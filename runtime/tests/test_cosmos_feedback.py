"""Unit tests for Cosmos Developer Feedback and Bug Reporting Engine."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_feedback import FeedbackManager, main as feedback_main, scrub_text

try:  # unittest discover -s runtime/tests
    from _world_isolation import isolate_world
except ImportError:  # dotted / pytest import
    from runtime.tests._world_isolation import isolate_world


class CosmosFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        # addCleanup (not tearDown) so it runs after isolate_world's chdir is
        # undone; Windows cannot delete the current working directory.
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)

    def test_gather_scrubbed_diagnostics(self):
        mgr = FeedbackManager(self.root)
        diag = mgr.gather_scrubbed_diagnostics()
        self.assertIn("platform", diag)
        self.assertIn("python_version", diag)
        self.assertIn("os_name", diag)
        # Verify no local absolute paths leaked in platform string
        self.assertNotIn("C:\\", diag["platform"])
        self.assertNotIn("/home/", diag["platform"])

    def test_record_feedback_requires_consent(self):
        mgr = FeedbackManager(self.root)
        with self.assertRaises(PermissionError):
            mgr.record_feedback("Broken layout in studio", consent=False)

    def test_record_feedback_creates_report_and_repro_fixture(self):
        mgr = FeedbackManager(self.root)
        report = mgr.record_feedback(
            title="Studio port collision",
            description="Port 8766 already bound by another daemon",
            category="bug",
            severity="high",
            consent=True,
        )

        self.assertTrue(report.feedback_id.startswith("fbk:"))
        self.assertEqual(report.category, "bug")
        self.assertEqual(report.severity, "high")

        # Verify files created in .cosmos/feedback
        fb_dir = self.root / ".cosmos" / "feedback"
        self.assertTrue(fb_dir.is_dir())

        report_file = fb_dir / f"report_{report.feedback_id.replace(':', '_')}.json"
        self.assertTrue(report_file.is_file())
        data = json.loads(report_file.read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "Studio port collision")
        self.assertTrue(data["consent_granted"])

        # Repro candidate fixture for hygiene loop
        repro_file = fb_dir / f"repro_{report.feedback_id.replace(':', '_')}.json"
        self.assertTrue(repro_file.is_file())
        repro_data = json.loads(repro_file.read_text(encoding="utf-8"))
        self.assertEqual(repro_data["status"], "candidate_for_hygiene")
        self.assertEqual(repro_data["target_failure"], "Studio port collision")

    def test_cli_invocation_with_consent(self):
        # W1a.05: the CLI's FeedbackManager() writes under Path.cwd()/.cosmos.
        isolate_world(self, self.root, chdir=True)
        code = feedback_main(["CLI argument parsing glitch", "--category", "dx", "--severity", "low", "--yes", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(any((self.root / ".cosmos" / "feedback").glob("report_*.json")))

    def test_scrub_text_redacts_paths_and_secrets(self):
        sample = "Error at C:\\Users\\johndoe\\secret_project with key sk-12345678901234567890abc"
        cleaned = scrub_text(sample)
        self.assertNotIn("johndoe", cleaned)
        self.assertNotIn("sk-12345678901234567890abc", cleaned)
        self.assertIn("<USER_HOME>", cleaned)
        self.assertIn("[REDACTED_SECRET]", cleaned)

    def test_list_pending_fixtures(self):
        mgr = FeedbackManager(self.root)
        mgr.record_feedback("Issue 1", consent=True)
        mgr.record_feedback("Issue 2", consent=True)
        fixtures = mgr.list_pending_fixtures()
        self.assertEqual(len(fixtures), 2)



if __name__ == "__main__":
    unittest.main()
