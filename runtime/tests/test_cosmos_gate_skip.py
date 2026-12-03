"""X-023: an unlabelled PR into main is judged, not ignored; the owner opts a PR out with the label gate-ignore; every skip is a
'skipped' event, so a stall is never silent. H-21 ('add missing PR labels') is replaced by this. Real rounds (run_once) over a
temporary git origin, gate home and events file."""
from __future__ import annotations

import json
import unittest

from runtime.tests.gate_local_support import LocalGate, TRUST_FILE
from tools import cosmos_events as events
from tools import cosmos_gate as gate


class IgnoreReasonTests(unittest.TestCase):
    def test_only_gate_ignore_a_foreign_base_or_a_stranger_without_the_label_is_not_judged(self):
        owner = "owner-user"
        self.assertIsNone(gate.ignore_reason({"labels": [], "author": owner}, owner), "no label: judged")
        self.assertIsNone(gate.ignore_reason({"labels": ["cosmos-gate"], "author": owner}, owner))
        self.assertIsNone(gate.ignore_reason({"labels": ["bug"], "author": owner, "base_ref": "main"}, owner))
        self.assertIn("gate-ignore", gate.ignore_reason({"labels": ["gate-ignore"], "author": owner}, owner))
        self.assertIn("not main", gate.ignore_reason({"labels": [], "author": owner, "base_ref": "release"}, owner))
        self.assertIn("not the owner", gate.ignore_reason({"labels": [], "author": "stranger"}, owner))
        self.assertIsNone(gate.ignore_reason({"labels": ["cosmos-gate"], "author": "stranger"}, owner),
                          "a stranger's PR is judged (and refused) only when someone with write access labelled it")

    def test_skipped_is_an_event_kind(self):
        self.assertIn("skipped", events.KINDS)


class UnlabelledRoundTests(LocalGate):
    def skipped_events(self):
        path = self.temp / "events.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
        return [row for row in rows if row["kind"] == "skipped"]

    def test_a_pr_with_no_label_is_judged(self):
        sha = self.open_pr(30, "feature/unlabelled", {TRUST_FILE: "X = 1\n"}, labels=[])
        result = self.round()[30]
        self.assertFalse(result.get("skipped"), "no label is not a reason to ignore a PR")
        self.assertEqual(result["verdict"], gate.FAILURE)
        self.assertTrue(any("needs owner approval" in r for r in result["reasons"]), result["reasons"])
        statuses = json.loads(self.records.read_text(encoding="utf-8"))["statuses"]
        self.assertIn(sha, statuses, "the gate set a status on the unlabelled PR")
        self.assertEqual(self.skipped_events(), [])

    def test_a_pr_labelled_gate_ignore_is_skipped_with_an_event_once_per_head(self):
        sha = self.open_pr(31, "feature/ignored", {TRUST_FILE: "X = 1\n"}, labels=["gate-ignore"])
        first = self.round()[31]
        self.assertTrue(first["skipped"])
        self.assertIn("gate-ignore", first["reason"])
        data = json.loads(self.records.read_text(encoding="utf-8"))
        self.assertNotIn(sha, data["statuses"], "no status")
        self.assertEqual(data["comments"], [], "no comment")
        self.round()
        rows = self.skipped_events()
        self.assertEqual([(r["pr"], r["sha"]) for r in rows], [(31, sha)], "one skipped event for the head, not one per round")
        self.assertIn("gate-ignore", rows[0]["detail"])
        new = self.commit_to("feature/ignored", {TRUST_FILE: "X = 2\n"})
        self.round()
        self.assertEqual([r["sha"] for r in self.skipped_events()], [sha, new], "a new head is a new skipped event")

    def test_removing_the_label_makes_the_gate_judge_the_pr(self):
        self.open_pr(32, "feature/was-ignored", {TRUST_FILE: "X = 1\n"}, labels=["gate-ignore"])
        self.assertTrue(self.round()[32]["skipped"])
        data = json.loads(self.records.read_text(encoding="utf-8"))
        data["prs"][0]["labels"] = []
        self.records.write_text(json.dumps(data), encoding="utf-8")
        self.assertFalse(self.round()[32].get("skipped"))

    def test_a_strangers_unlabelled_pr_is_skipped_and_a_labelled_one_is_refused(self):
        self.open_pr(33, "fork/unlabelled", {"README.md": "x\n"}, labels=[], author="stranger")
        self.open_pr(34, "fork/labelled", {"README.md": "y\n"}, labels=["cosmos-gate"], author="stranger")
        results = self.round()
        self.assertTrue(results[33]["skipped"])
        self.assertIn("not the owner", results[33]["reason"])
        self.assertFalse(results[34].get("skipped"))
        self.assertTrue(any("not opened by the owner" in r for r in results[34]["reasons"]), results[34]["reasons"])
        self.assertEqual([r["pr"] for r in self.skipped_events()], [33])

    def test_non_main_base_branch_pr_is_skipped_and_recorded_once(self):
        sha = self.open_pr(35, "feature/backport", {TRUST_FILE: "X = 1\n"}, labels=[])
        data = json.loads(self.records.read_text(encoding="utf-8"))
        data["prs"][0]["base_ref"] = "release"
        self.records.write_text(json.dumps(data), encoding="utf-8")
        first = self.round()[35]
        self.assertTrue(first["skipped"])
        self.assertIn("targets release, not main", first["reason"])
        self.round()
        rows = self.skipped_events()
        self.assertEqual([(r["pr"], r["sha"]) for r in rows], [(35, sha)])
        self.assertEqual(json.loads(self.records.read_text(encoding="utf-8"))["comments"], [])


if __name__ == "__main__":
    unittest.main()
