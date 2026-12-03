"""The owner's red alert for a conflicting approval (wave 2A, F-018; G-11). Positive controls: a refusal that is only waiting
for an approval is not a conflict; an approval over a rule conflict is pending, not in effect; it counts only after the
operator console confirms PROCEED; a tampered override ledger is never trusted (fail closed); the evidence carries the red
CAUTION banner while an override is pending or in effect; a plain approval is unchanged."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runtime.tests.gate_local_support import isolated_gate_env
from tools import cosmos_gate as gate
from tools import cosmos_gate_override as red
from tools import cosmos_override_gate as override


class OverrideTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="cosmos-red-alert-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        patch = mock.patch.dict(os.environ, isolated_gate_env(self.home))
        patch.start()
        self.addCleanup(patch.stop)
        self.repo, self.number, self.sha = "owner/repo", 7, "a" * 40

    def test_a_wait_for_approval_is_not_a_conflict(self):
        reasons = ["needs owner approval: the PR touches the gate's trust files (tools/cosmos_gate.py)"]
        self.assertEqual(red.conflicting_reasons(reasons), [])

    def test_a_failing_check_is_a_conflict(self):
        reasons = ["required check test:test_cosmos_gate failed", "needs owner approval: trust files"]
        self.assertEqual(red.conflicting_reasons(reasons), ["required check test:test_cosmos_gate failed"])

    def test_an_approval_over_a_conflict_is_pending_until_the_console_confirms(self):
        envelope = red.raise_red_alert(self.home, self.repo, self.number, self.sha, ["required check test:x failed"])
        gate.approve(self.repo, self.number, self.sha, "Harvey", override=envelope["proposal_id"])
        self.assertIsNone(gate.approved_sha_for(self.repo, self.number), "a pending red alert must not count as an approval")
        self.assertEqual(red.status_of(self.home, envelope["proposal_id"]), override.STATUS_PENDING)

        override.resolve(red.ledger_root(self.home), envelope["proposal_id"], decision="proceed", decider="Harvey",
                         channel=override.CHANNEL_OPERATOR_CONSOLE)
        self.assertEqual(gate.approved_sha_for(self.repo, self.number), self.sha)

    def test_an_agent_channel_cannot_confirm_the_red_alert(self):
        envelope = red.raise_red_alert(self.home, self.repo, self.number, self.sha, ["required check test:x failed"])
        gate.approve(self.repo, self.number, self.sha, "Harvey", override=envelope["proposal_id"])
        with self.assertRaises(override.OperatorAuthorityRequired):
            override.resolve(red.ledger_root(self.home), envelope["proposal_id"], decision="proceed", channel=override.CHANNEL_MCP)
        self.assertIsNone(gate.approved_sha_for(self.repo, self.number))

    def test_a_tampered_ledger_is_never_trusted(self):
        envelope = red.raise_red_alert(self.home, self.repo, self.number, self.sha, ["required check test:x failed"])
        gate.approve(self.repo, self.number, self.sha, "Harvey", override=envelope["proposal_id"])
        override.resolve(red.ledger_root(self.home), envelope["proposal_id"], decision="proceed", channel=override.CHANNEL_OPERATOR_CONSOLE)
        ledger = override._ledger_path(red.ledger_root(self.home))
        ledger.write_text(ledger.read_text(encoding="utf-8").replace("required check test:x failed", "nothing failed"), encoding="utf-8")
        self.assertEqual(red.status_of(self.home, envelope["proposal_id"]), "UNVERIFIED")
        self.assertIsNone(gate.approved_sha_for(self.repo, self.number))

    def test_a_plain_approval_is_unchanged(self):
        gate.approve(self.repo, self.number, self.sha, "Harvey")
        self.assertEqual(gate.approved_sha_for(self.repo, self.number), self.sha)
        self.assertIsNone(red.for_pr(self.home, gate._approvals_load().get(f"{self.repo}#{self.number}")))


class BannerTests(unittest.TestCase):
    def test_a_pending_or_confirmed_override_shows_a_caution_banner(self):
        pending = red.banner({"id": "ovr-1", "status": override.STATUS_PENDING})
        self.assertIn("> [!CAUTION]", pending)
        self.assertTrue(any("PENDING" in line for line in pending))
        confirmed = red.banner({"id": "ovr-1", "status": override.STATUS_CONFIRMED_PROCEED})
        self.assertTrue(any("in effect" in line for line in confirmed))

    def test_no_override_shows_no_banner(self):
        self.assertEqual(red.banner({}), [])
        self.assertEqual(red.banner({"id": "ovr-1", "status": override.STATUS_DECLINED}), [])

    def test_the_evidence_comment_carries_the_banner(self):
        result = {"pr": 7, "sha": "b" * 40, "verdict": "failure", "reasons": ["r"], "minutes": 0, "checks": [],
                  "profile": {}, "ledger": {}, "override": {"id": "ovr-1", "status": override.STATUS_PENDING}}
        self.assertIn("[!CAUTION]", gate.evidence_markdown(result))


class DecisionRecommendationTrustTests(unittest.TestCase):
    """What Cosmos recommends by is owner rule (F-019): the priority order, the ranking code and the check-proposal code are trust
    path. A PR that changes any of them needs the owner's approval for its exact head. Positive control: the same PR is allowed
    once the owner approves the head."""

    class _Forge:
        def owner(self):
            return "owner"

    def _refusals(self, changed, approved=False):
        pr = {"author": "owner", "head_repo": "", "base_repo": "", "body": ""}
        return gate.safety_refusals(self._Forge(), pr, changed, approved=approved, owned=True)

    def test_each_recommendation_file_is_trust_path(self):
        for path in ("docs/decision-priorities.json", "tools/cosmos_decision_rank.py", "tools/cosmos_check_proposal.py"):
            self.assertTrue(gate.is_trust_path(path), path)

    def test_a_pr_that_changes_one_needs_the_owners_approval(self):
        for path in ("docs/decision-priorities.json", "tools/cosmos_decision_rank.py", "tools/cosmos_check_proposal.py"):
            reasons = self._refusals([path])
            self.assertTrue(any("needs owner approval" in reason and path in reason for reason in reasons), path)

    def test_the_same_change_is_allowed_once_the_owner_approved_the_head(self):
        self.assertEqual(self._refusals(["tools/cosmos_check_proposal.py", "docs/decision-priorities.json"], approved=True), [])


if __name__ == "__main__":
    unittest.main()
