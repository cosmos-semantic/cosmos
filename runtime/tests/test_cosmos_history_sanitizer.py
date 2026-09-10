"""Unit tests for Cosmos Git History & Tree Sanitization Scanner (RP-02)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.cosmos_community_extractor import CommunityExtractor
from tools.cosmos_history_sanitizer import HistorySanitizer, main as sanitizer_main


class HistorySanitizerTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.extracted_repo = Path(self.tempdir.name) / "extracted_community"

    def tearDown(self):
        self.tempdir.cleanup()

    def test_clean_extracted_tree_passes(self):
        # Extract community tree
        extractor = CommunityExtractor()
        extractor.extract(self.extracted_repo, dry_run=False)

        # Scan with history sanitizer
        sanitizer = HistorySanitizer(self.extracted_repo)
        report = sanitizer.scan_tree()

        self.assertTrue(report.is_clean)
        self.assertEqual(len(report.findings), 0)

    def test_dirty_tree_fails_sanitization(self):
        dirty_dir = Path(self.tempdir.name) / "dirty_tree"
        dirty_dir.mkdir(parents=True, exist_ok=True)
        # Create a leaked enterprise file
        leaked_file = dirty_dir / "enterprise" / "audit" / "secret.ts"
        leaked_file.parent.mkdir(parents=True, exist_ok=True)
        leaked_file.write_text("// secret enterprise code", encoding="utf-8")

        sanitizer = HistorySanitizer(dirty_dir)
        report = sanitizer.scan_tree()

        self.assertFalse(report.is_clean)
        self.assertGreater(len(report.findings), 0)
        self.assertEqual(report.findings[0].category, "forbidden_path")


if __name__ == "__main__":
    unittest.main()
