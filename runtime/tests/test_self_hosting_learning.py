from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.reference_self_learning import (
    P905_ARTIFACT_PATH,
    P905_ARTIFACT_REF,
    P905_COMMIT,
    P905_EVIDENCE_REF,
    run_self_learning,
)


class SelfLearningTests(unittest.TestCase):
    def result(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-p9.06-test-")
        self.addCleanup(temp.cleanup)
        return run_self_learning(database_path=Path(temp.name) / "runtime.sqlite3")

    def test_learning_is_candidate_first_and_validated_separately(self):
        result = self.result()
        self.assertEqual(result["candidate_state"], "candidate")
        self.assertEqual(result["validated_state"], "validated")
        self.assertEqual(result["direct_active_knowledge_created"], 0)

    def test_p905_provenance_chain_is_preserved(self):
        result = self.result()
        self.assertEqual(result["p905_commit"], P905_COMMIT)
        self.assertEqual(result["p905_artifact"], P905_ARTIFACT_PATH)
        self.assertTrue(result["source_task_ref"])
        self.assertTrue(result["source_episode_ref"])
        self.assertTrue(result["source_event_refs"])
        self.assertTrue(result["source_evidence_refs"])
        self.assertIn(P905_ARTIFACT_REF, result["candidate_source_refs"])
        self.assertIn(P905_EVIDENCE_REF, result["candidate_evidence_refs"])

    def test_duplicate_conflict_and_idempotency_are_governed(self):
        result = self.result()
        self.assertEqual(
            set(result["scan_results"]),
            {"exact_duplicate", "confirmed_conflict"},
        )
        self.assertIn(result["candidate_intake_id"], result["reused_candidate_refs"])
        self.assertEqual(result["maintenance_status"], "queued")

    def test_derivatives_remain_derived_and_reachability_is_preserved(self):
        result = self.result()
        self.assertEqual(result["derived_index_authority"], "derived")
        self.assertTrue(result["derived_index_parity"])
        self.assertTrue(result["post_maintenance_reachability_unchanged"])


if __name__ == "__main__":
    unittest.main()
