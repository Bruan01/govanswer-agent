"""Cases that must keep the same meaning across turns and entry points."""
import unittest

from govanswer.interpretation.interpreter import interpret_turn_for_workflow
from govanswer.app.pilot import create_pilot_workflow
from govanswer.app.workflow import Case, Session


class ReviewRegressions(unittest.TestCase):
    def setUp(self):
        self.workflow = create_pilot_workflow()

    def conversation(self, *messages):
        state = Session()
        turns = []
        for text in messages:
            turn = self.workflow.handle_turn(state, text)
            state = turn.state
            turns.append(turn)
        return turns

    def test_unresolved_matter_keeps_short_reply_out_of_previous_case(self):
        turns = self.conversation(
            "公司裁员了，交了十个月，办了失业登记，也在找工作，能领失业金吗？",
            "出生证明要准备什么材料？孩子在家里出生的。",
            "没有了。",
        )
        self.assertEqual(turns[-1].action, "clarify_matter")
        self.assertEqual(turns[-1].state.cases, turns[-2].state.cases)
        self.assertEqual(self.conversation("办身份证需要准备什么材料？", "首次申领")[-1].action, "unsupported")

    def test_other_subject_does_not_inherit_query_or_pending_facts(self):
        active = Case("FS-001", facts={"insurance_months": 18}, pending="has_remaining_benefit_period")
        turn = interpret_turn_for_workflow("替我父亲问下失业金。", active)
        self.assertEqual(turn.subject, "father")
        self.assertNotIn("18个月", turn.query)
        self.assertEqual(turn.facts, {})

    def test_negation_questions_and_open_ended_short_answers(self):
        start = "我交了一年，办了失业登记，也在找工作，能领失业金吗？"
        self.assertEqual(self.conversation(start, "是")[-1].action, "clarify")
        denied = self.conversation("我交了一年，办了失业登记，也在找工作，我没有被裁，能领失业金吗？")[-1]
        self.assertIsNone(denied.case.facts.get("involuntary_job_loss"))
        self.assertEqual(denied.action, "clarify")
        declined = self.conversation("公司裁员了，交了十八个月，办了失业登记，但我没有在找工作，能领失业金吗？")[-1]
        self.assertIs(declined.case.facts.get("seeking_work"), False)
        self.assertNotIn("符合指南列出", declined.reply)
        ten = "公司裁员了，交了十个月，办了失业登记，也在找工作，能领失业金吗？"
        asked = self.conversation(ten, "之前的失业金是不是没领完？")[-1]
        self.assertEqual(asked.case.pending, "has_remaining_benefit_period")

    def test_retraction_and_correction_preserve_spoken_order(self):
        start = "公司裁员了，交了十个月，办了失业登记，也在找工作，能领失业金吗？"
        revoked = self.conversation(start, "还有三个月没领完，刚才说没领完这句撤回。")[-1]
        self.assertNotIn("has_remaining_benefit_period", revoked.case.facts)
        self.assertEqual(revoked.action, "clarify")
        corrected = self.conversation(start, "剩余领取期限先撤回，刚查到还有三个月没领完。")[-1]
        self.assertIs(corrected.case.facts.get("has_remaining_benefit_period"), True)

    def test_birthplace_and_registration_and_reissue_are_distinct(self):
        turn = self.conversation("第一次办出生证明，孩子在广东有助产资质的医院出生，打算在外省落户，能办吗？")[-1]
        self.assertEqual(turn.action, "answer")
        self.assertTrue(turn.case.facts["birth_in_guangdong"])
        self.assertFalse(turn.case.facts["planned_registration_in_guangdong"])
        self.assertEqual(self.conversation("孩子刚出生，出生证明丢了，怎么补发？")[-1].action, "unsupported")

    def test_three_existing_material_conversations(self):
        first = self.conversation("我要自己办失业金。单位的解除证明已经拿到了。我只想确认，还要准备委托书吗？")[-1]
        self.assertIn("代办人身份证明和承诺书不适用", first.reply)
        payment = self.conversation(
            "单位解除了合同，可我现在拿不到解除证明。申领时这一项怎么办？",
            "还有个事，我社保卡丢了，正在补办。身份证和我自己的银行卡都在，该怎么带？",
        )[-1]
        self.assertIn("借记卡", payment.reply)
        self.assertEqual(payment.action, "answer")
        delegate = self.conversation(
            "我是孩子妈妈。孩子在三水的助产医院出生，医院有资质，我是第一次给他办出生证明，父母信息也都有。我自己去的话要带什么？",
            "我改一下，能让我姐姐代领吗？她是孩子姨妈。",
        )[-1]
        self.assertIn("母亲出具的委托书", delegate.reply)
