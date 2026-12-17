"""Unit tests for Cosmos Internal Qualification Suite Runner (QUAL-005)."""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.cosmos_qualification import (
    CosmosInternalQualificationReport,
    CosmosInternalQualifier,
    run_qualify_cli,
    write_qualification_report,
)

try:  # unittest discover -s runtime/tests
    from _world_isolation import isolate_world, replace_defaults
except ImportError:  # dotted / pytest import
    from runtime.tests._world_isolation import isolate_world, replace_defaults

REPO_ROOT = Path(__file__).resolve().parents[2]


class CosmosQualificationSuiteTests(unittest.TestCase):
    def setUp(self):
        # W1a.05: the tracks write pilot/staging/signing reports, remediation
        # logs, and effect-log events. Run every track against a temporary
        # project root (with the release manifest the signing track reads)
        # and redirect the module-default report paths into it.
        tmp = TemporaryDirectory(prefix="cosmos-qualification-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        manifest = REPO_ROOT / "releases" / "cosmos-1.5" / "manifest.json"
        if manifest.is_file():
            target = self.root / "releases" / "cosmos-1.5" / "manifest.json"
            target.parent.mkdir(parents=True)
            target.write_bytes(manifest.read_bytes())
        isolate_world(self, self.root)
        # run_qualify_cli() constructs CosmosInternalQualifier() itself.
        replace_defaults(self, CosmosInternalQualifier.__init__, (self.root,))
        self.qualifier = CosmosInternalQualifier()

    def test_run_track_b(self):
        result = self.qualifier.run_track_b()
        self.assertTrue(result.passed)
        self.assertEqual(result.track_id, "track-b")
        self.assertIn("Simulated 5 turns", result.summary)

    def test_run_track_c_fast(self):
        result = self.qualifier.run_track_c(fast=True)
        self.assertTrue(result.passed)
        self.assertEqual(result.track_id, "track-c")
        self.assertIn("Availability: 100.0%", result.summary)

    def test_run_track_d(self):
        result = self.qualifier.run_track_d()
        self.assertTrue(result.passed)
        self.assertEqual(result.track_id, "track-d")
        self.assertTrue(any(algo in result.summary for algo in ("Ed25519", "HMAC-SHA256")))

    def test_run_all_subset(self):
        report = self.qualifier.run_all(tracks=["b", "d"])
        self.assertIsInstance(report, CosmosInternalQualificationReport)
        self.assertTrue(report.all_passed)
        self.assertEqual(report.overall_verdict, "QUALIFIED")
        self.assertIn("track_b_pilot", report.tracks)
        self.assertIn("track_d_signing", report.tracks)
        self.assertNotIn("track_a_security", report.tracks)

    def test_write_qualification_report(self):
        report = self.qualifier.run_all(tracks=["b"])
        with TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "summary.json"
            target = write_qualification_report(report, out_file)
            self.assertTrue(target.is_file())
            data = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(data["overall_verdict"], "QUALIFIED")
            self.assertIn("track_b_pilot", data["tracks"])

    def test_run_qualify_cli(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = run_qualify_cli(["--track", "pilot", "--json"])
        self.assertEqual(rc, 0)
        output = json.loads(out.getvalue())
        self.assertEqual(output["overall_verdict"], "QUALIFIED")
        self.assertIn("track_b_pilot", output["tracks"])


if __name__ == "__main__":
    unittest.main()
