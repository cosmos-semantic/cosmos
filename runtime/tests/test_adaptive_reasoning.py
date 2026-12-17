"""Unit and integration tests for Cosmos Adaptive Reasoning Engine."""

from __future__ import annotations

import unittest
from runtime.cosmos_runtime.adaptive_reasoning import (
    DeliberationBudget,
    DeliberationTier,
    RiskClassifier,
    RiskScoreBreakdown,
    escalate_deliberation,
)


class AdaptiveReasoningTests(unittest.TestCase):
    def test_deliberation_budget_defaults(self):
        b0 = DeliberationBudget.for_tier(DeliberationTier.TIER_0_DIRECT)
        self.assertEqual(b0.max_candidate_branches, 1)
        self.assertFalse(b0.requires_critique)
        self.assertFalse(b0.requires_human_approval)
        self.assertEqual(b0.max_deliberation_tokens, 500)

        b1 = DeliberationBudget.for_tier(DeliberationTier.TIER_1_COMPARATIVE)
        self.assertEqual(b1.max_candidate_branches, 3)
        self.assertFalse(b1.requires_critique)
        self.assertEqual(b1.max_deliberation_tokens, 2000)

        b2 = DeliberationBudget.for_tier(DeliberationTier.TIER_2_EXPLORE)
        self.assertEqual(b2.max_candidate_branches, 3)
        self.assertTrue(b2.requires_critique)
        self.assertEqual(b2.max_deliberation_tokens, 6000)

        b3 = DeliberationBudget.for_tier(DeliberationTier.TIER_3_HIGH_ASSURANCE)
        self.assertEqual(b3.max_candidate_branches, 5)
        self.assertTrue(b3.requires_critique)
        self.assertTrue(b3.requires_human_approval)
        self.assertEqual(b3.max_deliberation_tokens, 15000)

    def test_classify_routine_task_as_tier_0(self):
        breakdown = RiskClassifier.classify(
            objective="Fix typo in docs/README.md",
            scope_refs=["docs/README.md"],
        )
        self.assertEqual(breakdown.assigned_tier, DeliberationTier.TIER_0_DIRECT)
        self.assertLess(breakdown.total_risk, 25.0)
        self.assertEqual(breakdown.budget.max_candidate_branches, 1)

    def test_classify_comparative_task_as_tier_1(self):
        breakdown = RiskClassifier.classify(
            objective="Add helper method to format dates in utils module",
            scope_refs=["utils/dates.py", "utils/formatters.py", "tests/test_dates.py"],
        )
        self.assertEqual(breakdown.assigned_tier, DeliberationTier.TIER_1_COMPARATIVE)
        self.assertGreaterEqual(breakdown.total_risk, 16.0)
        self.assertLess(breakdown.total_risk, 40.0)

    def test_classify_architectural_task_as_tier_2(self):
        breakdown = RiskClassifier.classify(
            objective="Refactor subsystem architecture and contract interfaces across modules",
            scope_refs=[
                "core/engine.py",
                "core/interfaces.py",
                "spec/contract.md",
                "adapters/local.py",
                "adapters/remote.py",
                "tests/test_core.py",
            ],
        )
        self.assertEqual(breakdown.assigned_tier, DeliberationTier.TIER_2_EXPLORE)
        self.assertGreaterEqual(breakdown.total_risk, 40.0)
        self.assertTrue(breakdown.budget.requires_critique)

    def test_classify_security_consequential_task_as_tier_3(self):
        breakdown = RiskClassifier.classify(
            objective="Deploy new signing keys, delete old credentials, and update production auth tokens",
            scope_refs=["auth/keys.py", "secrets/vault.py"],
        )
        self.assertEqual(breakdown.assigned_tier, DeliberationTier.TIER_3_HIGH_ASSURANCE)
        self.assertGreaterEqual(breakdown.total_risk, 65.0)
        self.assertTrue(breakdown.budget.requires_human_approval)

    def test_explicit_metadata_override(self):
        breakdown = RiskClassifier.classify(
            objective="Trivial doc fix",
            metadata={"deliberation_tier": 3},
        )
        self.assertEqual(breakdown.assigned_tier, DeliberationTier.TIER_3_HIGH_ASSURANCE)
        self.assertIn("Explicit override", breakdown.rationale)

    def test_escalate_deliberation(self):
        t0 = DeliberationTier.TIER_0_DIRECT
        # Single pass maintain
        t, b, r = escalate_deliberation(t0, failure_signal="no_progress", attempt_count=1)
        self.assertEqual(t, DeliberationTier.TIER_0_DIRECT)

        # Escalate on swap
        t, b, r = escalate_deliberation(t0, failure_signal="swap", attempt_count=1)
        self.assertEqual(t, DeliberationTier.TIER_1_COMPARATIVE)
        self.assertIn("Escalated", r)

        # Escalate on regression
        t, b, r = escalate_deliberation(t, failure_signal="regression", attempt_count=2)
        self.assertEqual(t, DeliberationTier.TIER_2_EXPLORE)

        # Escalate on attempt >= 2
        t, b, r = escalate_deliberation(t, attempt_count=2)
        self.assertEqual(t, DeliberationTier.TIER_3_HIGH_ASSURANCE)

        # Cap at Tier 3
        t, b, r = escalate_deliberation(t, attempt_count=3)
        self.assertEqual(t, DeliberationTier.TIER_3_HIGH_ASSURANCE)


if __name__ == "__main__":
    unittest.main()
