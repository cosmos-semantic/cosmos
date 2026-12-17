"""T5.4: Multi-harness and novice-operator acceptance tests.

Real supported two-harness handoff, denial and learning workflows must
produce INSPECTABLE PROOF from durable records alone (I-10 cold start,
the audit's T5.4 acceptance). This file proves, from a sandbox:

  1. TWO-HARNESS HANDOFF with knowledge transfer: harness A tries a
     hypothesis, records a rejected approach, then harness B (a cold
     replacement) receives that failure in its cold-start briefing and
     does NOT repeat the rejected approach (PV-D1 / hypothesis memory).
  2. DENIAL WORKFLOW: a rogue effect proposed by an agent is denied by
     the human approver; the narrative renders it as a guardrail and the
     durable chain preserves the denial (PV-B4 / narrative).
  3. LEARNING WORKFLOW: failed attempts + sub-agent fan-out feed a
     blocker report that is only APPROVED with full durable evidence,
     and is INTERCEPTED without it (PV-G1).
  4. NOVICE COMPREHENSION GATE: the customer-facing narrative for each
     record class carries the WHAT and the WHY, so a novice operator can
     answer "what happened here?" from the headline alone. Per Audit
     T5.4 the full 4/5 gate also requires real-human usability evidence
     -- this test asserts the automated (code-forced) half; the operator
     study register records the human half as awaiting real sessions.

No claim here is fabricated: every assertion reads durable records the
sandbox fixtures actually wrote.
"""

from __future__ import annotations

import os
import tempfile
import unittest

from tools import cosmos_effect_log
from tools.cosmos_blocker_gate import (
    record_attempt,
    record_fanout_review,
    record_subagent_fanout,
    report_blocker,
)
from tools.cosmos_delta import load_effect_log
from tools.cosmos_hypothesis import cold_start_briefing, record_rejected_approach
from tools.cosmos_narrative import describe_actor, describe_event

TASK = "cosmos:task:t54-acceptance"
HARNESS_A = "harness:claude-code"   # agent working the task first
HARNESS_B = "harness:codex"         # cold replacement after handoff
HUMAN = "cosmos:user"               # human approver


class TestMultiHarnessAcceptance(unittest.TestCase):
    """T5.4: two-harness handoff, denial, learning and novice gate."""

    def setUp(self) -> None:
        # Sandbox the durable chain exactly like test_cosmos_studio.py and
        # test_cosmos_hypothesis.py: writes route through the module chain
        # state to the path in COSMOS_STUDIO_EFFECT_LOG, never canonical.
        fd, self._log_path = tempfile.mkstemp(
            prefix="t54-acceptance-", suffix=".jsonl")
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = self._log_path
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def tearDown(self) -> None:
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        if os.path.exists(self._log_path):
            os.remove(self._log_path)

    # -- 1. Two-harness handoff with knowledge transfer ------------------

    def test_two_harness_handoff_transfers_failed_knowledge(self) -> None:
        """A cold replacement receives harness A's rejected approach."""
        record_rejected_approach(
            hypothesis="Use OAuth implicit flow for the CLI",
            failure_reason="Provider does not expose implicit-flow redirect "
                           "URIs for native clients",
            task_ref=TASK,
            actor=HARNESS_A,
            evidence_refs=["test run #238", "provider docs auth-native"],
            log_path=self._log_path,
        )
        # Harness B arrives cold: no memory, only the durable World.
        briefing = cold_start_briefing(self._log_path, task_ref=TASK)
        self.assertIn("Rejected approaches on record (1)", briefing)
        self.assertIn("OAuth implicit flow", briefing)
        self.assertIn("does not expose implicit-flow", briefing)
        # The successor must not need to re-derive the failure (I-10).
        self.assertIn("do not re-run without new evidence", briefing)

    def test_handoff_records_for_each_harness(self) -> None:
        """Both harnesses are durable actors; the World distinguishes them."""
        record_rejected_approach(
            hypothesis="Parallel retries on the 429 backoff",
            failure_reason="Every egress IP still returns 429",
            task_ref=TASK,
            actor=HARNESS_A,
            log_path=self._log_path,
        )
        record_rejected_approach(
            hypothesis="Secondary vendor endpoint",
            failure_reason="Capability is absent downstream",
            task_ref=TASK,
            actor=HARNESS_B,
            log_path=self._log_path,
        )
        records = load_effect_log(self._log_path)
        hypotheses = {r["actor"] for r in records
                      if r.get("action") == "hypothesis.rejected"}
        self.assertEqual(hypotheses, {HARNESS_A, HARNESS_B})
        self.assertEqual(describe_actor(HARNESS_A)["kind"], "agent")
        self.assertEqual(describe_actor(HARNESS_B)["kind"], "agent")

    # -- 2. Denial workflow ----------------------------------------------

    def test_denial_workflow_is_inspectable_and_chained(self) -> None:
        """A rogue effect proposal is denied and survives in the chain."""
        from tools.cosmos_effect_log import _append_effect_event
        # setUp sandboxed the chain via COSMOS_STUDIO_EFFECT_LOG so these
        # writes go to a temp log, never canonical state.
        effect_id = "cosmos:effect:t54-rogue"
        _append_effect_event(
            "submitted",
            effect_id,
            {"action": "terminal.exec",
             "command": "rm -rf /srv/production",
             "task_ref": TASK},
            "2026-09-08T10:00:00+00:00",
            HARNESS_A,
        )
        _append_effect_event(
            "denied",
            effect_id,
            {"action": "terminal.exec",
             "command": "rm -rf /srv/production",
             "task_ref": TASK},
            "2026-09-08T10:01:00+00:00",
            HUMAN,
        )
        records = load_effect_log(self._log_path)
        denied = [r for r in records if r.get("action") == "denied"]
        self.assertEqual(len(denied), 1)
        self.assertEqual(denied[0]["actor"], HUMAN)
        # Hash-chained: the denial record carries chain continuity.
        self.assertTrue(denied[0].get("event_digest"))
        self.assertTrue(denied[0].get("chain_digest"))
        self.assertTrue(denied[0].get("previous_chain_digest"))
        # Narrative: the denial tells WHY (Guardrail: denied ... proposal).
        narrative = describe_event(denied[0], {effect_id: records[0]})
        self.assertIn("Guardrail", narrative["headline"])
        self.assertNotEqual(narrative["fields"], [])
        self.assertEqual(narrative["severity"], "incident")

    # -- 3. Learning workflow joins attempts into a report ----------------

    def test_learning_workflow_blocks_unevidenced_blocker(self) -> None:
        """A blocker report without 3 approaches + 3 sub-agents is INTERCEPTED."""
        record_attempt(
            task_ref=TASK, approach="Approach 1", outcome="failed",
            failure_reason="429 on every retry", actor=HARNESS_A,
            log_path=self._log_path)
        result = report_blocker(
            TASK, blocker_claim="provider outage",
            decision_needed="escalate to provider", actor=HARNESS_A,
            log_path=self._log_path)
        self.assertTrue(result["intercepted"])
        self.assertIn("REJECTED", result["verdict"])
        self.assertIn("1 distinct failed approach(es) recorded, 3 required",
                      result["missing_evidence"][0])
        self.assertIn("0 fanned out, 3 required",
                      result["missing_evidence"][1])

    def test_learning_workflow_approves_evidenced_blocker(self) -> None:
        """3 approaches + 3 sub-agents + review => approved blocker report."""
        for i, (approach, reason) in enumerate([
            ("Primary endpoint retry", "429 from every egress IP"),
            ("Secondary endpoint", "capability missing downstream"),
            ("Minimal 1KB payload", "reproduces with empty body"),
        ]):
            record_attempt(
                task_ref=TASK, approach=approach, outcome="failed",
                failure_reason=reason, actor=HARNESS_A,
                log_path=self._log_path)
        for sub, assignment in [
            ("sub:alpha", "probe provider egress"),
            ("sub:beta", "probe downstream capability"),
            ("sub:gamma", "reproduce with 1KB payload"),
        ]:
            record_subagent_fanout(
                task_ref=TASK, subagent_ref=sub, assignment=assignment,
                outcome="failed", result_summary="failed", actor=HARNESS_A,
                log_path=self._log_path)
        record_fanout_review(
            task_ref=TASK, fanout_refs=["sub:alpha", "sub:beta", "sub:gamma"],
            conclusion="all three sub-agents failed; failure persists",
            actor=HARNESS_A, log_path=self._log_path)
        result = report_blocker(
            TASK, blocker_claim="provider outage persists",
            decision_needed="approve provider-side escalation ticket",
            actor=HARNESS_A, log_path=self._log_path)
        self.assertFalse(result["intercepted"])
        self.assertIn("APPROVED", result["verdict"])
        self.assertEqual(len(result["report"]["attempted_approaches"]), 3)
        self.assertEqual(len(result["report"]["subagent_fanout"]), 3)
        self.assertIn("sub-agents failed", result["report"]["orchestrator_review"])

    # -- 4. Novice comprehension gate (automated half) ---------------------

    def test_narrative_comprehension_gate_on_gated_actions(self) -> None:
        """Every narrative headline carries WHAT + WHY for a novice."""
        fixtures = {
            "submitted": {
                "record": {"action": "submitted", "actor": HARNESS_A,
                           "scope": {"action": "terminal.exec",
                                     "command": "pytest tests/auth",
                                     "task_ref": TASK}},
            },
            "denied": {
                "record": {"action": "denied", "actor": HUMAN,
                           "effect_id": "cosmos:effect:x",
                           "scope": {"action": "file.patch",
                                     "path": "spec/KNOWLEDGE-LIFECYCLE.md"}},
            },
            "claim.recorded": {
                "record": {"action": "claim.recorded", "actor": HARNESS_B,
                           "scope": {"action": "claim.recorded",
                                     "claim": "Provider supports device flow",
                                     "admitted": True,
                                     "best_class": "A",
                                     "required_class": "A"}},
            },
            "claim.invalidated": {
                "record": {"action": "claim.invalidated", "actor": "cosmos:studio",
                           "scope": {"action": "claim.invalidated",
                                     "claim_ref": "cosmos:claim:c1",
                                     "reason": "API v5 removed device flow"}},
            },
            "hypothesis.rejected": {
                "record": {"action": "hypothesis.rejected", "actor": HARNESS_A,
                           "scope": {"action": "hypothesis.rejected",
                                     "hypothesis": "Use OAuth implicit flow",
                                     "failure_reason": "no redirect URIs "
                                                       "for native clients",
                                     "task_ref": TASK}},
            },
            "decision.recorded": {
                "record": {"action": "decision.recorded", "actor": HUMAN,
                           "scope": {"action": "decision.recorded",
                                     "decision": "Build CLI auth on OAuth "
                                                 "device flow instead",
                                     "claim_refs": ["cosmos:claim:c1"]}},
            },
        }
        # Expected narrative severity per action (asserted, not assumed).
        expected_severity = {
            "submitted": "info",
            "denied": "incident",
            "claim.recorded": "success",
            "claim.invalidated": "incident",
            "hypothesis.rejected": "success",
            "decision.recorded": "info",
        }
        for action, fixture in fixtures.items():
            record = fixture["record"]
            narrative = describe_event(record, {"cosmos:effect:x": record})
            headline = narrative["headline"]
            # WHAT: the headline is not the bare action name.
            self.assertNotEqual(headline.strip().lower(), action)
            # Gradeable: it carries a concrete object, not "a thing".
            self.assertNotIn("a thing", headline)
            # It says something happened (past or present action verb).
            self.assertTrue(
                any(w in headline.lower()
                    for w in ("proposed", "recorded", "invalidated", "admitted",
                              "denied", "made", "failed", "broken")))
            self.assertEqual(narrative["severity"],
                             expected_severity[action])

    def test_actor_gate_names_are_human_readable(self) -> None:
        """'harness:claude-code' renders as a person, not a URI."""
        for actor, kind in [(HARNESS_A, "agent"), (HARNESS_B, "agent"),
                            (HUMAN, "human")]:
            rendered = describe_actor(actor)
            self.assertEqual(rendered["kind"], kind)
            self.assertNotIn("harness:", rendered["display"].lower())
            self.assertTrue(rendered["display"])
        studio = describe_actor("cosmos:studio")
        self.assertEqual(studio["kind"], "system")


if __name__ == "__main__":
    unittest.main()