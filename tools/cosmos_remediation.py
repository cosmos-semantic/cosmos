"""Cosmos Subatomic Remediation & Loop Guardrail Engine (HYG-005, HYG-006).

Converts hygiene findings into subatomic remediation packets conforming to
skills-local/subatomic-planning/SKILL.md, and enforces 3-attempt convergence cap
with owner escalation per spec/hygiene/COSMOS-CERTIFICATION-CONTRACT.md.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from tools.cosmos_hypothesis import record_rejected_approach

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REMEDIATION_LOG = ROOT / ".cosmos" / "remediations" / "log.jsonl"


@dataclass
class RemediationTask:
    task_id: str
    description: str
    target_files: list[str]
    verification_gate: str


@dataclass
class RemediationPacket:
    remediation_id: str
    component_ref: str
    finding_summary: str
    attempt_number: int
    max_attempts: int
    target_files: list[str]
    verification_gate: str
    subatomic_tasks: list[RemediationTask]
    status: Literal["PENDING", "ATTEMPTED", "CONVERGED", "ESCALATED"]
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class RemediationOrchestrator:
    """Generates remediation packets and enforces the 3-attempt convergence guardrail."""

    MAX_CONVERGENCE_ATTEMPTS = 3

    def __init__(self, log_path: Path | None = None, repo_root: Path = ROOT):
        self.repo_root = repo_root.resolve()
        self.log_path = (log_path or DEFAULT_REMEDIATION_LOG).resolve()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def load_attempts(self, component_ref: str) -> list[RemediationPacket]:
        if not self.log_path.is_file():
            return []
        packets = []
        with open(self.log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    d = json.loads(line)
                    if d.get("component_ref") == component_ref:
                        tasks = [RemediationTask(**t) for t in d.get("subatomic_tasks", [])]
                        d_copy = dict(d)
                        d_copy["subatomic_tasks"] = tasks
                        packets.append(RemediationPacket(**d_copy))
        return packets

    def create_remediation_packet(
        self,
        component_ref: str,
        finding_summary: str,
        target_files: list[str],
        verification_gate: str,
    ) -> RemediationPacket:
        previous_attempts = self.load_attempts(component_ref)
        attempt_number = len(previous_attempts) + 1

        if attempt_number > self.MAX_CONVERGENCE_ATTEMPTS:
            # Convergence failed — trigger loop guardrail & owner escalation
            target_log = self.repo_root / ".cosmos" / "studio" / "effect-log.jsonl"
            target_log.parent.mkdir(parents=True, exist_ok=True)
            old_log = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
            os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(target_log)
            try:
                record_rejected_approach(
                    hypothesis=f"Automated remediation for {component_ref}",
                    failure_reason=f"Failed to converge after {self.MAX_CONVERGENCE_ATTEMPTS} attempts: {finding_summary}",
                    task_ref=f"remediation:{component_ref}",
                    evidence_refs=[str(self.log_path)],
                    actor="hygiene:loop-guardrail",
                )
            finally:
                if old_log is not None:
                    os.environ["COSMOS_STUDIO_EFFECT_LOG"] = old_log
                else:
                    os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)

            packet = RemediationPacket(
                remediation_id=f"rem:{component_ref.replace(':', '-')}:{attempt_number}",
                component_ref=component_ref,
                finding_summary=finding_summary,
                attempt_number=attempt_number,
                max_attempts=self.MAX_CONVERGENCE_ATTEMPTS,
                target_files=target_files,
                verification_gate=verification_gate,
                subatomic_tasks=[],
                status="ESCALATED",
            )
            self._save_packet(packet)
            return packet

        # Construct subatomic remediation tasks
        tasks = [
            RemediationTask(
                task_id=f"task:{component_ref.replace(':', '-')}-01",
                description=f"Fix defect in {component_ref}: {finding_summary}",
                target_files=target_files,
                verification_gate=verification_gate,
            ),
            RemediationTask(
                task_id=f"task:{component_ref.replace(':', '-')}-02",
                description=f"Verify gate for {component_ref}",
                target_files=target_files,
                verification_gate=verification_gate,
            ),
        ]

        packet = RemediationPacket(
            remediation_id=f"rem:{component_ref.replace(':', '-')}:{attempt_number}",
            component_ref=component_ref,
            finding_summary=finding_summary,
            attempt_number=attempt_number,
            max_attempts=self.MAX_CONVERGENCE_ATTEMPTS,
            target_files=target_files,
            verification_gate=verification_gate,
            subatomic_tasks=tasks,
            status="PENDING",
        )
        self._save_packet(packet)
        return packet

    def _save_packet(self, packet: RemediationPacket):
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(packet)) + "\n")
    def ingest_feedback_fixture(self, fixture: dict[str, Any] | Path) -> RemediationPacket:
        """Converts a feedback reproduction fixture into an actionable remediation packet."""
        if isinstance(fixture, (str, Path)):
            data = json.loads(Path(fixture).read_text(encoding="utf-8"))
        else:
            data = fixture

        component_ref = f"cosmos:feedback:{data.get('category', 'bug')}"
        target_failure = data.get("target_failure", "Unspecified feedback issue")
        fixture_id = data.get("fixture_id", "fixture:unknown")

        return self.create_remediation_packet(
            component_ref=component_ref,
            finding_summary=f"[{fixture_id}] {target_failure}",
            target_files=[],
            verification_gate="unittest",
        )

