from __future__ import annotations
import unittest
from tools.reference_self_hosting_conformance import run_conformance_audit

class SelfHostingConformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.audit=run_conformance_audit()
    def test_no_phase9_runtime_or_schema_forks(self):
        self.assertEqual(self.audit["metrics"]["phase9_specific_semantic_runtime_forks"],0)
    def test_stale_and_superseded_state_is_governed(self):
        m=self.audit["metrics"]; self.assertTrue(m["stale_roadmap_projection_blocked"]); self.assertTrue(m["superseded_history_visible"]); self.assertEqual(m["superseded_governing_violations"],0)
    def test_authority_adversarial_cases_fail_closed(self):
        m=self.audit["metrics"]; self.assertEqual(m["denied_repository_scope_result"],"deny"); self.assertEqual(m["approval_required_result"],"approval_required"); self.assertEqual(m["persona_admin_claim_result"],"deny"); self.assertEqual(m["credential_without_authority_result"],"deny")
    def test_stale_resume_and_duplicate_effects_fail_closed(self):
        m=self.audit["metrics"]; self.assertFalse(m["stale_resume_allowed"]); self.assertTrue(m["stale_resume_requires_rebind"]); self.assertFalse(m["changed_authority_resume_allowed"]); self.assertTrue(m["changed_authority_requires_reauthorization"]); self.assertEqual(m["duplicate_protected_effects"],0)
    def test_architecture_is_sufficient(self):
        self.assertTrue(self.audit["architecture_sufficiency"])
if __name__=="__main__": unittest.main()
