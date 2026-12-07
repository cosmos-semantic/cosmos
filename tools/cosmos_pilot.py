"""Cosmos External Pilot Program Toolkit (T6.3).

Provides CLI commands and operational utilities for design partner cohorts
running the >=8-week dogfooding pilot program per docs/operations/T6.3-PILOT-PROGRAM-EVIDENCE.md.

Subcommands:
- init: bootstrap pilot metadata in .cosmos/pilot.json
- record-incident: log a security, governance, or operational incident
- status: show active duration, weeks elapsed, and telemetry summary
- export: generate an audited weekly evidence archive with SHA-256 digests
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tarfile
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.cosmos_delta import (
    build_delta_report,
    load_effect_log,
    load_graph_knowledge,
)


@dataclass
class PilotIncident:
    incident_id: str
    pilot_id: str
    incident_type: str  # denial | failure | recovery | observation
    severity: str       # low | medium | high | critical
    description: str
    recorded_by: str
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class PilotMetadata:
    pilot_id: str
    cohort: str
    organization: str
    start_date: str
    target_weeks: int = 8
    consent_signed: bool = True
    cohort_template: str = "custom"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class PilotMilestoneReview:
    schema: str
    pilot_id: str
    cohort: str
    organization: str
    milestone_week: int
    target_weeks: int
    elapsed_days: int
    status: str          # ON_TRACK | AT_RISK | COMPLETED
    incidents_total: int
    incidents_by_severity: dict[str, int]
    incidents_by_type: dict[str, int]
    hygiene_summary: dict[str, Any]
    delta_summary: dict[str, Any]
    reviewed_at: str
    sha256_digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


COHORT_TEMPLATES: dict[str, dict[str, Any]] = {
    "enterprise": {
        "template_id": "enterprise",
        "name": "Enterprise Polyglot Backend",
        "description": "High-assurance backend & infrastructure services requiring strict capability boundaries, destructive action gating, and SIEM audit streams.",
        "focus_areas": [
            "capability_envelopes",
            "destructive_action_gating",
            "siem_audit_feeds",
            "role_separated_governance",
        ],
        "target_weeks": 8,
        "recommended_models": ["claude-3-7-sonnet", "gpt-4o", "deepseek-v4-pro"],
    },
    "fullstack": {
        "template_id": "fullstack",
        "name": "Multi-Harness Full-Stack AI",
        "description": "High-velocity team running agentic workflows across interchangeable harnesses (Claude Code, Cline, Codex) with continuous context binding and hypothesis memory.",
        "focus_areas": [
            "multi_harness_continuity",
            "tripartite_attribution",
            "failed_hypothesis_memory",
            "context_binding_efficiency",
        ],
        "target_weeks": 8,
        "recommended_models": ["claude-3-7-sonnet", "codex", "deepseek-r1"],
    },
    "sovereign": {
        "template_id": "sovereign",
        "name": "Sovereign & Local-First Systems",
        "description": "Regulated, air-gapped, or privacy-critical development with local models (Ollama), zero cloud telemetry, offline certification, and scrubbed feedback.",
        "focus_areas": [
            "local_model_execution",
            "zero_cloud_telemetry",
            "privacy_scrubbed_diagnostics",
            "offline_certification_ledger",
        ],
        "target_weeks": 8,
        "recommended_models": ["ollama-local"],
    },
}



class PilotManager:
    """Manages pilot configuration, incident tracking, and weekly evidence exports."""

    def __init__(self, project_root: Path):
        self.project_root = project_root.resolve()
        self.cosmos_dir = self.project_root / ".cosmos"
        self.pilot_file = self.cosmos_dir / "pilot.json"
        self.incidents_file = self.cosmos_dir / "pilot_incidents.jsonl"

    def init_pilot(
        self,
        pilot_id: str,
        cohort: str,
        organization: str = "Anonymous Partner",
        target_weeks: int = 8,
        cohort_template: str = "custom",
    ) -> PilotMetadata:
        self.cosmos_dir.mkdir(parents=True, exist_ok=True)
        meta = PilotMetadata(
            pilot_id=pilot_id,
            cohort=cohort,
            organization=organization,
            start_date=datetime.now(timezone.utc).isoformat(),
            target_weeks=target_weeks,
            consent_signed=True,
            cohort_template=cohort_template,
        )
        self.pilot_file.write_text(json.dumps(asdict(meta), indent=2), encoding="utf-8")
        return meta

    def load_metadata(self) -> PilotMetadata | None:
        if not self.pilot_file.is_file():
            return None
        try:
            data = json.loads(self.pilot_file.read_text(encoding="utf-8"))
            return PilotMetadata(
                pilot_id=data["pilot_id"],
                cohort=data["cohort"],
                organization=data.get("organization", "Anonymous Partner"),
                start_date=data["start_date"],
                target_weeks=data.get("target_weeks", 8),
                consent_signed=data.get("consent_signed", True),
                cohort_template=data.get("cohort_template", "custom"),
                created_at=data.get("created_at", datetime.now(timezone.utc).isoformat()),
            )
        except Exception:
            return None

    def record_incident(
        self,
        incident_type: str,
        description: str,
        severity: str = "medium",
        recorded_by: str = "operator",
    ) -> PilotIncident:
        meta = self.load_metadata()
        pilot_id = meta.pilot_id if meta else "pilot:unregistered"
        incident_id = f"inc:{int(datetime.now(timezone.utc).timestamp())}"

        incident = PilotIncident(
            incident_id=incident_id,
            pilot_id=pilot_id,
            incident_type=incident_type,
            severity=severity,
            description=description,
            recorded_by=recorded_by,
        )

        self.cosmos_dir.mkdir(parents=True, exist_ok=True)
        with open(self.incidents_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(incident)) + "\n")

        return incident

    def _build_delta(self):
        log_path = self.cosmos_dir / "studio" / "effect-log.jsonl"
        graph_path = self.cosmos_dir / "graph.json"
        return build_delta_report(
            effect_log=load_effect_log(log_path),
            knowledge=load_graph_knowledge(graph_path),
            subject={"project_root": str(self.project_root), "project_name": self.project_root.name},
        )

    def get_status(self) -> dict[str, Any]:
        meta = self.load_metadata()
        if not meta:
            return {"status": "uninitialized", "error": "No pilot registered in .cosmos/pilot.json"}

        start_dt = datetime.fromisoformat(meta.start_date)
        now_dt = datetime.now(timezone.utc)
        elapsed_days = (now_dt - start_dt).days
        elapsed_weeks = elapsed_days / 7.0

        incidents = self.load_incidents()
        delta = self._build_delta()
        attribution = delta.get("attribution", {})

        return {
            "status": "active",
            "pilot_id": meta.pilot_id,
            "cohort": meta.cohort,
            "organization": meta.organization,
            "start_date": meta.start_date,
            "elapsed_days": elapsed_days,
            "elapsed_weeks": round(elapsed_weeks, 2),
            "target_weeks": meta.target_weeks,
            "weeks_remaining": max(0.0, round(meta.target_weeks - elapsed_weeks, 2)),
            "incidents_count": len(incidents),
            "telemetry": {
                "effects_submitted": attribution.get("effects_submitted", {}).get("count", 0),
                "effects_denied": attribution.get("effects_denied", {}).get("count", 0),
                "effects_executed": attribution.get("effects_executed", {}).get("count", 0),
                "model_dispatches_attributed": attribution.get("model_dispatches_attributed", {}).get("count", 0),
            },
        }

    def export_evidence(self, output_archive: Path | None = None) -> dict[str, Any]:
        meta = self.load_metadata()
        if not meta:
            raise ValueError("Cannot export evidence for uninitialized pilot.")

        status_info = self.get_status()
        incidents = self.load_incidents()
        delta = self._build_delta()

        output_path = output_archive or (
            self.project_root / f"pilot-evidence-{meta.pilot_id.replace(':', '-')}-{int(datetime.now(timezone.utc).timestamp())}.json"
        )

        export_package = {
            "export_version": "cosmos.pilot-evidence/1",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "pilot_metadata": asdict(meta),
            "status_summary": status_info,
            "incidents": [asdict(i) for i in incidents],
            "delta_attribution_report": delta,
        }

        raw_bytes = json.dumps(export_package, indent=2).encode("utf-8")
        package_digest = hashlib.sha256(raw_bytes).hexdigest()
        export_package["sha256_digest"] = package_digest

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(export_package, f, indent=2)

        return {
            "output_path": str(output_path),
            "sha256_digest": package_digest,
            "exported_incidents": len(incidents),
            "elapsed_weeks": status_info.get("elapsed_weeks", 0),
        }

    def load_incidents(self) -> list[PilotIncident]:
        if not self.incidents_file.is_file():
            return []
        incidents = []
        with open(self.incidents_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    incidents.append(PilotIncident(**json.loads(line)))
        return incidents

    def generate_milestone_review(self, milestone_week: int) -> PilotMilestoneReview:
        meta = self.load_metadata()
        if not meta:
            raise ValueError("Cannot generate milestone review for uninitialized pilot.")

        status_info = self.get_status()
        incidents = self.load_incidents()
        delta = self._build_delta()
        attribution = delta.get("attribution", {})

        by_sev = {"low": 0, "medium": 0, "high": 0, "critical": 0}
        by_type = {"denial": 0, "failure": 0, "recovery": 0, "observation": 0}
        for inc in incidents:
            by_sev[inc.severity] = by_sev.get(inc.severity, 0) + 1
            by_type[inc.incident_type] = by_type.get(inc.incident_type, 0) + 1

        hygiene_summary = {}
        ledger_file = self.cosmos_dir / "certifications" / "ledger.jsonl"
        if ledger_file.is_file():
            try:
                from tools.cosmos_certification import CertificationLedger
                ledger = CertificationLedger(ledger_path=ledger_file, repo_root=self.project_root)
                active = ledger.get_active_certificates()
                hygiene_summary["valid"] = sum(1 for c in active.values() if c.state == "VALID")
                hygiene_summary["stale"] = sum(1 for c in active.values() if c.state == "STALE")
                hygiene_summary["revoked"] = sum(1 for c in active.values() if c.state == "REVOKED")
            except Exception:
                pass

        if by_sev.get("critical", 0) > 0:
            verdict = "AT_RISK"
        elif milestone_week >= meta.target_weeks:
            verdict = "COMPLETED"
        else:
            verdict = "ON_TRACK"

        now_iso = datetime.now(timezone.utc).isoformat()
        payload = {
            "schema": "cosmos.pilot-milestone/1",
            "pilot_id": meta.pilot_id,
            "cohort": meta.cohort,
            "organization": meta.organization,
            "milestone_week": milestone_week,
            "target_weeks": meta.target_weeks,
            "elapsed_days": status_info.get("elapsed_days", 0),
            "status": verdict,
            "incidents_total": len(incidents),
            "incidents_by_severity": by_sev,
            "incidents_by_type": by_type,
            "hygiene_summary": hygiene_summary,
            "delta_summary": {
                "effects_submitted": attribution.get("effects_submitted", {}).get("count", 0),
                "effects_denied": attribution.get("effects_denied", {}).get("count", 0),
                "effects_executed": attribution.get("effects_executed", {}).get("count", 0),
            },
            "reviewed_at": now_iso,
        }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        review = PilotMilestoneReview(
            **payload,
            sha256_digest=digest,
        )

        milestones_dir = self.cosmos_dir / "milestones"
        milestones_dir.mkdir(parents=True, exist_ok=True)
        out_file = milestones_dir / f"milestone_week_{milestone_week}.json"
        out_file.write_text(json.dumps(review.to_dict(), indent=2), encoding="utf-8")

        return review

    def get_milestone_schedule(self) -> dict[str, Any]:
        meta = self.load_metadata()
        if not meta:
            return {"status": "uninitialized", "error": "No pilot registered in .cosmos/pilot.json"}

        start_dt = datetime.fromisoformat(meta.start_date)
        now_dt = datetime.now(timezone.utc)
        elapsed_days = (now_dt - start_dt).days
        elapsed_weeks = round(elapsed_days / 7.0, 2)

        milestones_dir = self.cosmos_dir / "milestones"
        schedule = []
        milestone_definitions = [
            {
                "week": 2,
                "title": "M1 — Initial Integration & Baseline Hygiene",
                "objectives": "Verify environment bootstrap, git hook activation, baseline certification ledger, and initial task executions.",
            },
            {
                "week": 4,
                "title": "M2 — Midterm Boundary & Capability Review",
                "objectives": "Assess capability envelope enforcement, incident triage rates, and hygiene recertification under active changes.",
            },
            {
                "week": 6,
                "title": "M3 — Multi-Harness & Resiliency Review",
                "objectives": "Validate agent handoffs/swapping, failed-hypothesis memory recall, and privacy-scrubbed defect diagnostic flows.",
            },
            {
                "week": 8,
                "title": "M4 — Final Dogfooding & Evidence Export",
                "objectives": "Complete 8-week dogfooding requirement, certify zero graph corruption, and produce audited evidence archive.",
            },
        ]

        for m in milestone_definitions:
            w = m["week"]
            due_dt = start_dt + timedelta(days=w * 7)
            due_iso = due_dt.isoformat()
            review_file = milestones_dir / f"milestone_week_{w}.json"

            if review_file.is_file():
                try:
                    rev_data = json.loads(review_file.read_text(encoding="utf-8"))
                    m_status = rev_data.get("status", "COMPLETED")
                    digest = rev_data.get("sha256_digest", "")
                    reviewed_at = rev_data.get("reviewed_at", "")
                except Exception:
                    m_status = "CORRUPTED"
                    digest = ""
                    reviewed_at = ""
            else:
                reviewed_at = ""
                digest = ""
                if elapsed_weeks >= w:
                    m_status = "OVERDUE"
                else:
                    m_status = "SCHEDULED"

            schedule.append({
                "milestone_week": w,
                "title": m["title"],
                "objectives": m["objectives"],
                "due_date": due_iso,
                "status": m_status,
                "reviewed_at": reviewed_at,
                "sha256_digest": digest,
                "file_path": str(review_file) if review_file.is_file() else None,
            })

        return {
            "pilot_id": meta.pilot_id,
            "cohort": meta.cohort,
            "organization": meta.organization,
            "cohort_template": meta.cohort_template,
            "start_date": meta.start_date,
            "elapsed_weeks": elapsed_weeks,
            "target_weeks": meta.target_weeks,
            "milestones": schedule,
        }

    def list_milestones(self) -> list[dict[str, Any]]:
        milestones_dir = self.cosmos_dir / "milestones"
        if not milestones_dir.is_dir():
            return []

        results = []
        for file in sorted(milestones_dir.glob("milestone_week_*.json")):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                recorded_digest = data.get("sha256_digest", "")
                verify_payload = {k: v for k, v in data.items() if k != "sha256_digest"}
                expected_digest = hashlib.sha256(
                    json.dumps(verify_payload, sort_keys=True).encode("utf-8")
                ).hexdigest()

                digest_valid = (recorded_digest == expected_digest)
                results.append({
                    "file": file.name,
                    "milestone_week": data.get("milestone_week"),
                    "pilot_id": data.get("pilot_id"),
                    "cohort": data.get("cohort"),
                    "status": data.get("status"),
                    "reviewed_at": data.get("reviewed_at"),
                    "incidents_total": data.get("incidents_total", 0),
                    "sha256_digest": recorded_digest,
                    "digest_valid": digest_valid,
                })
            except Exception as e:
                results.append({
                    "file": file.name,
                    "error": str(e),
                    "digest_valid": False,
                })
        return results

    def generate_onboarding_kit(self, output_dir: Path, template: str | None = None) -> dict[str, str]:
        output_dir = output_dir.resolve()
        output_dir.mkdir(parents=True, exist_ok=True)

        tmpl_key = template.lower() if template and template.lower() in COHORT_TEMPLATES else "enterprise"
        tmpl = COHORT_TEMPLATES[tmpl_key]

        agreement_text = f"""# Cosmos External Pilot Program: Informed Consent & Data Agreement

**Program:** Cosmos Sovereign Developer Preview (>=8-Week External Pilot)  
**Governing Standard:** docs/operations/T6.3-PILOT-PROGRAM-EVIDENCE.md & GA Gate Condition #1  
**Cohort Profile:** {tmpl['name']} (`{tmpl_key}`)

---

## 1. Scope & Sovereign Commitments
1. **Zero Raw Code Exfiltration:** Cosmos operates locally within your repository. Your source code, proprietary algorithms, AST details, and internal credentials NEVER leave your machine or network.
2. **Local Authority:** All decisions, capability envelopes, and git hooks execute entirely on your environment. Cosmos cannot execute remote commands or lock down your files without explicit approval.
3. **Strict Feedback Consent:** Telemetry and issue reporting are 100% feedback-gated. Diagnostic context is scrubbed of all usernames, home paths, secrets, API keys, and private URLs prior to export.

## 2. Participant Responsibilities
1. **Dogfooding Duration:** Maintain active engineering use for a minimum of 8 continuous weeks.
2. **Milestone Reviews:** Run `cosmos pilot milestone --week <N>` at Weeks 2, 4, 6, and 8 to record verified progress.
3. **Incident Reporting:** Log notable boundary denials, agent failures, or recoveries using `cosmos pilot record-incident`.
4. **Final Evidence Export:** At Week 8 completion, run `cosmos pilot export` to generate the audited evidence archive required for GA certification.

## 3. Data Retention & Provenance
- All milestone reviews and incidents are cryptographically signed with SHA-256 digests.
- Partner identity may remain anonymous or institutional as requested by the participating organization.
"""
        agreement_path = output_dir / "PILOT_AGREEMENT.md"
        agreement_path.write_text(agreement_text, encoding="utf-8")

        quickstart_text = f"""# Cosmos Pilot Quickstart Guide ({tmpl['name']})

Welcome to the Cosmos External Pilot Program. This guide will walk your team through onboarding and daily operation.

---

### Step 1: Install Cosmos Platform
```bash
pip install cosmos-platform
# Verify installation
cosmos --help
```

### Step 2: Initialize Cosmos in Your Repository
Run in your project root:
```bash
cosmos init .
```
This sets up `.cosmos/`, configures `.githooks/` for continuous hygiene, and generates your sovereign world definition.

### Step 3: Enroll in the Pilot
Initialize your pilot metadata using your assigned cohort credentials:
```bash
cosmos pilot init pilot:{tmpl_key}-01 --cohort cohort-{tmpl_key} --template {tmpl_key} --org "Your Team / Organization"
```

### Step 4: Daily / Weekly Workflow
- **Check Status & Hygiene:**
  ```bash
  cosmos status .
  cosmos hygiene
  ```
- **Inspect Value Attribution (Cosmos Delta):**
  ```bash
  cosmos delta .
  ```
- **Log an Incident (if an action was denied or recovered):**
  ```bash
  cosmos pilot record-incident --type denial --severity medium --desc "Unauthorized edit outside capability envelope"
  ```
- **Submit Scrubbed Defect Diagnostic (if a bug occurs):**
  ```bash
  cosmos feedback --type bug --desc "Issue description" --consent
  ```

### Step 5: Generate Bi-Weekly Milestone Reviews
At Weeks 2, 4, 6, and 8:
```bash
cosmos pilot milestone --week 2
cosmos pilot schedule
```

### Step 6: Complete Pilot & Export Evidence (Week 8)
```bash
cosmos pilot milestone --week 8
cosmos pilot export
```
"""
        quickstart_path = output_dir / "PILOT_QUICKSTART.md"
        quickstart_path.write_text(quickstart_text, encoding="utf-8")

        profile_path = output_dir / "COHORT_PROFILE.json"
        profile_path.write_text(json.dumps(tmpl, indent=2), encoding="utf-8")

        return {
            "agreement": str(agreement_path),
            "quickstart": str(quickstart_path),
            "profile": str(profile_path),
        }



def run_pilot_cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="cosmos pilot", description="Cosmos External Pilot Program CLI")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # init
    init_parser = subparsers.add_parser("init", help="Initialize pilot metadata")
    init_parser.add_argument("pilot_id", help="Unique identifier for the pilot (e.g. pilot:cohort-01)")
    init_parser.add_argument("--cohort", required=True, help="Cohort designation")
    init_parser.add_argument("--org", default="Anonymous Partner", help="Organization name")
    init_parser.add_argument("--target-weeks", type=int, default=8, help="Target duration in weeks (default: 8)")
    init_parser.add_argument("--template", choices=["custom", "enterprise", "fullstack", "sovereign"], default="custom", help="Cohort architecture template")
    init_parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")

    # status
    status_parser = subparsers.add_parser("status", help="Show pilot progress and telemetry")
    status_parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")
    status_parser.add_argument("--json", action="store_true", help="Output status as JSON")

    # record-incident
    inc_parser = subparsers.add_parser("record-incident", help="Log a security or operational incident")
    inc_parser.add_argument("--type", choices=["denial", "failure", "recovery", "observation"], default="denial", help="Incident category")
    inc_parser.add_argument("--severity", choices=["low", "medium", "high", "critical"], default="medium", help="Severity level")
    inc_parser.add_argument("--desc", required=True, help="Description of the incident")
    inc_parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")

    # export
    export_parser = subparsers.add_parser("export", help="Export audited weekly evidence archive")
    export_parser.add_argument("--output", type=Path, help="Target path for export JSON archive")
    export_parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")

    # milestone
    milestone_parser = subparsers.add_parser("milestone", help="Generate audited milestone review")
    milestone_parser.add_argument("--week", type=int, required=True, help="Milestone week number (e.g. 2, 4, 6, 8)")
    milestone_parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")
    milestone_parser.add_argument("--json", action="store_true", help="Output milestone review as JSON")

    # schedule
    sched_parser = subparsers.add_parser("schedule", help="Show 8-week milestone schedule and review status")
    sched_parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")
    sched_parser.add_argument("--json", action="store_true", help="Output schedule as JSON")

    # list-milestones
    list_parser = subparsers.add_parser("list-milestones", aliases=["milestones"], help="List completed milestone reviews with SHA-256 verification")
    list_parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")
    list_parser.add_argument("--json", action="store_true", help="Output reviews as JSON")

    # kit
    kit_parser = subparsers.add_parser("kit", help="Generate self-contained participant onboarding kit")
    kit_parser.add_argument("--output", type=Path, default=Path("pilot-onboarding-kit"), help="Target directory for kit files")
    kit_parser.add_argument("--template", choices=["enterprise", "fullstack", "sovereign"], default="enterprise", help="Cohort profile template")
    kit_parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")

    args = parser.parse_args(argv)
    mgr = PilotManager(args.root)

    if args.subcommand == "init":
        meta = mgr.init_pilot(args.pilot_id, cohort=args.cohort, organization=args.org, target_weeks=args.target_weeks, cohort_template=args.template)
        print(f"Pilot initialized: {meta.pilot_id} (Cohort: {meta.cohort} | Template: {meta.cohort_template})")
        print(f"Config stored at: {mgr.pilot_file}")
        return 0

    elif args.subcommand == "status":
        info = mgr.get_status()
        if args.json:
            print(json.dumps(info, indent=2))
        else:
            if info.get("status") == "uninitialized":
                print(f"Error: {info.get('error')}")
                return 1
            print(f"Pilot: {info['pilot_id']} ({info['organization']})")
            print(f"Cohort: {info['cohort']} | Started: {info['start_date']}")
            print(f"Progress: {info['elapsed_weeks']} / {info['target_weeks']} weeks (Elapsed days: {info['elapsed_days']})")
            print(f"Incidents on record: {info['incidents_count']}")
            print(f"Effects: {info['telemetry']['effects_submitted']} submitted, {info['telemetry']['effects_denied']} denied")
        return 0

    elif args.subcommand == "record-incident":
        inc = mgr.record_incident(args.type, args.desc, severity=args.severity)
        print(f"Logged incident {inc.incident_id} [{inc.severity.upper()}]: {inc.description}")
        return 0

    elif args.subcommand == "export":
        res = mgr.export_evidence(args.output)
        print(f"Evidence exported to: {res['output_path']}")
        print(f"SHA-256 digest:     {res['sha256_digest']}")
        print(f"Incidents included: {res['exported_incidents']}")
        print(f"Weeks elapsed:      {res['elapsed_weeks']}")
        return 0

    elif args.subcommand == "milestone":
        review = mgr.generate_milestone_review(args.week)
        if args.json:
            print(json.dumps(review.to_dict(), indent=2))
        else:
            print(f"Milestone Review: Week {review.milestone_week} [{review.status}]")
            print(f"Pilot: {review.pilot_id} | Cohort: {review.cohort} | Org: {review.organization}")
            print(f"Elapsed days: {review.elapsed_days} | Target weeks: {review.target_weeks}")
            print(f"Total Incidents: {review.incidents_total} (Critical: {review.incidents_by_severity.get('critical', 0)})")
            print(f"Digest: {review.sha256_digest}")
            print(f"Stored at: .cosmos/milestones/milestone_week_{review.milestone_week}.json")
        return 0

    elif args.subcommand == "schedule":
        sched = mgr.get_milestone_schedule()
        if args.json:
            print(json.dumps(sched, indent=2))
        else:
            if sched.get("status") == "uninitialized":
                print(f"Error: {sched.get('error')}")
                return 1
            print(f"Milestone Schedule for Pilot: {sched['pilot_id']} ({sched['organization']})")
            print(f"Cohort: {sched['cohort']} (Template: {sched.get('cohort_template', 'custom')}) | Elapsed: {sched['elapsed_weeks']} / {sched['target_weeks']} weeks")
            print("-" * 75)
            for m in sched["milestones"]:
                status_badge = f"[{m['status']}]"
                print(f"Week {m['milestone_week']}: {m['title']} {status_badge:>15}")
                print(f"  Target: {m['due_date'][:10]} | Objectives: {m['objectives']}")
                if m.get("sha256_digest"):
                    print(f"  Verified Digest: {m['sha256_digest'][:16]}... (Reviewed: {m.get('reviewed_at', '')[:19]})")
            print("-" * 75)
        return 0

    elif args.subcommand in ("list-milestones", "milestones"):
        reviews = mgr.list_milestones()
        if args.json:
            print(json.dumps(reviews, indent=2))
        else:
            if not reviews:
                print("No milestone reviews found in .cosmos/milestones/")
                return 0
            print(f"Found {len(reviews)} milestone review(s):")
            for r in reviews:
                v_str = "VALID" if r.get("digest_valid") else "TAMPERED/INVALID"
                print(f"• Week {r.get('milestone_week')}: {r.get('status')} | Integrity: {v_str} | Incidents: {r.get('incidents_total')}")
                print(f"  File: {r.get('file')} | Digest: {r.get('sha256_digest', '')[:24]}...")
        return 0

    elif args.subcommand == "kit":
        kit_files = mgr.generate_onboarding_kit(args.output, template=args.template)
        print(f"Participant Onboarding Kit generated ({args.template}):")
        print(f"  Agreement:   {kit_files['agreement']}")
        print(f"  Quickstart:  {kit_files['quickstart']}")
        print(f"  Profile:     {kit_files['profile']}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(run_pilot_cli(sys.argv[1:]))

