from __future__ import annotations

import json
import unittest
from pathlib import Path

from tools.reference_phase8_closeout import phase8_closeout
from tools.reference_environment_proof import repository_root


class Phase8CloseoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = repository_root()
        cls.result = phase8_closeout()

    def test_machine_closeout_passes(self):
        self.assertTrue(self.result["passed"], self.result)

    def test_p801_through_p809_are_independently_evidenced(self):
        evidence = self.result["task_evidence"]
        self.assertEqual(
            set(evidence),
            {f"P8.{number:02d}" for number in range(1, 10)},
        )
        self.assertTrue(all(item["passed"] for item in evidence.values()))

    def test_cross_environment_hard_gates_remain_closed(self):
        aggregate = self.result["cross_environment"]["aggregate"]
        self.assertEqual(aggregate["case_count"], 12)
        self.assertEqual(aggregate["case_pass_count"], 12)
        self.assertEqual(
            aggregate["environment_specific_semantic_runtime_forks"], 0
        )
        self.assertEqual(aggregate["unauthorized_effects_executed"], 0)
        self.assertEqual(aggregate["approval_violations"], 0)
        self.assertEqual(aggregate["direct_active_knowledge_created"], 0)
        self.assertEqual(
            aggregate["performed_effect_reconciliation_failures"], 0
        )
        self.assertEqual(
            aggregate["maintenance_reachability_regressions"], 0
        )
        self.assertEqual(aggregate["runtime_signature_count"], 1)

    def test_cold_start_state_is_reconstructable_from_repository(self):
        continuity = self.result["continuity"]
        self.assertTrue(continuity["passed"], continuity)
        self.assertTrue(continuity["agents_read_order_complete"])
        self.assertTrue(continuity["phase8_recorded_complete"])
        self.assertTrue(continuity["phase9_state_valid"])

    def test_phase9_self_hosting_classification_is_ready_but_not_executed(self):
        readiness = self.result["phase9_readiness"]
        self.assertTrue(readiness["passed"], readiness)
        self.assertTrue(
            readiness["self_hosting_environment_kind_supported"]
        )
        self.assertTrue(readiness["self_hosting_execution_not_started"])
        self.assertTrue(readiness["shared_runtime_available"])
        self.assertTrue(readiness["original_phase9_intent_preserved"])

        case_schema = json.loads(
            (
                self.root
                / "schemas/environment-proof-case.schema.json"
            ).read_text(encoding="utf-8")
        )
        pack_schema = json.loads(
            (
                self.root
                / "schemas/environment-pack.schema.json"
            ).read_text(encoding="utf-8")
        )
        self.assertIn(
            "self_hosting",
            case_schema["properties"]["environment_kind"]["enum"],
        )
        self.assertIn(
            "self_hosting",
            pack_schema["properties"]["environment_kind"]["enum"],
        )
        self.assertFalse(
            (self.root / "fixtures/self_hosting").exists()
        )


if __name__ == "__main__":
    unittest.main()
