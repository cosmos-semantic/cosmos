"""Unit tests for Cosmos Staging & SLO Qualification Engine (QUAL-003)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.cosmos_staging_qualification import (
    StagingQualificationReport,
    StagingSloQualifier,
    write_staging_report,
)


class CosmosStagingQualificationTests(unittest.TestCase):
    def setUp(self):
        self.qualifier = StagingSloQualifier()

    def test_benchmark_execution(self):
        result = self.qualifier.run_benchmark(concurrency=2, total_requests=6)
        self.assertEqual(result.total_requests, 6)
        self.assertEqual(result.failed_requests, 0)
        self.assertEqual(result.successful_requests, 6)
        self.assertEqual(result.availability_pct, 100.0)
        self.assertTrue(result.availability_passed)
        self.assertGreater(result.p50_latency_ms, 0.0)
        self.assertGreater(result.p95_latency_ms, 0.0)
        self.assertTrue(result.latency_passed)

    def test_run_qualification(self):
        report = self.qualifier.run_qualification(concurrency=2, total_requests=4)
        self.assertIsInstance(report, StagingQualificationReport)
        self.assertTrue(report.all_passed)
        self.assertTrue(report.resilience_passed)
        self.assertEqual(report.evidence.get("provenance_type"), "internal-qualification")

    def test_write_staging_report(self):
        report = self.qualifier.run_qualification(concurrency=2, total_requests=2)
        with TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "staging_report.json"
            written = write_staging_report(report, out_file)
            self.assertTrue(written.exists())
            data = json.loads(written.read_text(encoding="utf-8"))
            self.assertEqual(data["run_id"], report.run_id)
            self.assertTrue(data["all_passed"])
            self.assertIn("slo_benchmark", data)


if __name__ == "__main__":
    unittest.main()
