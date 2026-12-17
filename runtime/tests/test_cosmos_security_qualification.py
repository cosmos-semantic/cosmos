from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.cosmos_security_qualification import (
    InternalSecurityQualifier,
    SecurityQualificationReport,
)


class CosmosSecurityQualificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-sec-qual-")
        self.repo_root = Path(self.temp_dir.name)
        self.qualifier = InternalSecurityQualifier(repo_root=self.repo_root)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_secrets_scanner_detects_leaks(self):
        # Create a clean file
        clean_file = self.repo_root / "clean.py"
        clean_file.write_text("class MyService:\n    pass\n", encoding="utf-8")

        res_clean = self.qualifier.scan_for_secrets()
        self.assertTrue(res_clean["passed"])
        self.assertEqual(res_clean["secrets_found"], 0)

        # Create a file with a hardcoded API key
        dirty_file = self.repo_root / "dirty.py"
        dirty_file.write_text('API_KEY = "my-secret-key-12345XYZ"\n', encoding="utf-8")

        res_dirty = self.qualifier.scan_for_secrets()
        self.assertFalse(res_dirty["passed"])
        self.assertEqual(res_dirty["secrets_found"], 1)
        self.assertEqual(res_dirty["findings"][0]["file"], "dirty.py")
        self.assertEqual(res_dirty["findings"][0]["line"], 1)

    def test_verify_auth_fail_closed(self):
        res = self.qualifier.verify_auth_fail_closed()
        self.assertTrue(res["passed"])
        self.assertIn("fail", res["reason"].lower() or "deny" in res["reason"].lower())

    def test_run_full_assessment(self):
        # Clean workspace
        (self.repo_root / "app.py").write_text("print('hello')", encoding="utf-8")
        report = self.qualifier.run_assessment()

        self.assertIsInstance(report, SecurityQualificationReport)
        self.assertTrue(report.secrets_scan_passed)
        self.assertTrue(report.fail_closed_verified)
        self.assertEqual(report.secrets_found_count, 0)
        self.assertEqual(report.evidence["provenance_type"], "internal-qualification")


if __name__ == "__main__":
    unittest.main()
