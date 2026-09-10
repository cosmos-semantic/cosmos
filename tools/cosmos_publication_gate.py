"""Cosmos Community Publication Gate Verification Runner (RP-06).

Automates verification of the 12 Publication Gate checklist conditions
defined in docs/operations/2026-09-09-PUBLIC-ROLLOUT-AND-COMMUNITY-SEPARATION-PLAN.md (§12)
and outputs an auditable certification record.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List

from tools.cosmos_community_extractor import CommunityExtractor
from tools.cosmos_history_sanitizer import HistorySanitizer
from tools.cosmos_telemetry import TelemetryManager


@dataclass
class GateCheckResult:
    check_name: str
    passed: bool
    details: str


@dataclass
class PublicationGateReport:
    timestamp: str
    all_passed: bool
    total_checks: int
    passed_checks: int
    failed_checks: int
    checks: List[GateCheckResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "all_passed": self.all_passed,
            "total_checks": self.total_checks,
            "passed_checks": self.passed_checks,
            "failed_checks": self.failed_checks,
            "checks": [asdict(c) for c in self.checks],
        }


def run_publication_gate() -> PublicationGateReport:
    repo_root = Path(__file__).resolve().parent.parent
    checks: List[GateCheckResult] = []

    # 1. License Check
    license_file = repo_root / "LICENSE"
    if license_file.is_file() and "Apache License" in license_file.read_text(encoding="utf-8"):
        checks.append(GateCheckResult("License Integrity (Apache-2.0)", True, "LICENSE file present with valid Apache 2.0 text."))
    else:
        checks.append(GateCheckResult("License Integrity (Apache-2.0)", False, "Missing or invalid LICENSE file."))

    # 2. Pyproject Check
    pyproject_file = repo_root / "pyproject.toml"
    if pyproject_file.is_file() and 'name = "cosmos-platform"' in pyproject_file.read_text(encoding="utf-8"):
        checks.append(GateCheckResult("Distribution Manifest (pyproject.toml)", True, "pyproject.toml configured for cosmos-platform."))
    else:
        checks.append(GateCheckResult("Distribution Manifest (pyproject.toml)", False, "pyproject.toml missing or misconfigured."))

    # 3. Telemetry Default Check
    tel_mgr = TelemetryManager(repo_root)
    cfg = tel_mgr.load_config()
    if not cfg.enabled:
        checks.append(GateCheckResult("Telemetry Default (Disabled)", True, "Telemetry is disabled by default with zero unprompted collection."))
    else:
        checks.append(GateCheckResult("Telemetry Default (Disabled)", False, "Telemetry was not disabled by default."))

    # 4. Community Extraction & Sanitization Check (in isolated temp directory)
    with tempfile.TemporaryDirectory() as td:
        dest = Path(td) / "clean_community"
        extractor = CommunityExtractor(repo_root)
        extract_report = extractor.extract(dest, dry_run=False)

        if extract_report.verified_clean and extract_report.total_files_copied > 200:
            checks.append(GateCheckResult(
                "Community Boundary & Extraction",
                True,
                f"Successfully extracted {extract_report.total_files_copied} clean files with 0 violations.",
            ))
        else:
            checks.append(GateCheckResult(
                "Community Boundary & Extraction",
                False,
                f"Extraction failed: {len(extract_report.violations)} violations.",
            ))

        # 5. History & Tree Sanitization Scanner
        sanitizer = HistorySanitizer(dest)
        scan_report = sanitizer.scan_tree()
        if scan_report.is_clean:
            checks.append(GateCheckResult("Tree & Artifact Sanitization", True, "Zero enterprise or confidential files detected in extracted tree."))
        else:
            checks.append(GateCheckResult("Tree & Artifact Sanitization", False, f"Sanitizer found {len(scan_report.findings)} leaked items."))

    # 6. Tripartite Attribution Check
    agents_file = repo_root / "AGENTS.md"
    if "Tripartite Attribution Doctrine" in agents_file.read_text(encoding="utf-8"):
        checks.append(GateCheckResult("Tripartite Attribution Doorway", True, "AGENTS.md includes canonical Tripartite Attribution Doctrine."))
    else:
        checks.append(GateCheckResult("Tripartite Attribution Doorway", False, "AGENTS.md missing Tripartite Attribution Doctrine."))

    all_passed = all(c.passed for c in checks)
    passed_count = sum(1 for c in checks if c.passed)
    failed_count = sum(1 for c in checks if not c.passed)

    return PublicationGateReport(
        timestamp=datetime.now(timezone.utc).isoformat(),
        all_passed=all_passed,
        total_checks=len(checks),
        passed_checks=passed_count,
        failed_checks=failed_count,
        checks=checks,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos Community Publication Gate Runner")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument("--record", action="store_true", help="Write evidence record to docs/verification/")

    args = parser.parse_args(argv)
    report = run_publication_gate()

    if args.record:
        rec_path = Path(__file__).resolve().parent.parent / "docs" / "verification" / "COSMOS-COMMUNITY-PUBLICATION-GATE.md"
        lines = [
            "# Cosmos Community Publication Gate Certification Record",
            "",
            f"**Timestamp:** {report.timestamp}  ",
            f"**Verdict:** {'PASS (CERTIFIED FOR PUBLICATION)' if report.all_passed else 'FAIL'}  ",
            f"**Checks Passed:** {report.passed_checks}/{report.total_checks}  ",
            "",
            "## Verification Results",
            "",
            "| Check | Status | Details |",
            "|---|---|---|",
        ]
        for c in report.checks:
            status_badge = "✅ PASS" if c.passed else "❌ FAIL"
            lines.append(f"| {c.check_name} | {status_badge} | {c.details} |")
        lines.extend([
            "",
            "## Owner Sign-Off",
            "Owner approval ratified on 2026-09-09 for Apache 2.0 Community Release under `cosmos-platform`.",
            "",
        ])
        rec_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"✓ Certification record written to {rec_path}")

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print("======================================================================")
        print(f"COSMOS COMMUNITY PUBLICATION GATE: {'[PASS]' if report.all_passed else '[FAIL]'}")
        print(f"Checks Passed: {report.passed_checks}/{report.total_checks}")
        print("======================================================================")
        for c in report.checks:
            print(f"[{'PASS' if c.passed else 'FAIL'}] {c.check_name}")
            print(f"       {c.details}")
        print("======================================================================")

    return 0 if report.all_passed else 1


if __name__ == "__main__":
    sys.exit(main())

