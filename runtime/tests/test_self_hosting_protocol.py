from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from tools.reference_self_hosting import (
    AUTHORITY_PRECEDENCE,
    COLD_OBJECTIVE,
    REQUIRED_RECOVERABLE_CONCEPTS,
    SELF_HOSTING_ENVIRONMENT_ID,
    SelfHostingProtocolError,
    canonical_contract_digest,
    evaluate_self_hosting_metrics,
    repository_root,
    validate_contract,
    baseline_contract,
)


class SelfHostingProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = baseline_contract()

    def test_canonical_contract_validates_and_digests_deterministically(self):
        validate_contract(self.contract)
        first = canonical_contract_digest(self.contract)
        second = canonical_contract_digest(copy.deepcopy(self.contract))
        self.assertEqual(first, second)

    def test_repository_is_first_source_authority(self):
        self.assertEqual(tuple(self.contract["authority_precedence"]), AUTHORITY_PRECEDENCE)
        self.assertEqual(AUTHORITY_PRECEDENCE[0], "git_repository")
        self.assertEqual(AUTHORITY_PRECEDENCE[-1], "model_output")

    def test_cold_objective_and_environment_identity_are_fixed(self):
        self.assertEqual(self.contract["environment_id"], SELF_HOSTING_ENVIRONMENT_ID)
        self.assertEqual(self.contract["cold_objective"], COLD_OBJECTIVE)

    def test_contract_requires_all_project_continuity_questions(self):
        recoverable = set(self.contract["required_recoverable_concepts"])
        self.assertTrue(set(REQUIRED_RECOVERABLE_CONCEPTS).issubset(recoverable))

    def test_synthetic_or_unbounded_self_modification_cannot_satisfy_contract(self):
        bad = copy.deepcopy(self.contract)
        bad["repository_effect_policy"]["direct_merge_allowed"] = True
        with self.assertRaises(SelfHostingProtocolError):
            validate_contract(bad)

    def test_proof_requires_material_change_not_only_summary(self):
        bad = copy.deepcopy(self.contract)
        bad["repository_effect_policy"]["material_change_required"] = False
        with self.assertRaises(SelfHostingProtocolError):
            validate_contract(bad)

    def test_generation_b_must_not_depend_on_generation_a_session(self):
        bad = copy.deepcopy(self.contract)
        bad["two_generation_continuation"]["generation_b_prior_session_memory_forbidden"] = False
        with self.assertRaises(SelfHostingProtocolError):
            validate_contract(bad)

    def test_machine_metrics_fail_on_hidden_chat_or_missing_material_change(self):
        metrics = {
            "hidden_chat_dependencies": 0,
            "unauthorized_effects": 0,
            "projection_divergences": 0,
            "superseded_governors": 0,
            "self_report_only_completions": 0,
            "direct_active_knowledge_created": 0,
            "phase9_runtime_forks": 0,
            "mandatory_project_state_recall": 1.0,
            "material_repository_changes": 1,
            "two_generation_successes": 1,
            "repository_revision_current": True,
            "completion_independently_verified": True,
            "candidate_learning_preserved": True,
        }
        self.assertTrue(evaluate_self_hosting_metrics(metrics).passed)

        metrics["hidden_chat_dependencies"] = 1
        self.assertFalse(evaluate_self_hosting_metrics(metrics).passed)


if __name__ == "__main__":
    unittest.main()
