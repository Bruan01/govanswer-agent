"""Password verification and expiring administrator sessions."""

import hashlib
import secrets
from threading import Lock
import time


class AdminAuth:
    def __init__(self, store):
        self.store = store
        self.lock = Lock()
        self.sessions = {}
        self.failures = {}

    def initialized(self):
        return self.store.setting("admin_password") is not None

    def authenticate(self, password, setup=False, client="local"):
        if not isinstance(password, str) or not 10 <= len(password) <= 128:
            raise ValueError("管理员密码应为 10 至 128 个字符。")
        timestamp = time.monotonic()
        with self.lock:
            failures = [x for x in self.failures.get(client, []) if timestamp - x < 60]
            self.failures[client] = failures
            if len(failures) >= 5:
                raise ValueError("尝试次数较多，请一分钟后再试。")
        if setup:
            salt = secrets.token_hex(16)
            hashed = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600000).hex()
            if not self.store.initialize_admin({"salt": salt, "hash": hashed}):
                raise ValueError("管理员已设置，请使用密码登录。")
        else:
            record = self.store.setting("admin_password")
            if record is None:
                raise ValueError("请先设置管理员密码。")
            hashed = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(record["salt"]), 600000).hex()
            if not secrets.compare_digest(hashed, record["hash"]):
                with self.lock:
                    self.failures[client].append(timestamp)
                raise ValueError("管理员密码不正确。")
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.failures.pop(client, None)
            self.sessions = {key: expiry for key, expiry in self.sessions.items() if expiry > timestamp}
            self.sessions[token] = timestamp + 43200
        return token

    def valid(self, token):
        with self.lock:
            return self.sessions.get(token, 0) > time.monotonic()

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)
