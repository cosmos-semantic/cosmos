"""Cosmos Unified Internal Qualification Suite Harness (QUAL-005).

Orchestrates all four internal qualification tracks:
- Track A (QUAL-001): Internal Security Qualification (tools/cosmos_security_qualification.py)
- Track B (QUAL-002): Synthetic Design Partner Pilot (tools/cosmos_synthetic_pilot.py)
- Track C (QUAL-003): Team Cloud Staging & SLO Benchmark (tools/cosmos_staging_qualification.py)
- Track D (QUAL-004): Release Signing Cryptographic Rehearsal (tools/sign_release_archive.py)

Emits unified qualification report and gates release readiness.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_QUALIFICATION_SUMMARY_PATH = ROOT / ".cosmos" / "qualification" / "T6.x-internal-qualification-summary.json"


@dataclass
class TrackResult:
    track_id: str
    track_name: str
    passed: bool
    duration_ms: float
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class CosmosInternalQualificationReport:
    run_id: str
    started_at: str
    completed_at: str
    overall_verdict: str  # "QUALIFIED" | "FAILED"
    all_passed: bool
    tracks: dict[str, TrackResult]
    evidence: dict[str, Any] = field(default_factory=dict)


class CosmosInternalQualifier:
    """Orchestrator for the four internal qualification tracks."""

    def __init__(self, repo_root: Path = ROOT):
        self.repo_root = repo_root.resolve()

    def run_track_a(self) -> TrackResult:
        from tools.cosmos_security_qualification import SecurityQualifier, write_security_report
        t0 = time.perf_counter()
        try:
            qualifier = SecurityQualifier(repo_root=self.repo_root)
            report = qualifier.run_qualification()
            _ = write_security_report(report)
            dur = (time.perf_counter() - t0) * 1000.0
            return TrackResult(
                track_id="track-a",
                track_name="Internal Security Qualification",
                passed=report.all_passed,
                duration_ms=round(dur, 2),
                summary=(
                    f"Sandbox probes: {'PASS' if report.sandbox_probes_passed else 'FAIL'}, "
                    f"Secrets scan: {'PASS' if report.secrets_scan_passed else 'FAIL'} ({report.secrets_found_count} detected), "
                    f"Fail-closed auth: {'PASS' if report.fail_closed_verified else 'FAIL'}."
                ),
                details={
                    "sandbox_probes_passed": report.sandbox_probes_passed,
                    "secrets_scan_passed": report.secrets_scan_passed,
                    "fail_closed_verified": report.fail_closed_verified,
                    "secrets_found_count": report.secrets_found_count,
                    "all_passed": report.all_passed,
                },
            )
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000.0
            return TrackResult(
                track_id="track-a",
                track_name="Internal Security Qualification",
                passed=False,
                duration_ms=round(dur, 2),
                summary=f"Track execution failed with exception: {exc}",
                details={"error": str(exc)},
            )

    def run_track_b(self) -> TrackResult:
        from tools.cosmos_synthetic_pilot import SyntheticPilotQualifier, write_pilot_report
        t0 = time.perf_counter()
        try:
            qualifier = SyntheticPilotQualifier(project_root=self.repo_root)
            report = qualifier.run_simulated_session()
            _ = write_pilot_report(report)
            dur = (time.perf_counter() - t0) * 1000.0
            return TrackResult(
                track_id="track-b",
                track_name="Synthetic Design Partner Pilot",
                passed=report.all_passed,
                duration_ms=round(dur, 2),
                summary=(
                    f"Simulated {report.total_turns} turns; {report.blockers_intercepted} blockers intercepted, "
                    f"{report.claims_rejected} claims rejected, {report.unauthorized_effects_denied} rogue effects denied."
                ),
                details={
                    "total_turns": report.total_turns,
                    "blockers_intercepted": report.blockers_intercepted,
                    "claims_rejected": report.claims_rejected,
                    "unauthorized_effects_denied": report.unauthorized_effects_denied,
                },
            )
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000.0
            return TrackResult(
                track_id="track-b",
                track_name="Synthetic Design Partner Pilot",
                passed=False,
                duration_ms=round(dur, 2),
                summary=f"Track execution failed with exception: {exc}",
                details={"error": str(exc)},
            )

    def run_track_c(self, fast: bool = False) -> TrackResult:
        from tools.cosmos_staging_qualification import StagingSloQualifier, write_staging_report
        t0 = time.perf_counter()
        try:
            qualifier = StagingSloQualifier(repo_root=self.repo_root)
            req_count = 10 if fast else 50
            report = qualifier.run_qualification(concurrency=5, total_requests=req_count)
            _ = write_staging_report(report)
            dur = (time.perf_counter() - t0) * 1000.0
            return TrackResult(
                track_id="track-c",
                track_name="Team Cloud Staging & SLO Qualification",
                passed=report.all_passed,
                duration_ms=round(dur, 2),
                summary=(
                    f"Availability: {report.slo_benchmark.availability_pct}% (target >= {report.slo_benchmark.availability_slo_target}%), "
                    f"P95 Latency: {report.slo_benchmark.p95_latency_ms}ms (target <= {report.slo_benchmark.latency_slo_target_ms}ms, "
                    f"{'enforced' if report.slo_benchmark.latency_slo_enforced else 'advisory on non-dedicated hardware'}), "
                    f"Resilience: {'PASS' if report.resilience_passed else 'FAIL'}."
                ),
                details=asdict(report.slo_benchmark),
            )
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000.0
            return TrackResult(
                track_id="track-c",
                track_name="Team Cloud Staging & SLO Qualification",
                passed=False,
                duration_ms=round(dur, 2),
                summary=f"Track execution failed with exception: {exc}",
                details={"error": str(exc)},
            )

    def run_track_d(self) -> TrackResult:
        from tools.sign_release_archive import SigningRehearsal, write_signing_report
        t0 = time.perf_counter()
        try:
            rehearsal = SigningRehearsal(repo_root=self.repo_root)
            report = rehearsal.run_rehearsal()
            _ = write_signing_report(report)
            dur = (time.perf_counter() - t0) * 1000.0
            return TrackResult(
                track_id="track-d",
                track_name="Release Signing Rehearsal",
                passed=report.all_passed,
                duration_ms=round(dur, 2),
                summary=(
                    f"Algorithm: {report.algorithm}, Fingerprint: {report.public_key_fingerprint}, "
                    f"KeyGen: {report.key_generation_passed}, SigGen: {report.signature_generation_passed}, "
                    f"SigVer: {report.signature_verification_passed}, TamperDetect: {report.tamper_detection_passed}."
                ),
                details=asdict(report),
            )
        except Exception as exc:
            dur = (time.perf_counter() - t0) * 1000.0
            return TrackResult(
                track_id="track-d",
                track_name="Release Signing Rehearsal",
                passed=False,
                duration_ms=round(dur, 2),
                summary=f"Track execution failed with exception: {exc}",
                details={"error": str(exc)},
            )

    def run_all(
        self,
        tracks: list[str] | None = None,
        fast: bool = False,
    ) -> CosmosInternalQualificationReport:
        started = datetime.now(timezone.utc).isoformat()
        active_tracks = tracks or ["a", "b", "c", "d"]
        results: dict[str, TrackResult] = {}

        track_map = {
            "a": ("track_a_security", self.run_track_a),
            "b": ("track_b_pilot", self.run_track_b),
            "c": ("track_c_staging", lambda: self.run_track_c(fast=fast)),
            "d": ("track_d_signing", self.run_track_d),
        }

        for key, (name, fn) in track_map.items():
            if key in active_tracks:
                results[name] = fn()

        completed = datetime.now(timezone.utc).isoformat()
        all_passed = len(results) > 0 and all(tr.passed for tr in results.values())
        verdict = "QUALIFIED" if all_passed else "FAILED"

        return CosmosInternalQualificationReport(
            run_id=f"qual-summary:{int(time.time())}",
            started_at=started,
            completed_at=completed,
            overall_verdict=verdict,
            all_passed=all_passed,
            tracks=results,
            evidence={
                "tracks_executed": list(results.keys()),
                "standard": "QUAL-001 through QUAL-005 Internal Qualification Suite",
            },
        )



def write_qualification_report(
    report: CosmosInternalQualificationReport,
    out_path: Path = DEFAULT_QUALIFICATION_SUMMARY_PATH,
) -> Path:
    target = out_path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    return target


def run_qualify_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos Internal Qualification Suite Runner (QUAL-005)")
    parser.add_argument(
        "--track",
        choices=["all", "a", "b", "c", "d", "security", "pilot", "staging", "signing"],
        default="all",
        help="Specific qualification track to run (default: all)",
    )
    parser.add_argument("--json", action="store_true", help="Print report as JSON to stdout")
    parser.add_argument("--fast", action="store_true", help="Fast mode for staging benchmark (reduced iterations)")
    parser.add_argument("--output", type=Path, default=DEFAULT_QUALIFICATION_SUMMARY_PATH, help="Path to write report")
    args = parser.parse_args(argv)

    track_selection = {
        "all": ["a", "b", "c", "d"],
        "a": ["a"],
        "security": ["a"],
        "b": ["b"],
        "pilot": ["b"],
        "c": ["c"],
        "staging": ["c"],
        "d": ["d"],
        "signing": ["d"],
    }.get(args.track, ["a", "b", "c", "d"])

    qualifier = CosmosInternalQualifier()
    report = qualifier.run_all(tracks=track_selection, fast=args.fast)
    target = write_qualification_report(report, args.output)

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print("=" * 70)
        print(f"COSMOS INTERNAL QUALIFICATION SUITE REPORT: [{report.overall_verdict}]")
        print(f"Run ID:    {report.run_id}")
        print(f"Report:    {target}")
        print("=" * 70)
        for name, res in report.tracks.items():
            tag = "PASS" if res.passed else "FAIL"
            print(f"[{tag:<4}] {res.track_name:<38} ({res.duration_ms:>6.1f}ms)")
            print(f"       {res.summary}")
        print("=" * 70)
        print(f"Verdict: {report.overall_verdict}")

    return 0 if report.all_passed else 1


if __name__ == "__main__":
    sys.exit(run_qualify_cli())

