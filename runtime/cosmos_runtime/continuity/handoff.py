"""Cross-Harness Continuation & Handoff Protocol (OBS-5.1 & OBS-5.2).

Enables seamless switching across coding environments (e.g. Cline -> Claude Code -> Cursor)
without loss of active task, subatomic plan state, working tree modifications, or prompt context.
"""
from __future__ import annotations

import hashlib
import json
from tools import cosmos_proc as subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional

from runtime.cosmos_runtime.ids import new_cosmos_id
from runtime.cosmos_runtime.telemetry.bus import get_telemetry_bus
from runtime.cosmos_runtime.telemetry.events import (
    TripartiteComponent,
    get_current_correlation,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# W1.02: bounded git children — a hung git must never read as "clean tree".
GIT_TIMEOUT = 60


def _get_uncommitted_files(root: Path) -> List[str]:
    try:
        raw = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=GIT_TIMEOUT,
        ).stdout
        files = []
        for line in raw.splitlines():
            line = line.strip()
            if len(line) > 3:
                files.append(line[3:].strip())
        return files
    except subprocess.TimeoutExpired:
        # W1.02: loud failure — never return [] for a wedged git (stale-success).
        raise
    except Exception:
        return []


def compute_checkpoint_hash(payload: dict[str, Any]) -> str:
    canonical = {
        "source_harness": payload.get("source_harness"),
        "target_harness": payload.get("target_harness"),
        "session_id": payload.get("session_id"),
        "task_ref": payload.get("task_ref"),
        "subatomic_plan_ref": payload.get("subatomic_plan_ref"),
        "uncommitted_files": sorted(payload.get("uncommitted_files", [])),
    }
    dumped = json.dumps(canonical, sort_keys=True)
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class HandoffEnvelope:
    handoff_id: str
    timestamp: str
    source_harness: str
    target_harness: str
    session_id: str
    task_ref: Optional[str] = None
    task_objective: Optional[str] = None
    subatomic_plan_ref: Optional[str] = None
    subatomic_step: Optional[str] = None
    uncommitted_files: List[str] = field(default_factory=list)
    recent_events: List[dict[str, Any]] = field(default_factory=list)
    checkpoint_hash: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HandoffEnvelope:
        return cls(**data)



def create_handoff(
    source_harness: str,
    target_harness: str,
    project_root: Path | str,
    task_ref: Optional[str] = None,
    task_objective: Optional[str] = None,
    subatomic_plan_ref: Optional[str] = None,
    subatomic_step: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> HandoffEnvelope:
    root = Path(project_root).resolve()
    handoff_id = new_cosmos_id()
    ts = _now()
    curr_corr = get_current_correlation()
    session_id = curr_corr.session_id

    uncommitted = _get_uncommitted_files(root)
    bus = get_telemetry_bus(root)
    recent_events = [e.to_dict() for e in bus.get_recent(limit=10)]

    base_payload = {
        "source_harness": source_harness,
        "target_harness": target_harness,
        "session_id": session_id,
        "task_ref": task_ref,
        "subatomic_plan_ref": subatomic_plan_ref,
        "uncommitted_files": uncommitted,
    }
    ckpt_hash = compute_checkpoint_hash(base_payload)

    envelope = HandoffEnvelope(
        handoff_id=handoff_id,
        timestamp=ts,
        source_harness=source_harness,
        target_harness=target_harness,
        session_id=session_id,
        task_ref=task_ref,
        task_objective=task_objective,
        subatomic_plan_ref=subatomic_plan_ref,
        subatomic_step=subatomic_step,
        uncommitted_files=uncommitted,
        recent_events=recent_events,
        checkpoint_hash=ckpt_hash,
        metadata=dict(metadata or {}),
    )

    handoffs_dir = root / ".cosmos" / "handoffs"
    handoffs_dir.mkdir(parents=True, exist_ok=True)
    target_file = handoffs_dir / f"{handoff_id.replace(':', '_')}.json"
    target_file.write_text(json.dumps(envelope.to_dict(), indent=2, sort_keys=True), encoding="utf-8")

    bus.emit(
        component=TripartiteComponent.COSMOS,
        category="continuity",
        action="handoff.prepared",
        payload={
            "handoff_id": handoff_id,
            "source": source_harness,
            "target": target_harness,
            "checkpoint_hash": ckpt_hash,
        },
    )

    return envelope


def resume_handoff(
    handoff_id: str,
    target_harness: str,
    project_root: Path | str,
) -> dict[str, Any]:
    root = Path(project_root).resolve()
    handoffs_dir = root / ".cosmos" / "handoffs"
    target_file = handoffs_dir / f"{handoff_id.replace(':', '_')}.json"

    if not target_file.is_file():
        raise FileNotFoundError(f"Handoff receipt not found: {handoff_id}")

    data = json.loads(target_file.read_text(encoding="utf-8"))
    envelope = HandoffEnvelope.from_dict(data)

    expected_hash = compute_checkpoint_hash(envelope.to_dict())
    if envelope.checkpoint_hash != expected_hash:
        raise ValueError(
            f"Checkpoint hash mismatch on handoff {handoff_id}: "
            f"expected {expected_hash}, recorded {envelope.checkpoint_hash}"
        )

    bus = get_telemetry_bus(root)
    bus.emit(
        component=TripartiteComponent.HARNESS,
        category="continuity",
        action="harness.switched",
        payload={
            "handoff_id": handoff_id,
            "from_harness": envelope.source_harness,
            "to_harness": target_harness,
            "session_id": envelope.session_id,
            "task_ref": envelope.task_ref,
        },
    )

    return {
        "resumed": True,
        "handoff_id": handoff_id,
        "source_harness": envelope.source_harness,
        "target_harness": target_harness,
        "session_id": envelope.session_id,
        "task_ref": envelope.task_ref,
        "task_objective": envelope.task_objective,
        "subatomic_plan_ref": envelope.subatomic_plan_ref,
        "subatomic_step": envelope.subatomic_step,
        "uncommitted_files_count": len(envelope.uncommitted_files),
        "checkpoint_hash": envelope.checkpoint_hash,
    }

