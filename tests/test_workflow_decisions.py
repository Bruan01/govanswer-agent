"""Check the public workflow's distinction between facts and knowledge gaps."""

import json
import subprocess
import sys
import unittest

from govanswer.app.pilot import PILOT_VERSIONS, create_pilot_workflow
from govanswer.app.workflow import (
    Assessment, Evidence, Interpretation, Question, Reference, Session, Statement, Workflow,
)


class WorkflowDecisions(unittest.TestCase):
    def test_known_method_does_not_require_eligibility_facts(self):
        turn = create_pilot_workflow().handle_turn(Session(), "失业保险金能网上办吗？")
        self.assertEqual(turn.action, "answer")
        self.assertEqual(turn.decision.reason, "ready")
        self.assertEqual(turn.decision.missing_fields, ())
        self.assertIsNone(turn.case.pending)
        self.assertNotIn("insurance_months", turn.case.facts)

    def test_correction_reopens_the_question_until_the_relevant_fact_is_known(self):
        workflow = create_pilot_workflow()
        state = Session()
        for text, reason, missing in (
            ("公司裁员了，已办失业登记，也在找工作，累计交了十八个月，能领失业保险金吗？",
             "ready", ()),
            ("更正一下，只交了十个月。", "missing_facts", ("has_remaining_benefit_period",)),
            ("以前领过，但不记得有没有领完。", "user_unknown", ("has_remaining_benefit_period",)),
            ("还有三个月可以领，之前还没领完。", "ready", ()),
        ):
            with self.subTest(text=text):
                turn = workflow.handle_turn(state, text)
                state = turn.state
                self.assertEqual(turn.decision.reason, reason)
                self.assertEqual(turn.decision.missing_fields, missing)

    def test_unretrieved_question_is_not_asked_or_saved_as_pending(self):
        workflow = Workflow(
            PILOT_VERSIONS,
            lambda text, case: Interpretation(("FS-001",), "eligibility"),
            lambda case: Assessment(question=Question(
                "insurance_months", "您累计缴费多少个月？", (Reference(19, 19),),
            )),
            lambda *args: (),
        )
        turn = workflow.handle_turn(Session(), "能申请吗？")
        self.assertEqual(turn.action, "partial")
        self.assertNotIn("您累计缴费多少个月？", turn.reply)
        self.assertIsNone(turn.case.pending)
        self.assertEqual(turn.decision.reason, "missing_evidence")
        self.assertEqual(turn.decision.missing_fields, ("insurance_months",))
        self.assertEqual(turn.decision.missing_references, (Reference(19, 19),))

    def test_unrelated_or_wrong_version_evidence_does_not_fill_a_gap(self):
        def retrieve(*args):
            return (
                Evidence("FS-001", "50", "https://example.org/guide", "办理方式",
                         Reference(9, 9), "测试方式"),
                Evidence("FS-001", "49", "https://example.org/guide", "受理条件",
                         Reference(19, 19), "旧版条件"),
                Evidence("FS-001", "50", "https://example.org/guide", "其他",
                         Reference(100, 100), "无关片段"),
            )

        workflow = Workflow(
            PILOT_VERSIONS,
            lambda text, case: Interpretation(("FS-001",), "eligibility"),
            lambda case: Assessment((Statement(
                "测试结论", (Reference(9, 9), Reference(19, 19)),
            ),)),
            retrieve,
        )
        turn = workflow.handle_turn(Session(), "能申请吗？")
        self.assertEqual(turn.action, "partial")
        self.assertEqual(turn.decision.reason, "missing_evidence")
        self.assertEqual(turn.decision.missing_references, (Reference(19, 19),))
        self.assertEqual(tuple(e.lines for e in turn.evidence), (Reference(9, 9),))
        self.assertNotIn("测试结论", turn.reply)

    def test_empty_or_unsourced_rule_output_is_not_a_complete_answer(self):
        for assessment, reason in (
            (Assessment(eligible=True), "knowledge_gap"),
            (Assessment((Statement("测试结论", ()),)), "missing_evidence"),
        ):
            with self.subTest(reason=reason):
                workflow = Workflow(
                    PILOT_VERSIONS,
                    lambda text, case: Interpretation(("FS-001",), "eligibility"),
                    lambda case: assessment,
                    lambda *args: (),
                )
                turn = workflow.handle_turn(Session(), "能申请吗？")
                self.assertEqual(turn.action, "partial")
                self.assertEqual(turn.decision.reason, reason)
                self.assertNotIn("测试结论", turn.reply)

    def test_rule_gap_remains_distinct_from_user_facts(self):
        workflow = create_pilot_workflow()
        first = workflow.handle_turn(
            Session(), "孩子是在三水有助产资质的医院出生。我是孩子爸爸，想第一次办出生证明，需要验亲子关系吗？",
        )
        turn = workflow.handle_turn(first.state, "医院没法核实孩子母亲的信息，我也拿不到她的委托书。")
        self.assertEqual(turn.action, "partial")
        self.assertEqual(turn.decision.reason, "knowledge_gap")
        self.assertIn("替代材料", turn.decision.knowledge_gap)
        self.assertEqual(turn.decision.missing_fields, ())

    def test_matter_clarification_and_unsupported_matter_have_explicit_reasons(self):
        for text, reason in (
            ("出生证明需要什么材料？", "matter_unclear"),
            ("出生证明丢了，怎么补发？", "unsupported"),
        ):
            with self.subTest(text=text):
                turn = create_pilot_workflow().handle_turn(Session(), text)
                self.assertEqual(turn.decision.reason, reason)

    def test_cli_explains_the_decision_and_preserves_json_output(self):
        command = [sys.executable, "-m", "govanswer.cli", "chat", "--explain"]
        message = "最近没工作了，能领失业保险金吗？\n"
        readable = subprocess.run(
            command, input=message, text=True, capture_output=True, check=True,
        )
        self.assertIn("[本轮判断]", readable.stdout)
        self.assertIn("[已知事实]", readable.stdout)
        self.assertIn("involuntary_job_loss", readable.stdout)
        structured = subprocess.run(
            command + ["--json"], input=message, text=True, capture_output=True, check=True,
        )
        result = json.loads(structured.stdout)
        self.assertEqual(result["action"], "clarify")
        self.assertEqual(result["decision"]["reason"], "missing_facts")
        self.assertEqual(result["decision"]["missing_fields"], ["involuntary_job_loss"])


if __name__ == "__main__":
    unittest.main()
