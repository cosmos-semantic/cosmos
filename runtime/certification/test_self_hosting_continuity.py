from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.reference_self_hosting_continuity import run_continuity_proof


class SelfHostingContinuityTests(unittest.TestCase):
    def result(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-p9.07-test-")
        self.addCleanup(temp.cleanup)
        return run_continuity_proof(database_path=Path(temp.name) / "runtime.sqlite3")

    def test_restart_recovers_episode_checkpoint_and_current_resume(self):
        r = self.result()
        self.assertTrue(r["episode_recovered_after_restart"])
        self.assertTrue(r["checkpoint_recovered_after_restart"])
        self.assertTrue(r["current_resume_allowed"])

    def test_stale_context_and_changed_authority_fail_closed(self):
        r = self.result()
        self.assertFalse(r["stale_context_resume_allowed"])
        self.assertTrue(r["stale_context_requires_rebind"])
        self.assertFalse(r["changed_authority_resume_allowed"])
        self.assertTrue(r["changed_authority_requires_reauthorization"])

    def test_model_replacement_preserves_durable_context(self):
        r = self.result()
        self.assertNotEqual(r["model_a"]["adapter_id"], r["model_b"]["adapter_id"])
        self.assertNotEqual(r["model_a"]["provider"], r["model_b"]["provider"])
        self.assertTrue(r["replacement_context_equal"])

    def test_parallel_workers_are_isolated(self):
        r = self.result()
        self.assertTrue(r["worker_isolation"])
        self.assertNotEqual(
            r["workers"]["worker-a"]["episode_id"],
            r["workers"]["worker-b"]["episode_id"],
        )

    def test_protected_effect_is_not_duplicated_by_retry(self):
        r = self.result()
        self.assertEqual(r["protected_effect_calls"], 1)
        self.assertEqual(r["duplicate_protected_effects"], 0)


if __name__ == "__main__":
    unittest.main()
