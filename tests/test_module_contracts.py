"""Check the reference adapters against the dialogue workflow contracts."""

import unittest

from govanswer.pilot import PILOT_VERSIONS, PilotEvidence, evaluate_case, interpret_turn
from govanswer.workflow import Assessment, Case, Evidence, Interpretation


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
