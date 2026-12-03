"""F-011: `cosmos observe` shows what Cosmos knows and what it last gave the agent, read-only, with no server."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_memory, cosmos_observe


class ObserveTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-observe-")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_unattached_project_writes_nothing_and_creates_no_cosmos_folder(self) -> None:
        text, page = cosmos_observe.run(self.root)
        self.assertIsNone(page)
        self.assertFalse((self.root / ".cosmos").exists())
        self.assertIn("not attached", text)

    def test_memory_states_and_last_bind_are_shown_and_html_is_escaped(self) -> None:
        (self.root / ".cosmos").mkdir()
        a = cosmos_memory.remember(self.root, "Tokens expire after 15 minutes.", kind="decision", about=["src/auth"])
        b = cosmos_memory.remember(self.root, "Tokens expire after 30 minutes.", kind="decision", about=["src/auth"],
                                   supersedes=a["ref"])
        c = cosmos_memory.remember(self.root, "Use <script>alert(1)</script> never.", kind="rule")
        cosmos_memory.retract(self.root, c["ref"], reason="was a test")
        payload = {"status": "success", "head": "abc123abc123", "world": "w",
                   "items": [{"kind": "decision", "statement": b["statement"], "source": "cosmos-memory.jsonl:2",
                              "why": "matches the task on: token"}],
                   "excluded": {"count": 3, "reasons": {"not connected to this task": 3}}, "text": "T"}
        self.assertTrue(cosmos_observe.record_last_bind(self.root, "fix logout", ["session"], payload, harness="x"))
        data = cosmos_observe.collect(self.root)
        self.assertEqual(data["memory"]["counts"], {"active": 1, "superseded": 1, "retracted": 1})
        self.assertEqual(data["last_bind"]["task"], "fix logout")
        text, page = cosmos_observe.run(self.root)
        self.assertEqual(page, (self.root / ".cosmos" / "observe" / "index.html").resolve())
        html = page.read_text(encoding="utf-8")
        for needle in ("superseded", "retracted", "fix logout", "matches the task on: token", "not connected to this task"):
            self.assertIn(needle, html)
        self.assertNotIn("<script>alert", html)  # a remembered statement can never run code in the page
        self.assertIn("&lt;script&gt;", html)
        self.assertEqual(len(list((self.root / ".cosmos" / "observe").iterdir())), 1)  # one file, no leftovers
        self.assertTrue(text.startswith("Cosmos: "))

    def test_record_last_bind_never_raises_and_needs_an_attached_project(self) -> None:
        self.assertFalse(cosmos_observe.record_last_bind(self.root, "t", [], {"status": "success"}))
        (self.root / ".cosmos").mkdir()
        self.assertTrue(cosmos_observe.record_last_bind(self.root, "t", None, {"status": "success", "items": [{"kind": "file"}]}))
        stored = json.loads((self.root / cosmos_observe.LAST_BIND_RELATIVE).read_text(encoding="utf-8"))
        self.assertEqual(stored["schema"], "cosmos.last-bind/1")

    def test_observe_does_not_write_memory_or_touch_the_index(self) -> None:
        (self.root / ".cosmos").mkdir()
        cosmos_memory.remember(self.root, "A fact.", kind="fact")
        before = (self.root / cosmos_memory.MEMORY_FILE).read_bytes()
        cosmos_observe.run(self.root)
        self.assertEqual((self.root / cosmos_memory.MEMORY_FILE).read_bytes(), before)
        self.assertFalse((self.root / ".cosmos" / "retrieval").exists())

    def test_observatory_includes_live_status_report_and_gate_events_and_escapes_html(self) -> None:
        import os
        from unittest import mock
        from tools import cosmos_events
        (self.root / ".cosmos").mkdir()
        (self.root / "docs").mkdir()
        (self.root / "docs" / "backlog.json").write_text(json.dumps({"items": [
            {"id": "F-001", "kind": "feature", "status": "done", "title": "Done"},
            {"id": "F-002", "kind": "feature", "status": "open", "title": "Next <script>alert(1)</script>"},
        ]}), encoding="utf-8")
        (self.root / "docs" / "handover.json").write_text(json.dumps({"duties": [
            {"id": "H-33", "duty": "Status reports", "backlog": "F-011", "status": "held"},
            {"id": "H-01", "duty": "Pick next task", "backlog": "F-013", "status": "handed_over"},
        ]}), encoding="utf-8")
        events_path = self.root / "events.jsonl"
        with mock.patch.dict(os.environ, {cosmos_events.ENV: str(events_path),
                                           "COSMOS_NEXT_HOME": str(self.root / "claims")}):
            cosmos_events.record("needs_approval", 41, "a" * 40, "needs owner approval: <script>x</script>")
            text, page = cosmos_observe.run(self.root)
        self.assertIsNotNone(page)
        rendered = page.read_text(encoding="utf-8")
        self.assertIn("Project &amp; gate status", rendered)
        self.assertIn("1 of 2 remain; 1 handed over", rendered)
        self.assertIn("F-002", rendered)
        self.assertIn("#41", rendered)
        self.assertIn("needs_approval", rendered)
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertNotIn("<script>x</script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("F-002", text)


if __name__ == "__main__":
    unittest.main()
