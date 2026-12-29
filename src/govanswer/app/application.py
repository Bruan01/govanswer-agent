"""Conversation orchestration with idempotent turns and persistent audit records."""

from threading import Lock
import time
import uuid

from .provider import DEFAULT_CONFIG, SiliconFlow, public_config, validate_config
from .react_agent import ReactAgent, decode_state
from .workflow import Session


MAX_TURNS = 100


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def validate_messages(messages):
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_TURNS:
        raise ValueError(f"messages must contain 1 to {MAX_TURNS} user messages")
    if any(not isinstance(message, str) or not message.strip() or len(message) > 1000 for message in messages):
        raise ValueError("each message must contain 1 to 1000 characters")


def chat_input(data):
    if "message" not in data and "turn" not in data:
        messages = data.get("messages")
        validate_messages(messages)
        return messages, None
    turn = data.get("turn")
    if "messages" in data or type(turn) is not int or not 1 <= turn <= MAX_TURNS:
        raise ValueError(f"turn must be an integer from 1 to {MAX_TURNS} for a single message")
    messages = [data.get("message")]
    validate_messages(messages)
    return messages, turn


def validate_id(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("会话编号格式不正确。") from None


class Application:
    def __init__(self, store, workflow, provider=None, *, corpus=None):
        self.store, self.workflow = store, workflow
        self.provider = provider if provider is not None else SiliconFlow()
        self.runtime = ReactAgent(workflow, self.provider, corpus, policy_store=store)
        self.locks = {}
        self.lock = Lock()

    def config(self):
        saved = self.store.setting("model_api", {})
        return {key: saved.get(key, default) for key, default in DEFAULT_CONFIG.items()}

    def save_config(self, data):
        config = validate_config(data, self.config())
        self.store.set_setting("model_api", config)
        # A previous connection test no longer validates a changed configuration.
        self.store.set_setting("api_test", None)
        return public_config(config)

    def public_settings(self):
        return {"config": public_config(self.config()), "last_test": self.store.setting("api_test")}

    def conversation_lock(self, conversation_id):
        with self.lock:
            return self.locks.setdefault(conversation_id, Lock())

    def chat(self, owner, conversation_id, messages, emit=lambda event, data: None, *, turn=None):
        validate_messages(messages)
        if turn is not None and (len(messages) != 1 or type(turn) is not int or not 1 <= turn <= MAX_TURNS):
            raise ValueError(f"turn must be an integer from 1 to {MAX_TURNS} for a single message")
        conversation_id = validate_id(conversation_id) if conversation_id else str(uuid.uuid4())
        with self.conversation_lock(conversation_id):
            if turn in (None, 1):
                if not self.store.create_conversation(conversation_id, owner, messages[0]):
                    raise RequestError(404, "会话不存在，请新建对话。")
            conversation = self.store.conversation(conversation_id, owner)
            if conversation is None:
                raise RequestError(404, "会话不存在，请新建对话。")
            turns = conversation["turns"]
            saved = [record["user_text"] for record in turns]
            if turn is not None:
                if turn == len(saved) and messages[0] == saved[-1]:
                    return {**turns[-1]["result"], "conversation_id": conversation_id, "cached": True}
                if turn != len(saved) + 1:
                    raise RequestError(409, "当前会话已有新消息，请刷新后继续。")
                messages = saved + messages
            if len(messages) < len(saved) or messages[:len(saved)] != saved:
                raise RequestError(409, "当前会话已有新消息，请刷新后继续。")
            if len(messages) == len(saved):
                return {**turns[-1]["result"], "conversation_id": conversation_id, "cached": True}
            state = Session()
            if turns:
                latest_state = turns[-1]["result"].get("runtime_state")
                if latest_state:
                    state = decode_state(latest_state)
                else:
                    for text in saved:
                        state = self.workflow.handle_turn(state, text).state
            presented = next((t["result"]["presented"] for t in reversed(turns)
                              if "presented" in t["result"]), [])
            history = [(turn["user_text"], turn["result"]["reply"]) for turn in turns[-5:]
                       if turn["result"].get("action") != "imported"]
            for number in range(len(saved), len(messages)):
                text = messages[number]
                started = time.monotonic()
                if number == len(messages) - 1:
                    result = self.runtime.run(state, text, self.config(), emit, history=history, presented=presented)
                else:
                    result = self.runtime.local_turn(state, text)
                    result["generation"] = {"mode": "local", "reason": "history_replay", "usage": {}}
                    result["trace"] = []
                self.store.append_turn(conversation_id, number + 1, text, result,
                                       round((time.monotonic() - started) * 1000))
                history.append((text, result["reply"]))
                state = decode_state(result["runtime_state"])
            return {**result, "conversation_id": conversation_id}

    def own_conversations(self, owner):
        listing = self.store.list_conversations(owner=owner, limit=1000)
        return {"conversations": [self.client_conversation(self.store.conversation(row["id"], owner))
                                  for row in listing["items"]]}

    def own_conversation(self, owner, conversation_id):
        conversation = self.store.conversation(validate_id(conversation_id), owner)
        if conversation is None:
            raise RequestError(404, "会话不存在。")
        return self.client_conversation(conversation)

    @staticmethod
    def client_conversation(conversation):
        messages = []
        for turn in conversation["turns"]:
            messages.extend([{"role": "user", "text": turn["user_text"]},
                             {"role": "assistant", "text": turn["result"]["reply"], "data": turn["result"]}])
        return {"id": conversation["id"], "title": conversation["title"], "messages": messages, "draft": ""}

    def import_conversation(self, owner, data):
        conversation_id = validate_id(data.get("id"))
        records = data.get("messages")
        if not isinstance(records, list) or not records or len(records) > 200:
            raise ValueError("历史对话格式不正确。")
        for index, row in enumerate(records):
            role = "user" if index % 2 == 0 else "assistant"
            if not isinstance(row, dict) or row.get("role") != role or not isinstance(row.get("text"), str):
                raise ValueError("历史消息应按用户和助手顺序排列。")
            if not row["text"].strip() or len(row["text"]) > (1000 if role == "user" else 12000):
                raise ValueError("历史消息长度不正确。")
        messages = [row.get("text") for row in records if isinstance(row, dict) and row.get("role") == "user"]
        validate_messages(messages)
        with self.conversation_lock(conversation_id):
            existing = self.store.conversation(conversation_id, owner)
            if existing:
                return {"ok": True, "imported": False}
            if not self.store.create_conversation(conversation_id, owner, messages[0]):
                raise RequestError(404, "会话不存在。")
            # Historical answers are imported as unverified records, never replayed as facts.
            turn_number = 0
            pending = None
            for row in records:
                if not isinstance(row, dict) or row.get("role") not in ("user", "assistant"):
                    raise ValueError("历史消息格式不正确。")
                text = row.get("text")
                if not isinstance(text, str) or len(text) > 12000:
                    raise ValueError("历史消息长度不正确。")
                if row["role"] == "user":
                    pending = text
                elif pending is not None:
                    turn_number += 1
                    result = {"action": "imported", "reply": text, "case": None, "sources": [], "decision": None,
                              "trace": [], "generation": {"mode": "imported", "usage": {}}}
                    original = row.get("data")
                    if isinstance(original, dict):
                        for field in ("case", "sources", "decision"):
                            if field in original:
                                result[field] = original[field]
                    self.store.append_turn(conversation_id, turn_number, pending, result)
                    pending = None
            return {"ok": True, "imported": True}
