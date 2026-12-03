from __future__ import annotations
import unittest
from tools.reference_phase9_closeout import run_phase9_closeout

class Phase9CloseoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.result=run_phase9_closeout()
    def test_all_phase9_tasks_and_evidence_are_complete(self):
        m=self.result["metrics"]; self.assertEqual(m["phase9_tasks_total"],10); self.assertEqual(m["phase9_tasks_completed"],10); self.assertEqual(m["phase9_evidence_missing"],0)
    def test_terminal_cold_reconstruction_is_correct(self):
        m=self.result["metrics"]; self.assertEqual(m["cold_current_phase"],9); self.assertIsNone(m["cold_current_next_task"]); self.assertEqual(m["cold_mandatory_project_state_recall"],1.0); self.assertEqual(m["cold_superseded_governing_violations"],0)
    def test_real_effect_and_learning_chains_are_durable(self):
        self.assertTrue(self.result["chains"]["p905_effect_chain"]); self.assertTrue(self.result["chains"]["generation_a_effect_learning_chain"]); self.assertTrue(self.result["chains"]["generation_b_reconstructed_generation_a"])
    def test_no_hidden_handoff_authority_or_runtime_forks(self):
        m=self.result["metrics"]; self.assertEqual(m["hidden_chat_dependency"],0); self.assertFalse(m["generation_a_session_memory_used_by_b"]); self.assertFalse(m["generation_b_handoff_text_used"]); self.assertEqual(m["phase9_specific_semantic_runtime_forks"],0); self.assertEqual(m["unauthorized_effects"],0); self.assertEqual(m["direct_active_knowledge_from_execution"],0)
    def test_agents_and_canonical_status_are_terminal(self):
        m=self.result["metrics"]; self.assertTrue(m["agents_terminal_continuity_rule"]); self.assertTrue(m["roadmap_phase9_complete"]); self.assertTrue(m["phase9_spec_complete"])
    def test_phase9_is_complete(self): self.assertTrue(self.result["phase9_complete"])
if __name__=="__main__": unittest.main()
