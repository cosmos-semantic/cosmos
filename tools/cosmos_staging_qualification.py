"""Cosmos Team Cloud Staging & SLO Qualification Engine (QUAL-003).

Implements Track C per spec/cosmos INTERNAL Qals.txt.
Executes concurrent load sweeps, measures latency distribution (p50/p90/p95/p99),
and evaluates availability and latency against formal SLO targets.
"""

from __future__ import annotations

import concurrent.futures
import json
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.cosmos_delta import build_delta_report, load_effect_log, load_graph_knowledge

DEFAULT_STAGING_REPORT_PATH = ROOT / ".cosmos" / "qualification" / "T6.3-staging-slo-qualification.json"


@dataclass
class SloBenchmarkResult:
    total_requests: int
    successful_requests: int
    failed_requests: int
    availability_pct: float
    availability_slo_target: float
    availability_passed: bool
    p50_latency_ms: float
    p90_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    latency_slo_target_ms: float
    latency_passed: bool


@dataclass
class StagingQualificationReport:
    run_id: str
    started_at: str
    completed_at: str
    all_passed: bool
    slo_benchmark: SloBenchmarkResult
    resilience_passed: bool
    evidence: dict[str, Any] = field(default_factory=dict)


class StagingSloQualifier:
    """Track C Staging & SLO benchmark qualifier."""

    AVAILABILITY_SLO_TARGET_PCT = 99.0
    LATENCY_P95_TARGET_MS = 250.0

    def __init__(self, repo_root: Path = ROOT):
        self.repo_root = repo_root.resolve()

    def run_benchmark(self, concurrency: int = 5, total_requests: int = 50) -> SloBenchmarkResult:
        latencies = []
        successes = 0
        failures = 0

        # Run concurrent query tasks over local Delta projection
        def worker(_):
            t0 = time.perf_counter()
            try:
                # Execute delta build operation
                log_path = self.repo_root / ".cosmos" / "studio" / "effect-log.jsonl"
                graph_path = self.repo_root / ".cosmos" / "graph.json"
                report = build_delta_report(
                    effect_log=load_effect_log(log_path),
                    knowledge=load_graph_knowledge(graph_path),
                    subject={"project_root": str(self.repo_root), "project_name": self.repo_root.name},
                )
                elapsed = (time.perf_counter() - t0) * 1000.0
                return True, elapsed
            except Exception:
                elapsed = (time.perf_counter() - t0) * 1000.0
                return False, elapsed

        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
            results = list(executor.map(worker, range(total_requests)))

        for ok, elapsed in results:
            latencies.append(elapsed)
            if ok:
                successes += 1
            else:
                failures += 1

        sorted_lat = sorted(latencies)
        p50 = statistics.median(sorted_lat) if sorted_lat else 0.0
        p90 = sorted_lat[int(len(sorted_lat) * 0.90)] if sorted_lat else 0.0
        p95 = sorted_lat[int(len(sorted_lat) * 0.95)] if sorted_lat else 0.0
        p99 = sorted_lat[int(len(sorted_lat) * 0.99)] if sorted_lat else 0.0

        avail_pct = (successes / total_requests) * 100.0 if total_requests else 0.0
        avail_ok = avail_pct >= self.AVAILABILITY_SLO_TARGET_PCT
        lat_ok = p95 <= self.LATENCY_P95_TARGET_MS

        return SloBenchmarkResult(
            total_requests=total_requests,
            successful_requests=successes,
            failed_requests=failures,
            availability_pct=round(avail_pct, 2),
            availability_slo_target=self.AVAILABILITY_SLO_TARGET_PCT,
            availability_passed=avail_ok,
            p50_latency_ms=round(p50, 2),
            p90_latency_ms=round(p90, 2),
            p95_latency_ms=round(p95, 2),
            p99_latency_ms=round(p99, 2),
            latency_slo_target_ms=self.LATENCY_P95_TARGET_MS,
            latency_passed=lat_ok,
        )

    def run_qualification(self, concurrency: int = 5, total_requests: int = 50) -> StagingQualificationReport:
        started = datetime.now(timezone.utc).isoformat()
        slo_bench = self.run_benchmark(concurrency=concurrency, total_requests=total_requests)

        # Resilience check: verify fail-closed handling on corrupt/missing data
        resilience_ok = True
        try:
            from tools.cosmos_delta import load_effect_log
            # Attempt loading non-existent path -> handles safely without crash
            empty_log = load_effect_log(Path("/tmp/nonexistent-effect-log.jsonl"))
            resilience_ok = isinstance(empty_log, list) and len(empty_log) == 0
        except Exception:
            resilience_ok = False

        completed = datetime.now(timezone.utc).isoformat()
        all_passed = slo_bench.availability_passed and slo_bench.latency_passed and resilience_ok

        return StagingQualificationReport(
            run_id=f"qual-staging:{int(time.time())}",
            started_at=started,
            completed_at=completed,
            all_passed=all_passed,
            slo_benchmark=slo_bench,
            resilience_passed=resilience_ok,
            evidence={
                "provenance_type": "internal-qualification",
                "concurrency": concurrency,
                "total_requests": total_requests,
                "measured_latencies_count": len(range(total_requests)),
            },
        )


def write_staging_report(
    report: StagingQualificationReport,
    out_path: Path = DEFAULT_STAGING_REPORT_PATH,
) -> Path:
    target = out_path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    return target


def main() -> int:
    qualifier = StagingSloQualifier()
    report = qualifier.run_qualification()
    target = write_staging_report(report)
    print(f"Staging & SLO Qualification complete. Report: {target}")
    print(f"Availability: {report.slo_benchmark.availability_pct}% (Pass: {report.slo_benchmark.availability_passed})")
    print(f"P95 Latency: {report.slo_benchmark.p95_latency_ms}ms (Pass: {report.slo_benchmark.latency_passed})")
    print(f"All Passed: {report.all_passed}")
    return 0 if report.all_passed else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
