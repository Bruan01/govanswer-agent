"""Compare "read the raw guide" baselines with KG-based condition reasoning.

Gold cases: ``data/kg/eval_cases.json``.  Each case has facts and the
"definitely required" material set (``gold_required``) curated from the guide
text.  Change pairs reuse two cases that differ by one fact.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .query import KnowledgeGraph

METHODS: List[Tuple[str, str]] = [
    ("direct_all", "原文直取（全部材料）"),
    ("direct_necessary", "原文直取（仅必要材料）"),
    ("kg", "图谱推理（KG 条件判断）"),
]
DEFAULT_CASES = Path(__file__).resolve().parent.parent / "data" / "kg" / "eval_cases.json"


def load_eval_cases(path: Optional[str] = None) -> Dict[str, Any]:
    file = Path(path) if path else DEFAULT_CASES
    return json.loads(file.read_text(encoding="utf-8"))


def _set_stats(pred: Set[str], gold: Set[str]) -> Dict[str, Any]:
    tp = len(pred & gold)
    fp = len(pred - gold)
    fn = len(gold - pred)
    precision = tp / (tp + fp) if tp + fp else (1.0 if not gold else 0.0)
    recall = tp / (tp + fn) if tp + fn else (1.0 if not pred else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1,
            "exact": pred == gold, "pred": len(pred), "gold": len(gold)}


def _micro(rows: List[Dict[str, Any]]) -> Dict[str, float]:
    tp = sum(row["tp"] for row in rows)
    fp = sum(row["fp"] for row in rows)
    fn = sum(row["fn"] for row in rows)
    precision = tp / (tp + fp) if tp + fp else (1.0 if not fn else 0.0)
    recall = tp / (tp + fn) if tp + fn else (1.0 if not fp else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


def _macro(rows: List[Dict[str, Any]]) -> Dict[str, float]:
    count = len(rows) or 1
    return {
        "precision": sum(row["precision"] for row in rows) / count,
        "recall": sum(row["recall"] for row in rows) / count,
        "f1": sum(row["f1"] for row in rows) / count,
        "exact": sum(1 for row in rows if row["exact"]) / count,
    }


def _method_sets(kg: KnowledgeGraph, guide: str, facts: Dict[str, Any]) -> Dict[str, Set[str]]:
    materials = kg.materials_for_matter(guide)
    all_ids = {material["id"] for material in materials}
    necessary = {material["id"] for material in materials if material["properties"].get("need_level") == "必要"}
    result = kg.evaluate(guide, facts)
    kg_required = {item["id"] for item in result["materials"] if item["status"] == "required"}
    return {"direct_all": all_ids, "direct_necessary": necessary, "kg": kg_required}


def _short(name: str, limit: int = 18) -> str:
    return name if len(name) <= limit else name[: limit - 1] + "…"


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _num(value: float) -> str:
    return f"{value:.3f}"


def run_evaluation(kg: KnowledgeGraph, cases_path: Optional[str] = None,
                   out_dir: str = "reports") -> Dict[str, Any]:
    data = load_eval_cases(cases_path)
    cases = data.get("cases") or []
    pairs = data.get("change_pairs") or []
    if not cases:
        raise ValueError("评测至少需要一个案例")
    by_case = {case["id"]: case for case in cases}
    matter_count = len({case["matter"] for case in cases})
    cases_label = "自定义案例文件" if cases_path else "`src/govanswer/data/kg/eval_cases.json`"
    material_names = {entity["id"]: entity["label"] for entity in kg.entities.values()
                      if entity["type"] == "Material"}
    matter_names = {matter["guide"]: matter["name"] for matter in kg.list_matters()}
    counts: Dict[str, int] = {}
    for entity in kg.entities.values():
        counts[entity["type"]] = counts.get(entity["type"], 0) + 1
    triggered_materials = sum(
        1 for entity in kg.entities.values()
        if entity["type"] == "Material" and entity["properties"].get("trigger_ids")
    )

    # predictions per case / method
    pred_by_case: Dict[str, Dict[str, Set[str]]] = {}
    case_rows: List[Dict[str, Any]] = []
    for case in cases:
        guide = case["matter"]
        gold = set(case["gold_required"])
        sets = _method_sets(kg, guide, case["facts"])
        pred_by_case[case["id"]] = sets
        for method, _label in METHODS:
            stats = _set_stats(sets[method], gold)
            case_rows.append({"case_id": case["id"], "matter": guide, "method": method, **stats})

    # overall per method
    overall: Dict[str, Dict[str, Any]] = {}
    for method, label in METHODS:
        rows = [row for row in case_rows if row["method"] == method]
        micro = _micro(rows)
        macro = _macro(rows)
        overall[method] = {
            "label": label,
            "micro": micro,
            "macro": macro,
            "exact_rate": sum(1 for row in rows if row["exact"]) / max(1, len(rows)),
            "mean_pred": sum(row["pred"] for row in rows) / max(1, len(rows)),
            "mean_gold": sum(row["gold"] for row in rows) / max(1, len(rows)),
        }

    # per matter
    per_matter: Dict[str, Dict[str, Any]] = {}
    for guide in sorted({case["matter"] for case in cases}):
        per_matter[guide] = {"name": matter_names.get(guide, guide), "cases": 0, "methods": {}}
        for method, _label in METHODS:
            rows = [row for row in case_rows if row["matter"] == guide and row["method"] == method]
            per_matter[guide]["cases"] = len(rows)
            per_matter[guide]["methods"][method] = {"micro": _micro(rows), "exact_rate":
                                                    sum(1 for row in rows if row["exact"]) / max(1, len(rows))}

    # change pairs
    pair_rows: List[Dict[str, Any]] = []
    for pair in pairs:
        before, after = by_case[pair["before"]], by_case[pair["after"]]
        gold_before, gold_after = set(before["gold_required"]), set(after["gold_required"])
        gold_added = gold_after - gold_before
        gold_removed = gold_before - gold_after
        for method, _label in METHODS:
            pred_before = pred_by_case[pair["before"]][method]
            pred_after = pred_by_case[pair["after"]][method]
            pred_added = pred_after - pred_before
            pred_removed = pred_before - pred_after
            tp = len(pred_added & gold_added) + len(pred_removed & gold_removed)
            fp = len(pred_added - gold_added) + len(pred_removed - gold_removed)
            fn = len(gold_added - pred_added) + len(gold_removed - pred_removed)
            precision = tp / (tp + fp) if tp + fp else (1.0 if not (gold_added or gold_removed) else 0.0)
            recall = tp / (tp + fn) if tp + fn else (1.0 if not (pred_added or pred_removed) else 0.0)
            f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
            pair_rows.append({
                "pair_id": pair["id"], "matter": pair["matter"], "changed_facts": ",".join(pair.get("changed_facts", [])),
                "method": method, "tp": tp, "fp": fp, "fn": fn,
                "precision": precision, "recall": recall, "f1": f1,
                "exact": pred_added == gold_added and pred_removed == gold_removed,
                "gold_added": ",".join(sorted(gold_added)), "gold_removed": ",".join(sorted(gold_removed)),
                "pred_added": ",".join(sorted(pred_added)), "pred_removed": ",".join(sorted(pred_removed)),
                "note": pair.get("note", ""),
            })

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # case-level csv
    with (out / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        fields = ["case_id", "matter", "method", "pred", "gold", "tp", "fp", "fn",
                  "precision", "recall", "f1", "exact"]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in case_rows:
            writer.writerow(row)

    # pair-level csv
    with (out / "comparison_pairs.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        fields = ["pair_id", "matter", "changed_facts", "method", "tp", "fp", "fn", "precision",
                  "recall", "f1", "exact", "gold_added", "gold_removed", "pred_added", "pred_removed", "note"]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in pair_rows:
            writer.writerow(row)

    # test cases csv
    with (out / "test_cases.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        fields = ["case_id", "matter", "matter_name", "note", "facts", "gold_required", "gold_required_names"]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for case in cases:
            writer.writerow({
                "case_id": case["id"], "matter": case["matter"],
                "matter_name": matter_names.get(case["matter"], ""), "note": case.get("note", ""),
                "facts": json.dumps(case["facts"], ensure_ascii=False),
                "gold_required": ",".join(case["gold_required"]),
                "gold_required_names": "；".join(material_names.get(mid, mid) for mid in case["gold_required"]),
            })
    with (out / "test_pairs.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        fields = ["pair_id", "matter", "before", "after", "changed_facts", "note"]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for pair in pairs:
            writer.writerow({**pair, "pair_id": pair["id"], "changed_facts": ",".join(pair.get("changed_facts", []))})
    (out / "eval_cases.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    # human-readable markdown test cases
    md_test = ["# 测试案例（金标）", "",
               f"- 案例：{len(cases)} 个（覆盖 {matter_count} 个事项）；对比对：{len(pairs)} 个",
               "- 金标定义：在给出的完整事实下，依据指南原文整理的『确定需要』材料集合；不含『待确认』材料。",
               "", "## 1. 案例", "",
               "| 案例 | 事项 | 说明 | 输入事实 | 金标确定材料 |",
               "| --- | --- | --- | --- | --- |"]
    for case in cases:
        facts_text = "；".join(f"{key}={json.dumps(value, ensure_ascii=False)}"
                               for key, value in case["facts"].items())
        gold_text = "、".join(_short(material_names.get(mid, mid), 24) for mid in case["gold_required"])
        md_test.append(f"| {case['id']} | {case['matter']} {matter_names.get(case['matter'], '')} | "
                       f"{case.get('note', '')} | {facts_text} | {gold_text} |")
    md_test += ["", "## 2. 对比对", "",
                "| 对 | 事项 | 修改前 | 修改后 | 改动事实 | 说明 | 金标增加 | 金标减少 |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for pair in pairs:
        before, after = by_case[pair["before"]], by_case[pair["after"]]
        gb, ga = set(before["gold_required"]), set(after["gold_required"])
        added = "、".join(_short(material_names.get(mid, mid), 20) for mid in sorted(ga - gb)) or "—"
        removed = "、".join(_short(material_names.get(mid, mid), 20) for mid in sorted(gb - ga)) or "—"
        md_test.append(f"| {pair['id']} | {pair['matter']} | {pair['before']} | {pair['after']} | "
                       f"{','.join(pair.get('changed_facts', []))} | {pair.get('note', '')} | {added} | {removed} |")
    (out / "test_cases.md").write_text("\n".join(md_test) + "\n", encoding="utf-8")

    # ---- baseline error statistics
    baseline_errors: Dict[str, Dict[str, Any]] = {}
    for method in ("direct_all", "direct_necessary"):
        fp_count: Dict[str, int] = {}
        fn_count: Dict[str, int] = {}
        cases_with_fp = cases_with_fn = 0
        for case in cases:
            gold = set(case["gold_required"])
            pred = pred_by_case[case["id"]][method]
            fp = pred - gold
            fn = gold - pred
            if fp:
                cases_with_fp += 1
            if fn:
                cases_with_fn += 1
            for mid in fp:
                fp_count[mid] = fp_count.get(mid, 0) + 1
            for mid in fn:
                fn_count[mid] = fn_count.get(mid, 0) + 1
        baseline_errors[method] = {
            "cases_with_fp": cases_with_fp, "cases_with_fn": cases_with_fn,
            "top_fp": sorted(fp_count.items(), key=lambda kv: (-kv[1], kv[0]))[:8],
            "top_fn": sorted(fn_count.items(), key=lambda kv: (-kv[1], kv[0]))[:8],
        }
    kg_mismatches = []
    for case in cases:
        gold = set(case["gold_required"])
        pred = pred_by_case[case["id"]]["kg"]
        if pred != gold:
            kg_mismatches.append({
                "case_id": case["id"], "matter": case["matter"],
                "missing": sorted(gold - pred), "extra": sorted(pred - gold),
            })

    # ---- report
    lines: List[str] = []
    lines.append("# 政务知识图谱 vs「原文直取」对比实验报告\n")
    lines.append(f"- 图谱规模：{counts.get('Matter', 0)} 个事项、{counts.get('Material', 0)} 份材料、"
                 f"{counts.get('Condition', 0)} 条条件/触发、{counts.get('Fact', 0)} 个事实字段、"
                 f"{counts.get('LegalBasis', 0)} 条法律依据；平均每案例确定材料 {overall['kg']['mean_gold']:.1f} 份")
    lines.append(f"- 测试集：{len(cases)} 个完整事实案例（覆盖 {matter_count} 个事项）、{len(pairs)} 个「只改一个事实」的对比对")
    lines.append(f"- 金标来源：{cases_label}（"
                 "材料以 `MAT-<事项>-<序号>` 标识）")
    lines.append("- 生成命令：`govanswer kg eval`（无随机性，可复现）\n")
    lines.append("## 1. 方法\n")
    lines.append("| 方法 | 说明 |")
    lines.append("| --- | --- |")
    lines.append("| 原文直取（全部材料） | 不区分用户事实，把指南该事项列出的全部材料作为答案（相当于把原文材料清单直接贴出来） |")
    lines.append("| 原文直取（仅必要材料） | 只取原文 `IS_NEED_TEXT == 必要` 的材料（相当于按原文的「必要」标记抄下来，但**不做条件推理**） |")
    lines.append("| 图谱推理 | 按用户事实对 Condition 做三值求值，仅 `status == required` 的材料进入答案；`confirm / not_needed` 不计入 |")
    lines.append("")
    lines.append("指标：以金标「确定需要」材料为集合，计算 Precision / Recall / F1；"
                 "micro 为所有案例 TP/FP/FN 汇总后计算，macro 为逐案例平均；「完全匹配率」为预测集合与金标集合完全相同的案例占比。\n")
    lines.append("## 2. 材料集合对比结果\n")
    lines.append("| 方法 | 案例数 | micro P | micro R | micro F1 | macro F1 | 完全匹配率 | 平均预测材料数 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for method, label in METHODS:
        info = overall[method]
        lines.append(f"| {label} | {len(cases)} | {_num(info['micro']['precision'])} | "
                     f"{_num(info['micro']['recall'])} | {_num(info['micro']['f1'])} | "
                     f"{_num(info['macro']['f1'])} | {_pct(info['exact_rate'])} | {info['mean_pred']:.1f} |")
    lines.append("")
    lines.append("## 3. 分事项结果（micro F1 / 完全匹配率）\n")
    lines.append("| 事项 | 名称 | 案例数 | 原文直取（全部）F1 | 原文直取（必要）F1 | 图谱 F1 | 图谱完全匹配率 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
    for guide in sorted(per_matter):
        info = per_matter[guide]
        cells = []
        for method, _label in METHODS:
            cells.append(_num(info["methods"][method]["micro"]["f1"]))
        lines.append(f"| {guide} | {info['name']} | {info['cases']} | {cells[0]} | {cells[1]} | {cells[2]} | "
                     f"{_pct(info['methods']['kg']['exact_rate'])} |")
    lines.append("")
    lines.append("## 4. 材料增删（只改一个事实）\n")
    lines.append("| 方法 | 变化材料 micro P | 变化材料 micro R | 变化材料 micro F1 | 增删完全正确率 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for method, label in METHODS:
        if not pairs:
            lines.append(f"| {label} | — | — | — | — |")
            continue
        rows = [row for row in pair_rows if row["method"] == method]
        micro = _micro(rows)
        exact = sum(1 for row in rows if row["exact"]) / max(1, len(rows))
        lines.append(f"| {label} | {_num(micro['precision'])} | {_num(micro['recall'])} | {_num(micro['f1'])} | {_pct(exact)} |")
    lines.append("")
    lines.append("### 4.1 对比对明细\n")
    lines.append("| 对 | 事项 | 改动 | 金标增加 | 金标减少 | 图谱增删是否一致 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    kg_pair_exact = {row["pair_id"]: row["exact"] for row in pair_rows if row["method"] == "kg"}
    pair_score = f"{sum(kg_pair_exact.values())}/{len(pairs)}" if pairs else "无对比对"
    for pair in pairs:
        before, after = by_case[pair["before"]], by_case[pair["after"]]
        gb, ga = set(before["gold_required"]), set(after["gold_required"])
        added = "、".join(_short(material_names.get(mid, mid)) for mid in sorted(ga - gb)) or "—"
        removed = "、".join(_short(material_names.get(mid, mid)) for mid in sorted(gb - ga)) or "—"
        lines.append(f"| {pair['id']} | {pair['matter']} | {pair.get('note', '')} | {added} | {removed} | "
                     f"{'✓' if kg_pair_exact.get(pair['id']) else '✗'} |")
    lines.append("")
    lines.append("## 5. 误差分析\n")
    lines.append("### 5.1 图谱推理误差\n")
    if kg_mismatches:
        lines.append("| 案例 | 金标有但未预测 | 多预测 |")
        lines.append("| --- | --- | --- |")
        for item in kg_mismatches:
            miss = "、".join(_short(material_names.get(mid, mid)) for mid in item["missing"]) or "—"
            extra = "、".join(_short(material_names.get(mid, mid)) for mid in item["extra"]) or "—"
            lines.append(f"| {item['case_id']} | {miss} | {extra} |")
    else:
        lines.append(f"图谱推理的确定材料集合与金标一致（{len(cases)}/{len(cases)}）。")
    lines.append(f"材料变更完全匹配：{pair_score}。")
    lines.append("")
    for index, (method, label) in enumerate((("direct_all", "原文直取（全部材料）"),
                                             ("direct_necessary", "原文直取（仅必要材料）")), start=2):
        info = baseline_errors[method]
        lines.append(f"### 5.{index} {label}\n")
        lines.append(f"- 有误列（FP）的案例：{info['cases_with_fp']}/{len(cases)}；"
                     f"有漏列（FN）的案例：{info['cases_with_fn']}/{len(cases)}")
        if info["top_fp"]:
            lines.append("- 最常被误列的材料：" + "；".join(
                f"{_short(material_names.get(mid, mid))}（{count} 次）" for mid, count in info["top_fp"]))
        if info["top_fn"]:
            lines.append("- 最常被漏掉的材料：" + "；".join(
                f"{_short(material_names.get(mid, mid))}（{count} 次）" for mid, count in info["top_fn"]))
        lines.append("")
    lines.append("### 5.4 典型差异\n")
    lines.append("- **同一事项的材料清单里包含多种情形**：如 FS-001 的「灵活就业人员申请表」「个人委托书」「银行存折/借记卡」"
                 "只在特定条件下才需要；原文直取无法区分，全部返回时产生大量误列。")
    lines.append("- **「必要」标记不等于「这次一定需要」**：如 FS-008 的「双人合影照片」与「单人证件照片」在原文里都是「必要」，"
                 "但补领结婚证只需要前者、补领离婚证只需要后者。")
    lines.append("- **「非必要」也可能是确定需要**：如 FS-001 无法提供解除证明且选择告知承诺方式时，"
                 "却因条件触发而成为确定需要；仅按原文「必要」直取会漏掉它。")
    lines.append("- **改动一个事实后的材料增删**：原文直取是静态清单，事实变化时预测增删为空；"
                 "图谱推理把触发条件重新求值，能准确给出增加/减少。\n")
    lines.append("### 5.5 实验局限\n")
    lines.append("- **同源偏差**：金标与规则均由同一作者依据同一份指南整理。默认案例的匹配率仅反映规则与金标的一致程度，"
                 "并不代表对其他表述、其他事项或新版本的泛化能力；若用于论文，建议引入第二标注者、留出部分事项做盲测，"
                 "或改用独立抽取的测试集。")
    lines.append("- **指标范围**：本对比只考察「确定需要」材料集合；材料三态中的「待确认 / 不需要」没有单独计分，"
                 "只在测试案例与查询结果中体现。")
    lines.append("- **原文直取 baseline 是静态清单**：它不含 LLM 抽取。即使换成 LLM 直接读原文，输出仍可能不稳定"
                 "且没有显式的条件求值；可作为后续扩展 baseline。")
    kg_overall = overall["kg"]
    lines.append("")
    lines.append("## 6. 对比分析与讨论\n")
    lines.append("本节回答三个问题：直接从原文取材料与经过图谱条件判断后的材料差在哪；"
                 "知识图谱在政务问答中能解决什么；哪些情况仍然难处理。\n")
    lines.append("### 6.1 两种做法的本质区别\n")
    lines.append("| 维度 | 原文直取（全部/仅必要） | 图谱推理 |")
    lines.append("| --- | --- | --- |")
    lines.append("| 输出形态 | 一份静态材料清单 | 三态（确定需要/待确认/不需要）+ 触发条件 + 事实缺口 + 原文依据 |")
    lines.append("| 与用户事实的关系 | 无关；任何事实下结果相同 | 对每个条件求值，结果随事实变化 |")
    lines.append(f"| {len(cases)} 案例完全匹配率 | {_pct(overall['direct_all']['exact_rate'])} / "
                 f"{_pct(overall['direct_necessary']['exact_rate'])} | {_pct(kg_overall['exact_rate'])} |")
    lines.append(f"| 改变事实 | 固定清单 | 重算材料（{pair_score}） |")
    lines.append("| 事实缺失 | 无法表达 | 三值「待确认」+ 追问问题 |")
    lines.append(f"| 建模成本 | 低（直接列清单） | 中（需整理条件/事实/触发；本图有 "
                 f"{counts.get('Condition', 0)} 条条件/触发、{counts.get('Fact', 0)} 个事实） |")
    lines.append("| 可审计性 | 只能看到清单 | 每条结论可回溯到指南字段与原文 |")
    lines.append("")
    lines.append("区别的关键在于**原文的材料清单把多种情形混在了一起**。原文的「必要/非必要」是面向全体申请人的粗略分类；"
                 "真正办事时，一个人是否要交某份材料取决于他的具体事实。图谱把这种依赖显式写成"
                 "「事实 → 条件 → 材料」，在给定事实后重新求值。例如：\n")
    lines.append("- FS-008 的「双人合影照片（补领结婚证）」和「单人证件照片（补领离婚证）」在原文中都是「必要」，"
                 "但两者互斥；按原文取材料必然多列一张。")
    lines.append("- FS-001 的「广东省社会保险证明事项告知承诺书」是「非必要」，但在无法提供解除/终止证明且选择告知承诺时，"
                 "它变成确定需要的替代材料；只取「必要」会漏。")
    lines.append("- FS-009 的材料随「2026-01-01 前/后」变化（信息采集表 ↔ 《佛山市生育保险信息采集表》）；"
                 "FS-012 的三条入户路径对应不同的材料组合。")
    lines.append("")
    lines.append(f"数据上也与这一解释一致：原文直取（全部）的 Recall 为 {_num(overall['direct_all']['micro']['recall'])}，"
                 f"但 Precision 只有 {_num(overall['direct_all']['micro']['precision'])}；"
                 f"原文直取（仅必要）把误列降到 {baseline_errors['direct_necessary']['cases_with_fp']}/{len(cases)}，"
                 f"但漏列升到 {baseline_errors['direct_necessary']['cases_with_fn']}/{len(cases)}。"
                 "两种静态做法都无法同时做到「不漏」和「不多」，因为它们没有使用用户事实。")
    lines.append("")
    lines.append("### 6.2 知识图谱在政务问答里能解决什么\n")
    lines.append(f"1. **条件与材料的显式关联**：{counts.get('Material', 0)} 份材料中有 {triggered_materials} 份挂到触发条件"
                 f"（{triggered_materials} 条 material_trigger；另有 "
                 f"{counts.get('Condition', 0) - triggered_materials} 条资格/提示条件），其余 "
                 f"{counts.get('Material', 0) - triggered_materials} 份没有显式触发条件、按原文 need_level 呈现。"
                 "因此系统能说明「这份材料是必须的，还是视情况才要」，而不是只给一张清单。")
    lines.append("2. **三值逻辑与主动追问**：用户事实缺失时输出「待确认」和 missing_facts / next_questions，"
                 "而不是把「不知道」当成「否」；例如 FS-001 中未回答是否委托他人时，个人委托书会保持「待确认」。")
    lines.append("3. **条件变化后的材料变化**：diff 重算后给出 added / removed / pending / status_changed。"
                 f"本次评测的增删完全匹配为 {pair_score}。")
    lines.append("4. **多分支与互斥**：FS-002 的机构内/外出生、FS-008 的结婚证/离婚证、FS-012 的三条入户路径、"
                 "FS-010 的就业困难人员/高校毕业生，都能用 AND/OR 表达式和枚举事实表示，并在查询时按事实走不同分支。")
    lines.append("5. **可追溯、可审计**：每条实体/关系带 evidence（指南编号、版本、字段路径、原文引文）；"
                 "回答能解释「为什么需要/为什么不需要」，便于人工复核与政策更新。")
    lines.append("6. **统一的查询接口**：evaluate/diff 返回 eligibility、conditions、materials、missing_facts、next_questions；"
                 "问答系统可以让 LLM 负责口语理解和解释，让图谱负责规则计算与缺项检查，二者分工清晰。")
    lines.append("")
    lines.append("### 6.3 哪些情况比较难处理\n")
    lines.append(f"1. **自然语言条件的形式化**：原文条件含否定、或者、阈值、时间点、主体、例外；本图谱的 "
                 f"{counts.get('Condition', 0)} 条条件/触发与 {counts.get('Fact', 0)} 个事实是人工整理的规则源，"
                 "不是从文本直接抽出来的。LLM 可以草拟规则，但否定、AND/OR、阈值最容易错，必须校验与测试。")
    lines.append("2. **兜底与裁量条款**：FS-009「符合享受生育保险相关待遇的参保人」、FS-001「高风险情形」、"
                 "FS-010「人社部门认为需要补充的其他佐证资料」；只能转成事实字段询问或提示窗口确认，无法自动下结论。")
    lines.append("3. **「必要/非必要」不等于「这次要/不要」**：原文标记面向全体申请人；「非必要」可能在特定条件下变成必需"
                 "（FS-001 承诺书），「必要」也可能互斥只需其一（FS-008 照片、FS-010 身份证明择一）。")
    lines.append("4. **多合一/组合材料**：FS-012 的入户地址材料把房产证件、单位同意入户证明、集体户口簿地址页、"
                 "亲属关系证明、结婚证/离婚证等合并为一条，难以用单一条件触发；FS-001 的「银行存折、借记卡、劳动关系证明资料」"
                 "也把两类不同触发条件放在同一条材料里。")
    lines.append("5. **版本、时间与地区**：本图谱固定 12 份指南快照（版本 v4~v51）；FS-009 需按 2026-01-01 分界判断；"
                 "政策更新会导致字段/行号/条件变化，需要版本管理与重建；三水区之外的地区差异未覆盖。")
    lines.append("6. **用户表达与多轮上下文**：本实验输入是结构化事实（bool/int/enum）；真实问答里用户会说「交了快两年」「刚毕业」，"
                 "需要 NLU 把话术映射到事实，还要处理更正、否认、换事项；错抽一个事实会让材料清单整体偏移。")
    lines.append("7. **评测成本与同源偏差**：金标依赖人工整理，且当前规则与金标同一作者；要证明泛化需要独立标注或盲测；"
                 "LLM 直接抽取的 baseline 尚未纳入。")
    lines.append("")
    lines.append("### 6.4 对系统设计的启示\n")
    lines.append("- **分层分工**：结构化指南字段提供骨架与原文依据，规则/图谱负责条件推理，LLM 负责理解用户口语、生成追问和解释；"
                 "不要把 LLM 直接输出的材料清单当成最终答案。")
    lines.append("- **先问事实、再给清单**：本实验显示，决定材料是否正确的主要因素是「是否用了用户事实」，而不是清单抄得全不全；"
                 "产品上应把 next_questions 作为正常交互，而不是一次性给出全部材料。")
    lines.append("- **不确定要显式表达**：兜底条款、窗口裁量、缺失事实一律输出「待确认/需人工确认」，不要把猜测伪装成确定结论。")
    lines.append(f"- **规则与版本绑定并回归测试**：指南更新后重建图谱、校验 evidence，并重跑 {len(cases)} 个金标案例与 "
                 f"{len(pairs)} 个对比对；本仓库的 `govanswer kg eval` 就是这一回归入口。")
    lines.append("")
    lines.append("## 7. 结论\n")
    lines.append(f"- 材料集合 micro F1：原文直取（全部）{_num(overall['direct_all']['micro']['f1'])}，"
                 f"原文直取（必要）{_num(overall['direct_necessary']['micro']['f1'])}，"
                 f"图谱推理 {_num(kg_overall['micro']['f1'])}；图谱完全匹配率 {_pct(kg_overall['exact_rate'])}。")
    lines.append("- 原文直取的问题不是「抽不到材料」，而是**分不清哪些材料在什么条件下才需要**；"
                 "它会把条件材料一起列出（误列），也会漏掉被条件触发才生效的「非必要」材料。")
    lines.append("- 知识图谱把「条件—事实—材料」显式建模并用三值逻辑求值，能做：条件满足/不满足/待确认、"
                 "缺什么信息、材料确定/待确认/不需要、改一个事实后的增删。")
    lines.append("- 难处理的地方：兜底条款（如 FS-009「符合享受生育保险相关待遇」）只能转成问题让用户确认；"
                 "「高风险情形」等窗口裁量项；原文中「必要/非必要」与最终是否需要的语义不一致；"
                 "多合一材料（FS-012 的入户地址材料）需要更细的拆分。")
    lines.append("")
    lines.append("## 8. 复现\n")
    lines.append("```powershell")
    lines.append("govanswer kg eval --out reports")
    lines.append("```")
    lines.append("")
    lines.append("产物：`comparison.csv`（案例级）、`comparison_pairs.csv`（对比对级）、"
                 "`test_cases.md` / `test_cases.csv` / `test_pairs.csv`（测试案例）、`eval_cases.json`（金标副本）。")
    report_path = out / "comparison.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "out_dir": str(out),
        "cases": len(cases),
        "pairs": len(pairs),
        "overall": overall,
        "pairs_exact": {method: sum(1 for row in pair_rows if row["method"] == method and row["exact"])
                        for method, _ in METHODS},
        "kg_mismatches": kg_mismatches,
        "report": str(report_path),
    }
