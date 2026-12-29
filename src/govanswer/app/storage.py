"""SQLite records for conversations and server-only configuration."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from threading import RLock


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path=":memory:"):
        if str(path) != ":memory:":
            path = Path(path).resolve()
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
            os.chmod(path, 0o600)
        self.lock = RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.transaction() as db:
            db.executescript("""
                PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS settings (
                    name TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS policy_trees (
                    digest TEXT PRIMARY KEY, expression TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS conversations_owner ON conversations(owner);
                CREATE TABLE IF NOT EXISTS turns (
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    number INTEGER NOT NULL, user_text TEXT NOT NULL,
                    result TEXT NOT NULL, created_at TEXT NOT NULL,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (conversation_id, number)
                );
            """)

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            yield self.db

    def close(self):
        with self.lock:
            self.db.close()

    def setting(self, name, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
            return json.loads(row[0]) if row else default

    def set_setting(self, name, value):
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)",
                       (name, json.dumps(value, ensure_ascii=False)))

    def policy_tree(self, digest):
        with self.lock:
            row = self.db.execute("SELECT expression FROM policy_trees WHERE digest=?", (digest,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_policy_tree(self, digest, tree):
        with self.transaction() as db:
            db.execute("INSERT OR IGNORE INTO policy_trees VALUES (?, ?, ?)",
                       (digest, json.dumps(tree, ensure_ascii=False), now()))

    def initialize_admin(self, record):
        with self.transaction() as db:
            cursor = db.execute("INSERT OR IGNORE INTO settings VALUES ('admin_password', ?)",
                                (json.dumps(record),))
            return cursor.rowcount == 1

    def conversation(self, conversation_id, owner=None):
        with self.lock:
            row = self.db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            if row is None or (owner is not None and (row["owner"] != owner or row["deleted"])):
                return None
            result = dict(row)
            result["client"] = hashlib.sha256(result.pop("owner").encode()).hexdigest()[:8]
            rows = self.db.execute(
                "SELECT * FROM turns WHERE conversation_id=? ORDER BY number", (conversation_id,),
            ).fetchall()
            result["turns"] = [{**dict(turn), "result": json.loads(turn["result"])} for turn in rows]
            return result

    def create_conversation(self, conversation_id, owner, text):
        timestamp = now()
        with self.transaction() as db:
            existing = db.execute("SELECT owner, deleted FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            if existing:
                return existing["owner"] == owner and not existing["deleted"]
            db.execute("INSERT INTO conversations VALUES (?, ?, ?, ?, ?, 0)",
                       (conversation_id, owner, text[:40], timestamp, timestamp))
            return True

    def append_turn(self, conversation_id, number, user_text, result, latency_ms=0):
        timestamp = now()
        with self.transaction() as db:
            db.execute("INSERT INTO turns VALUES (?, ?, ?, ?, ?, ?)", (
                conversation_id, number, user_text, json.dumps(result, ensure_ascii=False), timestamp, latency_ms,
            ))
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (timestamp, conversation_id))

    def delete_conversation(self, conversation_id, owner):
        with self.transaction() as db:
            return db.execute(
                "UPDATE conversations SET deleted=1, updated_at=? WHERE id=? AND owner=? AND deleted=0",
                (now(), conversation_id, owner),
            ).rowcount == 1

    def list_conversations(self, owner=None, query="", status="active", page=1, limit=30):
        conditions, params = [], []
        if owner is not None:
            conditions.append("c.owner=?")
            params.append(owner)
        if status != "all":
            conditions.append("c.deleted=?")
            params.append(int(status == "deleted"))
        if query:
            conditions.append("(instr(c.title,?)>0 OR EXISTS (SELECT 1 FROM turns t WHERE "
                              "t.conversation_id=c.id AND (instr(t.user_text,?)>0 OR instr(t.result,?)>0)))")
            params.extend([query] * 3)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with self.lock:
            total = self.db.execute("SELECT COUNT(*) FROM conversations c" + where, params).fetchone()[0]
            rows = self.db.execute(
                "SELECT c.*, (SELECT COUNT(*) FROM turns t WHERE t.conversation_id=c.id) turn_count, "
                "(SELECT result FROM turns t WHERE t.conversation_id=c.id ORDER BY number DESC LIMIT 1) latest "
                "FROM conversations c" + where + " ORDER BY c.updated_at DESC, c.id LIMIT ? OFFSET ?",
                params + [limit, (page - 1) * limit],
            ).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["client"] = hashlib.sha256(item.pop("owner").encode()).hexdigest()[:8]
                raw = item.pop("latest")
                latest = json.loads(raw) if raw else {}
                item["action"] = latest.get("action", "")
                item["matter"] = (latest.get("case") or {}).get("matter", "")
                item["mode"] = latest.get("generation", {}).get("mode", "local")
                items.append(item)
            return {"items": items, "total": total, "page": page, "limit": limit}

    def stats(self):
        with self.lock:
            counts = self.db.execute("SELECT COUNT(*), SUM(deleted) FROM conversations").fetchone()
            rows = self.db.execute("SELECT result FROM turns").fetchall()
            api_calls = 0
            tokens = 0
            for row in rows:
                generation = json.loads(row[0]).get("generation", {})
                api_calls += int(generation.get("mode") in ("llm", "react", "fallback"))
                value = generation.get("usage", {}).get("total_tokens", 0)
                tokens += value if type(value) is int and value >= 0 else 0
            return {"conversations": counts[0], "deleted": counts[1] or 0,
                    "turns": len(rows), "api_calls": api_calls, "total_tokens": tokens}
