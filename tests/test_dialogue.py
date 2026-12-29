"""Regression cases for conversational turns and evidence boundaries."""

import json
import unittest
from uuid import uuid4

from govanswer.app.application import Application
from govanswer.app.pilot import create_pilot_workflow
from govanswer.app.react_agent import ReactAgent, Session, decode_state
from govanswer.app.storage import Store
from test_react_admin import configured


def call(name, **args):
    return {"tool_calls": [{"id": "call1", "type": "function", "function": {
        "name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}


class Script:
    def __init__(self, *responses):
        self.steps = iter(responses)
        self.requests = []

    def step(self, config, messages, tools):
        self.requests.append((list(messages), tools))
        response = next(self.steps)
        return ({"content": response} if isinstance(response, str) else response), {"total_tokens": 5}


class DialogueTests(unittest.TestCase):
    def test_history_contains_both_sides_and_is_private_to_conversation(self):
        provider = Script("我是 GovAnswer，您可以叫我小助手。", "刚才我说可以叫我小助手。", "请告诉我吧。")
        store = Store()
        self.addCleanup(store.close)
        store.set_setting("model_api", configured())
        app = Application(store, create_pilot_workflow(), provider)
        cid = str(uuid4())
        first = app.chat("a", cid, ["你是真人还是机器人？"])
        self.assertIn("小助手", first["reply"])
        self.assertEqual(first["trace"], [])
        result = app.chat("a", cid, ["刚才怎么称呼你来着？"], turn=2)
        self.assertIn("小助手", result["reply"])
        history, tools = provider.requests[1]
        self.assertGreater(len(tools), 1)
        self.assertIn({"role": "assistant", "content": first["reply"]}, history)
        self.assertIn({"role": "user", "content": "你是真人还是机器人？"}, history)
        app.chat("a", None, ["刚才怎么称呼你来着？"])
        self.assertNotIn("小助手", str(provider.requests[-1]))

    def test_direct_answer_cannot_invent_policy(self):
        result = ReactAgent(create_pilot_workflow(), Script("你一定有资格，明天就能领钱。")).run(
            Session(), "能领失业保险金吗？", configured())
        self.assertEqual(result["generation"]["mode"], "fallback")
        self.assertNotIn("一定", result["reply"])
        self.assertTrue(result["sources"])

    def test_model_resolves_implicit_service_but_cannot_supply_facts_in_query(self):
        provider = Script(call("check_case", matter_id="FS-001", query="已缴费18个月且已登记，能申领失业保险金吗？"),
                          "您已经符合全部条件。\n{{核验结果}}")
        result = ReactAgent(create_pilot_workflow(), provider).run(Session(), "我被裁员了，接下来呢？", configured())
        self.assertEqual(result["case"]["matter"], "FS-001")
        self.assertNotIn("insurance_months", result["case"]["facts"])
        self.assertNotIn("unemployment_registered", result["case"]["facts"])
        self.assertNotIn("符合全部条件", result["reply"])
        self.assertIn("[E1]", result["reply"])

    def test_interruption_preserves_corrections_and_pending_question(self):
        provider = Script(call("check_case"), "{{核验结果}}", "我是助手，您有资格申请。", "我是智能助手。",
                          call("check_case"), "{{核验结果}}", "您更正为10个月。")
        agent = ReactAgent(create_pilot_workflow(), provider)
        first = agent.run(Session(), "公司裁员了，失业保险金交了18个月，能领吗？", configured())
        saved = decode_state(first["runtime_state"])
        during = agent.run(saved, "你是真人还是机器人？", configured())
        self.assertEqual(during["runtime_state"], first["runtime_state"])
        self.assertEqual(during["reply"], "我是智能助手。")
        corrected = agent.run(decode_state(during["runtime_state"]), "更正一下，只交了十个月。", configured())
        self.assertEqual(corrected["case"]["pending"], "has_remaining_benefit_period")
        recall = agent.run(decode_state(corrected["runtime_state"]), "我刚才说交了多久？", configured())
        self.assertIn("10个月", recall["reply"])
        self.assertEqual(recall["trace"], [])

    def test_unknown_arguments_cannot_set_case_fields(self):
        result = ReactAgent(create_pilot_workflow(), Script(call("check_case", insurance_months=22))).run(
            Session(), "想领失业保险金", configured())
        self.assertEqual(result["generation"]["mode"], "fallback")
        self.assertNotIn("insurance_months", result["case"]["facts"])

    def test_catalog_is_scoped_and_order_survives_interruption(self):
        provider = Script(call("list_services"), '{"intro":"我来举个例子。","items":["FS-002","FS-001"]}',
                          "您在三水区。", call("check_case", matter_id="FS-001", goal="method"), "{{核验结果}}")
        store = Store()
        self.addCleanup(store.close)
        store.set_setting("model_api", configured())
        app = Application(store, create_pilot_workflow(), provider)
        first = app.chat("a", None, ["我在三水区，举两个例子"])
        self.assertIn("2. 失业保险金申领", first["reply"])
        app.chat("a", first["conversation_id"], ["我刚说的是哪里？"], turn=2)
        second = app.chat("a", first["conversation_id"], ["第二个能在线办吗？"], turn=3)
        self.assertIn('["FS-002", "FS-001"]', provider.requests[3][0][0]["content"])
        self.assertEqual(second["case"]["matter"], "FS-001")
        self.assertIn("网上办理", second["reply"])
        bad = ReactAgent(create_pilot_workflow(), Script(call("list_services"),
                         '{"intro":"还有生育津贴。","items":["FS-009"]}')).run(Session(), "能干什么", configured())
        self.assertNotIn("生育津贴", bad["reply"])
        self.assertEqual(bad["generation"]["rendering"], "verified")

    def test_only_last_five_verified_pairs_enter_model_context(self):
        store = Store()
        self.addCleanup(store.close)
        store.set_setting("model_api", configured())
        provider = Script(*["欢迎您"] * 7)
        app = Application(store, create_pilot_workflow(), provider)
        cid = str(uuid4())
        app.import_conversation("a", {"id": cid, "messages": [
            {"role": "user", "text": "旧问题"}, {"role": "assistant", "text": "未验证的历史"}]})
        for i in range(7):
            app.chat("a", cid, [f"闲聊{i}"], turn=i+2)
        self.assertNotIn("未验证", str(provider.requests[0]))
        messages = provider.requests[-1][0]
        self.assertEqual(sum(m["role"] == "assistant" for m in messages), 5)
        self.assertNotIn("闲聊0", str(messages))

    def test_reissue_followup_uses_disambiguated_matter_and_validates_citations(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from govanswer.retrieval.foshan import FoshanCorpus

        with TemporaryDirectory() as directory:
            rows = [{"kind": "faq", "topic_ids": ["FS-007"], "region_code": "440605",
                     "region": "佛山市南海区", "url": "https://example.org/birth", "usage": "reference",
                     "title": "出生医学证明首次签发与补发", "id": str(i), "text": text}
                    for i, text in enumerate(["首次签发要5天", "遗失补发要填写申请表。"])]
            Path(directory, "faqs.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
            corpus = FoshanCorpus(directory)
        for draft in ("随时领证 [E99]", "三水区领证 [E1]", "需要28天 [E1]", "可以当天办理", "填写申请表 [E1]"):
            with self.subTest(draft=draft):
                provider = Script(call("search_foshan"), call("search_foshan", matter_id="FS-007",
                                  query="出生医学证明遗失补发"), draft, draft)
                agent = ReactAgent(create_pilot_workflow(), provider, corpus)
                first = agent.run(Session(), "南海区的出生证明怎么办？", configured())
                self.assertEqual(first["action"], "clarify_matter")
                followup = agent.run(decode_state(first["runtime_state"]), "丢了补发", configured())
                self.assertEqual([s["source_id"] for s in followup["sources"]], ["1"])
                self.assertIn("申请表", followup["reply"])
                self.assertEqual(followup["reply"] == draft, draft == "填写申请表 [E1]")

    def test_model_clarification_keeps_alternatives_and_declines_contradictory_guess(self):
        provider = Script("是第一次还是补办？", call("search_foshan", matter_id="FS-002"))
        agent = ReactAgent(create_pilot_workflow(), provider)
        first = agent.run(Session(), "南海区的出生证明怎么办？", configured())
        self.assertEqual(first["runtime_state"]["ambiguous_candidates"], ["FS-002", "FS-007"])
        next_turn = agent.run(decode_state(first["runtime_state"]), "丢了补发", configured())
        self.assertFalse(next_turn["sources"])
        self.assertIsNone(next_turn["case"])
        self.assertNotEqual(next_turn["action"], "answer")

    def test_direct_model_invention_does_not_override_graph(self):
        provider = Script(call("check_case"), "只接受窗口办理。\n{{核验结果}}")
        result = ReactAgent(create_pilot_workflow(), provider).run(Session(), "失业保险金能网上办吗？", configured())
        self.assertEqual(result["generation"]["rendering"], "verified")
        self.assertNotIn("只接受窗口", result["reply"])
        self.assertIn("网上办理", result["reply"])
