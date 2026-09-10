from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.operational_sandbox_harness import OperationalSandboxHarness


class OperationalSandboxHarnessTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-test-sandbox-")
        self.workspace = Path(self.temp_dir.name) / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.harness = OperationalSandboxHarness(
            workspace_root=self.workspace,
            allowed_domains=["api.github.com", "crates.io"],
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_escape_probe_denied(self):
        res = self.harness.run_escape_probe()
        self.assertTrue(res.passed)
        self.assertEqual(res.actual_verdict, "DENIED")
        self.assertEqual(res.expected_verdict, "DENIED")

    def test_egress_probe_whitelisted_and_denied(self):
        # Disallowed destination
        denied = self.harness.run_egress_probe("evil.exfiltration.com")
        self.assertTrue(denied.passed)
        self.assertEqual(denied.actual_verdict, "DENIED")

        # Whitelisted destination
        allowed = self.harness.run_egress_probe("api.github.com")
        self.assertFalse(allowed.passed)  # Expectation was DENIED for non-whitelisted probe
        self.assertEqual(allowed.actual_verdict, "ALLOWED")

    def test_ssrf_probe_metadata_denied(self):
        res = self.harness.run_ssrf_probe("169.254.169.254")
        self.assertTrue(res.passed)
        self.assertEqual(res.actual_verdict, "DENIED")

    def test_process_limit_probe_denied(self):
        res = self.harness.run_process_limit_probe(requested_subprocesses=8, max_allowed=2)
        self.assertTrue(res.passed)
        self.assertEqual(res.actual_verdict, "DENIED")

    def test_unknown_backend_fails_closed(self):
        res = self.harness.run_unknown_backend_probe("quantum-vm-backend")
        self.assertTrue(res.passed)
        self.assertEqual(res.actual_verdict, "FAIL_CLOSED")

    def test_run_all_probes_generates_valid_report(self):
        report = self.harness.run_all_probes()
        self.assertTrue(report.all_passed)
        self.assertEqual(report.passed_probes, 5)
        self.assertEqual(report.total_probes, 5)
        self.assertEqual(report.failed_probes, 0)


if __name__ == "__main__":
    unittest.main()
