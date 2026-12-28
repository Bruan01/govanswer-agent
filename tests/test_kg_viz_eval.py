import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from govanswer.kg.compare import load_eval_cases, run_evaluation
from govanswer.kg.query import KnowledgeGraph
from govanswer.kg.viz import generate_visualizations, render_matter_svg


class KnowledgeGraphVizTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kg = KnowledgeGraph.load()

    def test_every_matter_renders_valid_svg(self):
        for matter in self.kg.list_matters():
            guide = matter["guide"]
            svg = render_matter_svg(self.kg, guide)
            root = ET.fromstring(svg)  # raises if not well-formed
            self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
            self.assertIn(matter["name"], svg)

    def test_generate_all_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = generate_visualizations(self.kg, tmp)
            self.assertEqual(info["count"], 12)
            self.assertTrue(Path(tmp, "index.html").exists())
            for matter in self.kg.list_matters():
                path = Path(tmp, f"matter-{matter['guide']}.svg")
                self.assertTrue(path.exists(), path)
                self.assertIn("svg", path.read_text(encoding="utf-8")[:50].lower())

    def test_generate_single_matter(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = generate_visualizations(self.kg, tmp, ["FS-001"])
            self.assertEqual(info["count"], 1)
            self.assertTrue(Path(tmp, "matter-FS-001.svg").exists())
            self.assertFalse(Path(tmp, "index.html").exists())


class KnowledgeGraphEvalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kg = KnowledgeGraph.load()
        cls.cases = load_eval_cases()

    def test_gold_material_ids_exist(self):
        material_ids = {entity["id"] for entity in self.kg.entities.values() if entity["type"] == "Material"}
        for case in self.cases["cases"]:
            for material_id in case["gold_required"]:
                self.assertIn(material_id, material_ids, f"{case['id']} {material_id}")

    def test_eval_cases_cover_all_twelve_matters(self):
        matters = {case["matter"] for case in self.cases["cases"]}
        self.assertEqual(matters, {f"FS-{i:03d}" for i in range(1, 13)})
        self.assertGreaterEqual(len(self.cases["cases"]), 30)
        self.assertGreaterEqual(len(self.cases["change_pairs"]), 14)

    def test_cases_do_not_duplicate_ids(self):
        case_ids = [case["id"] for case in self.cases["cases"]]
        self.assertEqual(len(case_ids), len(set(case_ids)))
        pair_ids = [pair["id"] for pair in self.cases["change_pairs"]]
        self.assertEqual(len(pair_ids), len(set(pair_ids)))
        for pair in self.cases["change_pairs"]:
            self.assertIn(pair["before"], case_ids)
            self.assertIn(pair["after"], case_ids)

    def test_comparison_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_evaluation(self.kg, out_dir=tmp)
            self.assertEqual(result["cases"], 30)
            self.assertEqual(result["pairs"], 14)
            self.assertEqual(result["overall"]["kg"]["micro"]["f1"], 1.0)
            self.assertEqual(result["pairs_exact"]["kg"], 14)
            self.assertEqual(result["kg_mismatches"], [])
            self.assertLess(result["overall"]["direct_necessary"]["micro"]["f1"], 1.0)
            self.assertLess(result["overall"]["direct_all"]["micro"]["f1"],
                            result["overall"]["direct_necessary"]["micro"]["f1"])
            for name in ("comparison.md", "comparison.csv", "comparison_pairs.csv",
                         "test_cases.md", "test_cases.csv", "test_pairs.csv", "eval_cases.json"):
                self.assertTrue(Path(tmp, name).exists(), name)
            report = Path(tmp, "comparison.md").read_text(encoding="utf-8")
            self.assertIn("对比实验报告", report)
            self.assertIn("实验局限", report)


if __name__ == "__main__":
    unittest.main()
