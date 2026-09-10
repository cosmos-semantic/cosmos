"""Unit tests for Cosmos Community Extractor and Sanitization Engine (RP-01)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.cosmos_community_extractor import CommunityExtractor


class CosmosCommunityExtractorTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.dest = Path(self.tempdir.name) / "community_repo"

    def tearDown(self):
        self.tempdir.cleanup()

    def test_allowlist_filtering(self):
        extractor = CommunityExtractor()

        # Allowed files
        self.assertTrue(extractor.is_path_allowed("README.md"))
        self.assertTrue(extractor.is_path_allowed("AGENTS.md"))
        self.assertTrue(extractor.is_path_allowed("runtime/cosmos_runtime/intake.py"))
        self.assertTrue(extractor.is_path_allowed("tools/cosmos.py"))
        self.assertTrue(extractor.is_path_allowed("spec/ontology/SEMANTIC-GRAPH.md"))
        self.assertTrue(extractor.is_path_allowed("releases/cosmos-1.5/manifest.json"))

        # Strictly forbidden files
        self.assertFalse(extractor.is_path_allowed("enterprise/audit/package.json"))
        self.assertFalse(extractor.is_path_allowed("enterprise/execution/src/index.ts"))
        self.assertFalse(extractor.is_path_allowed("docs/audits/2026-09-09-LAUNCH-READY-AUDIT.md"))
        self.assertFalse(extractor.is_path_allowed("docs/operations/T6.4-GA-GATE-CHECKLIST.md"))
        self.assertFalse(extractor.is_path_allowed("docs/security/THREAT-MODEL.md"))
        self.assertFalse(extractor.is_path_allowed("tools/harness_staging_sync.py"))
        self.assertFalse(extractor.is_path_allowed("tools/cosmos_community_extractor.py"))

    def test_extraction_end_to_end(self):
        extractor = CommunityExtractor()
        report = extractor.extract(self.dest, dry_run=False)

        self.assertTrue(report.verified_clean)
        self.assertEqual(len(report.violations), 0)
        self.assertGreater(report.total_files_copied, 200)
        self.assertTrue(report.license_written)
        self.assertTrue(report.pyproject_written)

        # Verify Apache 2.0 LICENSE
        license_path = self.dest / "LICENSE"
        self.assertTrue(license_path.is_file())
        self.assertIn("Apache License", license_path.read_text(encoding="utf-8"))

        # Verify pyproject.toml
        pyproject_path = self.dest / "pyproject.toml"
        self.assertTrue(pyproject_path.is_file())
        pyproject_text = pyproject_path.read_text(encoding="utf-8")
        self.assertIn('name = "cosmos-platform"', pyproject_text)
        self.assertIn('license = { text = "Apache-2.0" }', pyproject_text)

        # Verify no enterprise directory exists
        self.assertFalse((self.dest / "enterprise").exists())
        self.assertFalse((self.dest / "docs" / "audits").exists())
        self.assertFalse((self.dest / "docs" / "security").exists())


if __name__ == "__main__":
    unittest.main()
