import json
import subprocess
import sys
import unittest

from govanswer.app.pilot import PILOT_VERSIONS, create_pilot_workflow, evaluate_case, interpret_turn
from govanswer.app.workflow import Session, Workflow


class PilotWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = create_pilot_workflow()
        self.state = Session()

    def send(self, message):
        turn = self.workflow.handle_turn(self.state, message)
        self.state = turn.state
        return turn

    def test_voluntary_information_is_retained_and_only_missing_fact_is_asked(self):
        first = self.send("最近没工作了，能领失业保险金吗？")
        self.assertEqual(first.case.pending, "involuntary_job_loss")
        second = self.send("合同到期，单位不续签。我已经办了失业登记，也在找工作。")
        self.assertEqual(second.case.pending, "insurance_months")
        self.assertTrue(second.case.facts["unemployment_registered"])
        self.assertTrue(second.case.facts["seeking_work"])
        answer = self.send("一年半。")
        self.assertEqual(answer.action, "answer")
        self.assertIsNone(answer.case.pending)
        self.assertEqual(answer.case.facts["insurance_months"], 18)
        self.assertIn("符合指南列出的申领条件", answer.reply)
        self.assertEqual([(x.matter, x.version, x.lines.start) for x in answer.evidence], [("FS-001", "50", 19)])
        self.assertIn("非因本人意愿中断就业", answer.evidence[0].text)
        location = self.send("那我去哪办？")
        self.assertEqual(location.case.pending, "last_insured_region")
        self.assertIn("三水区", self.send("最后在佛山三水参保。").reply)

    def test_correction_reopens_eligibility_and_unknown_is_not_no(self):
        self.send("公司裁员了，我已办了失业登记，也在找工作，累计交了十八个月，能领失业保险金吗？")
        corrected = self.send("更正一下，我只交了十个月。")
        self.assertEqual(corrected.case.facts["insurance_months"], 10)
        self.assertEqual(corrected.case.pending, "has_remaining_benefit_period")
        uncertain = self.send("以前领过，但不记得有没有领完。")
        self.assertEqual(uncertain.action, "partial")
        self.assertNotIn("has_remaining_benefit_period", uncertain.case.facts)
        denied = self.send("之前的已经领完了。")
        self.assertEqual(denied.action, "answer")
        self.assertIn("不满足", denied.reply)

    def test_remaining_entitlement_is_an_alternative_to_contributions(self):
        self.send("公司裁员了，累计缴费十个月，已办失业登记，也在找工作，能领失业保险金吗？")
        approved = self.send("还有三个月可以领，之前还没领完。")
        self.assertTrue(approved.case.facts["has_remaining_benefit_period"])
        self.assertIn("符合指南列出的申领条件", approved.reply)

    def test_employment_delegate_and_return_to_self(self):
        delegate = self.send("我帮父母代办失业保险金，需要委托书吗？")
        self.assertEqual(delegate.case.subject, "parents")
        self.assertEqual(delegate.action, "answer")
        self.assertIn("被委托人承诺书", delegate.reply)
        self.assertIsNone(delegate.case.pending)
        own = self.send("改成父母本人去办。")
        self.assertEqual(own.case.subject, "parents")
        self.assertEqual(own.case.facts["application_actor"], "self")
        self.assertIn("不适用", own.reply)

    def test_delegate_retraction_reopens_the_actor_question(self):
        own = self.send("我自己去办失业保险金，需要用到委托书吗？")
        self.assertIn("不适用", own.reply)
        delegate = self.send("改成让家人代办。")
        self.assertIn("被委托人承诺书", delegate.reply)
        withdrawn = self.send("刚才说委托代办先撤回。")
        self.assertNotIn("application_actor", withdrawn.case.facts)
        self.assertEqual(withdrawn.case.pending, "application_actor")
        self.assertNotIn("被委托人承诺书", withdrawn.reply)

    def test_commitment_is_only_required_after_the_applicant_selects_it(self):
        proof = self.send("申领失业保险金，单位不给我开解除证明，这一项怎么办？")
        self.assertEqual(proof.case.pending, "uses_commitment")
        self.assertEqual(proof.action, "clarify")
        accepted = self.send("可以。")
        self.assertEqual(accepted.action, "answer")
        self.assertTrue(accepted.case.facts["uses_commitment"])
        self.assertIn("需准备广东省社会保险证明事项告知承诺书", accepted.reply)

    def test_birth_materials_change_when_mother_delegates(self):
        basic = self.send("孩子刚出生，第一次办出生医学证明，需要什么材料？")
        self.assertEqual(basic.case.pending, "birth_setting")
        own = self.send("在三水有助产资质的医院出生，孩子妈妈自己去，父母信息都有。")
        self.assertEqual(own.action, "answer")
        self.assertNotIn("委托书", own.reply)
        other = self.send("改成让孩子姨妈代领。")
        self.assertEqual(other.action, "answer")
        self.assertIn("母亲出具的委托书", other.reply)
        self.assertIn("领证人的身份证", other.reply)
        self.assertEqual(other.case.facts["birth_setting"], "facility")
        self.assertTrue(all(source.matter == "FS-002" and source.version == "13" for source in other.evidence))

    def test_outside_birth_uses_registration_location(self):
        first = self.send("孩子在家里出生，之前没开过出生证明，能申请吗？")
        self.assertEqual(first.case.pending, "planned_registration_in_guangdong")
        second = self.send("三水落户。要带什么？")
        self.assertIn("亲子鉴定证明", second.reply)
        self.assertIn("亲子关系声明", second.reply)
        end = self.send("孩子母亲亲自办，父母的信息都齐。")
        self.assertEqual(end.action, "answer")

    def test_birth_rule_gap_is_reported_as_partial(self):
        first = self.send("孩子是在三水有助产资质的医院出生。我是孩子爸爸，想第一次给孩子办出生证明，需要验亲子关系吗？")
        self.assertEqual(first.case.pending, "mother_info_verifiable")
        partial = self.send("医院没法核实孩子母亲的信息，我也拿不到她的委托书。")
        self.assertEqual(partial.action, "partial")
        self.assertIn("父子亲子鉴定证明", partial.reply)
        self.assertIn("需向办理窗口确认", partial.reply)

    def test_explicit_switch_isolates_and_restores_facts(self):
        old = self.send("公司裁员了，累计交了十个月，已办了失业登记，也在找工作，能领失业保险金吗？")
        self.assertEqual(old.case.pending, "has_remaining_benefit_period")
        birth = self.send("失业金先不问了。孩子刚出生，第一次开出生证明需要什么材料？")
        self.assertEqual(birth.case.matter, "FS-002")
        self.assertNotIn("insurance_months", birth.case.facts)
        newer = self.send("在三水有助产资质的医院出生的，孩子妈妈自己去，父母信息都齐。")
        self.assertEqual(newer.action, "answer")
        resumed = self.send("回到失业保险金。")
        self.assertEqual(resumed.case.matter, "FS-001")
        self.assertEqual(resumed.case.facts["insurance_months"], 10)
        self.assertEqual(resumed.case.pending, "has_remaining_benefit_period")
        self.assertNotIn("birth_setting", resumed.case.facts)

    def test_first_issue_and_reissue_are_distinguished(self):
        ambiguous = self.send("出生证明要准备什么材料？孩子在家里出生的。")
        self.assertEqual(ambiguous.action, "clarify_matter")
        resolved = self.send("第一次办")
        self.assertEqual(resolved.case.matter, "FS-002")
        self.assertEqual(resolved.case.pending, "planned_registration_in_guangdong")
        reissue = self.send("出生证明丢了，怎么补发？")
        self.assertEqual(reissue.action, "unsupported")
        self.assertEqual(reissue.evidence, ())

    def test_unsupported_claim_is_not_returned_without_evidence(self):
        workflow = Workflow(PILOT_VERSIONS, interpret_turn, evaluate_case, lambda *args: ())
        result = workflow.handle_turn(Session(), "失业保险金能网上办吗？")
        self.assertEqual(result.action, "partial")
        self.assertNotIn("快递申请", result.reply)

    def test_cli_json_uses_real_entry_point_and_reset(self):
        run = subprocess.run(
            [sys.executable, "-m", "govanswer.cli", "chat", "--json"],
            input="最近没工作了，能领失业保险金吗？\n/reset\n孩子刚出生，第一次办出生证明，能申请吗？\n",
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        turns = [json.loads(row) for row in run.stdout.splitlines()]
        self.assertEqual([turn["action"] for turn in turns], ["clarify", "reset", "clarify"])
        self.assertEqual(turns[0]["case"]["matter"], "FS-001")
        self.assertEqual(turns[2]["case"]["matter"], "FS-002")


if __name__ == "__main__":
    unittest.main()
