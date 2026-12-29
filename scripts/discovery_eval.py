"""Opt-in online replay using an ephemeral HTTP server and the local RAG snapshot."""
import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys
from threading import Thread

from dialogue_eval import run
from govanswer.app.provider import DEFAULT_CONFIG, validate_config
from govanswer.app.web import create_server
from govanswer.retrieval.postgres import PostgresCorpus, connection_string


SCENARIOS = {
    "离职": ["我今年35岁，在佛山工作了5年，最近被公司辞退了，现在有什么钱可以领？"],
    "新生儿": ["我刚生完孩子，在三水区，有什么手续要办？"],
    "证件": ["三水区身份证和社保卡都弄丢了，分别怎么办？"],
    "缺口": ["南海区普通护照首次申领需要什么材料？"],
    "补贴": ["我在三水区自己接单干活，想申请灵活就业社保补贴，我符合条件吗？", "我已经登记为就业困难人员了。"],
    "改口": ["我在三水区，公司裁员了，能领失业保险金吗？", "累计交了18个月", "说错了，只有10个月。"],
}


def check(row):
    """Check specific observable behaviours, not overall policy correctness."""
    if row["mode"] != "react" or row["selection"] == "fallback" or row.get("eligibility_fallback"):
        return False
    group, turn = row["group"], row["turn"]
    reply = row["reply"]
    if group == "缺口":
        return row["reason"] == "missing_evidence" and not row["sources"]
    cited = {int(i) for i in re.findall(r"\[E(\d+)\]", reply)}
    if not cited or cited != set(range(1, len(row["sources"]) + 1)):
        return False
    topics = {key for _, key in row["sources"]}
    if group != "离职" and any(region != "佛山市三水区" for region, _ in row["sources"]):
        return False
    if group == "离职":
        return "FS-001" in topics and "收费" not in reply and row["action"] == "clarify"
    if group == "新生儿":
        return topics == {"FS-002", "FS-009"} and "补发" not in reply
    if group == "证件":
        return topics == {"FS-003", "FS-005"} and "办理方式" in reply
    if group == "补贴":
        reports = row.get("eligibility") or []
        if not reports or (turn == 2 and not any(r["cache"] == "hit" for r in reports)):
            return False
        question = row.get("pending") or reply.partition("还需确认")[2]
        return ("FS-010" in topics and row["reason"] == "evidence_followup"
                and ("就业困难" in question if turn == 1 else
                     "就业困难" not in question and ("登记就业" in question or "缴纳" in question)))
    case = row.get("case") or {}
    months = case.get("facts", {}).get("insurance_months")
    pending = ("insurance_months", "unemployment_registered", "has_remaining_benefit_period")[turn - 1]
    return months == (None, 18, 10)[turn - 1] and case.get("pending") == pending


def main():
    parser = argparse.ArgumentParser(description="在线测试会产生模型 API 用量")
    parser.add_argument("--online", action="store_true", required=True)
    parser.add_argument("--model", help="只覆盖本轮测试模型，不改后台设置")
    parser.add_argument("--group", choices=SCENARIOS, action="append")
    args = parser.parse_args()
    db = sqlite3.connect(Path("var/govanswer.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = db.execute("SELECT value FROM settings WHERE name='model_api'").fetchone()
    finally:
        db.close()
    config = validate_config(json.loads(row[0]) if row else {}, DEFAULT_CONFIG)
    if args.model:
        config = validate_config({"model": args.model}, config)
    if not config["model"] or not config["api_key"]:
        parser.error("请先配置模型")
    corpus = PostgresCorpus(connection_string("var"))
    try:
        with create_server(None, port=0, corpus=corpus) as server:
            server.application.store.set_setting("model_api", config)
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                records = [item for key in args.group or SCENARIOS for item in run(server, key, SCENARIOS[key])]
            finally:
                server.shutdown()
                worker.join()
    finally:
        corpus.close()
    expected = sum(len(SCENARIOS[key]) for key in args.group or SCENARIOS)
    passed = sum(check(row) for row in records)
    print(f"行为检查通过 {passed}/{expected}，实际返回 {len(records)} 轮", file=sys.stderr)
    if passed != expected:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
