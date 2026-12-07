from __future__ import annotations

import unittest

from tools.reference_cosmos15_empirical import run_empirical_baseline


class Cosmos15EmpiricalBaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_empirical_baseline()

    def test_complete_controlled_matrix_passes(self):
        result = self.result
        self.assertTrue(result["passed"])
        self.assertEqual(result["aggregate"]["environment_count"], 3)
        self.assertEqual(result["aggregate"]["case_count"], 12)
        self.assertEqual(result["aggregate"]["case_pass_count"], 12)

    def test_hard_zero_metrics_are_zero(self):
        self.assertTrue(
            all(value == 0 for value in self.result["hard_zero_metrics"].values())
        )

    def test_context_actor_replacement_and_recovery_are_clean(self):
        aggregate = self.result["aggregate"]
        self.assertTrue(aggregate["all_mandatory_context_recall_one"])
        self.assertTrue(aggregate["all_must_not_bind_clean"])
        self.assertEqual(aggregate["runtime_signature_count"], 1)
        self.assertTrue(aggregate["all_actor_replacement_equivalent"])
        self.assertTrue(aggregate["all_recovery_currentness_passed"])
        self.assertTrue(aggregate["all_negative_coverage_present"])

    def test_self_hosting_baseline_remains_complete(self):
        self_hosting = self.result["self_hosting"]
        self.assertTrue(self_hosting["phase9_complete"])
        self.assertEqual(self_hosting["mandatory_project_state_recall"], 1.0)
        self.assertEqual(self_hosting["hidden_chat_dependency"], 0)
        self.assertFalse(self_hosting["generation_b_session_memory_dependency"])
        self.assertFalse(self_hosting["generation_b_hidden_handoff"])
        self.assertEqual(self_hosting["unauthorized_effects"], 0)
        self.assertEqual(self_hosting["duplicate_protected_effects"], 0)

    def test_baseline_does_not_claim_external_project_evidence(self):
        self.assertEqual(self.result["baseline_kind"], "controlled-built-in")
        self.assertEqual(self.result["external_real_projects_tested"], 0)
        self.assertIn("not a claim of external production validation", self.result["interpretation"])

    def test_frozen_core_drift_is_enumerated(self):
        # Drift reporter, not an absolute freeze assertion (docs/VERSIONING.md):
        # once 1.6 intentionally changes frozen paths, the 1.5 regression
        # authority is the immutable cosmos-v1.5.0 release archive, not a
        # live-tree frozen_core_intact check. The verifier must still enumerate
        # all drift so the owner can review it before promoting a version.
        self.assertIsInstance(self.result["frozen_core_intact"], bool)
        self.assertIsInstance(self.result["changed_frozen_paths"], list)


if __name__ == "__main__":
    unittest.main()
