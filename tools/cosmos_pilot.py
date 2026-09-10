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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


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
    ) -> PilotMetadata:
        self.cosmos_dir.mkdir(parents=True, exist_ok=True)
        meta = PilotMetadata(
            pilot_id=pilot_id,
            cohort=cohort,
            organization=organization,
            start_date=datetime.now(timezone.utc).isoformat(),
            target_weeks=target_weeks,
            consent_signed=True,
        )
        self.pilot_file.write_text(json.dumps(asdict(meta), indent=2), encoding="utf-8")
        return meta

    def load_metadata(self) -> PilotMetadata | None:
        if not self.pilot_file.is_file():
            return None
        try:
            data = json.loads(self.pilot_file.read_text(encoding="utf-8"))
            return PilotMetadata(**data)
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



def run_pilot_cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="cosmos pilot", description="Cosmos External Pilot Program CLI")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # init
    init_parser = subparsers.add_parser("init", help="Initialize pilot metadata")
    init_parser.add_argument("pilot_id", help="Unique identifier for the pilot (e.g. pilot:cohort-01)")
    init_parser.add_argument("--cohort", required=True, help="Cohort designation")
    init_parser.add_argument("--org", default="Anonymous Partner", help="Organization name")
    init_parser.add_argument("--target-weeks", type=int, default=8, help="Target duration in weeks (default: 8)")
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

    args = parser.parse_args(argv)
    mgr = PilotManager(args.root)

    if args.subcommand == "init":
        meta = mgr.init_pilot(args.pilot_id, cohort=args.cohort, organization=args.org, target_weeks=args.target_weeks)
        print(f"Pilot initialized: {meta.pilot_id} (Cohort: {meta.cohort})")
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

    return 1


if __name__ == "__main__":
    sys.exit(run_pilot_cli(sys.argv[1:]))

