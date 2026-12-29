"""Local chat UI and HTTP adapter for the existing dialogue workflow."""

from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from importlib.resources import files
import json
import logging
from pathlib import Path
import re
import secrets
from urllib.parse import parse_qs, urlsplit

from .admin_auth import AdminAuth
from .application import MAX_TURNS, Application, RequestError, chat_input
from .provider import ProviderError, validate_config
from .storage import Store, now
from .knowledge import knowledge_view
from .pilot import create_pilot_workflow
from .workflow import Session


MAX_BODY = 131072
MAX_IMPORT_BODY = 8 * 1024 * 1024
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/assets/app.css": ("app.css", "text/css; charset=utf-8"),
    "/assets/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/admin": ("admin.html", "text/html; charset=utf-8"),
    "/assets/admin.css": ("admin.css", "text/css; charset=utf-8"),
    "/assets/knowledge.js": ("knowledge.js", "text/javascript; charset=utf-8"),
    "/assets/knowledge.css": ("knowledge.css", "text/css; charset=utf-8"),
    "/assets/admin.js": ("admin.js", "text/javascript; charset=utf-8"),
}


def answer_chat(workflow, messages):
    """Replay only user turns into an isolated session; never share chat state."""
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_TURNS:
        raise ValueError(f"messages must contain 1 to {MAX_TURNS} user messages")
    for message in messages:
        if not isinstance(message, str) or not message.strip() or len(message) > 1000:
            raise ValueError("each message must contain 1 to 1000 characters")
    state = Session()
    for message in messages:
        turn = workflow.handle_turn(state, message)
        state = turn.state
    return {
        "action": turn.action,
        "reply": turn.reply,
        "case": asdict(turn.case) if turn.case else None,
        "sources": [asdict(source) for source in turn.evidence],
        "decision": asdict(turn.decision) if turn.decision else None,
    }


def create_server(agent, host="127.0.0.1", port=8000, workflow=None, data_dir=None, provider=None, *, corpus=None):
    """Create a server with injectable tools, provider and storage location."""
    workflow = workflow if workflow is not None else create_pilot_workflow()
    store = Store(Path(data_dir) / "govanswer.sqlite3" if data_dir is not None else ":memory:")
    app = Application(store, workflow, provider, corpus=corpus)
    auth = AdminAuth(store)

    class Handler(BaseHTTPRequestHandler):
        def cookies(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
            except Exception:
                return {}
            return {key: value.value for key, value in cookie.items()}

        def owner(self):
            if not hasattr(self, "_owner"):
                self._owner = self.cookies().get("govanswer_client", "")
                if not re.fullmatch(r"[A-Za-z0-9_-]{43}", self._owner):
                    self._owner = secrets.token_urlsafe(32)
                    self._new_owner = True
            return self._owner

        def common_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; connect-src 'self'; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            ))
            if getattr(self, "_new_owner", False):
                self.send_header("Set-Cookie", "govanswer_client=" + self._owner +
                                 "; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000")

        def respond(self, status, body, content_type, cookie=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.common_headers()
            if cookie is not None:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, data, cookie=None):
            self.respond(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                         "application/json; charset=utf-8", cookie)

        def authenticated(self):
            return auth.valid(self.cookies().get("govanswer_admin", ""))

        def require_admin(self):
            if not self.authenticated():
                raise RequestError(401, "请先登录管理后台。")

        def do_GET(self):
            parsed = urlsplit(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                if path == "/health":
                    self.send_json(200, {"status": "ok"})
                elif path in STATIC:
                    name, content_type = STATIC[path]
                    body = files("govanswer.app").joinpath("static").joinpath(name).read_bytes()
                    self.respond(200, body, content_type)
                elif path == "/api/conversations":
                    self.send_json(200, app.own_conversations(self.owner()))
                elif path.startswith("/api/conversations/"):
                    self.send_json(200, app.own_conversation(self.owner(), path.rsplit("/", 1)[-1]))
                elif path == "/api/admin/auth":
                    self.send_json(200, {"initialized": auth.initialized(), "authenticated": self.authenticated()})
                elif path.startswith("/api/admin/"):
                    self.require_admin()
                    if path.startswith("/api/admin/knowledge/"):
                        try:
                            view = knowledge_view(path.removeprefix("/api/admin/knowledge/"), parsed.query, corpus)
                        except OSError:
                            raise RequestError(503, "知识库连接暂时不可用，请稍后重试。") from None
                        self.send_json(200, view)
                    elif path == "/api/admin/settings":
                        self.send_json(200, app.public_settings())
                    elif path == "/api/admin/conversations":
                        query = parse_qs(parsed.query)
                        search = query.get("q", [""])[0][:200]
                        status = query.get("status", ["all"])[0]
                        if status not in ("all", "active", "deleted"):
                            raise ValueError("筛选状态不正确。")
                        page = int(query.get("page", ["1"])[0])
                        if not 1 <= page <= 100000:
                            raise ValueError("页码不正确。")
                        listing = store.list_conversations(query=search, status=status, page=page)
                        self.send_json(200, {**listing, "stats": store.stats()})
                    elif path.startswith("/api/admin/conversations/"):
                        conversation = store.conversation(path.rsplit("/", 1)[-1])
                        if conversation is None:
                            raise RequestError(404, "会话不存在。")
                        self.send_json(200, conversation)
                    else:
                        self.send_json(404, {"error": "not found"})
                else:
                    self.send_json(404, {"error": "not found"})
            except RequestError as exc:
                self.send_json(exc.status, {"error": str(exc)})
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})

        def check_write(self):
            origin = self.headers.get("Origin")
            if (origin and origin != "http://" + self.headers.get("Host", "")) or (
                self.headers.get("Sec-Fetch-Site") == "cross-site"
            ):
                raise RequestError(403, "cross-origin requests are not accepted")

        def read_json(self, max_body=MAX_BODY):
            self.check_write()
            if self.headers.get_content_type() != "application/json":
                raise RequestError(415, "Content-Type must be application/json")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= max_body:
                raise ValueError(f"request body must be 1 to {max_body} bytes")
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("request must be a JSON object")
            return data

        def stream_chat(self, conversation_id, messages, turn):
            owner = self.owner()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("X-Accel-Buffering", "no")
            self.common_headers()
            self.end_headers()
            connected = True

            def emit(event, value):
                nonlocal connected
                if connected:
                    try:
                        payload = json.dumps(value, ensure_ascii=False)
                        self.wfile.write(f"event: {event}\ndata: {payload}\n\n".encode())
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        connected = False
            try:
                result = app.chat(owner, conversation_id, messages, emit, turn=turn)
                emit("result", result)
            except RequestError as exc:
                emit("error", {"error": str(exc), "status": exc.status})
            except ValueError as exc:
                emit("error", {"error": str(exc), "status": 400})
            except Exception:
                logging.exception("Chat execution failed")
                emit("error", {"error": "本轮查询未完成，请稍后重试。"})

        def do_POST(self):
            path = urlsplit(self.path).path
            try:
                data = self.read_json(MAX_IMPORT_BODY if path == "/api/conversations/import" else MAX_BODY)
                if path == "/api/chat":
                    messages, turn = chat_input(data)
                    conversation_id = data.get("conversation_id")
                    if data.get("stream") is True:
                        self.stream_chat(conversation_id, messages, turn)
                        return
                    result = app.chat(self.owner(), conversation_id, messages, turn=turn)
                elif path == "/api/conversations/import":
                    result = app.import_conversation(self.owner(), data)
                elif path == "/ask":
                    result = agent.ask(data.get("question"), data.get("region", ""), data.get("top_k", 3))
                elif path in ("/api/admin/setup", "/api/admin/login"):
                    token = auth.authenticate(data.get("password"), setup=path.endswith("setup"), client=self.client_address[0])
                    self.send_json(200, {"ok": True}, "govanswer_admin=" + token +
                                   "; Path=/api/admin; HttpOnly; SameSite=Strict; Max-Age=43200")
                    return
                elif path == "/api/admin/logout":
                    auth.logout(self.cookies().get("govanswer_admin", ""))
                    self.send_json(200, {"ok": True}, "govanswer_admin=; Path=/api/admin; HttpOnly; SameSite=Strict; Max-Age=0")
                    return
                elif path.startswith("/api/admin/"):
                    self.require_admin()
                    if path == "/api/admin/settings":
                        result = {"config": app.save_config(data)}
                    elif path == "/api/admin/models":
                        config = validate_config(data, app.config())
                        result = {"models": app.provider.models(config)}
                    elif path == "/api/admin/test":
                        config = validate_config(data, app.config())
                        try:
                            result = app.provider.test(config)
                        except ProviderError as exc:
                            result = {"ok": False, "error": str(exc)}
                        # Tests use current saved settings; secrets and upstream raw errors are not persisted.
                        store.set_setting("api_test", {**result, "tested_at": now(),
                                                       "saved_config": config == app.config()})
                    else:
                        raise RequestError(404, "not found")
                else:
                    raise RequestError(404, "not found")
            except RequestError as exc:
                self.send_json(exc.status, {"error": str(exc)})
                return
            except (ValueError, UnicodeError, ProviderError) as exc:
                self.send_json(400, {"error": str(exc)})
                return
            except Exception:
                logging.exception("GovAnswer request failed")
                self.send_json(500, {"error": "服务暂时未完成本次查询，请稍后重试。"})
                return
            self.send_json(200, result)

        def do_DELETE(self):
            try:
                self.check_write()
                path = urlsplit(self.path).path
                if not path.startswith("/api/conversations/"):
                    raise RequestError(404, "not found")
                deleted = store.delete_conversation(path.rsplit("/", 1)[-1], self.owner())
                if not deleted:
                    raise RequestError(404, "会话不存在。")
                self.send_json(200, {"ok": True})
            except RequestError as exc:
                self.send_json(exc.status, {"error": str(exc)})

        def log_message(self, format, *args):
            logging.info("HTTP %s %s", self.command, urlsplit(self.path).path)

    class Server(ThreadingHTTPServer):
        def server_close(self):
            super().server_close()
            store.close()

    server = Server((host, port), Handler)
    server.application = app
    return server
