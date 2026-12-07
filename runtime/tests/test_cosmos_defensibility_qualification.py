"""Unit tests for the Enterprise Defensibility Qualification Suite (QUAL-002 / Track DEF).

Each track is checked against the actual backing module's real behavior, not
a description of intended behavior: Track 2 against tools.cosmos_binding's
real return shape, Track 3 against tools.cosmos_override_gate's real replay
defense, Track 5 against genuinely computed (not asserted) metrics. See the
module docstring in tools/cosmos_defensibility_qualification.py for why the
snapshot's original Track 2/3/5 checks were defective (fabricated or
mismatched against main) and had to be rewritten rather than imported as-is.
"""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.cosmos_defensibility_qualification import (
    EnterpriseDefensibilityQualifier,
    EnterpriseDefensibilityReport,
    run_cli,
    write_defensibility_package,
)

try:  # unittest discover -s runtime/tests
    from _world_isolation import isolate_world, replace_defaults
except ImportError:  # dotted / pytest import
    from runtime.tests._world_isolation import isolate_world, replace_defaults

REPO_ROOT = Path(__file__).resolve().parents[2]


class DefensibilityQualifierTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cosmos-defensibility-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        isolate_world(self, self.root)
        replace_defaults(self, EnterpriseDefensibilityQualifier.__init__, (self.root,))
        self.qualifier = EnterpriseDefensibilityQualifier(self.root)

    def test_track_1_sandbox_probes_pass(self):
        results = self.qualifier.audit_track_1_sandbox()
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].passed)
        self.assertEqual(results[0].check_id, "DEF-T1-PROBES")

    def test_track_2_mcp_binds_against_real_return_shape(self):
        results = self.qualifier.audit_track_2_mcp()
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertTrue(result.passed, result.details)
        self.assertGreaterEqual(result.metrics["tools_registered"], 8)

    def test_track_3_override_gate_replay_defense_is_real(self):
        results = self.qualifier.audit_track_3_override_gate()
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertTrue(result.passed, result.details)
        self.assertTrue(result.metrics["bound_ok"])
        self.assertTrue(result.metrics["replay_rejected"])
        self.assertTrue(result.metrics["garbage_rejected"])

    def test_track_4_scale_concurrency(self):
        results = self.qualifier.audit_track_4_scale()
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].passed)
        self.assertEqual(results[0].metrics["records_committed"], 50)

    def test_track_5_visibility_reports_computed_not_fabricated_metrics(self):
        results = self.qualifier.audit_track_5_visibility()
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertTrue(result.passed, result.details)
        # An empty scratch World has no graph yet: ground_truth_nodes must be
        # the real (zero) count, never a hardcoded "looks healthy" constant.
        self.assertEqual(result.metrics["ground_truth_nodes"], 0)

    def test_run_qualification_produces_full_report(self):
        report = self.qualifier.run_qualification()
        self.assertIsInstance(report, EnterpriseDefensibilityReport)
        self.assertEqual(report.total_checks, 5)
        self.assertTrue(report.all_passed, [c.details for c in report.checks if not c.passed])
        self.assertEqual(report.overall_verdict, "ENTERPRISE QUALIFIED")
        self.assertIn("epistemic_moat", report.defensibility_summary)

    def test_write_defensibility_package_round_trips(self):
        report = self.qualifier.run_qualification()
        out = self.root / "custom-report.json"
        target = write_defensibility_package(report, out)
        self.assertEqual(target, out)
        loaded = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(loaded["overall_verdict"], report.overall_verdict)
        self.assertEqual(len(loaded["checks"]), 5)


class DefensibilityQualifierCliTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cosmos-defensibility-cli-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        isolate_world(self, self.root)
        replace_defaults(self, EnterpriseDefensibilityQualifier.__init__, (self.root,))

    def test_cli_json_output_is_well_formed(self):
        out = self.root / "cli-report.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = run_cli(["--json", "--output", str(out)])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["overall_verdict"], "ENTERPRISE QUALIFIED")
        self.assertTrue(out.is_file())

    def test_cli_text_output_lists_every_track(self):
        out = self.root / "cli-report-text.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = run_cli(["--output", str(out)])
        self.assertEqual(code, 0)
        text = buf.getvalue()
        for track_name in (
            "Track 1: Sandbox Hardening",
            "Track 2: Governed MCP Mutations",
            "Track 3: Operator Override Gate",
            "Track 4: Durability & Concurrency",
            "Track 5: Defensibility Visibility",
        ):
            self.assertIn(track_name, text)


if __name__ == "__main__":
    unittest.main()
