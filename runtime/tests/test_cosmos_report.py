"""H-15, H-33: `cosmos progress` generates the project state and the owner's status report from the backlog, the handover ledger,
the claims and the gate's event log. Nothing is stored by hand: change a source and the report changes. Temporary folders only."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_events as events
from tools import cosmos_next as nxt
from tools import cosmos_proc as proc
from tools import cosmos_report as report

ROOT = Path(__file__).resolve().parents[2]


def _item(item_id: str, kind: str = "feature", status: str = "open") -> dict:
    return {"id": item_id, "kind": kind, "status": status, "title": f"title {item_id}", "now_possible": "x", "proof": "y"}


class ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="cosmos-report-test-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.project = self.work / "project"
        (self.project / "docs").mkdir(parents=True)
        self.backlog = self.project / "docs" / "backlog.json"
        self.handover = self.project / "docs" / "handover.json"
        self.events = self.work / "events.jsonl"
        env = mock.patch.dict(os.environ, {nxt.HOME_ENV: str(self.work / "claims"), events.ENV: str(self.events)})
        env.start()
        self.addCleanup(env.stop)
        self.set_backlog([_item("F-001", status="done"), _item("F-002"), _item("F-003"), _item("X-001", "failure")])
        self.handover.write_text(json.dumps({"duties": [
            {"id": "H-01", "duty": "decide", "backlog": "F-002", "status": "held"},
            {"id": "H-02", "duty": "relay", "backlog": "F-003", "status": "handed_over"}]}), encoding="utf-8")

    def set_backlog(self, items: list) -> None:
        self.backlog.write_text(json.dumps({"items": items}), encoding="utf-8")

    def test_the_counts_the_next_item_and_the_duties_come_from_the_files(self) -> None:
        data = report.build(self.project)
        self.assertEqual(data["items"]["counts"]["feature:done"], 1)
        self.assertEqual(data["items"]["counts"]["feature:open"], 2)
        self.assertEqual(data["items"]["next"]["id"], "F-002")
        self.assertEqual(data["duties"]["total"], 2)
        self.assertEqual(data["duties"]["handed_over"], 1)
        self.assertEqual([d["id"] for d in data["duties"]["remaining"]], ["H-01"])

    def test_changing_a_source_changes_the_report_so_nothing_is_hand_kept(self) -> None:
        before = report.render(report.build(self.project))
        self.set_backlog([_item("F-001", status="done"), _item("F-002", status="done"), _item("F-003"), _item("X-001", "failure")])
        after = report.render(report.build(self.project))
        self.assertIn("Next to build: F-002", before)
        self.assertIn("Next to build: F-003", after)
        self.assertIn("2 done, 1 open", after.replace("Features: ", ""))

    def test_claims_show_who_works_on_what(self) -> None:
        nxt.claim_next(self.project, "agent-a")
        text = report.render(report.build(self.project))
        self.assertIn("Being worked on now: F-002 by agent-a", text)

    def test_the_gate_events_give_each_pull_requests_latest_state_and_what_waits_for_the_owner(self) -> None:
        events.record("judged", 7, "a" * 40, "round 1")
        events.record("needs_approval", 7, "a" * 40, "trust files")
        events.record("merged", 8, "b" * 40, "merged")
        events.record("refused", 9, "c" * 40, "check failed")
        text = report.render(report.build(self.project))
        self.assertIn("#7: needs_approval", text)
        self.assertIn("#8: merged", text)
        self.assertIn("#9: refused", text)
        self.assertIn("Waiting for you: #7", text)
        self.assertNotIn("#8 need", text)

    def test_no_events_is_said_plainly(self) -> None:
        self.assertIn("no pull request events", report.render(report.build(self.project)))

    def test_the_command_prints_json_and_writes_the_file_only_when_asked(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
        out = self.work / "STATUS.md"
        done = proc.run([sys.executable, "-m", "tools.cosmos", "progress", "--project", str(self.project), "--json"], cwd=str(ROOT),
                        env=env, capture_output=True, text=True, timeout=120, stdin=proc.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["items"]["next"]["id"], "F-002")
        self.assertFalse(out.exists())
        done = proc.run([sys.executable, "-m", "tools.cosmos", "progress", "--project", str(self.project), "--write", str(out)],
                        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120, stdin=proc.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(out.read_text(encoding="utf-8"), done.stdout)


if __name__ == "__main__":
    unittest.main()
