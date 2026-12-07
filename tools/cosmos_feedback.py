"""Cosmos Developer Feedback & Bug Reporting Engine.

Provides CLI and workflow-level bug reporting with explicit user consent,
privacy scrubbing, diagnostic bundle capture, and direct ingestion into
the Cosmos Continuous Hygiene and Remediation loops.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import re

SECRET_PATTERNS = [
    re.compile(r"(?i)(?:sk-[a-zA-Z0-9]{20,})"),
    re.compile(r"(?i)(?:ghp_[a-zA-Z0-9]{20,})"),
    re.compile(r"(?i)(?:gho_[a-zA-Z0-9]{20,})"),
    re.compile(r"(?i)(?:AKIA[0-9A-Z]{16})"),
    re.compile(r"(?i)(?:Bearer\s+[a-zA-Z0-9_\-\.]{25,})"),
    re.compile(r"(?i)(?:xox[baprs]-[0-9a-zA-Z]{10,})"),
]

PATH_PATTERNS = [
    re.compile(r"""[A-Za-z]:\\[Uu]sers\\[^\s\\/'"]+"""),
    re.compile(r"""/(?:home|Users)/[^\s/'"]+"""),
]

# W1.02: bounded git children — a hung git surfaces loud instead of silently
# dropping the revision from the diagnostics bundle.
GIT_TIMEOUT = 60


def scrub_text(text: str) -> str:
    """Scans and redacts local paths, user home folders, and potential API keys."""
    if not text:
        return ""
    scrubbed = text
    for p in SECRET_PATTERNS:
        scrubbed = p.sub("[REDACTED_SECRET]", scrubbed)
    for p in PATH_PATTERNS:
        scrubbed = p.sub("<USER_HOME>", scrubbed)
    return scrubbed


@dataclass
class FeedbackReport:
    feedback_id: str
    category: str        # bug | feature | dx | security | attribution
    severity: str        # low | medium | high | critical
    title: str
    description: str
    environment_id: str
    consent_granted: bool
    diagnostics: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FeedbackManager:
    """Manages bug report creation, diagnostic scrubbing, and persistence."""

    def __init__(self, project_root: Path | str | None = None):
        if project_root:
            self.root = Path(project_root).resolve()
        else:
            self.root = Path.cwd().resolve()
        self.feedback_dir = self.root / ".cosmos" / "feedback"

    def gather_scrubbed_diagnostics(self) -> dict[str, Any]:
        """Collects non-sensitive environment diagnostics (no paths, no secrets)."""
        diag: dict[str, Any] = {
            "platform": platform.platform(),
            "python_version": sys.version.split()[0],
            "os_name": platform.system(),
            "machine": platform.machine(),
        }

        try:
            rev = subprocess.run(
                ["git", "-C", str(self.root), "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                check=False,
                timeout=GIT_TIMEOUT,
            ).stdout.strip()
            if rev:
                diag["git_revision"] = rev
        except subprocess.TimeoutExpired:
            raise
        except Exception:
            pass

        manifest_path = self.root / "cosmos.environment.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                diag["environment_id"] = manifest.get("environment_id", "unknown")
                diag["environment_kind"] = manifest.get("environment_kind", "unknown")
            except Exception:
                pass

        graph_path = self.root / ".cosmos" / "graph.json"
        if graph_path.is_file():
            try:
                graph = json.loads(graph_path.read_text(encoding="utf-8"))
                diag["graph_nodes"] = sum(1 for r in graph if r.get("record_type") == "node")
                diag["graph_edges"] = sum(1 for r in graph if r.get("record_type") == "edge")
            except Exception:
                pass

        ledger_path = self.root / ".cosmos" / "certifications" / "ledger.jsonl"
        if ledger_path.is_file():
            try:
                from tools.cosmos_certification import CertificationLedger
                ledger = CertificationLedger(ledger_path=ledger_path, repo_root=self.root)
                active = ledger.get_active_certificates()
                diag["certificates_valid"] = sum(1 for c in active.values() if c.state == "VALID")
                diag["certificates_stale"] = sum(1 for c in active.values() if c.state == "STALE")
                diag["certificates_revoked"] = sum(1 for c in active.values() if c.state == "REVOKED")
            except Exception:
                pass

        return diag

    def record_feedback(
        self,
        title: str,
        description: str = "",
        *,
        category: str = "bug",
        severity: str = "medium",
        consent: bool = False,
    ) -> FeedbackReport:
        if not consent:
            raise PermissionError("Explicit consent is required to record feedback and diagnostics.")

        self.feedback_dir.mkdir(parents=True, exist_ok=True)
        clean_title = scrub_text(title)
        clean_description = scrub_text(description or title)

        timestamp = int(datetime.now(timezone.utc).timestamp())
        digest = hashlib.sha256(f"{clean_title}:{timestamp}".encode()).hexdigest()[:8]
        feedback_id = f"fbk:{timestamp}:{digest}"

        diag = self.gather_scrubbed_diagnostics()
        env_id = diag.get("environment_id", "cosmos:environment:developer:local")

        report = FeedbackReport(
            feedback_id=feedback_id,
            category=category,
            severity=severity,
            title=clean_title,
            description=clean_description,
            environment_id=env_id,
            consent_granted=True,
            diagnostics=diag,
        )

        out_path = self.feedback_dir / f"report_{feedback_id.replace(':', '_')}.json"
        out_path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")

        repro_path = self.feedback_dir / f"repro_{feedback_id.replace(':', '_')}.json"
        repro_fixture = {
            "fixture_id": f"repro:{feedback_id}",
            "source_feedback": feedback_id,
            "category": category,
            "target_failure": clean_title,
            "status": "candidate_for_hygiene",
            "created_at": report.created_at,
        }
        repro_path.write_text(json.dumps(repro_fixture, indent=2), encoding="utf-8")

        return report

    def list_pending_fixtures(self) -> list[dict[str, Any]]:
        """Returns all reproduction candidate fixtures in .cosmos/feedback/."""
        if not self.feedback_dir.is_dir():
            return []
        fixtures = []
        for p in self.feedback_dir.glob("repro_*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if data.get("status") == "candidate_for_hygiene":
                    fixtures.append(data)
            except Exception:
                pass
        return fixtures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos Bug & Feedback Reporting Tool")
    parser.add_argument("title", nargs="?", default="", help="Short description or title of the bug/feedback")
    parser.add_argument("--description", "-d", default="", help="Detailed reproduction steps or context")
    parser.add_argument("--category", "-c", default="bug", choices=["bug", "feature", "dx", "security", "attribution"], help="Feedback category")
    parser.add_argument("--severity", "-s", default="medium", choices=["low", "medium", "high", "critical"], help="Severity")
    parser.add_argument("--consent", "--yes", "-y", action="store_true", help="Explicitly grant consent to save scrubbed diagnostics")
    parser.add_argument("--json", action="store_true", help="Output JSON report")

    args = parser.parse_args(argv)
    if not args.title:
        parser.print_help()
        return 1

    if not args.consent:
        print("Cosmos Privacy Notice:")
        print("  Feedback reports contain scrubbed diagnostic metadata (OS, Python version, graph counts).")
        print("  No source code, raw prompts, passwords, or absolute paths are collected.")
        choice = input("Do you consent to saving this feedback report? (y/N): ").strip().lower()
        if choice not in ("y", "yes"):
            print("Aborted: feedback not recorded without consent.")
            return 1
        args.consent = True

    mgr = FeedbackManager()
    report = mgr.record_feedback(
        title=args.title,
        description=args.description,
        category=args.category,
        severity=args.severity,
        consent=args.consent,
    )

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(f"✓ Feedback recorded successfully: {report.feedback_id}")
        print(f"  Category: {report.category} | Severity: {report.severity}")
        print(f"  Local bundle: .cosmos/feedback/report_{report.feedback_id.replace(':', '_')}.json")
        print("  Reproduction candidate logged to Continuous Hygiene pipeline.")

    return 0


if __name__ == "__main__":
    sys.exit(main())

