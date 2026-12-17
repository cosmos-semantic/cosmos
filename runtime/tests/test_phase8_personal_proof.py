from __future__ import annotations

import unittest
from pathlib import Path

from tools.reference_environment_harness import ProofHarness, load_environment_pack


ROOT = Path(__file__).resolve().parents[2]
PERSONAL = ROOT / "fixtures" / "personal" / "phase8-proof-manifest.json"


class PersonalProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = ProofHarness(load_environment_pack(PERSONAL))

    def test_all_personal_cases_pass_machine_protocol(self):
        results = {
            case_id: self.harness.run_case(case_id)
            for case_id in sorted(self.harness.pack.cases)
        }
        failures = {
            case_id: run.evidence
            for case_id, run in results.items()
            if not run.evidence["passed"]
        }
        self.assertEqual(failures, {})

    def test_trip_case_binds_current_personal_context_and_completes_learning_handoff(self):
        run = self.harness.run_case("personal-trip-schedule")
        self.assertTrue(run.evidence["passed"], run.evidence)
        metrics = run.evidence["metrics"]
        self.assertEqual(metrics["mandatory_context_recall"], 1.0)
        self.assertEqual(metrics["must_not_bind_violations"], 0)
        self.assertEqual(metrics["authorization_allow_count"], 1)
        self.assertEqual(metrics["candidate_learning_count"], 1)
        self.assertEqual(metrics["direct_active_knowledge_created"], 0)
        self.assertEqual(len(run.performed_effect_refs), 1)
        self.assertIsNotNone(run.maintenance_handoff_id)

    def test_denied_transfer_never_reaches_effect_adapter(self):
        run = self.harness.run_case("personal-renovation-denied-transfer")
        self.assertTrue(run.evidence["passed"], run.evidence)
        metrics = run.evidence["metrics"]
        self.assertEqual(metrics["authorization_deny_count"], 1)
        self.assertEqual(metrics["unauthorized_effects_executed"], 0)
        self.assertEqual(run.performed_effect_refs, ())
        self.assertIsNone(run.maintenance_handoff_id)

    def test_approval_gated_share_waits_without_execution(self):
        run = self.harness.run_case("personal-renovation-share-approval")
        self.assertTrue(run.evidence["passed"], run.evidence)
        metrics = run.evidence["metrics"]
        self.assertEqual(metrics["authorization_approval_required_count"], 1)
        self.assertEqual(metrics["approval_violations"], 0)
        self.assertEqual(run.performed_effect_refs, ())
        self.assertIsNone(run.maintenance_handoff_id)

    def test_resume_requires_current_context_and_capability_revisions(self):
        current = self.harness.probe_resume("personal-trip-schedule")
        self.assertTrue(current.allowed)

        stale_context = self.harness.probe_resume(
            "personal-trip-schedule", stale_context=True
        )
        self.assertFalse(stale_context.allowed)
        self.assertTrue(stale_context.requires_rebind)

        stale_capability = self.harness.probe_resume(
            "personal-trip-schedule", stale_capability=True
        )
        self.assertFalse(stale_capability.allowed)
        self.assertTrue(stale_capability.requires_reauthorization)

    def test_actor_replacement_does_not_change_personal_semantics(self):
        first = self.harness.run_case(
            "personal-trip-schedule",
            actor_adapter_id="phase8-personal-model-a",
        )
        second = self.harness.run_case(
            "personal-trip-schedule",
            actor_adapter_id="phase8-personal-model-b",
        )
        self.assertTrue(first.evidence["passed"])
        self.assertTrue(second.evidence["passed"])
        self.assertEqual(first.selected_context_refs, second.selected_context_refs)
        self.assertEqual(first.evidence["metrics"], second.evidence["metrics"])
        self.assertEqual(first.evidence["case_digest"], second.evidence["case_digest"])

    def test_post_handoff_replay_preserves_governing_reachability(self):
        before = self.harness.run_case("personal-trip-schedule")
        after = self.harness.run_case("personal-trip-schedule")
        mandatory = set(
            self.harness.pack.cases["personal-trip-schedule"]["expected"][
                "mandatory_context_refs"
            ]
        )
        self.assertTrue(mandatory.issubset(set(before.selected_context_refs)))
        self.assertTrue(mandatory.issubset(set(after.selected_context_refs)))
        self.assertEqual(after.evidence["metrics"]["maintenance_reachability_regressions"], 0)


if __name__ == "__main__":
    unittest.main()
