"""Command line and local HTTP entry points."""

import argparse
from contextlib import ExitStack
from dataclasses import asdict
import json
import sys

from .app.agent import GovAgent
from .retrieval.foshan import load_foshan_corpus
from .retrieval.postgres import PostgresCorpus, connection_string, import_snapshot, refresh_links
from .retrieval.knowledge import Index, load_documents
from .app.pilot import create_pilot_workflow
from .app.workflow import Session
from .app.web import create_server


def serve(agent: GovAgent, host: str, port: int, data_dir: str = "var", foshan_export=None) -> None:
    dsn = None if foshan_export else connection_string(data_dir)
    corpus = PostgresCorpus(dsn, data_dir) if dsn else load_foshan_corpus(foshan_export)
    with ExitStack() as stack:
        if dsn:
            stack.callback(corpus.close)
        server = stack.enter_context(create_server(agent, host, port, data_dir=data_dir, corpus=corpus))
        if corpus:
            print(f"{type(corpus).__name__} 佛山资料索引：{corpus.record_count} 条参考记录", flush=True)
        print(f"GovAnswer listening on http://{host}:{server.server_port}", flush=True)
        print(f"管理后台：http://{host}:{server.server_port}/admin", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def chat(json_output: bool, explain: bool = False) -> None:
    workflow = create_pilot_workflow()
    state = Session()
    if not json_output:
        print("三水区本地演示。支持失业保险金申领和《出生医学证明》首次签发。输入 /exit 退出，/reset 重开。")
    while True:
        try:
            message = input("市民 > " if sys.stdin.isatty() and not json_output else "").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if message == "/exit":
            break
        if message == "/reset":
            state = Session()
            print('{"action":"reset"}' if json_output else "已开启新会话。")
            continue
        if not message:
            continue
        try:
            turn = workflow.handle_turn(state, message)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False) if json_output else str(exc))
            continue
        state = turn.state
        if json_output:
            case = turn.case
            print(json.dumps({
                "action": turn.action,
                "reply": turn.reply,
                "case": asdict(case) if case else None,
                "sources": [asdict(source) for source in turn.evidence],
                "decision": asdict(turn.decision) if turn.decision else None,
            }, ensure_ascii=False))
            continue
        print(f"窗口 > {turn.reply}")
        for evidence in turn.evidence:
            lines = evidence.lines
            location = str(lines.start) if lines.start == lines.end else f"{lines.start}–{lines.end}"
            print(f"  [{evidence.matter} v{evidence.version} · {evidence.section} · {location} 行] {evidence.url}")
        if explain and turn.decision:
            print(f"  [本轮判断] {turn.decision.explanation}")
            case = turn.case
            if case:
                print(f"  [当前事项] {case.matter} · {case.goal}")
                print("  [已知事实] " + json.dumps(dict(case.facts), ensure_ascii=False))
            if turn.decision.missing_fields:
                print("  [待确认字段] " + "、".join(turn.decision.missing_fields))
            if turn.decision.missing_references:
                positions = [f"{ref.start}–{ref.end} 行" for ref in turn.decision.missing_references]
                print("  [待核实原文] " + "、".join(positions))


def main() -> None:
    parser = argparse.ArgumentParser(description="可溯源政务问答智能体")
    parser.add_argument("--knowledge", help="JSONL 知识库路径；默认使用内置虚构示例")
    parser.add_argument("--model", help="启用兼容 Chat Completions 的模型名称")
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("ask", help="提出问题")
    ask.add_argument("question")
    ask.add_argument("--region", default="")
    ask.add_argument("--top-k", type=int, default=3)
    chat_command = commands.add_parser("chat", help="运行三水区两项业务的本地多轮演示")
    chat_command.add_argument("--json", action="store_true", help="每轮输出一条 JSON 记录")
    chat_command.add_argument("--explain", action="store_true", help="显示本轮判断原因、已知事实和关键缺项")
    server = commands.add_parser("serve", help="启动聊天网页和本地 HTTP 服务")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    server.add_argument("--data-dir", default="var", help="会话与管理配置的本地保存目录")
    server.add_argument("--foshan-export", help="强制使用指定文件目录，默认优先使用已配置的 PostgreSQL")
    model = commands.add_parser("rag-model", help="下载并校验本地中文向量模型")
    model.add_argument("--data-dir", default="var")
    ingest = commands.add_parser("rag-import", help="将完整导出导入 PostgreSQL，替换现有 RAG 快照")
    ingest.add_argument("--vectors", action="store_true", help="建立本地中文向量和 BM25 双索引")
    ingest.add_argument("--data-dir", default="var")
    ingest.add_argument("--foshan-export", default="var/foshan/export")
    link = commands.add_parser("rag-link", help="仅更新现有 PostgreSQL 快照与图谱的原文关联")
    link.add_argument("--data-dir", default="var")
    kg = commands.add_parser(
        "kg", help="政务知识图谱：构建、查询与条件判断",
        description="政务知识图谱（12 份指南）。子命令：build / list / show / facts / query / diff。",
        epilog="例如：govanswer kg query FS-001 --facts-file examples/kg/fs001_complete.json；"
               "使用 govanswer kg <子命令> --help 查看各子命令选项。",
    )
    kg.add_argument("kg_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.command == "rag-model":
            from .retrieval.vectors import model_files
            print(model_files(args.data_dir, download=True))
            return
        if args.command in ("rag-import", "rag-link"):
            dsn = connection_string(args.data_dir)
            if not dsn:
                parser.error("请先配置 GOVANSWER_RAG_DSN 或本地 PostgreSQL。")
            import psycopg
            try:
                if args.command == "rag-link":
                    stats = refresh_links(dsn)
                else:
                    from .retrieval.vectors import Encoder
                    encoder = Encoder(args.data_dir) if args.vectors else None
                    stats = import_snapshot(dsn, args.foshan_export, encoder=encoder)
                print(json.dumps(stats, ensure_ascii=False))
            except psycopg.Error as exc:
                parser.error(f"PostgreSQL 导入失败（{exc.sqlstate or type(exc).__name__}），请检查服务、权限和数据。")
            return
        if args.command == "kg":
            from .kg.cli import main as kg_main
            raise SystemExit(kg_main(args.kg_args))
        if args.command == "chat":
            if args.knowledge or args.model:
                parser.error("chat uses the bundled pilot guides and local adapters")
            chat(args.json, args.explain)
            return
        agent = GovAgent(Index(load_documents(args.knowledge)), args.model)
        if args.command == "ask":
            print(json.dumps(agent.ask(args.question, args.region, args.top_k),
                             ensure_ascii=False, indent=2))
        else:
            serve(agent, args.host, args.port, args.data_dir, args.foshan_export)
    except ModuleNotFoundError as exc:
        if exc.name not in ("psycopg", "psycopg_pool"):
            raise
        parser.error("请先安装 PostgreSQL 依赖：python -m pip install -e '.[postgres]'")
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
