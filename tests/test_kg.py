import json
import tempfile
import unittest
from pathlib import Path

import govanswer
from govanswer.kg.build import build_kg, field_value
from govanswer.kg.query import KnowledgeGraph

PACKAGE_SOURCE = Path(govanswer.__file__).resolve().parent / "data" / "kg" / "source"

FS001_OK = {
    "involuntary_job_loss": True,
    "insurance_months": 18,
    "unemployment_registered": True,
    "seeking_work": True,
    "has_termination_document": True,
    "card_usable": True,
    "insurance_type": "employee",
    "application_actor": "self",
    "is_veteran": False,
    "high_risk_situation": False,
}


class KnowledgeGraphBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.summary = build_kg(str(PACKAGE_SOURCE), cls.tmp.name)
        cls.kg = KnowledgeGraph.load(cls.tmp.name)
        cls.guides = {}
        for path in sorted((Path(cls.tmp.name) / "source").glob("FS-*.json")):
            cls.guides[path.stem] = json.loads(path.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_build_counts_and_structure(self):
        self.assertEqual(self.summary["guides"], 12)
        entity_types = self.summary["by_entity_type"]
        self.assertEqual(entity_types["Matter"], 12)
        self.assertEqual(entity_types["Material"], 58)
        self.assertEqual(entity_types["Department"], 5)
        self.assertEqual(entity_types["Channel"], 3)
        self.assertEqual(entity_types["Condition"], 55)
        rel_types = self.summary["by_relation_type"]
        self.assertEqual(rel_types["REQUIRES_MATERIAL"], 58)
        self.assertEqual(rel_types["REQUIRES_CONDITION"], 29)
        self.assertEqual(rel_types["TRIGGERS_MATERIAL"], 26)
        self.assertEqual(rel_types["HANDLED_BY"], 12)
        self.assertEqual(rel_types["HAS_LEGAL_BASIS"], 204)

    def test_every_entity_and_relation_has_evidence(self):
        for entity in self.kg.entities.values():
            self.assertTrue(entity["evidence"], entity["id"])
        for rel in self.kg.relations:
            self.assertTrue(rel["evidence"], rel["id"])

    def test_every_evidence_quote_is_in_the_source_guide(self):
        for entity in self.kg.entities.values():
            for item in entity["evidence"]:
                value = field_value(self.guides[item["guide"]], item["field"])
                self.assertIn(item["quote"], value if isinstance(value, str) else str(value),
                              f"{entity['id']} {item}")
        for rel in self.kg.relations:
            for item in rel["evidence"]:
                value = field_value(self.guides[item["guide"]], item["field"])
                self.assertIn(item["quote"], value if isinstance(value, str) else str(value),
                              f"{rel['id']} {item}")

    def test_condition_ids_are_unique(self):
        condition_ids = [entity["properties"]["condition_id"] for entity in self.kg.entities.values()
                         if entity["type"] == "Condition"]
        self.assertEqual(len(condition_ids), len(set(condition_ids)))

    def test_every_matter_has_conditions_materials_and_facts(self):
        for matter in self.kg.list_matters():
            guide = matter["guide"]
            self.assertGreater(matter["materials"], 0, guide)
            self.assertGreater(matter["conditions"], 0, guide)
            result = self.kg.evaluate(guide, {})
            self.assertEqual(result["eligibility"], "unknown", guide)
            self.assertEqual(self.kg.facts_for_matter(guide) != [], True, guide)


class KnowledgeGraphQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kg = KnowledgeGraph.load()

    def test_fs001_complete_facts(self):
        result = self.kg.evaluate("FS-001", FS001_OK)
        self.assertEqual(result["eligibility"], "eligible")
        by_name = {item["name"]: item for item in result["materials"]}
        for name in ("失业保险待遇申请表", "社会保障卡或身份证", "解除或终止劳动关系证明材料", "失业登记"):
            self.assertEqual(by_name[name]["status"], "required", name)
        for name in ("灵活就业人员失业保险待遇申请表", "广东省社会保险证明事项告知承诺书（失业保险申领）",
                     "个人委托书", "代办人身份证明、被委托人承诺书"):
            self.assertEqual(by_name[name]["status"], "not_needed", name)
        conditions = {item["id"]: item for item in result["conditions"]}
        self.assertEqual(conditions["FS-001-C1"]["status"], "satisfied")
        self.assertEqual(conditions["FS-001-C2"]["status"], "satisfied")
        self.assertEqual(conditions["FS-001-C3"]["status"], "satisfied")

    def test_fs001_unknown_facts_are_reported_not_assumed(self):
        result = self.kg.evaluate("FS-001", {})
        self.assertEqual(result["eligibility"], "unknown")
        keys = {item["key"] for item in result["missing_facts"]}
        self.assertIn("insurance_year_met", keys)
        self.assertIn("involuntary_job_loss", keys)
        self.assertTrue(result["next_questions"])
        by_name = {item["name"]: item for item in result["materials"]}
        self.assertEqual(by_name["个人委托书"]["status"], "confirm")
        self.assertEqual(by_name["失业保险待遇申请表"]["status"], "required")

    def test_fs001_correction_removes_and_adds_materials(self):
        changed = dict(FS001_OK, has_termination_document=False, uses_commitment=True)
        diff = self.kg.diff("FS-001", FS001_OK, changed)
        self.assertEqual(set(diff["added"]), {"广东省社会保险证明事项告知承诺书（失业保险申领）"})
        self.assertEqual(set(diff["removed"]), {"解除或终止劳动关系证明材料"})
        changes = {item["id"]: item for item in diff["condition_changes"]}
        self.assertEqual(changes["FS-001-T2"]["after"], "满足")
        self.assertEqual(changes["FS-001-T3"]["after"], "不满足")

    def test_fs001_delegate(self):
        diff = self.kg.diff("FS-001", FS001_OK, dict(FS001_OK, application_actor="delegate"))
        self.assertEqual(set(diff["added"]), {"个人委托书", "代办人身份证明、被委托人承诺书"})
        self.assertEqual(diff["removed"], [])

    def test_fs001_under_one_year_but_remaining_period(self):
        facts = dict(FS001_OK, insurance_months=10, has_remaining_benefit_period=True)
        result = self.kg.evaluate("FS-001", facts)
        self.assertEqual(result["eligibility"], "eligible")
        facts = dict(FS001_OK, insurance_months=10, has_remaining_benefit_period=False)
        result = self.kg.evaluate("FS-001", facts)
        self.assertEqual(result["eligibility"], "not_eligible")

    def test_fs002_facility_vs_outside(self):
        facts = {
            "birth_setting": "facility", "birth_in_guangdong": True, "qualified_birth_facility": True,
            "planned_registration_in_guangdong": False, "missing_parent_info": "none",
            "mother_info_verifiable": True, "birth_application_actor": "mother",
        }
        result = self.kg.evaluate("FS-002", facts)
        self.assertEqual(result["eligibility"], "eligible")
        by_name = {item["name"]: item for item in result["materials"]}
        self.assertEqual(by_name["亲子鉴定证明"]["status"], "not_needed")
        self.assertEqual(by_name["办理出生医学证明授权委托书"]["status"], "not_needed")
        outside = dict(facts, birth_setting="outside", planned_registration_in_guangdong=True)
        result = self.kg.evaluate("FS-002", outside)
        by_name = {item["name"]: item for item in result["materials"]}
        self.assertEqual(by_name["亲子鉴定证明"]["status"], "required")
        self.assertEqual(by_name["亲子关系声明"]["status"], "required")

    def test_fs004_guardian_materials(self):
        facts = {"applicant_scope": "foshan_hukou", "age": 15}
        result = self.kg.evaluate("FS-004", facts)
        by_name = {item["name"]: item for item in result["materials"]}
        guardian = [item for name, item in by_name.items() if name.startswith("未满16周岁由监护人")]
        self.assertEqual(len(guardian), 1)
        self.assertEqual(guardian[0]["status"], "required")
        self.assertEqual(guardian[0]["name"], "未满16周岁由监护人携同前往申领的，提供监护人的居住信息、居民身份证、居民户口簿及亲属关系证明材料（如户口簿、出生证等）。")

    def test_fs008_marriage_vs_divorce_photos(self):
        facts = {"in_marriage_registry_scope": True, "registered_and_maintained": True,
                 "has_valid_id": True, "has_marriage_record": True, "in_person": True,
                 "cert_type": "marriage"}
        result = self.kg.evaluate("FS-008", facts)
        by_name = {item["name"]: item for item in result["materials"]}
        self.assertEqual(by_name["双人合影照片（补领结婚证）"]["status"], "required")
        self.assertEqual(by_name["单人证件照片（补领离婚证）"]["status"], "not_needed")
        diff = self.kg.diff("FS-008", facts, dict(facts, cert_type="divorce"))
        self.assertEqual(set(diff["added"]), {"单人证件照片（补领离婚证）"})
        self.assertEqual(set(diff["removed"]), {"双人合影照片（补领结婚证）"})

    def test_fs012_or_routes(self):
        facts = {"non_foshan_hukou": True, "owns_property_in_foshan": True,
                 "stable_employment_3y": False, "has_stable_residence": False,
                 "gaoming_residence_half_year": False}
        result = self.kg.evaluate("FS-012", facts)
        self.assertEqual(result["eligibility"], "eligible")
        by_name = {item["name"]: item for item in result["materials"]}
        self.assertEqual(by_name["入户申请审批表"]["status"], "required")
        self.assertTrue(any(item["status"] == "required" and "入户地址房产证件" in name for name, item in by_name.items()))
        route2 = dict(facts, owns_property_in_foshan=False, stable_employment_3y=True, has_stable_residence=True)
        diff = self.kg.diff("FS-012", facts, route2)
        self.assertEqual(diff["eligibility"], {"before": "eligible", "after": "eligible"})
        self.assertTrue(any(name.startswith("最近连续3年以上") for name in diff["added"]))
        not_local = dict(facts, non_foshan_hukou=False)
        self.assertEqual(self.kg.evaluate("FS-012", not_local)["eligibility"], "not_eligible")

    def test_fs009_vague_condition_becomes_a_question(self):
        result = self.kg.evaluate("FS-009", {})
        self.assertEqual(result["eligibility"], "unknown")
        self.assertTrue(any("生育保险" in question for question in result["next_questions"]))
        eligible = self.kg.evaluate("FS-009", {"maternity_benefit_eligible": True,
                                               "event_date_period": "from_2026",
                                               "application_actor": "self"})
        self.assertEqual(eligible["eligibility"], "eligible")
        by_name = {item["name"]: item for item in eligible["materials"]}
        self.assertEqual(by_name["《佛山市生育保险信息采集表》"]["status"], "required")
        self.assertEqual(by_name["信息采集表"]["status"], "not_needed")

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            self.kg.evaluate("FS-001", {"no_such_fact": True})
        with self.assertRaises(ValueError):
            self.kg.evaluate("FS-001", {"insurance_months": "18"})
        with self.assertRaises(ValueError):
            self.kg.evaluate("FS-001", {"insurance_type": "student"})
        with self.assertRaises(ValueError):
            self.kg.evaluate("FS-002", {"birth_setting": "hospital"})

    def test_unknown_matter_name_is_rejected(self):
        with self.assertRaises(ValueError):
            self.kg.evaluate("FS-999", {})


if __name__ == "__main__":
    unittest.main()
