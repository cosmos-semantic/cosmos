"""F-017: the gate's event log and `cosmos wait` (tools/cosmos_events.py). A temporary events file; nothing touches the
owner's ~/.cosmos/events.jsonl."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from tools import cosmos_events as events


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class EventLogTests(unittest.TestCase):
    def setUp(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-events-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.file = temp / "events.jsonl"
        patcher = mock.patch.dict(os.environ, {events.ENV: str(self.file)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_record_writes_one_json_line_with_the_fields(self):
        row = events.record("judged", 369, "abc123", "success")
        lines = self.file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        stored = json.loads(lines[0])
        self.assertEqual(set(stored), {"at", "kind", "pr", "sha", "detail"})
        self.assertEqual((stored["kind"], stored["pr"], stored["sha"]), ("judged", 369, "abc123"))
        self.assertEqual(stored["at"], row["at"])

    def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            events.record("done-ish")

    def test_wait_returns_an_event_written_after_it_started_within_two_seconds(self):
        def write_later():
            time.sleep(0.5)
            events.record("merged", 7, "sha7", "merge commit")
        threading.Thread(target=write_later, daemon=True).start()
        started = time.time()
        row = events.wait(pr=7, kinds=("merged",), timeout=10, poll=0.1)
        self.assertIsNotNone(row)
        self.assertLess(time.time() - started, 2.0, "the wait returns within 2 s of the event")

    def test_a_timeout_returns_none(self):
        self.assertIsNone(events.wait(pr=99, kinds=("merged",), timeout=0.3, poll=0.05))

    def test_an_event_inside_since_counts_even_though_it_came_first(self):
        before = _iso(time.time() - 1)
        events.record("needs_approval", 12, "sha12", "needs owner approval")
        row = events.wait(pr=12, kinds=("needs_approval",), since=before, timeout=0.5, poll=0.05)
        self.assertIsNotNone(row, "an event at or after --since must not be missed")
        self.assertEqual(row["pr"], 12)

    def test_without_since_an_earlier_event_is_not_returned(self):
        events.record("merged", 5, "sha5", "earlier")
        self.assertIsNone(events.wait(pr=5, kinds=("merged",), timeout=0.3, poll=0.05))

    def test_the_pr_and_kind_filters_apply(self):
        events.record("judged", 1, "a", "success")
        events.record("merged", 2, "b", "merge")
        row = events.wait(pr=2, kinds=("merged",), since=_iso(time.time() - 60), timeout=0.5, poll=0.05)
        self.assertEqual((row["pr"], row["kind"]), (2, "merged"))


if __name__ == "__main__":
    unittest.main()
