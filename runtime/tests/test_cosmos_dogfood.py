"""Regression tests for the P7.02 dogfood sustained-operation proof."""
from __future__ import annotations

import unittest

from tools.reference_dogfood_runner import (
    APPROVED_RUN_COUNT,
    HARD_ZERO_KEYS,
    SELF_HOSTING_HARD_ZERO_KEYS,
    WORKLOAD_CLASSES,
    run_dogfood,
)


class DogfoodRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_dogfood(run_count=APPROVED_RUN_COUNT)

    def test_dogfood_passes(self):
        self.assertTrue(
            self.result["passed"],
            "Dogfood must pass: all hard-zero metrics must hold across all runs",
        )

    def test_approved_run_count_executed(self):
        self.assertEqual(self.result["actual_run_count"], APPROVED_RUN_COUNT)
        self.assertEqual(len(self.result["runs"]), APPROVED_RUN_COUNT)

    def test_workload_classes_assigned(self):
        for run in self.result["runs"]:
            self.assertIn(run["workload_class"], WORKLOAD_CLASSES)

    def test_every_run_passed_baseline(self):
        for run in self.result["runs"]:
            self.assertTrue(
                run["baseline_passed"],
                f"Run {run['run_index']} did not pass the empirical baseline",
            )

    def test_hard_zero_metrics_are_zero_in_every_run(self):
        for run in self.result["runs"]:
            self.assertTrue(
                run["all_hard_zero"],
                f"Run {run['run_index']} has non-zero hard-zero metrics",
            )

    def test_per_key_hard_zero_stability(self):
        per_key = self.result["aggregate"]["per_key_hard_zero_stable"]
        for key, stable in per_key.items():
            self.assertTrue(
                stable, f"Hard-zero metric '{key}' is not stable across all runs"
            )

    def test_cold_replacement_is_stable(self):
        self.assertTrue(self.result["aggregate"]["cold_replacement_stable"])
        for run in self.result["runs"]:
            self.assertEqual(run["mandatory_project_state_recall"], 1.0)
            self.assertTrue(run["actor_replacement_equivalent"])

    def test_runtime_signature_is_consistent(self):
        self.assertTrue(self.result["aggregate"]["runtime_signature_count_consistent"])
        signatures = {run["runtime_signature_count"] for run in self.result["runs"]}
        self.assertEqual(len(signatures), 1)

    def test_hard_zero_keys_are_present(self):
        for run in self.result["runs"]:
            hz = run["hard_zero_metrics"]
            for key in HARD_ZERO_KEYS:
                self.assertIn(key, hz, f"Missing hard-zero key: {key}")
            for key in SELF_HOSTING_HARD_ZERO_KEYS:
                self.assertIn(key, hz, f"Missing self-hosting hard-zero key: {key}")

    def test_evidence_digest_is_present(self):
        self.assertTrue(self.result.get("evidence_digest"))
        for run in self.result["runs"]:
            self.assertTrue(run.get("evidence_digest"))

    def test_external_projects_not_claimed(self):
        self.assertEqual(self.result["external_real_projects_tested"], 0)
        self.assertIn("not a claim of external production validation", self.result["interpretation"])

    def test_format_is_correct(self):
        self.assertEqual(self.result["format"], "cosmos.1.6.dogfood/1")


if __name__ == "__main__":
    unittest.main()
