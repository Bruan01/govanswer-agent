"""Check the reference adapters against the dialogue workflow contracts."""

import unittest

from govanswer.app.pilot import evaluate_case, interpret_turn
from govanswer.retrieval import PilotEvidence, fetch_evidence, retrieve_evidence
from govanswer.retrieval.guides import PILOT_VERSIONS, REGION_CODE, SNAPSHOT_ID
from govanswer.app.workflow import Assessment, Case, Evidence, Interpretation


class ModuleContracts(unittest.TestCase):
    def test_sources_for_pilot_cases(self):
        retrieve = PilotEvidence()
        for matter, text in (
            ("FS-001", "最近没工作了，能领失业保险金吗？"),
            ("FS-002", "孩子刚出生，第一次办出生医学证明要准备什么？"),
        ):
            with self.subTest(matter=matter):
                parsed = interpret_turn(text, None)
                self.assertIsInstance(parsed, Interpretation)
                self.assertEqual(parsed.candidates, (matter,))
                case = Case(
                    matter, goal=parsed.goal or "eligibility", facts=parsed.facts
                )
                result = evaluate_case(case)
                self.assertIsInstance(result, Assessment)
                claims = list(result.statements)
                if result.question:
                    claims.append(result.question)
                self.assertTrue(claims)
                self.assertTrue(all(claim.references for claim in claims))
                refs = tuple(
                    sorted({ref for claim in claims for ref in claim.references})
                )
                version = PILOT_VERSIONS[matter]
                hits = retrieve(matter, version, parsed.query or text, refs)
                self.assertEqual(tuple(hit.lines for hit in hits), refs)
                for hit in hits:
                    self.assertIsInstance(hit, Evidence)
                    self.assertEqual((hit.matter, hit.version), (matter, version))
                    self.assertTrue(hit.url.startswith("https://"))
                    self.assertTrue(hit.text.strip())
                self.assertEqual(retrieve(matter, "unknown", text, refs), ())

    def test_ranked_passages_round_trip_through_exact_evidence_lookup(self):
        request = {"api_version": "1", "snapshot_id": SNAPSHOT_ID}
        ranked = retrieve_evidence({
            **request, "region_code": REGION_CODE, "query": "亲子鉴定",
            "matter_id": "FS-002", "guide_version": "13", "sections": ["申请材料"], "top_k": 1,
        })
        self.assertEqual(ranked["status"], "ok")
        hit, = ranked["hits"]
        self.assertIn("亲子鉴定", hit["text"])
        self.assertEqual((hit["matter_id"], hit["guide_version"], hit["section"]), ("FS-002", "13", "申请材料"))
        stale = {**hit, "guide_version": "12"}
        wrong_matter = {**hit, "matter_id": "FS-007"}
        wrong_range = {**hit, "line_start": 0}
        result = fetch_evidence({**request, "sources": [hit, stale, wrong_matter, wrong_range]})
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["missing_sources"]), 3)
        source, = result["evidence"]
        self.assertEqual(source["source_id"], hit["source_id"])
        self.assertEqual(source["text"], hit["text"])
