"""Validate the four datasets, replay inputs locally and export only reviewed references."""

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

from govanswer.interpretation.interpreter import VALID_GOALS, interpret_turn_v1
from govanswer.kg.query import KnowledgeGraph
from govanswer.retrieval.knowledge import Index, load_documents
from govanswer.app.pilot import create_pilot_workflow
from govanswer.app.workflow import Session

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/foshan"
SNAP = BASE / "stage1/20261228"
WEEK = ROOT / "data/foshan-week1/guides.jsonl"
MODULES = ("interpretation", "retrieval", "kg", "agent")
STATES = ("待标注", "已标注", "待讨论", "已复核", "剔除")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    values = {}
    for line in path.read_text(encoding="utf8").splitlines():
        r = json.loads(line)
        require(r["id"] not in values, f"{path} 重复编号 {r['id']}")
        values[r["id"]] = r
    return values


def label_ok(module, x, y, week, materials):
    if module == "interpretation":
        return (
            set(y) == {"matters", "goal", "facts", "unset", "cannot_confirm"}
            and isinstance(y["matters"], list)
            and set(y["matters"]) <= week.keys()
            and y["goal"] in VALID_GOALS | {None}
            and type(y["cannot_confirm"]) is bool
            and isinstance(y["facts"], dict)
            and isinstance(y["unset"], list)
            and not y["facts"].keys() & set(y["unset"])
        )
    if module == "kg":
        if set(y) == {"eligibility"}:
            return y["eligibility"] in ("eligible", "not_eligible", "unknown")
        return (
            set(y) == {"material", "status"}
            and y["material"].startswith("MAT-" + x["matter"] + "-")
            and y["status"] in ("required", "not_needed", "confirm")
        )
    if module == "retrieval":
        if set(y) != {"doc_id", "ranges"}:
            return False
        doc = y["doc_id"]
        if x["corpus"] == "stage1_materials":
            return (
                doc in materials
                and materials[doc]["region_code"] == x["region_code"]
                and materials[doc]["usage"] != "hold"
                and y["ranges"] == []
            )
        return (
            x["corpus"] == "week1"
            and doc in week
            and week[doc]["region_code"] == x["region_code"]
            and bool(y["ranges"])
            and all(1 <= a <= b <= len(week[doc]["text"].splitlines()) for a, b in y["ranges"])
        )
    return (
        set(y) == {"matter", "pending", "action", "check"}
        and y["matter"] in week.keys() | {None}
        and y["action"] in ("answer", "clarify", "partial", "clarify_matter", "unsupported")
        and (y["pending"] is None or isinstance(y["pending"], str))
        and bool(y["check"].strip())
    )


def review(module, folder):
    week, materials = read(WEEK), read(SNAP / "materials.jsonl")
    graph = KnowledgeGraph.load() if module == "kg" else None
    inputs = read(folder / "inputs.jsonl")
    needed = {(k, i + 1) for k, r in inputs.items() for i in range(len(r["input"].get("turns", [None])))}
    approved = {}
    counts = Counter()
    seen = set()
    with (folder / "review.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            key, t = row["编号"], int(row["轮次"])
            require((key, t) in needed - seen, f"{key}/{t} 编号或轮次缺失、重复")
            seen.add((key, t))
            state = row["状态"].strip()
            require(state in STATES, f"{key} 无效状态")
            counts[state] += 1
            x = inputs[key]["input"]
            if module == "agent":
                require(x["turns"][t - 1] == row["输入摘要"], f"{key} 轮次不一致")
            if module in ("interpretation", "retrieval"):
                require(
                    row["输入摘要"].split(" | ")[0] == x.get("text", x.get("query")), f"{key} 输入不一致"
                )
            if state in ("剔除", "待讨论"):
                require(row["备注"].strip(), f"{key} 缺少{state}原因")
            if state == "剔除":
                continue
            where = row["核对原文"].strip()
            require(where, f"{key} 缺少核对原文")
            label = json.loads(row["修订标注"].strip() or row["候选标注"])
            require(label_ok(module, x, label, week, materials), f"{key} 标注字段或引用有误")
            if module == "kg":
                require(where.startswith(x["matter"] + "@"), f"{key} 指南与图谱事项不一致")
                if "material" in label:
                    ids = {r["id"] for r in graph.materials_for_matter(x["matter"])}
                    require(label["material"] in ids, f"{key} 图谱材料不存在")
            if module == "retrieval":
                doc = label["doc_id"]
                if x["corpus"] == "stage1_materials":
                    mat = materials[doc]
                    source = f"{mat['parent_id']}@{mat['version']} 材料表第{mat['position']}项"
                    require(where == source, f"{key} 材料定位与标注不一致")
                else:
                    require(where.startswith(doc + "@"), f"{key} 指南与标注不一致")
            if where.startswith("FS-"):
                m = re.fullmatch(r"(FS-\d{3})@(\d+):L(\d+)-L(\d+)", where)
                require(
                    m
                    and m[1] in week
                    and m[2] == str(week[m[1]]["version"])
                    and 1 <= int(m[3]) <= int(m[4]) <= len(week[m[1]]["text"].splitlines()),
                    f"{key} 无效指南引用",
                )
                if module == "retrieval":
                    require(
                        all(int(m[3]) <= a <= b <= int(m[4]) for a, b in label["ranges"]),
                        f"{key} 证据行超出核对原文范围",
                    )
            author, checker = row["标注人"].strip(), row["复核人"].strip()
            if state in ("已标注", "已复核"):
                require(author, f"{key} 缺少标注人")
            if state == "已复核":
                require(checker and author != checker, f"{key} 需要不同的复核人")
                approved[key, t] = dict(label=label, source=where)
    require(seen == needed, f"{module} 有未对齐的输入和标注行")
    results = []
    for key, r in inputs.items():
        n = len(r["input"].get("turns", [None]))
        if all((key, t) in approved for t in range(1, n + 1)):
            results.append(dict(id=key, labels=[approved[key, t] for t in range(1, n + 1)]))
    return inputs, counts, results


def replay(module, inputs):
    """No reference files are passed to a model or adapter."""
    if module == "kg":
        graph = KnowledgeGraph.load()
    if module == "retrieval":
        indexes = {
            "week1": Index(load_documents(str(WEEK))),
            "stage1_materials": Index(load_documents(str(SNAP / "materials.jsonl"))),
        }
        regions = {r["region_code"]: r["region"] for r in read(SNAP / "materials.jsonl").values()}
    if module == "agent":
        workflow = create_pilot_workflow()
    for k, row in inputs.items():
        x = row["input"]
        if module == "interpretation":
            prediction = interpret_turn_v1(x)
            require(prediction["status"] != "error", k)
        elif module == "kg":
            result = graph.evaluate(x["matter"], x["facts"])
            prediction = dict(
                eligibility=result["eligibility"],
                materials={m["id"]: m["status"] for m in result["materials"]},
            )
        elif module == "retrieval":
            hits = indexes[x["corpus"]].search(x["query"], regions[x["region_code"]], top_k=5)
            prediction = [doc.id for doc in hits]
        else:
            state = Session()
            prediction = []
            for text in x["turns"]:
                turn = workflow.handle_turn(state, text)
                state = turn.state
                prediction.append(
                    dict(
                        action=turn.action,
                        matter=turn.case.matter if turn.case else None,
                        pending=turn.case.pending if turn.case else None,
                        reply=turn.reply,
                        evidence=[
                            f"{e.matter}@{e.version}:L{e.lines.start}-L{e.lines.end}"
                            for e in turn.evidence
                        ],
                    )
                )
        yield dict(id=k, prediction=prediction)


def write(path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf8")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--replay", action="store_true", help="离线运行现有模块，保存预测")
    p.add_argument("--export", action="store_true", help="导出已完成人工复核的参考答案")
    args = p.parse_args()
    for module in MODULES:
        inputs, counts, approved = review(module, BASE / "eval-v1" / module)
        print(module, len(inputs), dict(counts), "完整复核", len(approved))
        out = ROOT / "var/foshan/eval-v1"
        if args.replay or args.export:
            out.mkdir(parents=True, exist_ok=True)
        if args.replay:
            write(out / (module + ".predictions.jsonl"), replay(module, inputs))
        if args.export:
            write(out / (module + ".approved.jsonl"), approved)


if __name__ == "__main__":
    main()
