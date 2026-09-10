"""Unit tests for Cosmos Community Publication Gate Runner (RP-06)."""

from __future__ import annotations

import unittest
from tools.cosmos_publication_gate import run_publication_gate, main as gate_main


class PublicationGateTests(unittest.TestCase):
    def test_publication_gate_passes(self):
        report = run_publication_gate()
        self.assertTrue(report.all_passed)
        self.assertEqual(report.failed_checks, 0)
        self.assertGreaterEqual(report.passed_checks, 6)

    def test_cli_runner_json(self):
        code = gate_main(["--json"])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
