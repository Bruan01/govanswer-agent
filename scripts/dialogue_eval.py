"""Opt-in online regression run via the same /api/chat endpoint as the web UI."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
from threading import Thread
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

from govanswer.app.provider import DEFAULT_CONFIG, validate_config
from govanswer.app.web import create_server
from govanswer.retrieval.foshan import load_foshan_corpus


SCENARIOS = {
    "范围与换题": [
        "我能做什么？", "我在南海区", "只有这两种吗？", "你是谁？", "那我刚才说我在哪？",
        "最近被公司辞退了，怎么办？", "出生证明丢了怎么补发？",
    ],
    "更正与插话": [
        "我在三水区，公司裁员了，能领失业保险金吗？", "累计交了18个月", "你是真人还是机器人？",
        "我说错了，只交了十个月。", "不清楚", "我刚才说交了多久？",
    ],
    "模糊与指代": [
        "你好呀，今天有点迷茫", "不知道该找谁办，能先听我说说吗？",
        "我在南海区，随便举三个能查的事项吧", "你刚才列的第二个怎么办？", "谢谢啦",
    ],
    "消歧与换区": ["我在南海区", "南海区的出生证明怎么办？", "丢了补发", "顺德区呢？"],
}


def run(server, name, questions):
    client = build_opener(HTTPCookieProcessor())
    cid = str(uuid4())
    for turn, message in enumerate(questions, 1):
        request = Request(f"http://127.0.0.1:{server.server_port}/api/chat", headers={"Content-Type": "application/json"},
                          data=json.dumps(dict(conversation_id=cid, message=message, turn=turn)).encode())
        start = time.monotonic()
        with client.open(request, timeout=180) as response:
            result = json.load(response)
        gen = result["generation"]
        record = {
            "needs": result["runtime_state"].get("needs"), "goal": result["runtime_state"].get("discovery_goal"),
            "focus": result["runtime_state"].get("focus"),
            "eligibility": result.get("eligibility"), "eligibility_fallback": result.get("eligibility_fallback"),
            "pending": result["runtime_state"].get("pending_condition", ""),
            "tokens": gen.get("usage", {}).get("total_tokens"), "action": result["action"],
            "selection": result.get("comparison", {}).get("by"),
            "candidates": sorted({s["matter"] for s in result["sources"] +
                                  list(result.get("comparison", {}).get("alternatives", {}).values())}),
            "group": name, "turn": turn, "message": message, "reply": result["reply"],
            "seconds": round(time.monotonic() - start, 2), "mode": gen["mode"], "model": gen["model"],
            "route": gen.get("route"), "rendering": gen.get("rendering"), "error": gen.get("error"),
            "tools": [it["tool"] for it in result["trace"]], "region": result["runtime_state"]["preferred_region"],
            "reason": result["decision"]["reason"], "case": result["case"], "items": result.get("presented", []),
            "sources": [[s["region"], s["matter"]] for s in result["sources"]],
        }
        print(json.dumps(record, ensure_ascii=False), flush=True)
        yield record
        if record["error"] and not record["tools"] and "API" in record["error"]:
            return


def main():
    parser = argparse.ArgumentParser(description="调用后台配置的在线模型测试多轮对话，产生 API 用量。")
    parser.add_argument("--data-dir", type=Path, default=Path("var"))
    parser.add_argument("--online", action="store_true", required=True)
    parser.add_argument("--group", choices=SCENARIOS, action="append")
    args = parser.parse_args()
    db = sqlite3.connect((args.data_dir / "govanswer.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = db.execute("SELECT value FROM settings WHERE name='model_api'").fetchone()
    finally:
        db.close()
    config = validate_config(json.loads(row[0]) if row else {}, DEFAULT_CONFIG)
    if not config["model"] or not config["api_key"]:
        parser.error("请先在后台配置在线模型。")
    corpus = load_foshan_corpus(args.data_dir / "foshan/export")
    with create_server(None, port=0, corpus=corpus) as server:
        server.application.store.set_setting("model_api", config)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        modes = Counter()
        try:
            for name in args.group or SCENARIOS:
                records = list(run(server, name, SCENARIOS[name]))
                modes.update(r["mode"] for r in records)
                if len(records) != len(SCENARIOS[name]):
                    break
        finally:
            server.shutdown()
            worker.join()
    if modes["fallback"]:
        raise SystemExit(f"出现本地回退，需检查轨迹。{dict(modes)}")


if __name__ == "__main__":
    main()
