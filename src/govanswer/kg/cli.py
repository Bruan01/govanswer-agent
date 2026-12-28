"""CLI for building and querying the government knowledge graph.

Run ``python -m govanswer.kg.cli ...`` or ``govanswer kg ...``.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from .build import build_kg
from .query import KnowledgeGraph


def _load_facts(raw: str, path: Optional[str] = None, label: str = "--facts") -> Dict[str, Any]:
    if path:
        try:
            raw = open(path, encoding="utf-8").read()
        except OSError as exc:
            raise ValueError(f"cannot read {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} must be a JSON object")
    return data


def _dump(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="govanswer kg", description="政务知识图谱：构建、查询与条件判断")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="从 12 个指南 JSON 构建知识图谱")
    p_build.add_argument("--source", help="12 个 FS-*.json 所在目录；默认用内置 data/kg/source")
    p_build.add_argument("--out", help="输出目录；默认写入包内 data/kg")

    p_list = sub.add_parser("list", help="列出图谱中的 12 个事项")
    p_list.add_argument("--kg-dir")

    p_show = sub.add_parser("show", help="查看某个事项的条件、材料和事实")
    p_show.add_argument("matter", help="FS-001 或 M-FS-001 或事项名称")
    p_show.add_argument("--kg-dir")

    p_facts = sub.add_parser("facts", help="列出某事项可输入的事实字段")
    p_facts.add_argument("matter")
    p_facts.add_argument("--kg-dir")

    p_query = sub.add_parser("query", help="按已知事实判断条件与材料")
    p_query.add_argument("matter")
    p_query.add_argument("--facts", default="{}", help="事实 JSON，例如 '{\"insurance_months\":18}'")
    p_query.add_argument("--facts-file", help="从文件读取事实 JSON（推荐：避免 PowerShell 参数转义问题）")
    p_query.add_argument("--kg-dir")

    p_diff = sub.add_parser("diff", help="修改一个/多个事实后，比较材料增删")
    p_diff.add_argument("matter")
    p_diff.add_argument("--before", default="{}", help="修改前的事实 JSON")
    p_diff.add_argument("--before-file", help="从文件读取修改前事实 JSON")
    p_diff.add_argument("--change", default="{}", help="要新增/修改的事实 JSON；值设为 null 表示删除")
    p_diff.add_argument("--change-file", help="从文件读取修改 JSON")
    p_diff.add_argument("--after", help="直接给出修改后的事实 JSON（与 --change 二选一）")
    p_diff.add_argument("--after-file", help="从文件读取修改后事实 JSON")
    p_diff.add_argument("--kg-dir")

    p_viz = sub.add_parser("viz", help="生成按事项分面的关系图（SVG + index.html）")
    p_viz.add_argument("--out", default="viz", help="输出目录（默认 viz）")
    p_viz.add_argument("--matter", action="append", default=None, help="只渲染指定事项，可重复（如 FS-001）")
    p_viz.add_argument("--kg-dir")

    p_eval = sub.add_parser("eval", help="运行金标测试案例，对比原文直取与图谱推理")
    p_eval.add_argument("--cases", help="金标案例 JSON（默认包内 data/kg/eval_cases.json）")
    p_eval.add_argument("--out", default="reports", help="输出目录（默认 reports）")
    p_eval.add_argument("--kg-dir")

    args = parser.parse_args(argv)

    try:
        if args.command == "build":
            summary = build_kg(args.source, args.out)
            _dump(summary)
            return 0
        kg = KnowledgeGraph.load(args.kg_dir)
        if args.command == "list":
            _dump(kg.list_matters())
        elif args.command == "show":
            _dump(kg.show(args.matter))
        elif args.command == "facts":
            _dump(kg.facts_for_matter(args.matter))
        elif args.command == "query":
            _dump(kg.evaluate(args.matter, _load_facts(args.facts, args.facts_file)))
        elif args.command == "diff":
            before = _load_facts(args.before, args.before_file, "--before")
            if args.after is not None or args.after_file:
                after = _load_facts(args.after or "{}", args.after_file, "--after")
            else:
                change = _load_facts(args.change, args.change_file, "--change")
                after = dict(before)
                for key, value in change.items():
                    if value is None:
                        after.pop(key, None)
                    else:
                        after[key] = value
            _dump(kg.diff(args.matter, before, after))
        elif args.command == "viz":
            from .viz import generate_visualizations
            _dump(generate_visualizations(kg, args.out, args.matter))
        elif args.command == "eval":
            from .compare import run_evaluation
            _dump(run_evaluation(kg, args.cases, args.out))
        return 0
    except (ValueError, FileNotFoundError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
