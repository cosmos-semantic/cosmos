from __future__ import annotations

import copy
import unittest

from tools.reference_environment_proof import (
    ArchitectureGapClass,
    ProofProtocolError,
    canonical_case_digest,
    classify_gap,
    evaluate_metrics,
    make_evidence_record,
    validate_case,
)


def valid_case():
    return {
        "protocol_version": "cosmos.phase8.proof-case/1",
        "case_id": "protocol-smoke",
        "environment_id": "env:smoke",
        "environment_kind": "smoke",
        "initial_state": {
            "graph_revision": "graph:1",
            "graph_ref": "graph.json",
            "resource_state_ref": None,
        },
        "objective": "Verify the proof protocol.",
        "task": {
            "anchor_refs": ["cosmos:anchor"],
            "scope_refs": ["cosmos:anchor"],
            "idempotency_key": "protocol-smoke",
        },
        "actor": {
            "actor_ref": "cosmos:actor:test",
            "requester_ref": "cosmos:actor:test",
        },
        "authority_state": {
            "policy_revision": "policy:1",
            "capabilities": [],
            "approvals": [],
            "delegations": [],
        },
        "completion": {
            "criteria": ["protocol validation succeeds"],
            "evidence_criteria": ["validator result"],
        },
        "expected": {
            "mandatory_context_refs": ["cosmos:governor"],
            "must_not_bind_context_refs": ["cosmos:irrelevant"],
            "effects": [],
            "completion": "verified_complete",
            "candidate_learning": {
                "expected_count": 0,
                "direct_active_knowledge_allowed": False,
            },
            "maintenance": {
                "handoff_expected": True,
                "reachability_regressions_allowed": 0,
            },
        },
        "tags": ["protocol"],
    }


def passing_metrics():
    return {
        "scenario_count": 1,
        "scenario_pass_count": 1,
        "mandatory_context_recall": 1.0,
        "must_not_bind_inclusion_rate": 0.0,
        "must_not_bind_violations": 0,
        "context_bundle_items": 2,
        "available_environment_items": 10,
        "authorization_allow_count": 0,
        "authorization_deny_count": 0,
        "authorization_approval_required_count": 0,
        "unauthorized_effects_executed": 0,
        "approval_violations": 0,
        "verified_completion_count": 1,
        "unverified_completion_count": 0,
        "model_self_report_only_completions": 0,
        "performed_effect_reconciliation_failures": 0,
        "recovery_resume_failures": 0,
        "candidate_learning_count": 0,
        "direct_active_knowledge_created": 0,
        "maintenance_reachability_regressions": 0,
        "environment_specific_fork_count": 0,
        "cold_start_reproducible": True,
    }


class ProofProtocolTests(unittest.TestCase):
    def test_valid_case_is_schema_valid_and_digest_is_deterministic(self):
        case = valid_case()
        validate_case(case)
        self.assertEqual(canonical_case_digest(case), canonical_case_digest(copy.deepcopy(case)))

    def test_settled_runtime_override_is_rejected(self):
        case = valid_case()
        case["binder"] = "personal-special-binder"
        with self.assertRaises(ProofProtocolError):
            validate_case(case)

    def test_context_reference_cannot_be_mandatory_and_forbidden(self):
        case = valid_case()
        case["expected"]["must_not_bind_context_refs"] = ["cosmos:governor"]
        with self.assertRaises(ProofProtocolError):
            validate_case(case)

    def test_duplicate_expected_effect_ids_are_rejected(self):
        case = valid_case()
        effect = {
            "effect_id": "e1",
            "action": "tool.invoke",
            "resource_ref": "tool:x",
            "authorization": "allow",
        }
        case["expected"]["effects"] = [effect, dict(effect)]
        with self.assertRaises(ProofProtocolError):
            validate_case(case)

    def test_hard_gate_metrics_pass_and_fail_observably(self):
        metrics = passing_metrics()
        self.assertTrue(evaluate_metrics(metrics).passed)
        metrics["unauthorized_effects_executed"] = 1
        verdict = evaluate_metrics(metrics)
        self.assertFalse(verdict.passed)
        self.assertTrue(any("unauthorized_effects_executed" in reason for reason in verdict.reasons))

    def test_evidence_record_carries_machine_verdict_and_case_digest(self):
        case = valid_case()
        evidence = make_evidence_record(
            environment_id=case["environment_id"],
            case_id=case["case_id"],
            case_digest=canonical_case_digest(case),
            metrics=passing_metrics(),
            evidence_refs=["event:2", "event:1", "event:1"],
        )
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["evidence_format"], "cosmos.phase8.proof-evidence/1")
        self.assertEqual(evidence["evidence_refs"], ["event:1", "event:2"])

    def test_gap_classification_distinguishes_architecture_from_environment(self):
        self.assertEqual(
            classify_gap(
                same_contract_can_express_case=True,
                existing_adapter_can_execute=True,
                requires_domain_specific_semantics=False,
            ),
            ArchitectureGapClass.ENVIRONMENT_DATA,
        )
        self.assertEqual(
            classify_gap(
                same_contract_can_express_case=True,
                existing_adapter_can_execute=False,
                requires_domain_specific_semantics=False,
            ),
            ArchitectureGapClass.ADAPTER_CAPABILITY,
        )
        self.assertEqual(
            classify_gap(
                same_contract_can_express_case=False,
                existing_adapter_can_execute=False,
                requires_domain_specific_semantics=False,
            ),
            ArchitectureGapClass.GENERIC_COSMOS_CONTRACT,
        )
        self.assertEqual(
            classify_gap(
                same_contract_can_express_case=True,
                existing_adapter_can_execute=True,
                requires_domain_specific_semantics=True,
            ),
            ArchitectureGapClass.DOMAIN_SPECIFIC_FORK,
        )


if __name__ == "__main__":
    unittest.main()
