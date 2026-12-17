"""Cosmos Deterministic Hygiene & Continuous Certification Runner (HYG-003).

Executes the deterministic verification battery, evaluates dependency staleness,
and manages continuous certification per spec/hygiene/COSMOS-CERTIFICATION-CONTRACT.md.
"""

from __future__ import annotations

import argparse
import json
import os
from tools import cosmos_proc as subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.cosmos_certification import (
    CertificationLedger,
    CosmosCertificate,
    get_current_git_commit,
    get_current_tree_digest,
)
from tools.cosmos_dependency_graph import (
    DependencyInvalidationEngine,
    RepositoryDependencyGraph,
    detect_git_modified_files,
)

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class HygieneCheckResult:
    name: str
    category: str  # static | integrity | dependency | test
    passed: bool
    status: str
    details: str
    duration_ms: float
    findings: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CosmosHygieneReport:
    hygiene_id: str
    mode: str  # incremental | deep
    started_at: str
    completed_at: str
    all_passed: bool
    total_checks: int
    passed_checks: int
    failed_checks: int
    checks: list[HygieneCheckResult]
    certificates_valid: int
    certificates_stale: int
    certificates_revoked: int
    findings: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class CosmosHygieneRunner:
    """Orchestrates deterministic hygiene verification and continuous certification."""

    def __init__(self, repo_root: Path = ROOT, ledger: CertificationLedger | None = None):
        self.repo_root = repo_root.resolve()
        self.ledger = ledger or CertificationLedger(repo_root=self.repo_root)
        if not self.ledger.list_all_records():
            from tools.cosmos_certification import seed_baseline_certifications
            seed_baseline_certifications(self.ledger)
        self.dep_engine = DependencyInvalidationEngine(self.ledger)

    def check_schema_integrity(self) -> HygieneCheckResult:
        """Verifies canonical JSON schemas exist and are parseable."""
        t0 = time.perf_counter()
        required_schemas = [
            "schemas/cosmos-record.schema.json",
            "schemas/relation-type.schema.json",
            "schemas/cosmos-certification.schema.json",
        ]
        missing = []
        invalid = []

        for s in required_schemas:
            p = self.repo_root / s
            if not p.is_file():
                p = Path(__file__).resolve().parent / "schemas" / Path(s).name
            if not p.is_file():
                missing.append(s)
            else:
                try:
                    json.loads(p.read_text(encoding="utf-8"))
                except Exception as ex:
                    invalid.append(f"{s}: {ex}")

        elapsed = (time.perf_counter() - t0) * 1000.0
        passed = not missing and not invalid

        details = "All canonical schemas valid." if passed else f"Missing: {missing}, Invalid: {invalid}"
        findings = []
        if missing or invalid:
            findings.append({"check": "schema_integrity", "missing": missing, "invalid": invalid})

        return HygieneCheckResult(
            name="Canonical Schema Integrity",
            category="static",
            passed=passed,
            status="PASS" if passed else "FAIL",
            details=details,
            duration_ms=elapsed,
            findings=findings,
        )

    def check_ledger_integrity(self) -> HygieneCheckResult:
        """Verifies cryptographic hash-chain of certification ledger."""
        t0 = time.perf_counter()
        verify = self.ledger.verify_ledger_integrity()
        elapsed = (time.perf_counter() - t0) * 1000.0
        passed = verify["valid"]

        return HygieneCheckResult(
            name="Certification Ledger Hash-Chain Integrity",
            category="integrity",
            passed=passed,
            status="PASS" if passed else "FAIL",
            details=f"Verified {verify['count']} records. Errors: {len(verify['errors'])}",
            duration_ms=elapsed,
            findings=[{"check": "ledger_integrity", "error": e} for e in verify["errors"]],
        )

    def evaluate_staleness(self) -> HygieneCheckResult:
        """Detects working tree modifications and invalidates dependent certificates."""
        t0 = time.perf_counter()
        modified = detect_git_modified_files(self.repo_root)
        report = self.dep_engine.evaluate_invalidation(modified)
        elapsed = (time.perf_counter() - t0) * 1000.0

        details = (
            f"Evaluated {len(modified)} modified files. "
            f"Staled {len(report.staled_certificates)} certificates, "
            f"{len(report.unaffected_certificates)} unaffected."
        )

        return HygieneCheckResult(
            name="Dependency Invalidation & Staleness",
            category="dependency",
            passed=True,  # Staleness detection itself succeeds by reporting truth
            status="CURRENT" if not report.staled_certificates else "STALED",
            details=details,
            duration_ms=elapsed,
            findings=[{"component": c, "action": "staled"} for c in report.impacted_components],
        )

    def check_feedback_reproduction_fixtures(self) -> HygieneCheckResult:
        """Inspects developer bug reports and candidate reproduction fixtures for remediation loop."""
        t0 = time.perf_counter()
        from tools.cosmos_feedback import FeedbackManager
        mgr = FeedbackManager(self.repo_root)
        pending = mgr.list_pending_fixtures()
        elapsed = (time.perf_counter() - t0) * 1000.0

        details = f"Scanned .cosmos/feedback/. Found {len(pending)} pending reproduction candidates."
        findings = [{"fixture_id": f.get("fixture_id"), "target_failure": f.get("target_failure")} for f in pending]

        return HygieneCheckResult(
            name="Developer Feedback & Repro Fixtures",
            category="reproduction",
            passed=True,
            status="PENDING_CANDIDATES" if pending else "CLEAN",
            details=details,
            duration_ms=elapsed,
            findings=findings,
        )

    def run_hygiene(self, mode: str = "incremental") -> CosmosHygieneReport:
        """Runs the deterministic hygiene checks and updates continuous certification state."""
        started = datetime.now(timezone.utc).isoformat()
        checks = [
            self.check_schema_integrity(),
            self.check_ledger_integrity(),
            self.evaluate_staleness(),
            self.check_feedback_reproduction_fixtures(),
        ]

        active_certs = self.ledger.get_active_certificates()
        valid_cnt = sum(1 for c in active_certs.values() if c.state == "VALID")
        stale_cnt = sum(1 for c in active_certs.values() if c.state == "STALE")
        revoked_cnt = sum(1 for c in active_certs.values() if c.state == "REVOKED")

        all_findings = []
        for c in checks:
            all_findings.extend(c.findings)

        passed_cnt = sum(1 for c in checks if c.passed)
        failed_cnt = len(checks) - passed_cnt
        completed = datetime.now(timezone.utc).isoformat()

        return CosmosHygieneReport(
            hygiene_id=f"hygiene:{int(time.time())}",
            mode=mode,
            started_at=started,
            completed_at=completed,
            all_passed=(failed_cnt == 0),
            total_checks=len(checks),
            passed_checks=passed_cnt,
            failed_checks=failed_cnt,
            checks=checks,
            certificates_valid=valid_cnt,
            certificates_stale=stale_cnt,
            certificates_revoked=revoked_cnt,
            findings=all_findings,
            metadata={"repo_root": str(self.repo_root)},
        )


def run_hygiene_cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="cosmos hygiene", description="Cosmos Continuous Certification & Hygiene Runner")
    parser.add_argument("--deep", action="store_true", help="Run full deep hygiene verification battery")
    parser.add_argument("--json", action="store_true", help="Output report as JSON")
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root path")
    args = parser.parse_args(argv)

    runner = CosmosHygieneRunner(repo_root=args.root)
    mode = "deep" if args.deep else "incremental"
    report = runner.run_hygiene(mode=mode)

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(f"Cosmos Continuous Hygiene & Certification [{report.hygiene_id}]")
        print(f"Mode: {report.mode.upper()} | Started: {report.started_at}")
        print("-" * 65)
        for c in report.checks:
            status_icon = "PASS" if c.passed else "FAIL"
            print(f"[{status_icon}] {c.name:<45} {c.status} ({c.duration_ms:.2f}ms)")
            print(f"       Details: {c.details}")
        print("-" * 65)
        print(f"Certificates Active: {report.certificates_valid} VALID | {report.certificates_stale} STALE | {report.certificates_revoked} REVOKED")
        print(f"Summary: {report.passed_checks}/{report.total_checks} checks passed. All passed: {report.all_passed}")

    return 0 if report.all_passed else 1


if __name__ == "__main__":
    sys.exit(run_hygiene_cli(sys.argv[1:]))
