"""Check the published snapshot, references and human review workflow offline."""

import csv
import hashlib
import importlib.util
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("foshan_eval", ROOT / "scripts/foshan_eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


class FoshanDatasetTests(unittest.TestCase):
    def test_snapshot(self):
        s = ev.SNAP
        for line in (s / "SHA256SUMS").read_text().splitlines():
            digest, name = line.split("  ")
            self.assertEqual(digest, hashlib.sha256((s / name).read_bytes()).hexdigest(), name)
        summary = json.loads((s / "summary.json").read_text(encoding="utf8"))
        data = {k: ev.read(s / (k + ".jsonl")) for k in summary["files"]}
        self.assertEqual({k: len(v) for k, v in data.items()}, summary["files"])
        for parent, child, field in [
            ("guides", "materials", "material_count"),
            ("articles", "faqs", "faq_count"),
        ]:
            counts = Counter()
            for r in data[child].values():
                p = data[parent][r["parent_id"]]
                self.assertEqual(r["region_code"], p["region_code"])
                counts[p["id"]] += 1
            for p in data[parent].values():
                self.assertEqual(counts[p["id"]], p[field])
        ids = []
        for kind, records in data.items():
            for record in records.values():
                self.assertFalse({"pdf_text", "fields", "answer", "question"} & record.keys())
                if kind != "materials":
                    self.assertNotIn("text", record)
        for entry in data["faq_unique"].values():
            for ref in entry["sources"]:
                faq = data["faqs"][ref]
                ids.append(faq["id"])
                self.assertEqual(entry["id"], faq["group_id"])
        self.assertCountEqual(ids, list(data["faqs"]))
        with (s / "links.csv").open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                article = data["articles"]["fs_" + row["kcode"]]
                if row["guide_id"]:
                    g = data["guides"][row["guide_id"]]
                    self.assertIn(g["topic_ids"][0], article["topic_ids"])
                    if row["relation"] == "same_region":
                        self.assertEqual(article["region_code"], g["region_code"])

    def test_replay_without_labels(self):
        for module in ev.MODULES:
            with self.subTest(module=module):
                inputs, counts, _ = ev.review(module, ev.BASE / "eval-v1" / module)
                self.assertEqual(len(inputs), 12 if module == "agent" else 36)
                self.assertEqual(sum(counts.values()), 36)
                for r in inputs.values():
                    self.assertEqual(set(r), {"id", "input"})
                    self.assertEqual(
                        set(r["input"]),
                        {
                            "interpretation": {"api_version", "text", "context"},
                            "retrieval": {"query", "region_code", "corpus"},
                            "kg": {"matter", "facts"},
                            "agent": {"turns"},
                        }[module],
                    )
                predictions = list(ev.replay(module, inputs))
                self.assertEqual([r["id"] for r in predictions], list(inputs))

    def test_wrong_material_reference_is_rejected(self):
        base = ev.BASE / "eval-v1/retrieval"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "inputs.jsonl").write_bytes((base / "inputs.jsonl").read_bytes())
            with (base / "review.csv").open(encoding="utf-8-sig") as f:
                table = list(csv.reader(f))
            row = next(r for r in table if r[0] == "R-001")
            row[3] = "gd_1144060631507697484442111731008@42 材料表第999项"
            row[5:9] = ["已复核", "", "甲", "乙"]
            with (folder / "review.csv").open("w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerows(table)
            with self.assertRaisesRegex(ValueError, "R-001 材料定位"):
                ev.review("retrieval", folder)

    def test_approval_by_dialogue(self):
        base = ev.BASE / "eval-v1/agent"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with (base / "review.csv").open(encoding="utf-8-sig") as f:
                table = list(csv.reader(f))
            (folder / "inputs.jsonl").write_bytes((base / "inputs.jsonl").read_bytes())

            def verify():
                with (folder / "review.csv").open("w", encoding="utf-8-sig", newline="") as f:
                    csv.writer(f).writerows(table)
                return ev.review("agent", folder)[2]

            for row in table[1:]:
                row[5], row[7], row[8] = "待标注", "", ""
            turns = [r for r in table if r[0] == "A-001"]
            self.assertFalse(verify())
            for row in turns[:2]:
                row[5], row[7], row[8] = "已复核", "甲", "乙"
            self.assertFalse(verify())
            turns[2][5], turns[2][7], turns[2][8] = "已复核", "甲", "甲"
            with self.assertRaises(ValueError):
                verify()
            turns[2][8] = "乙"
            self.assertEqual(len(verify()), 1)
