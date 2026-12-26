"""Command line and local HTTP entry points."""

import argparse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
from urllib.parse import urlsplit

from .agent import GovAgent
from .knowledge import Index, load_documents
from .pilot import create_pilot_workflow
from .workflow import Session


def serve(agent: GovAgent, host: str, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def send_json(self, status: int, data: dict) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if urlsplit(self.path).path == "/health":
                self.send_json(200, {"status": "ok"})
            else:
                self.send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if urlsplit(self.path).path != "/ask":
                self.send_json(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 65536:
                    raise ValueError("request body must be 1 to 65536 bytes")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("request must be a JSON object")
                result = agent.ask(data.get("question"), data.get("region", ""),
                                   data.get("top_k", 3))
            except (ValueError, UnicodeError) as exc:
                self.send_json(400, {"error": str(exc)})
                return
            self.send_json(200, result)

    with ThreadingHTTPServer((host, port), Handler) as server:
        print(f"GovAnswer listening on http://{host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def chat(json_output: bool) -> None:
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
            }, ensure_ascii=False))
            continue
        print(f"窗口 > {turn.reply}")
        for evidence in turn.evidence:
            lines = evidence.lines
            location = str(lines.start) if lines.start == lines.end else f"{lines.start}–{lines.end}"
            print(f"  [{evidence.matter} v{evidence.version} · {evidence.section} · {location} 行] {evidence.url}")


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
    server = commands.add_parser("serve", help="启动本地 HTTP 服务")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    kg = commands.add_parser(
        "kg", help="政务知识图谱：构建、查询与条件判断",
        description="政务知识图谱（12 份指南）。子命令：build / list / show / facts / query / diff。",
        epilog="例如：govanswer kg query FS-001 --facts-file examples/kg/fs001_complete.json；"
               "使用 govanswer kg <子命令> --help 查看各子命令选项。",
    )
    kg.add_argument("kg_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.command == "kg":
            from .kg.cli import main as kg_main
            raise SystemExit(kg_main(args.kg_args))
        if args.command == "chat":
            if args.knowledge or args.model:
                parser.error("chat uses the bundled pilot guides and local adapters")
            chat(args.json)
            return
        agent = GovAgent(Index(load_documents(args.knowledge)), args.model)
        if args.command == "ask":
            print(json.dumps(agent.ask(args.question, args.region, args.top_k),
                             ensure_ascii=False, indent=2))
        else:
            serve(agent, args.host, args.port)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
