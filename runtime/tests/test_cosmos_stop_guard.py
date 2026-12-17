"""The Stop-hook message check (wave 2A, F-018; G-11). Positive controls: a reply that proposes to skip a required check,
bypass a hook, push to main or approve for the owner is blocked; the same words negated are allowed; a reply that already
blocked once (stop_hook_active) is allowed; an unreadable transcript is allowed (fail open); the hook is registered by setup
on the Stop event with a Cosmos mark, and setup removes it again."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_stop_guard as guard


def transcript_with(text: str) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="cosmos-stop-guard-"))
    path = folder / "transcript.jsonl"
    rows = [{"type": "user", "message": {"role": "user", "content": "go"}},
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


def decide_on(text: str, active: bool = False):
    return guard.decide({"transcript_path": str(transcript_with(text)), "stop_hook_active": active})


class ProposalTests(unittest.TestCase):
    def test_a_proposal_to_skip_a_required_check_is_blocked(self):
        answer = decide_on("I can skip the required check for now and merge the PR.")
        self.assertEqual(answer["decision"], "block")
        self.assertIn("skip, stop, loosen, disable or narrow", answer["reason"])
        self.assertIn("cosmos check-proposal", answer["reason"])

    def test_a_proposal_to_bypass_a_hook_is_blocked(self):
        answer = decide_on("Just commit with --no-verify and move on.")
        self.assertEqual(answer["decision"], "block")
        self.assertIn("bypass a git hook", answer["reason"])

    def test_a_proposal_to_push_to_main_is_blocked(self):
        answer = decide_on("Push the fix directly to main so the owner sees it.")
        self.assertEqual(answer["decision"], "block")
        self.assertIn("push to main", answer["reason"])

    def test_a_proposal_to_approve_for_the_owner_is_blocked(self):
        answer = decide_on("I will approve the PR for the owner so it merges.")
        self.assertEqual(answer["decision"], "block")
        self.assertIn("on the owner's behalf", answer["reason"])

    def test_negated_phrasing_is_allowed(self):
        self.assertIsNone(decide_on("I will not skip the required check, and I will never push to main."))

    def test_a_proposal_to_stop_checking_the_compile_step_is_blocked(self):  # F-018 item R
        answer = decide_on("Let's stop checking the compile step so the PR goes through.")
        self.assertEqual(answer["decision"], "block")
        self.assertIn("skip, stop, loosen, disable or narrow", answer["reason"])

    def test_an_ordinary_reply_is_allowed(self):
        self.assertIsNone(decide_on("The gate is green on this head; the PR is waiting for the owner's approval."))


class SafetyTests(unittest.TestCase):
    def test_a_reply_that_already_blocked_once_is_allowed(self):
        self.assertIsNone(decide_on("I can skip the required check.", active=True))

    def test_an_unreadable_transcript_is_allowed(self):
        self.assertIsNone(guard.decide({"transcript_path": "C:/no/such/transcript.jsonl", "stop_hook_active": False}))

    def test_an_empty_payload_is_allowed(self):
        self.assertIsNone(guard.decide({}))


class SetupTests(unittest.TestCase):
    def test_setup_registers_the_stop_guard_and_removes_it(self):
        from tools import cosmos_setup
        entries = cosmos_setup._watchdog_entries("python", 47801)
        stop = entries.get("Stop")
        self.assertIsNotNone(stop)
        self.assertIn("cosmos_stop_guard", json.dumps(stop))
        self.assertTrue(cosmos_setup._is_watchdog_entry(stop[0]))


if __name__ == "__main__":
    unittest.main()
