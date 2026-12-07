"""Tests for the tracker kernel-status renderer (Wave 2, Gap 4, W0.5.15 first
slice): a mechanically-generated block replacing one delimited region of the
tracker doc, sourced from the obligation ledger and branch audit -- both
reused unmodified, no new verification logic here.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools import cosmos_obligations as obl
from tools import cosmos_tracker_render as render


class RenderTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-tracker-render-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.write(
            str(obl.SOURCES_RELATIVE),
            '{"schema": "%s", "sources": [{"namespace": "PROGRAM", "path": "docs/TRACKER.md", "extractors": ["checkbox"]}]}'
            % obl.SOURCES_SCHEMA,
        )
        self.write("docs/TRACKER.md", "- [x] T1 done thing\n- [ ] T2 open thing\n")
        obl.sync(self.root)

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class RenderStatusBlockTests(RenderTestBase):
    def test_includes_obligation_counts_and_branch_audit_line(self):
        block = render.render_status_block(self.root, do_fetch=False)
        self.assertIn("2 total", block)
        self.assertIn("1 open", block)
        self.assertIn("1 claimed done but uncertified", block)
        self.assertIn("Branch audit:", block)  # no .git dir here -> "unavailable"


class TrackerFileUpdateTests(RenderTestBase):
    def tracker_path(self) -> Path:
        return self.write(
            "docs/TRACKER.md",
            "# Tracker\n\n"
            "Some hand-authored prose above.\n\n"
            f"{render.BLOCK_BEGIN}\nold placeholder content\n{render.BLOCK_END}\n\n"
            "- [x] T1 done thing\n- [ ] T2 open thing\n"
            "More hand-authored prose below, never touched.\n",
        )

    def test_update_replaces_only_the_delimited_block(self):
        path = self.tracker_path()
        result = render.update_tracker(self.root, do_fetch=False, tracker_path=path)
        self.assertTrue(result["changed"])
        text = path.read_text(encoding="utf-8")
        self.assertIn("Some hand-authored prose above.", text)
        self.assertIn("More hand-authored prose below, never touched.", text)
        self.assertNotIn("old placeholder content", text)
        self.assertIn("2 total", text)

    def test_update_is_idempotent_second_run_reports_unchanged(self):
        path = self.tracker_path()
        render.update_tracker(self.root, do_fetch=False, tracker_path=path)
        second = render.update_tracker(self.root, do_fetch=False, tracker_path=path)
        self.assertFalse(second["changed"])

    def test_check_reports_stale_then_current_after_update(self):
        path = self.tracker_path()
        before = render.check_tracker(self.root, do_fetch=False, tracker_path=path)
        self.assertTrue(before["stale"])
        render.update_tracker(self.root, do_fetch=False, tracker_path=path)
        after = render.check_tracker(self.root, do_fetch=False, tracker_path=path)
        self.assertFalse(after["stale"])

    def test_missing_markers_raises_rather_than_silently_appending(self):
        path = self.write("docs/TRACKER.md", "# Tracker\n\nNo markers here.\n")
        with self.assertRaises(render.TrackerRenderError):
            render.update_tracker(self.root, do_fetch=False, tracker_path=path)

    def test_duplicate_markers_raises(self):
        path = self.write(
            "docs/TRACKER.md",
            f"{render.BLOCK_BEGIN}\na\n{render.BLOCK_END}\n\n{render.BLOCK_BEGIN}\nb\n{render.BLOCK_END}\n",
        )
        with self.assertRaises(render.TrackerRenderError):
            render.update_tracker(self.root, do_fetch=False, tracker_path=path)


if __name__ == "__main__":
    unittest.main()
