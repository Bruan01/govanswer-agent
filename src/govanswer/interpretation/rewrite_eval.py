"""原话检索 vs 方案 A 改写检索的离线评测与脏模板过滤对照脚本。"""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import time
from typing import Any, Callable, Optional

from .interpreter import API_VERSION, interpret_turn_v1
from ..retrieval.knowledge import Document, Index, load_documents

DEFAULT_GUIDES_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "foshan-week1" / "guides.jsonl"
)
DEFAULT_QUERIES_PATH = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "foshan-week1"
    / "citizen_queries.jsonl"
)
DEFAULT_REGION = "佛山市三水区"


def strip_dirty_process_templates(doc: Document) -> Document:
    """过滤“办理流程”章节中与本事项无关的“未开放档案”脏模板行。"""
    cleaned_lines: list[str] = []
    in_process_section = False
    for line in doc.text.splitlines():
        if line.startswith("## 办理流程"):
            in_process_section = True
        elif line.startswith("## "):
            in_process_section = False
        if in_process_section and (
            "未开放档案" in line or "各级国家档案馆" in line
        ):
            continue
        cleaned_lines.append(line)
    return replace(doc, text="\n".join(cleaned_lines))


def load_query_dataset(path: Path = DEFAULT_QUERIES_PATH) -> list[dict[str, Any]]:
    """读取 JSONL 格式的模拟市民口语测试集。"""
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _rank_of_target(
    index: Index, query: str, target_matter: str, region: str = DEFAULT_REGION
) -> Optional[int]:
    hits = index.search(query, region=region, top_k=len(index.documents))
    for rank, doc in enumerate(hits, 1):
        if doc.id == target_matter:
            return rank
    return None


def _summarize_ranks(ranks: list[Optional[int]]) -> dict[str, float]:
    total = max(1, len(ranks))
    hit1 = sum(1 for r in ranks if r == 1)
    hit3 = sum(1 for r in ranks if r is not None and r <= 3)
    mrr = sum((1.0 / r) for r in ranks if r is not None) / total
    return {
        "count": float(len(ranks)),
        "hit1": hit1 / total,
        "hit3": hit3 / total,
        "mrr": mrr,
    }


def evaluate_nlu(
    rows: list[dict[str, Any]],
    interpreter_fn: Callable[[dict[str, Any]], dict[str, Any]] = interpret_turn_v1,
) -> dict[str, Any]:
    """在 72 条测试集上评测意图、目标、主体、事实与撤回/未知守卫准确率。"""
    metrics = {
        "total": len(rows),
        "matter_exact": 0,
        "goal_exact": 0,
        "subject_exact": 0,
        "facts_exact": 0,
        "unset_exact": 0,
        "cannot_confirm_exact": 0,
        "failures": [],
    }
    t0 = time.perf_counter()
    for row in rows:
        req = {
            "api_version": API_VERSION,
            "text": row["text"],
            "context": row["context"],
        }
        res = interpreter_fn(req)
        actual_set: dict[str, Any] = {}
        actual_unset: set[str] = set()
        for upd in res.get("fact_updates") or []:
            if upd["op"] == "unset":
                actual_unset.add(upd["field"])
                actual_set.pop(upd["field"], None)
            else:
                actual_set[upd["field"]] = upd["value"]
                actual_unset.discard(upd["field"])

        matter_ok = res.get("matter_candidates") == row["expected_matters"]
        goal_ok = res.get("goal") == row["expected_goal"]
        subject_ok = res.get("subject_id") == row["expected_subject"]
        facts_ok = actual_set == row["expected_facts"]
        unset_ok = actual_unset == set(row["expected_unset"])
        cc_ok = bool(res.get("cannot_confirm")) == bool(row["expected_cannot_confirm"])

        metrics["matter_exact"] += int(matter_ok)
        metrics["goal_exact"] += int(goal_ok)
        metrics["subject_exact"] += int(subject_ok)
        metrics["facts_exact"] += int(facts_ok)
        metrics["unset_exact"] += int(unset_ok)
        metrics["cannot_confirm_exact"] += int(cc_ok)

        if not (matter_ok and goal_ok and subject_ok and facts_ok and unset_ok and cc_ok):
            metrics["failures"].append({
                "id": row["id"],
                "text": row["text"],
                "expected": {
                    "matters": row["expected_matters"],
                    "goal": row["expected_goal"],
                    "subject": row["expected_subject"],
                    "facts": row["expected_facts"],
                    "unset": row["expected_unset"],
                    "cannot_confirm": row["expected_cannot_confirm"],
                },
                "actual": {
                    "matters": res.get("matter_candidates"),
                    "goal": res.get("goal"),
                    "subject": res.get("subject_id"),
                    "facts": actual_set,
                    "unset": sorted(actual_unset),
                    "cannot_confirm": res.get("cannot_confirm"),
                },
            })
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    metrics["avg_latency_ms"] = elapsed_ms / max(1, len(rows))
    return metrics


def evaluate_retrieval(
    guides_path: Path = DEFAULT_GUIDES_PATH,
    queries_path: Path = DEFAULT_QUERIES_PATH,
    filter_dirty: bool = True,
    interpreter_fn: Callable[[dict[str, Any]], dict[str, Any]] = interpret_turn_v1,
) -> dict[str, Any]:
    """对比“原话检索”与“改写后检索”在 12 份指南 BM25 索引上的 Top-1 / Top-3 / MRR。"""
    docs = load_documents(str(guides_path))
    if filter_dirty:
        docs = [strip_dirty_process_templates(doc) for doc in docs]
    index = Index(docs)
    rows = load_query_dataset(queries_path)

    single_raw_ranks: list[Optional[int]] = []
    single_rewritten_ranks: list[Optional[int]] = []
    dev_raw_ranks: list[Optional[int]] = []
    dev_rewritten_ranks: list[Optional[int]] = []
    eval_raw_ranks: list[Optional[int]] = []
    eval_rewritten_ranks: list[Optional[int]] = []
    multi_raw_ranks: list[Optional[int]] = []
    multi_rewritten_ranks: list[Optional[int]] = []

    improved: list[dict[str, Any]] = []
    degraded: list[dict[str, Any]] = []
    still_missed: list[dict[str, Any]] = []

    for row in rows:
        expected = row["expected_matters"]
        if len(expected) != 1:
            continue
        target = expected[0]
        res = interpreter_fn({
            "api_version": API_VERSION,
            "text": row["text"],
            "context": row["context"],
        })
        rewritten = res.get("rewritten_query") or row["text"]

        raw_rank = _rank_of_target(index, row["text"], target)
        rew_rank = _rank_of_target(index, rewritten, target)

        if row["category"] == "single_turn":
            single_raw_ranks.append(raw_rank)
            single_rewritten_ranks.append(rew_rank)
            if row["split"] == "dev":
                dev_raw_ranks.append(raw_rank)
                dev_rewritten_ranks.append(rew_rank)
            else:
                eval_raw_ranks.append(raw_rank)
                eval_rewritten_ranks.append(rew_rank)
        else:
            multi_raw_ranks.append(raw_rank)
            multi_rewritten_ranks.append(rew_rank)

        raw_sort = raw_rank if raw_rank is not None else 999
        rew_sort = rew_rank if rew_rank is not None else 999
        record = {
            "id": row["id"],
            "split": row["split"],
            "category": row["category"],
            "target": target,
            "text": row["text"],
            "rewritten": rewritten,
            "raw_rank": raw_rank,
            "rewritten_rank": rew_rank,
            "raw_top1": (index.search(row["text"], DEFAULT_REGION, 1)[0].id
                         if index.search(row["text"], DEFAULT_REGION, 1) else None),
            "rewritten_top1": (index.search(rewritten, DEFAULT_REGION, 1)[0].id
                               if index.search(rewritten, DEFAULT_REGION, 1) else None),
        }
        if rew_sort < raw_sort:
            improved.append(record)
        elif rew_sort > raw_sort:
            degraded.append(record)
        if rew_rank != 1:
            still_missed.append(record)

    return {
        "filter_dirty": filter_dirty,
        "single_turn_raw": _summarize_ranks(single_raw_ranks),
        "single_turn_rewritten": _summarize_ranks(single_rewritten_ranks),
        "dev_raw": _summarize_ranks(dev_raw_ranks),
        "dev_rewritten": _summarize_ranks(dev_rewritten_ranks),
        "eval_raw": _summarize_ranks(eval_raw_ranks),
        "eval_rewritten": _summarize_ranks(eval_rewritten_ranks),
        "multi_turn_raw": _summarize_ranks(multi_raw_ranks),
        "multi_turn_rewritten": _summarize_ranks(multi_rewritten_ranks),
        "improved": improved,
        "degraded": degraded,
        "still_missed": still_missed,
    }


def main() -> None:
    rows = load_query_dataset()
    nlu = evaluate_nlu(rows)
    raw_idx_eval = evaluate_retrieval(filter_dirty=False)
    clean_idx_eval = evaluate_retrieval(filter_dirty=True)

    print("=== 1. 方案 A NLU 解析评测（72 题全集） ===")
    total = nlu["total"]
    for key in (
        "matter_exact",
        "goal_exact",
        "subject_exact",
        "facts_exact",
        "unset_exact",
        "cannot_confirm_exact",
    ):
        print(f"  {key}: {nlu[key]}/{total} ({nlu[key] / total:.1%})")
    print(f"  avg_latency_ms: {nlu['avg_latency_ms']:.3f} ms/turn")
    if nlu["failures"]:
        print(f"  failures ({len(nlu['failures'])}):")
        for fail in nlu["failures"]:
            print("   ", json.dumps(fail, ensure_ascii=False))

    for label, report in (
        ("原文索引（未过滤未开放档案）", raw_idx_eval),
        ("清洗索引（已过滤未开放档案）", clean_idx_eval),
    ):
        print(f"\n=== 2. 检索对比：{label} ===")
        for part in ("single_turn", "dev", "eval", "multi_turn"):
            r = report[f"{part}_raw"]
            w = report[f"{part}_rewritten"]
            print(
                f"  [{part:11s}] 原话 Hit@1={r['hit1']:.1%} Hit@3={r['hit3']:.1%} MRR={r['mrr']:.3f} "
                f"| 改写 Hit@1={w['hit1']:.1%} Hit@3={w['hit3']:.1%} MRR={w['mrr']:.3f}"
            )
        print(
            f"  改善={len(report['improved'])} 题, 变差={len(report['degraded'])} 题, 改写后未排第一={len(report['still_missed'])} 题"
        )
        if report["degraded"]:
            print("  -- 改写后变差 Bad Cases --")
            for item in report["degraded"]:
                print("   ", json.dumps(item, ensure_ascii=False))
        if report["still_missed"]:
            print("  -- 改写后仍未排第一 --")
            for item in report["still_missed"]:
                print("   ", json.dumps(item, ensure_ascii=False))


if __name__ == "__main__":
    main()
