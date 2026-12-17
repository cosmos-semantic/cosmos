"""Decision cards (F-019, the enforceable slice; owner directive 2026-10-13): an unlabelled question to the owner is denied
inside scope, a correct card passes, a faked Cosmos verdict is denied, another project is untouched, and a malformed payload
is denied inside scope and allowed outside it."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_decision_guard as guard
from tools import cosmos_proc as proc

COSMOS_NOT_YET = "Cosmos: not yet computable (F-019 pending)"


def git(folder, *args):
    done = proc.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=120,
                    env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid",
                         "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.invalid"})
    assert done.returncode == 0, done.stderr
    return done.stdout


def question(options=None, text="Which way should the gate go?", asked="Asked by: Coder", recommended="Recommended: Option A"):
    if options is None:
        options = [{"label": "Option A", "description": "the first way"}, {"label": "Option B", "description": "the second"},
                   {"label": COSMOS_NOT_YET.split(": ", 1)[0], "description": COSMOS_NOT_YET.split(": ", 1)[1]}]
    body = "\n".join(line for line in [text, asked, recommended] if line)
    return {"question": body, "header": "Decision", "options": options, "multiSelect": False}


def payload(cwd, questions=None, tool="AskUserQuestion"):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": str(cwd),
                       "tool_input": {"questions": questions if questions is not None else [question()]}}).encode("utf-8")


class DecisionGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-decision-guard-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.cosmos = base / "cosmos"
        self.worktree = base / "cosmos-wt"
        self.other = base / "other"
        for folder in (self.cosmos, self.other):
            folder.mkdir()
            git(folder, "init", "-q")
            (folder / "README.md").write_text("x\n", encoding="utf-8")
            git(folder, "add", ".")
            git(folder, "commit", "-q", "-m", "seed")
        git(self.cosmos, "worktree", "add", "-q", "-b", "wt", str(self.worktree))
        self.decisions = base / "decisions.jsonl"
        patch = mock.patch.dict(os.environ, {guard.ROOT_ENV: str(self.cosmos), guard.DECISIONS_ENV: str(self.decisions)})
        patch.start()
        self.addCleanup(patch.stop)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)

    def denied(self, raw):
        decision = guard.evaluate(raw)
        return decision is not None and decision["hookSpecificOutput"]["permissionDecision"] == "deny"

    def reason(self, raw):
        return guard.evaluate(raw)["hookSpecificOutput"]["permissionDecisionReason"]

    def test_an_unlabelled_question_inside_the_cosmos_repo_is_denied(self):
        raw = payload(self.cosmos, [question(asked=None, recommended=None,
                                             options=[{"label": "Yes"}, {"label": "No"}])])
        self.assertTrue(self.denied(raw))
        reason = self.reason(raw)
        self.assertIn("Asked by", reason)
        self.assertIn("Cosmos", reason)
        self.assertIn("SendMessage", reason)

    def test_a_question_in_a_cosmos_worktree_is_in_scope(self):
        self.assertTrue(self.denied(payload(self.worktree, [question(asked=None, recommended=None)])))

    def test_a_correct_card_passes(self):
        self.assertIsNone(guard.evaluate(payload(self.cosmos, [question()])))

    def test_a_faked_cosmos_verdict_is_denied(self):
        faked = [{"label": "Cosmos: COMPLIANT", "description": "check id deadbeef99"}, {"label": "Option A"}]
        raw = payload(self.cosmos, [question(options=[{"label": "Option A"}] + faked[:1],
                                             recommended="Recommended: Option A")])
        self.assertTrue(self.denied(raw))
        self.assertIn("not in the decisions log", self.reason(raw))

    def test_a_verdict_with_an_id_from_the_log_passes(self):
        self.decisions.write_text(json.dumps({"check_id": "abc12345", "verdict": "COMPLIANT"}) + "\n", encoding="utf-8")
        options = [{"label": "Option A"}, {"label": "Cosmos: COMPLIANT", "description": "check id abc12345"}]
        self.assertIsNone(guard.evaluate(payload(self.cosmos, [question(options=options)])))

    def log_row(self, **fields):
        self.decisions.write_text(json.dumps({"check_id": "abc12345", "verdict": "COMPLIANT", **fields}) + "\n", encoding="utf-8")

    def test_asked_by_must_be_the_session_cosmos_checked_for(self):
        self.log_row(asked_by="sess-real-1", asked_by_bound=True)
        options = [{"label": "Option A"}, {"label": "Cosmos: COMPLIANT", "description": "check id abc12345"}]
        faked = payload(self.cosmos, [question(options=options, asked="Asked by: Planner")])
        self.assertTrue(self.denied(faked))
        self.assertIn("not the session Cosmos checked this for (sess-real-1)", self.reason(faked))
        honest = payload(self.cosmos, [question(options=options, asked="Asked by: sess-real-1 (bound to this session)")])
        self.assertFalse(self.denied(honest))

    def test_an_unbound_row_does_not_constrain_asked_by(self):
        self.log_row(asked_by="Coder", asked_by_bound=False)
        options = [{"label": "Option A"}, {"label": "Cosmos: COMPLIANT", "description": "check id abc12345"}]
        self.assertFalse(self.denied(payload(self.cosmos, [question(options=options, asked="Asked by: Planner")])))

    def test_the_recommendation_must_be_the_one_cosmos_made(self):
        self.log_row(recommends="B")
        options = [{"label": "A"}, {"label": "B"}, {"label": "Cosmos: COMPLIANT", "description": "check id abc12345"}]
        wrong = payload(self.cosmos, [question(options=options, recommended="Recommended: A")])
        self.assertTrue(self.denied(wrong))
        self.assertIn("does not name B", self.reason(wrong))
        self.assertFalse(self.denied(payload(self.cosmos, [question(options=options, recommended="Recommended: B")])))
        near = payload(self.cosmos, [question(options=options + [{"label": "B2"}], recommended="Recommended: B2")])
        self.assertTrue(self.denied(near))  # B2 is not B

    def test_a_verdict_claimed_without_an_id_is_denied(self):
        options = [{"label": "Option A"}, {"label": "Cosmos: COMPLIANT", "description": "no id given"}]
        raw = payload(self.cosmos, [question(options=options)])
        self.assertTrue(self.denied(raw))
        self.assertIn("without a check id", self.reason(raw))

    def test_a_card_whose_recommendation_names_no_option_is_denied(self):
        raw = payload(self.cosmos, [question(recommended="Recommended: Option Z")])
        self.assertTrue(self.denied(raw))
        self.assertIn("Recommended", self.reason(raw))

    def test_another_project_is_untouched_even_with_an_unlabelled_question(self):
        self.assertIsNone(guard.evaluate(payload(self.other, [question(asked=None, recommended=None)])))

    def test_a_malformed_payload_inside_scope_is_denied(self):
        os.chdir(self.cosmos)
        self.assertTrue(self.denied(b"{not json"))

    def test_a_malformed_payload_outside_scope_is_allowed(self):
        os.chdir(self.other)
        self.assertIsNone(guard.evaluate(b"{not json"))

    def test_a_payload_that_is_not_an_object_is_handled_by_scope(self):
        os.chdir(self.cosmos)
        self.assertTrue(self.denied(b"[1, 2]"))

    def test_a_question_list_that_is_empty_inside_scope_is_denied(self):
        raw = json.dumps({"tool_name": "AskUserQuestion", "cwd": str(self.cosmos), "tool_input": {"questions": []}}).encode()
        self.assertTrue(self.denied(raw))

    def test_other_tools_are_never_blocked_by_this_guard(self):
        self.assertIsNone(guard.evaluate(payload(self.cosmos, tool="Bash")))


class DecisionTrustPathTests(unittest.TestCase):
    """X-026: the owner-authority criterion and the card that weighs it live on trust paths. A PR that changes them is
    refused by the gate's safety rules until the owner approves that exact head SHA."""

    class _Forge:
        def owner(self):
            return "owner-user"

    def test_a_priority_or_ranking_change_is_refused_without_the_owners_per_sha_approval(self):
        from tools import cosmos_gate as gate
        pr = {"head_repo": "o/r", "base_repo": "o/r", "author": "owner-user"}
        trusted = ("docs/decision-priorities.json", "tools/cosmos_decision_rank.py",
                   "tools/cosmos_check_proposal.py")
        for path in trusted:
            with self.subTest(path=path):
                self.assertTrue(gate.is_trust_path(path), path)
                without = gate.safety_refusals(self._Forge(), pr, [path], owned=True)
                self.assertTrue(any("needs owner approval" in r for r in without), without)
                self.assertEqual(gate.safety_refusals(self._Forge(), pr, [path], approved=True, owned=True), [])


if __name__ == "__main__":
    unittest.main()
