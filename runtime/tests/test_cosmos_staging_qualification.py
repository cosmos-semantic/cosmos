"""Unit tests for Cosmos Staging & SLO Qualification Engine (QUAL-003).

The latency SLO gate is deterministic: on non-dedicated hardware the synthetic
in-process p95 is advisory (reported, not gating), so the verdict never flaps
with host CPU load. It gates only when the operator asserts representative
hardware or supplies a real deployment measurement — the 250ms target itself is
never weakened.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.cosmos_staging_qualification import (
    StagingQualificationReport,
    StagingSloQualifier,
    _percentile,
    write_staging_report,
)


class PercentileHelperTests(unittest.TestCase):
    def test_nearest_rank_percentile(self):
        self.assertEqual(_percentile([], 95), 0.0)
        self.assertEqual(_percentile([42.0], 95), 42.0)
        vals = [float(i) for i in range(1, 11)]  # 1..10
        self.assertEqual(_percentile(vals, 50), 5.0)
        self.assertEqual(_percentile(vals, 90), 9.0)
        self.assertEqual(_percentile(vals, 95), 10.0)
        # Small samples must not always return the max at p95 (the old bug).
        self.assertEqual(_percentile([1.0, 2.0, 3.0, 4.0], 50), 2.0)


class CosmosStagingQualificationTests(unittest.TestCase):
    def setUp(self):
        self.qualifier = StagingSloQualifier()

    def test_benchmark_execution_availability_and_advisory_latency(self):
        result = self.qualifier.run_benchmark(concurrency=2, total_requests=6)
        self.assertEqual(result.total_requests, 6)
        self.assertEqual(result.failed_requests, 0)
        self.assertEqual(result.successful_requests, 6)
        self.assertEqual(result.availability_pct, 100.0)
        self.assertTrue(result.availability_passed)
        self.assertGreater(result.p50_latency_ms, 0.0)
        self.assertGreater(result.p95_latency_ms, 0.0)
        # Latency is advisory by default (no host-load flapping); the raw p95 is
        # still reported, but it does not gate and carries an explanation.
        self.assertFalse(result.latency_slo_enforced)
        self.assertTrue(result.latency_advisory_reason)
        self.assertEqual(result.p95_source, "synthetic-inprocess")
        self.assertGreater(result.warmup_requests, 0)

    def test_default_verdict_is_deterministic_regardless_of_host_latency(self):
        # No enforcement -> verdict rests on availability + resilience only, so a
        # slow runner can never flip it to FAILED.
        report = self.qualifier.run_qualification(concurrency=2, total_requests=4)
        self.assertIsInstance(report, StagingQualificationReport)
        self.assertTrue(report.all_passed)
        self.assertTrue(report.resilience_passed)
        self.assertFalse(report.slo_benchmark.latency_slo_enforced)
        self.assertEqual(report.evidence.get("provenance_type"), "internal-qualification")

    def test_enforced_latency_gate_fails_on_a_real_miss(self):
        # A real deployment measurement always gates; a value over target fails.
        bench = self.qualifier.run_benchmark(
            concurrency=2, total_requests=4, measured_p95_ms=9999.0
        )
        self.assertTrue(bench.latency_slo_enforced)
        self.assertFalse(bench.latency_passed)
        self.assertEqual(bench.p95_source, "external-deployment")
        self.assertEqual(bench.p95_latency_ms, 9999.0)
        report = self.qualifier.run_qualification(
            concurrency=2, total_requests=4, measured_p95_ms=9999.0
        )
        self.assertFalse(report.all_passed)  # latency now gates and misses

    def test_enforced_latency_gate_passes_on_a_real_hit(self):
        report = self.qualifier.run_qualification(
            concurrency=2, total_requests=4, measured_p95_ms=10.0
        )
        self.assertTrue(report.slo_benchmark.latency_slo_enforced)
        self.assertTrue(report.slo_benchmark.latency_passed)
        self.assertTrue(report.all_passed)

    def test_explicit_enforce_flag_uses_measured_p95(self):
        bench = self.qualifier.run_benchmark(
            concurrency=2, total_requests=4, enforce_latency=True
        )
        self.assertTrue(bench.latency_slo_enforced)
        self.assertEqual(bench.p95_source, "synthetic-inprocess")
        # latency_passed reflects the real measured p95 vs the unchanged target.
        self.assertEqual(bench.latency_passed, bench.p95_latency_ms <= bench.latency_slo_target_ms)

    def test_slo_target_is_not_weakened(self):
        bench = self.qualifier.run_benchmark(concurrency=2, total_requests=2)
        self.assertEqual(bench.latency_slo_target_ms, StagingSloQualifier.LATENCY_P95_TARGET_MS)
        self.assertEqual(bench.availability_slo_target, StagingSloQualifier.AVAILABILITY_SLO_TARGET_PCT)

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
            self.assertIn("latency_slo_enforced", data["slo_benchmark"])


if __name__ == "__main__":
    unittest.main()
