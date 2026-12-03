"""X-024 (owner directive 2026-10-13): a PR that changes while the gate judges it is not merged. Positive control: a PR closed
mid-run is not merged; a moved head, changed labels or a changed claim are not merged either; an unchanged PR is."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_gate as gate

JUDGED = {"number": 7, "labels": ["cosmos-gate"], "body": "Backlog: F-007\nNow possible: x\nProof: y\n"}


class RecheckTests(unittest.TestCase):
    def test_a_pr_closed_mid_run_is_not_merged(self):
        reason = gate.judging_change(JUDGED, "aaaa111", None, None)
        self.assertEqual(reason, "the PR is no longer open")

    def test_a_moved_head_is_not_merged_and_the_new_head_is_named(self):
        reason = gate.judging_change(JUDGED, "aaaa111222333", JUDGED, "bbbb444555666")
        self.assertIn("its head moved from aaaa11122233 to bbbb44455566", reason)

    def test_changed_labels_are_not_merged(self):
        now = {**JUDGED, "labels": ["cosmos-gate", "gate-ignore"]}
        self.assertEqual(gate.judging_change(JUDGED, "aaaa", now, "aaaa"), "its labels changed")

    def test_a_changed_claim_is_not_merged(self):
        now = {**JUDGED, "body": "Backlog: F-017\nNow possible: x\nProof: y\n"}
        self.assertEqual(gate.judging_change(JUDGED, "aaaa", now, "aaaa"), "its claim (body) changed")

    def test_an_unchanged_pr_is_merged(self):
        self.assertIsNone(gate.judging_change(JUDGED, "aaaa", dict(JUDGED), "aaaa"))

    def test_line_endings_alone_do_not_count_as_a_claim_change(self):
        now = {**JUDGED, "body": JUDGED["body"].replace("\n", "\r\n")}
        self.assertIsNone(gate.judging_change(JUDGED, "aaaa", now, "aaaa"))


LIVE = {**JUDGED, "head_ref": "pr/7", "title": "t"}  # the PR as the forge lists it


class _Forge:
    """The few forge calls process_pr makes, with a PR that can change between the judging and the merge."""

    def __init__(self, after_judging):
        self.after_judging = after_judging  # the PR as the forge returns it just before the merge (None: closed)
        self.merged, self.comments, self.statuses = [], [], []
        self.sha = "a" * 40

    def repo(self):
        return "owner/repo"

    def head_sha(self, pr):
        return pr.get("_sha", self.sha)

    def open_prs(self):
        return [] if self.after_judging is None else [self.after_judging]

    def set_status(self, sha, state, text, context=None):
        self.statuses.append((sha, state))

    def comment(self, number, text):
        self.comments.append((number, text))

    def merge(self, pr, sha):
        self.merged.append(sha)
        return "m" * 40

    def remote_url(self):
        return "unused"

    def base_sha(self):
        return "b" * 40

    def open_bookkeeping(self, ids, number, sha):
        return "bookkeeping"


def _judged_success(pr):
    return {"schema": gate.SCHEMA_RESULT, "pr": pr["number"], "title": "t", "sha": "a" * 40, "changed": ["docs/x.md"],
            "refused": False, "approved": False, "approval": {}, "owned": None, "profile": {"sha256": "0" * 64, "approved": True},
            "dry_run": False, "ledger": {}, "override": None, "verdict": gate.SUCCESS, "reasons": [], "checks": [],
            "minutes": 0.0}


class ProcessPrRecheckTests(unittest.TestCase):
    """X-024 and X-061 through process_pr itself: the PR is read again just before the merge."""

    def run_round(self, after_judging):
        home = Path(tempfile.mkdtemp(prefix="cosmos-recheck-"))
        env = {"COSMOS_GATE_HOME": str(home), "COSMOS_EVENTS_FILE": str(home / "events.jsonl")}
        forge = _Forge(after_judging)
        with mock.patch.dict(os.environ, env),                 mock.patch.object(gate, "evaluate", side_effect=lambda f, pf, pr, *a, **k: _judged_success(pr)),                 mock.patch.object(gate.union, "trial_merge", return_value={"state": "clean"}):
            first = gate.process_pr(forge, {}, dict(LIVE), 60, home / "cache")
            state = json.loads((home / "state.json").read_text(encoding="utf-8")) if (home / "state.json").is_file() else {}
            second = gate.process_pr(forge, {}, dict(LIVE), 60, home / "cache")
            events = [json.loads(line) for line in (home / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        return forge, first, second, state, events

    def test_an_unchanged_pr_is_merged_and_recorded(self):
        forge, first, second, state, _events = self.run_round(dict(LIVE))
        self.assertEqual(forge.merged, ["a" * 40])
        self.assertTrue(first["merge"])
        self.assertIn("owner/repo#7", state)
        self.assertTrue(second.get("skipped"))  # the judged head is recorded, so it is not judged twice

    def test_a_pr_closed_while_judged_is_not_merged_and_the_reason_is_recorded(self):
        forge, first, _second, _state, events = self.run_round(None)
        self.assertEqual(forge.merged, [])
        self.assertIn("no longer open", first["not_merged"])
        self.assertTrue(any("no longer open" in text for _n, text in forge.comments), forge.comments)
        self.assertTrue(any(e["kind"] == "refused" and "no longer open" in e["detail"] for e in events), events)

    def test_a_pr_whose_claim_changed_while_judged_is_not_merged_and_is_judged_again(self):
        changed = {**LIVE, "body": "Backlog: F-017" + chr(10) + "Now possible: x" + chr(10) + "Proof: y" + chr(10)}
        forge, first, second, state, events = self.run_round(changed)  # X-061
        self.assertEqual(forge.merged, [], "a changed claim must not merge on the old verdict")
        self.assertIn("its claim (body) changed", first["not_merged"])
        self.assertNotIn("owner/repo#7", state, "the head must not be recorded as done")
        self.assertFalse(second.get("skipped"), "the next round judges the PR again")
        self.assertTrue(any(e["kind"] == "refused" for e in events), events)

    def test_a_moved_head_is_not_merged(self):
        moved = {**LIVE, "_sha": "c" * 40}
        forge, first, _second, _state, _events = self.run_round(moved)
        self.assertEqual(forge.merged, [])
        self.assertIn("its head moved", first["not_merged"])


if __name__ == "__main__":
    unittest.main()
