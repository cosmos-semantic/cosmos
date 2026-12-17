"""PV-G1: Blocker Reporting Gate tests (owner executive decision).

No blocker reaches the user without durable evidence: >=3 distinct failed
approaches, >=3 fanned-out sub-agents with failed results, orchestrator
review recorded. Unevidenced reports are intercepted with a continuation
directive; any success invalidates the blocker; approved reports are
assembled from the evidence and durably recorded.
"""

from __future__ import annotations

import os
import tempfile
import unittest

from tools import cosmos_effect_log
from tools.cosmos_blocker_gate import (
    evaluate_blocker_report,
    record_attempt,
    record_fanout_review,
    record_subagent_fanout,
    report_blocker,
)

TASK = "cosmos:task:blocked"

APPROACHES = [
    ("Retry with exponential backoff",
     "Provider kept returning 429 for 10 minutes"),
    ("Switch to the secondary provider endpoint",
     "Secondary endpoint lacks the required capability"),
    ("Reduce the request payload below the documented limit",
     "Failure persists even with a minimal payload"),
]

SUBAGENTS = [
    ("subagent:alpha", "Investigate provider 429 behavior", "failed",
     "429s persist from every egress IP"),
    ("subagent:beta", "Audit the secondary endpoint contract", "failed",
     "Capability absent in the secondary provider's catalog"),
    ("subagent:gamma", "Minimal-payload reproduction attempt", "failed",
     "Reproduced with a 1KB payload — not payload-related"),
]


def seed_complete_evidence(log_path: str) -> None:
    for approach, reason in APPROACHES:
        record_attempt(task_ref=TASK, approach=approach, outcome="failed",
                       failure_reason=reason, evidence_refs=["test run #238"],
                       log_path=log_path)
    fanout_refs = []
    for ref, assignment, outcome, summary in SUBAGENTS:
        fanout = record_subagent_fanout(
            task_ref=TASK, subagent_ref=ref, assignment=assignment,
            outcome=outcome, result_summary=summary, log_path=log_path)
        fanout_refs.append(fanout["effect_id"])
    record_fanout_review(task_ref=TASK, fanout_refs=fanout_refs,
                         conclusion="All three sub-agent investigations "
                                    "failed; the failure persists",
                         log_path=log_path)


class TestBlockerReportingGate(unittest.TestCase):
    def setUp(self) -> None:
        fd, self._log_path = tempfile.mkstemp(
            prefix="blocker-gate-", suffix=".jsonl")
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = self._log_path
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def tearDown(self) -> None:
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        if os.path.exists(self._log_path):
            os.remove(self._log_path)

    def test_unevidenced_blocker_is_intercepted(self) -> None:
        result = report_blocker(
            TASK, blocker_claim="Cannot connect to the provider",
            decision_needed="Should we give up?", log_path=self._log_path)
        self.assertTrue(result["intercepted"])
        self.assertIn("REJECTED", result["verdict"])
        self.assertFalse(result["attempted_approaches"]["satisfied"])
        self.assertFalse(result["subagent_fanout"]["satisfied"])
        self.assertTrue(any("attempted-approach" in m
                            for m in result["missing_evidence"]))
        self.assertTrue(any("sub-agent fan-out" in m
                            for m in result["missing_evidence"]))
        self.assertIn("Continue executing the task", result["directive"])

    def test_two_attempts_still_intercepted(self) -> None:
        for approach, reason in APPROACHES[:2]:
            record_attempt(task_ref=TASK, approach=approach,
                           outcome="failed", failure_reason=reason,
                           log_path=self._log_path)
        evaluation = evaluate_blocker_report(TASK, log_path=self._log_path)
        self.assertFalse(evaluation["can_report_blocker"])
        self.assertEqual(evaluation["attempted_approaches"]["count"], 2)
        self.assertTrue(any("attempted-approach evidence: 2 distinct"
                            in m for m in evaluation["missing_evidence"]))

    def test_three_attempts_without_fanout_intercepted(self) -> None:
        for approach, reason in APPROACHES:
            record_attempt(task_ref=TASK, approach=approach,
                           outcome="failed", failure_reason=reason,
                           log_path=self._log_path)
        result = report_blocker(
            TASK, blocker_claim="Still cannot connect",
            decision_needed="?", log_path=self._log_path)
        self.assertTrue(result["intercepted"])
        self.assertTrue(result["attempted_approaches"]["satisfied"])
        self.assertFalse(result["subagent_fanout"]["satisfied"])
        self.assertTrue(any("sub-agent fan-out" in m
                            for m in result["missing_evidence"]))

    def test_duplicate_approaches_count_once(self) -> None:
        for _ in range(3):
            record_attempt(task_ref=TASK, approach="Retry with backoff",
                           outcome="failed",
                           failure_reason="same failure every time",
                           log_path=self._log_path)
        evaluation = evaluate_blocker_report(TASK, log_path=self._log_path)
        self.assertEqual(evaluation["attempted_approaches"]["count"], 1)
        self.assertFalse(evaluation["attempted_approaches"]["satisfied"])

    def test_fanout_without_orchestrator_review_intercepted(self) -> None:
        for approach, reason in APPROACHES:
            record_attempt(task_ref=TASK, approach=approach,
                           outcome="failed", failure_reason=reason,
                           log_path=self._log_path)
        for ref, assignment, outcome, summary in SUBAGENTS:
            record_subagent_fanout(task_ref=TASK, subagent_ref=ref,
                                   assignment=assignment, outcome=outcome,
                                   result_summary=summary,
                                   log_path=self._log_path)
        result = report_blocker(
            TASK, blocker_claim="Everything failed",
            decision_needed="?", log_path=self._log_path)
        self.assertTrue(result["intercepted"])
        self.assertTrue(result["subagent_fanout"]["satisfied"])
        self.assertFalse(result["orchestrator_review_recorded"])
        self.assertTrue(any("orchestrator review" in m
                            for m in result["missing_evidence"]))

    def test_any_success_invalidates_the_blocker(self) -> None:
        seed_complete_evidence(self._log_path)
        record_attempt(task_ref=TASK, approach="Fourth try after reboot",
                       outcome="succeeded", result="It worked",
                       log_path=self._log_path)
        evaluation = evaluate_blocker_report(TASK, log_path=self._log_path)
        self.assertFalse(evaluation["can_report_blocker"])
        self.assertFalse(evaluation["attempted_approaches"]["satisfied"])
        self.assertTrue(any("BLOCKER INVALID" in m
                            for m in evaluation["missing_evidence"]))
        result = report_blocker(
            TASK, blocker_claim="But the other three failed",
            decision_needed="?", log_path=self._log_path)
        self.assertTrue(result["intercepted"])
        self.assertTrue(any("BLOCKER INVALID" in m
                            for m in result["missing_evidence"]))

    def test_complete_evidence_approves_and_assembles_disclosure(self) -> None:
        seed_complete_evidence(self._log_path)
        result = report_blocker(
            TASK,
            blocker_claim="Provider connectivity cannot be established "
                          "from this environment",
            decision_needed="Approve provider-side escalation ticket",
            log_path=self._log_path)
        self.assertFalse(result["intercepted"])
        self.assertIn("APPROVED", result["verdict"])
        report = result["report"]
        self.assertEqual(len(report["attempted_approaches"]), 3)
        self.assertEqual(report["attempted_approaches"][0]["approach"],
                         "Retry with exponential backoff")
        self.assertEqual(len(report["subagent_fanout"]), 3)
        self.assertEqual(report["subagent_fanout"][0]["subagent_ref"],
                         "subagent:alpha")
        self.assertIn("failure persists", report["orchestrator_review"])
        self.assertEqual(report["blocker_claim"],
                         "Provider connectivity cannot be established "
                         "from this environment")
        self.assertEqual(report["decision_needed"],
                         "Approve provider-side escalation ticket")
        # The approved report is itself a durable, chained record.
        verdict = cosmos_effect_log.verify_effect_log()
        self.assertTrue(verdict["valid"], verdict)


if __name__ == "__main__":
    unittest.main()

