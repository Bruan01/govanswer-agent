"""Foshan pilot contract and merge-review regressions using the bundled graph."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from govanswer.kg import KnowledgeGraph, evaluate_case
from govanswer.kg.compare import load_eval_cases, run_evaluation
from govanswer.interpretation.interpreter import interpret_turn_v1


def request(matter, goal, facts, version=None):
    return {
        "matter_id": matter, "goal": goal, "facts": facts, "region_code": "440607",
        "api_version": "1", "snapshot_id": "foshan-week1-20261221",
        "guide_version": version or {"FS-001": "50", "FS-002": "13"}.get(matter),
    }


def materials(response):
    return {row["id"]: row["state"] for row in response["materials"]}


class PilotKGContract(unittest.TestCase):
    def test_fs001_payment_and_risk_trigger_separate_materials(self):
        args = request("FS-001", "materials", {"card_usable": False, "high_risk_situation": False})
        payment = evaluate_case(args)
        self.assertEqual(materials(payment)["MAT-FS-001-06"], "required")
        self.assertEqual(materials(payment)["MAT-FS-001-06-risk"], "not_required")
        source_ids = {s["source_id"] for row in payment["materials"] if row["id"] == "MAT-FS-001-06" for s in row["sources"]}
        self.assertEqual(source_ids, {"FS-001@50:L59-L59"})
        risk = evaluate_case({**args, "facts": {"card_usable": True, "high_risk_situation": True}})
        self.assertEqual(materials(risk)["MAT-FS-001-06"], "not_required")
        self.assertEqual(materials(risk)["MAT-FS-001-06-risk"], "required")
        diff = KnowledgeGraph.load().diff("FS-001", args["facts"], {**args["facts"], "high_risk_situation": True})
        self.assertEqual(diff["added"], ["高风险情形下的劳动关系证明资料"])

    def test_unselected_commitment_and_withdrawn_delegate_remain_unknown(self):
        original = {"has_termination_document": False}
        response = evaluate_case(request("FS-001", "proof", original))
        self.assertEqual(response["status"], "needs_facts")
        self.assertEqual(materials(response)["MAT-FS-001-05"], "pending")
        chosen = evaluate_case(request("FS-001", "proof", {**original, "uses_commitment": True}))
        self.assertEqual(materials(chosen)["MAT-FS-001-05"], "required")
        self.assertEqual(materials(chosen)["MAT-FS-001-04"], "not_required")
        diff = KnowledgeGraph.load().diff("FS-001", {"application_actor": "delegate"}, {})
        self.assertEqual(diff["removed"], [])
        self.assertIn("个人委托书", diff["pending"])

    def test_exact_months_win_and_only_relevant_facts_are_asked(self):
        facts = {
            "insurance_months": 10, "insurance_year_met": True, "seeking_work": True,
            "involuntary_job_loss": True, "unemployment_registered": True,
        }
        not_yet = evaluate_case(request("FS-001", "eligibility", facts))
        self.assertEqual(not_yet["eligibility"], "unknown")
        self.assertEqual([field["field"] for field in not_yet["missing_facts"]], ["has_remaining_benefit_period"])
        self.assertTrue(facts["insurance_year_met"])
        covered = evaluate_case(request("FS-001", "eligibility", {**facts, "has_remaining_benefit_period": True}))
        self.assertEqual(covered["eligibility"], "met")
        self.assertEqual(covered["missing_facts"], [])
        malformed = evaluate_case(request("FS-001", "eligibility", {**facts, "insurance_months": -1}))
        self.assertEqual(malformed["status"], "error")

    def test_birth_routes_and_specialized_paternity_goal(self):
        graph = KnowledgeGraph.load()
        inside = graph.evaluate("FS-002", {
            "birth_setting": "facility", "birth_in_guangdong": True, "qualified_birth_facility": True,
        })
        self.assertEqual(inside["eligibility"], "eligible")
        self.assertFalse(any("资格条件" in note for note in inside["notes"]))
        outside = evaluate_case(request("FS-002", "paternity", {"birth_setting": "outside"}))
        self.assertEqual(materials(outside), {"MAT-FS-002-04": "required"})
        self.assertEqual(outside["missing_facts"], [])
        father = evaluate_case(request("FS-002", "materials", {
            "birth_setting": "facility", "application_actor": "father", "has_authorization": False,
        }))
        self.assertEqual(father["status"], "knowledge_gap")
        self.assertEqual(father["knowledge_gaps"][0]["sources"][0]["source_id"], "FS-002@13:L53-L57")
        mismatch = evaluate_case(request("FS-002", "paternity", {}, version="12"))
        self.assertEqual(mismatch["error"]["code"], "guide_version_mismatch")

    def test_two_pilot_matters_accept_interpreter_dataset_facts(self):
        dataset = Path(__file__).resolve().parents[1] / "data/foshan-week1/citizen_queries.jsonl"
        count = 0
        for row in map(json.loads, dataset.read_text(encoding="utf-8").splitlines()):
            context = row.get("context") or {}
            result = interpret_turn_v1({"api_version": "1", "text": row["text"], "context": context})
            candidates = result["matter_candidates"]
            if candidates not in (["FS-001"], ["FS-002"]):
                continue
            count += 1
            matter = candidates[0]
            facts = {}
            if context.get("matter_id") == matter and result["subject_id"] in (None, context.get("subject_id")):
                facts.update(context.get("facts", {}))
            for update in result["fact_updates"]:
                if update["op"] == "unset":
                    facts.pop(update["field"], None)
                else:
                    facts[update["field"]] = update["value"]
            goal = result.get("goal") or context.get("goal") or "eligibility"
            response = evaluate_case(request(matter, goal, facts))
            with self.subTest(id=row["id"]):
                self.assertIn(response["status"], {"ok", "needs_facts", "knowledge_gap"}, response)
        self.assertEqual(count, 20)

    def test_custom_evaluation_reports_actual_cases_and_pair_count(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "input.json")
            case = dict(load_eval_cases()["cases"][0], gold_required=[])
            path.write_text(json.dumps({"cases": [case], "change_pairs": []}), encoding="utf-8")
            result = run_evaluation(KnowledgeGraph.load(), cases_path=str(path), out_dir=tmp)
            report = Path(result["report"]).read_text(encoding="utf-8")
            self.assertEqual(result["overall"]["kg"]["exact_rate"], 0.0)
            self.assertIn("覆盖 1 个事项", report)
            self.assertIn("无对比对", report)
            self.assertNotIn("30/30", report)
            self.assertNotIn("14/14", report)
