# -*- coding: utf-8 -*-
"""四种组合的对比实验：{fixed, struct} × {bm25, vector}。

用法：
    python -X utf8 evaluate.py

指标：对每个问题检索前 3 条，统计“正确内容出现在第 1 条 / 前 3 条”的比例。
判定“命中”：结果块的事项编号 == 标准答案事项编号，
且结果块的行范围与标准答案的原文行区间有重叠。
"""

import json
from pathlib import Path

from search import GovSearcher

BASE_DIR = Path(__file__).resolve().parent
QUESTIONS_PATH = BASE_DIR / "tests" / "questions.json"
RESULTS_DIR = BASE_DIR / "results"
META_PATH = BASE_DIR / "data" / "embedding_meta.json"

SPLITS = ["fixed", "struct"]
METHODS = ["bm25", "vector"]
COMBOS = [(s, m) for s in SPLITS for m in METHODS]


def is_hit(result, q):
    if result["doc_id"] != q["gold_doc"]:
        return False
    rs, re_ = result["line_start"], result["line_end"]
    for gs, ge in q["gold_ranges"]:
        if not (re_ < gs or rs > ge):
            return True
    return False


def main():
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    embedding_meta = {}
    if META_PATH.is_file():
        embedding_meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    searcher = GovSearcher()
    summary = []
    details = {}

    for split, method in COMBOS:
        combo = "%s+%s" % (split, method)
        top1_hits = top3_hits = 0
        rows = []
        for q in questions:
            results = searcher.search(q["query"], k=3, split=split, method=method)
            top1 = bool(results and is_hit(results[0], q))
            top3 = any(is_hit(r, q) for r in results)
            top1_hits += int(top1)
            top3_hits += int(top3)
            rows.append({
                "id": q["id"],
                "query": q["query"],
                "gold_doc": q["gold_doc"],
                "top1_hit": top1,
                "top3_hit": top3,
                "results": [
                    {
                        "rank": r["rank"],
                        "doc_id": r["doc_id"],
                        "section": r["section"],
                        "subsection": r["subsection"],
                        "lines": [r["line_start"], r["line_end"]],
                        "score": r["score"],
                        "hit": is_hit(r, q),
                    }
                    for r in results
                ],
            })
        n = len(questions)
        summary.append({
            "combo": combo,
            "split": split,
            "method": method,
            "n": n,
            "top1_hits": top1_hits,
            "top3_hits": top3_hits,
            "top1_rate": round(top1_hits / n, 4),
            "top3_rate": round(top3_hits / n, 4),
        })
        details[combo] = rows

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "eval_details.json").write_text(
        json.dumps({"summary": summary, "details": details},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 写一份方便阅读的 Markdown 报告
    lines = []
    lines.append("# 四种组合对比（团队问题集，%d 条单轮）" % len(questions))
    lines.append("")
    lines.append("测试集：`tests/questions.json`，来自王毅 `citizen_queries.jsonl` 的 single_turn 问题；其余 12 条多轮问题需接入问题理解/改写后再评测。")
    lines.append("")
    lines.append("命中定义：事项编号一致，且检索块的行范围与标注证据行区间重叠。")
    lines.append("")
    if embedding_meta:
        lines.append("向量模型：%s / %s（%s 维）" % (
            embedding_meta.get("provider", ""),
            embedding_meta.get("model", ""),
            embedding_meta.get("dimension", ""),
        ))
        lines.append("")
    lines.append("| 方案（切分 + 检索） | Top1 命中 | Top3 命中 |")
    lines.append("| --- | --- | --- |")
    for s in summary:
        lines.append("| %s + %s | %d/%d (%.1f%%) | %d/%d (%.1f%%) |" % (
            s["split"], s["method"],
            s["top1_hits"], s["n"], s["top1_rate"] * 100,
            s["top3_hits"], s["n"], s["top3_rate"] * 100,
        ))
    lines.append("")
    lines.append("## 逐题 Top1 是否命中")
    lines.append("")
    lines.append("| 题号 | 问题 | 标准事项 | " +
                 " | ".join("%s+%s" % (s, m) for s, m in COMBOS) + " |")
    lines.append("| --- | --- | --- | " + " | ".join(["---"] * len(COMBOS)) + " |")
    for i, q in enumerate(questions):
        marks = []
        for s, m in COMBOS:
            r = details["%s+%s" % (s, m)][i]
            marks.append("✓" if r["top1_hit"] else "✗")
        lines.append("| %s | %s | %s | %s |" % (
            q["id"], q["query"], q["gold_doc"], " | ".join(marks)))
    lines.append("")
    lines.append("## 没命中第 1 条时，第 1 条检索到了什么")
    lines.append("")
    for s, m in COMBOS:
        combo = "%s+%s" % (s, m)
        bad = [r for r in details[combo] if not r["top1_hit"]]
        lines.append("### %s（未命中 %d 题）" % (combo, len(bad)))
        lines.append("")
        for r in bad:
            if not r["results"]:
                lines.append("- %s：没有检索到任何结果" % r["id"])
                continue
            t = r["results"][0]
            lines.append("- %s（标准 %s）：第 1 条是 %s %s / %s，行 %d-%d，分数 %s" % (
                r["id"], r["gold_doc"], t["doc_id"], t["section"],
                t["subsection"], t["lines"][0], t["lines"][1], t["score"]))
        lines.append("")

    report_path = RESULTS_DIR / "eval_report.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")

    # 控制台打印总表
    print("%-14s %-12s %-12s" % ("方案", "Top1", "Top3"))
    if embedding_meta:
        print("向量模型：%s / %s（%s 维）" % (
            embedding_meta.get("provider", ""),
            embedding_meta.get("model", ""),
            embedding_meta.get("dimension", ""),
        ))
    print("-" * 40)
    for s in summary:
        print("%-14s %-12s %-12s" % (
            s["combo"],
            "%d/%d (%.1f%%)" % (s["top1_hits"], s["n"], s["top1_rate"] * 100),
            "%d/%d (%.1f%%)" % (s["top3_hits"], s["n"], s["top3_rate"] * 100),
        ))
    print("\n报告已写入：%s" % report_path)


if __name__ == "__main__":
    main()
