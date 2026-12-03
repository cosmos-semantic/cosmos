"""X-004 (lessons: never about the gate's own PRs or operational state, one per reason, retraction), X-006 (backlog
adoption), the profile backfill (item 5). Temporary folders and gate homes only."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runtime.tests.gate_local_support import isolated_gate_env
from tools import cosmos_gate as gate
from tools import cosmos_gate_backlog as backlog
from tools import cosmos_gate_governance as governance
from tools import cosmos_memory as memory


def refused(reason):
    return {"refused": True, "reasons": [reason], "checks": []}


def failed(name):
    return {"refused": False, "reasons": [], "checks": [{"name": name, "kind": "required", "status": "fail"}]}


class LessonStatementTests(unittest.TestCase):
    def test_a_profile_refusal_is_operational_and_never_a_lesson(self):
        self.assertIsNone(gate.lesson_statement(refused("gate profile not approved (sha256 abc): the owner approves it"),
                                                {"head_ref": "pr/1"}))

    def test_a_budget_failure_is_operational_and_never_a_lesson(self):
        self.assertIsNone(gate.lesson_statement(
            {"refused": False, "checks": [{"name": "x", "kind": "required", "status": "timeout"}]}, {"head_ref": "pr/1"}))

    def test_a_missing_claim_is_a_lesson_keyed_by_the_reason_not_the_pr(self):
        statement = gate.lesson_statement(refused("no capability claimed: the PR body needs a 'Backlog:' line"),
                                          {"head_ref": "pr/1"})
        self.assertTrue(statement.startswith("A labelled PR was refused: no capability claimed"))
        self.assertNotIn("#", statement)
        self.assertNotIn("sha", statement.lower())

    def test_a_failing_required_check_is_a_lesson_keyed_by_the_check(self):
        self.assertEqual(gate.lesson_statement(failed("tests/test_pricing.py"), {"head_ref": "pr/1"}),
                         "A labelled PR fails the required check tests/test_pricing.py")

    def test_the_gates_own_lessons_and_bookkeeping_prs_are_never_a_lesson_subject(self):
        # The exclusion is about branch OWNERSHIP, not the result shape: use the real constants so a rename of the
        # prefix cannot silently re-admit the gate's own PRs as lesson subjects, and prove an ordinary PR carrying the
        # very same failure DOES yield a lesson (otherwise this test would pass even if lesson_statement never learned).
        for gate_ref in (gate.LESSON_BRANCH, governance.BOOKKEEPING_PREFIX + "X-004+X-006"):
            self.assertIsNone(gate.lesson_statement(failed("x"), {"head_ref": gate_ref}))
            self.assertIsNone(gate.lesson_statement(refused("no capability claimed: x"), {"head_ref": gate_ref}))
        self.assertEqual(gate.lesson_statement(failed("x"), {"head_ref": "feature/x-004"}),
                         "A labelled PR fails the required check x")


class MemoryRetractionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-retract-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_a_retracted_item_is_derived_as_retracted_and_stays_visible(self):
        stored = memory.remember(self.root, "Refunds are allowed within 14 days.", kind="decision")
        memory.retract(self.root, stored["ref"], reason="stated in error")
        items = memory.effective(memory.load(self.root)[0])
        self.assertEqual(items[stored["ref"]]["state"], "retracted")
        nodes = {n["id"]: n for n in memory.memory_records(self.root)}
        self.assertEqual(nodes[stored["ref"]]["lifecycle_state"], "retracted")

    def test_a_retraction_needs_a_reason_and_a_real_item(self):
        stored = memory.remember(self.root, "A fact.", kind="fact")
        self.assertEqual(memory.retract(self.root, stored["ref"], reason="")["status"], "rejected")
        self.assertEqual(memory.retract(self.root, "mem:nope", reason="x")["status"], "rejected")

    def test_the_same_statement_is_remembered_once(self):
        first = memory.remember(self.root, "The gate refused PRs that lack a claim.", kind="lesson")
        second = memory.remember(self.root, "The gate refused PRs that lack a claim.", kind="lesson")
        self.assertEqual(first["status"], "stored")
        self.assertEqual(second["status"], "existing")
        self.assertEqual(len([r for r in memory.load(self.root)[0] if r.get("kind") == "lesson"]), 1)


class BacklogAdoptionTests(unittest.TestCase):
    OPEN = json.dumps({"items": [{"id": "F-001", "kind": "feature", "status": "open"}]})
    DONE = json.dumps({"items": [{"id": "F-001", "kind": "feature", "status": "done"}]})

    def test_adopting_a_backlog_with_done_items_is_refused_without_approval(self):
        self.assertTrue(backlog.done_refusals(None, self.DONE, adoption_approved=False))

    def test_adopting_a_backlog_with_open_items_is_accepted(self):
        self.assertEqual(backlog.done_refusals(None, self.OPEN, adoption_approved=False), [])

    def test_adopting_with_the_owners_approval_accepts_any_status(self):
        self.assertEqual(backlog.done_refusals(None, self.DONE, adoption_approved=True), [])


class ProfileBackfillTests(unittest.TestCase):
    def test_a_profile_whose_hash_is_approved_gets_its_content_stored_without_a_new_approval(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-backfill-")
        self.addCleanup(temp.cleanup)
        with mock.patch.dict(os.environ, isolated_gate_env(temp.name)):
            profile = {"required": [{"name": "a", "always": True, "argv": ["x"]}], "budget_seconds": 60}
            gate.approve_profile("o/r", gate.profile_hash(profile), "owner")  # approved without content (older record)
            self.assertIsNone(gate.approved_profile_content("o/r"))
            self.assertTrue(gate.backfill_profile_content("o/r", profile))
            self.assertEqual(gate.approved_profile_content("o/r"), profile)
            self.assertFalse(gate.backfill_profile_content("o/r", {"required": []}))


if __name__ == "__main__":
    unittest.main()
