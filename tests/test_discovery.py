"""Open retrieval through the same agent used by the chat API."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from govanswer.app.pilot import create_pilot_workflow
from govanswer.app.react_agent import ReactAgent, Session, decode_state
from govanswer.retrieval.foshan import FoshanCorpus
from test_dialogue import Script, call
from test_react_admin import configured
from test_selection import choice


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        rows = []
        for topic, title, body, code, region, usage in [
            ("FS-013", "普通护照申领", "普通护照可预约。", "440605", "南海区", "reference"),
            ("FS-013", "普通护照申领", "普通护照需到窗口。", "440607", "三水区", "reference"),
            ("FS-013", "普通护照申领", "过时内容。", "440605", "南海区", "hold"),
            ("CITY-X", "人才安居补助", "人才安居补助可线上办理。", "440605", "南海区", "reference"),
            ("FS-008", "婚姻登记", "住房公积金提取时可能使用。", "440605", "南海区", "reference"),
        ]:
            rows.append(dict(id=str(len(rows)), title=title, kind="faq", topic_ids=[topic],
                             region_code=code, region="佛山市" + region, usage=usage,
                             text=body, url="https://example.org/" + str(len(rows))))
        with TemporaryDirectory() as directory:
            Path(directory, "faqs.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
            self.corpus = FoshanCorpus(directory)
        self.agent = ReactAgent(create_pilot_workflow(), None, self.corpus)

    def test_new_topic_without_region_then_narrow(self):
        result = self.agent.local_turn(Session(), "普通护照怎么办？")
        self.assertEqual({s["source_id"] for s in result["sources"]}, {"0", "1"})
        follow = self.agent.local_turn(decode_state(result["runtime_state"]), "南海区")
        self.assertEqual([s["matter"] for s in follow["sources"]], ["FS-013"])
        self.assertIn("可预约", follow["reply"])
        self.assertNotIn("过时", follow["reply"])

    def test_switch_from_rule_check_and_change_region(self):
        previous = self.agent.local_turn(Session(), "我失业了，能领失业保险金吗？")
        self.assertIsNotNone(previous["runtime_state"]["active"])
        switched = self.agent.local_turn(decode_state(previous["runtime_state"]), "人才安居补助怎么办？")
        self.assertEqual([s["matter"] for s in switched["sources"]], ["CITY-X"])
        self.assertIsNone(switched["case"])
        passport = self.agent.local_turn(Session(), "南海区普通护照申领")
        updated = self.agent.local_turn(decode_state(passport["runtime_state"]), "三水区")
        self.assertEqual([s["source_id"] for s in updated["sources"]], ["1"])

    def test_no_match_or_incidental_mention(self):
        for text in ["住房公积金提取", "量子通信设备许可", "顺德区普通护照申领"]:
            result = self.agent.local_turn(Session(), text)
            self.assertEqual(result["decision"]["reason"], "missing_evidence")
            self.assertFalse(result["sources"])

    def test_catalog_and_cross_topic(self):
        self.assertIn("人才安居补助", self.agent.local_turn(Session(), "你能做什么？")["reply"])
        result = self.agent.local_turn(Session(), "南海区普通护照申领和人才安居补助如何办理？")
        self.assertEqual({s["matter"] for s in result["sources"]}, {"FS-013", "CITY-X"})
        self.assertTrue(all(s["region"] == "佛山市南海区" for s in result["sources"]))

    def test_model_discovery_with_verified_region(self):
        provider = Script(call("discover_services", query="人才安居补助"),
                          choice("rag", ["R1"], "三水区可线上办理 [R1]"),
                          choice("rag", ["R1"], "南海区可线上办理 [R1]"))
        answer = ReactAgent(create_pilot_workflow(), provider, self.corpus).run(
            Session(), "南海人才安居补助怎么办", configured())
        self.assertEqual(answer["reply"], "南海区可线上办理 [E1]")
        self.assertEqual(answer["comparison"]["by"], "model")
        self.assertEqual(answer["sources"][0]["matter"], "CITY-X")

    def test_graph_can_recall_multiple_services_without_rag(self):
        result = self.agent.local_turn(Session(), "三水区失业保险金和生育津贴分别有什么条件？")
        self.assertEqual({h["matter"] for h in result["sources"]}, {"FS-001", "FS-009"})
        self.assertEqual(result["comparison"]["choice"], "kg")

    def test_dynamic_conditions_on_unregistered_topic_and_answer_memory(self):
        row = dict(id="g", title="人才安居补助", kind="guide", topic_ids=["NEW-X"],
                   region_code="440605", region="佛山市南海区", usage="reference",
                   text="受理条件\n1.已参加人才登记。2.在本区居住。", url="https://example.org/g")
        with TemporaryDirectory() as directory:
            Path(directory, "guides.jsonl").write_text(json.dumps(row), encoding="utf8")
            corpus = FoshanCorpus(directory)

        class Planner:
            def __init__(self):
                self.requests = []
                self.outputs = iter([
                    {"needs": ["人才安居补助"], "goal": "eligibility", "continuation": "new"},
                    {"ids": ["R1"], "ask": "R1.99"},
                    {"ids": ["R1"], "ask": "R1.1"},
                    {"needs": ["人才安居补助"], "goal": "eligibility", "continuation": "continue"},
                    {"ids": ["R1"], "ask": "R1.1"},
                ])

            def completion(self, config, messages):
                self.requests.append(json.loads(messages[-1]["content"]))
                return json.dumps(next(self.outputs)), {}

        planner = Planner()
        agent = ReactAgent(create_pilot_workflow(), planner, corpus)
        result = agent.run(Session(), "南海区人才安居补助我符合条件吗？", configured())
        self.assertEqual(result["action"], "clarify")
        self.assertEqual(result["runtime_state"]["pending_condition"], "已参加人才登记")
        updated = agent.run(decode_state(result["runtime_state"]), "已登记。", configured())
        self.assertEqual(updated["runtime_state"]["pending_condition"], "在本区居住")
        self.assertEqual(planner.requests[-1]["历次待核实条件和用户原话"], [["已参加人才登记", "已登记。"]])
        self.assertEqual(updated["sources"][0]["matter"], "NEW-X")
        self.assertEqual(updated["runtime_state"]["cases"], [])

    def test_parallel_needs_are_merged_and_wrong_scope_is_filtered(self):
        first = call("discover_services", needs=["普通护照申领"])
        other = call("discover_services", needs=["人才安居补助"])
        other["tool_calls"][0]["id"] = "second"
        first["tool_calls"].extend(other["tool_calls"])
        agent = ReactAgent(create_pilot_workflow(), Script(first, '{"ids":["R1","R2"]}'), self.corpus)
        answer = agent.run(Session(), "南海区普通护照和人才安居补助怎么办？", configured())
        self.assertEqual({s["matter"] for s in answer["sources"]}, {"CITY-X", "FS-013"})
        self.assertEqual(answer["comparison"]["by"], "model")
        self.assertTrue(all(s["region"] == "佛山市南海区" for s in answer["sources"]))

    def test_correction_of_earlier_months_while_another_fact_pending(self):
        state = Session()
        for text in ("我在三水区，公司裁员了，能领失业保险金吗？", "累计交了18个月", "说错了，只有10个月。"):
            answer = self.agent.local_turn(state, text)
            state = decode_state(answer["runtime_state"])
        self.assertEqual(answer["case"]["facts"]["insurance_months"], 10)
        self.assertFalse(answer["case"]["facts"]["insurance_year_met"])
        self.assertEqual(answer["case"]["pending"], "has_remaining_benefit_period")

    def test_rerank_distinguishes_issue_from_reissue(self):
        from govanswer.retrieval.discovery import rerank
        from govanswer.kg.reference import discover_graph
        from govanswer.interpretation.dialogue import TITLES
        needs = ["出生医学证明首次签发", "生育津贴"]
        groups = [(n, discover_graph(n, "440607", "method")) for n in needs]
        hits = rerank(groups, TITLES, "method")
        self.assertEqual({h.matter for h in hits}, {"FS-002", "FS-009"})
