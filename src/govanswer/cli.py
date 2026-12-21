"""Command line and local HTTP entry points."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
from urllib.parse import urlsplit

from .agent import GovAgent
from .knowledge import Index, load_documents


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


def main() -> None:
    parser = argparse.ArgumentParser(description="可溯源政务问答智能体")
    parser.add_argument("--knowledge", help="JSONL 知识库路径；默认使用内置虚构示例")
    parser.add_argument("--model", help="启用兼容 Chat Completions 的模型名称")
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("ask", help="提出问题")
    ask.add_argument("question")
    ask.add_argument("--region", default="")
    ask.add_argument("--top-k", type=int, default=3)
    server = commands.add_parser("serve", help="启动本地 HTTP 服务")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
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
