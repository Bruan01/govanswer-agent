"""Dual recall uses one scope and exposes only verified citations as selected."""

import json
import unittest

from govanswer.app.pilot import create_pilot_workflow
from govanswer.app.react_agent import ReactAgent, Session, decode_state
from govanswer.contracts import Evidence
from govanswer.kg.reference import graph_references
from test_dialogue import Script, call
from test_react_admin import configured


def choice(lane, ids, text="", basis="direct"):
    return json.dumps(dict(choice=lane, ids=ids, basis=basis, answer=text), ensure_ascii=False)


class Corpus:
    def __init__(self):
        self.queries = []

    def covers(self, matter):
        return True

    def search(self, matter, query, region):
        self.queries.append((matter, query, region))
        return (
            Evidence(matter, "", "https://example.org/1", "官方问答", None, "工作日可咨询窗口。",
                     region="佛山市三水区", source_id="faq1"),
            Evidence(matter, "", "https://example.org/2", "官方问答", None, "办理进度可线上查询。",
                     region="佛山市三水区", source_id="faq2"),
            Evidence(matter, "", "https://example.org/3", "其他地区", None, "不相关资料",
                     region="佛山市南海区", source_id="faq3"),
        )


class SelectionTests(unittest.TestCase):
    def ask(self, message, draft, state=None, corpus=None, tool="search_foshan", **args):
        self.corpus = corpus or Corpus()
        self.provider = Script(call(tool, **args), draft, draft)
        agent = ReactAgent(create_pilot_workflow(), self.provider, self.corpus)
        return agent.run(state or Session(), message, configured())

    def test_scoped_parallel_candidates_and_remapped_citations(self):
        answer = self.ask("三水区社保卡补领进度怎么查？", choice("rag", ["R2"], "办理进度可线上查询。[R2]"))
        self.assertEqual(answer["reply"], "办理进度可线上查询。[E1]")
        self.assertEqual(answer["comparison"]["selected"], ["R2"])
        self.assertEqual(answer["sources"][0]["source_id"], "faq2")
        self.assertEqual(len(self.corpus.queries), 1)
        context = json.loads(self.provider.requests[1][0][-1]["content"])
        self.assertEqual(set(context["候选原文"]), {"K1", "R1", "R2"})
        self.assertNotIn("不相关资料", str(answer))
        self.assertIn("K1", answer["comparison"]["alternatives"])

    def test_both_and_kg_can_win(self):
        msg = "三水区社保卡补领要几个工作日？"
        answer = self.ask(msg, choice("both", ["K1", "R1"], "承诺办结时限为1个工作日 [K1]。\n工作日可咨询窗口 [R1]。",
                                      "complement"))
        self.assertEqual(answer["comparison"]["by"], "model")
        self.assertEqual(answer["comparison"]["choice"], "both")
        self.assertIn("[E2]", answer["reply"])
        self.assertEqual(answer["sources"][0]["text"], "1")
        self.assertEqual(answer["sources"][0]["kg_nodes"], ("M-FS-003",))
        kg = self.ask(msg, choice("kg", ["K1"], "承诺办结时限为1个工作日 [K1]。"))
        self.assertEqual(kg["comparison"]["choice"], "kg")
        self.assertEqual(len(kg["sources"]), 1)

    def test_invalid_decisions_never_enter_answer(self):
        for draft in (choice("rag", ["R3"], "违规内容 [R3]"), choice("both", ["R1"], "违规内容 [R1]"),
                      choice("rag", ["R1"], "违规内容 99 天 [R1]"), choice("kg", ["K1"], "违规内容 [R1]"),
                      choice("rag", ["R1"], "南海区违规内容 [R1]"), "违规内容"):
            result = self.ask("三水区社保卡补领需要多久？", draft)
            self.assertNotIn("违规内容", result["reply"])
            self.assertEqual(result["comparison"]["by"], "fallback")

    def test_conflicting_or_insufficient_evidence_abstains(self):
        for kind in ("conflict", "insufficient"):
            answer = self.ask("三水区社保卡补领需要多久？", choice(kind, [], basis=kind))
            self.assertEqual(answer["action"], "partial")
            self.assertFalse(answer["sources"])
            self.assertEqual(answer["comparison"]["choice"], kind)
            self.assertEqual(len(answer["comparison"]["alternatives"]), 3)

    def test_same_guide_is_not_presented_as_independent_support(self):
        from dataclasses import replace

        class Shared(Corpus):
            def search(self, *args):
                source = super().search(*args)[0]
                guide = graph_references("FS-003", "440607", "时限")[0]
                return (replace(source, url=guide.url),)

        answer = self.ask("三水区社保卡补领要多久？",
                          choice("both", ["K1", "R1"], "承诺时限为1个工作日 [K1]。\n工作日可咨询窗口 [R1]。",
                                 "complement"), corpus=Shared())
        self.assertIn("同一份指南", answer["comparison"]["reason"])

    def test_case_pending_fact_survives_rag_and_invalid_choice(self):
        first = self.ask("最近没工作了，能领失业保险金吗？",
                         choice("kg", ["K1"], basis="rules"), tool="check_case")
        self.assertEqual(first["comparison"]["by"], "model")
        self.assertEqual(first["sources"][0]["source_id"], "FS-001@50:L19-L19")
        self.assertEqual(first["comparison"]["counts"]["rag"], 2)
        self.assertEqual(first["case"]["pending"], "involuntary_job_loss")
        next_turn = self.ask("正常结束的", choice("rag", ["R1"], "您符合条件 [R1]"),
                             decode_state(first["runtime_state"]), tool="check_case")
        self.assertIn("主动辞职", next_turn["reply"])
        self.assertNotIn("您符合", next_turn["reply"])
        self.assertFalse(next_turn["case"]["facts"])

    def test_reference_query_does_not_trigger_payment_followup(self):
        answer = self.ask("三水区领失业保险金期间，医保费还得自己交吗？",
                          choice("rag", ["R1"], "工作日可咨询窗口。[R1]"), goal="payment", matter_id="FS-001")
        self.assertIsNone(answer["case"])
        self.assertEqual(answer["comparison"]["choice"], "rag")
        self.assertNotIn("社保卡", answer["reply"])

    def test_no_graph_for_other_district_and_no_rag_on_outage(self):
        self.assertFalse(graph_references("FS-003", "440605", "时限"))
        answer = self.ask("南海区社保卡补领多久？", "工作日可咨询窗口。[E1]")
        self.assertEqual(answer["comparison"]["counts"], {"kg": 0, "rag": 1})

        class Unavailable(Corpus):
            def search(self, *args):
                raise OSError("database")

        answer = self.ask("三水区补领社保卡要多久？", "", corpus=Unavailable())
        self.assertEqual(answer["comparison"]["choice"], "kg")
        self.assertEqual(answer["sources"][0]["text"], "1")
        self.assertNotIn("database", str(answer))
