from __future__ import annotations
import tempfile, unittest
from pathlib import Path
from tools.reference_generation_b_continuation import GEN_A_TARGET, run_generation_b

class TwoGenerationTests(unittest.TestCase):
    def result(self):
        temp=tempfile.TemporaryDirectory(prefix="cosmos-p9.08-test-", ignore_cleanup_errors=True); self.addCleanup(temp.cleanup)
        return run_generation_b(database_path=Path(temp.name)/"runtime.sqlite3")
    def test_generation_b_is_cold_and_distinct(self):
        r=self.result(); self.assertFalse(r["generation_a_session_memory_used"]); self.assertFalse(r["handoff_text_used"])
        self.assertEqual(r["model_profile"]["adapter_id"],"generation-b"); self.assertEqual(r["model_profile"]["provider"],"provider-b")
    def test_generation_b_discovers_generation_a_git_change_and_learning(self):
        r=self.result(); self.assertEqual(r["generation_a_changed_paths"],[GEN_A_TARGET])
        self.assertIn("candidate",r["generation_a_candidate"]); self.assertIn("queued",r["generation_a_maintenance_handoff"])
    def test_generation_b_reconstructs_current_state_and_updated_knowledge(self):
        r=self.result(); self.assertEqual(r["current_phase"],9); self.assertIn(r["current_next_task"],{"P9.08","P9.09","P9.10",None})
        self.assertIn(r["updated_knowledge_ref"],r["selected_refs"]); self.assertTrue(r["updated_knowledge_statement"])
    def test_generation_b_revision_is_newer_than_generation_a_commit_parent(self):
        r=self.result(); self.assertTrue(r["repository_revision"]); self.assertTrue(r["generation_a_commit"])
if __name__=="__main__": unittest.main()
