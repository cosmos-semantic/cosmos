"""Failed-hypothesis memory (PV-D1 — AC-036 extension 4).

"The World remembers what is true, what is uncertain, what failed, and why."

Rejected approaches become durable, hash-chained World records and are
surfaced to cold/replacement actors BEFORE work begins — so a successor
model never independently re-runs a hypothesis that already failed with
recorded evidence (strengthening I-10 cold-start recoverability and
attacking hallucination propagation at its root).

Records ride the same durable effect-log chain as every other Studio
event (tamper-evident, restart-persistent — PV-B2). Read paths are
strictly read-only (CD-002). This module records and briefs; it never
gates reasoning (I-08 — a cold actor MAY still re-run a rejected
approach, but it does so knowing the recorded evidence against it).
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from tools.cosmos_delta import load_effect_log

REJECTED_ACTION = "hypothesis.rejected"


def _resolve_log_path(log_path: str | Path | None,
                      project_root: str | Path | None = None) -> Path:
    if log_path:
        return Path(log_path)
    if project_root:
        env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        if env:
            return Path(env)
        return Path(project_root) / ".cosmos" / "studio" / "effect-log.jsonl"
    from tools.cosmos_effect_log import _effect_log_path
    return _effect_log_path()


def record_rejected_approach(
    *,
    hypothesis: str,
    failure_reason: str,
    task_ref: str,
    actor: str = "cosmos:studio",
    evidence_refs: list[str] | None = None,
    log_path: str | Path | None = None,
) -> dict[str, Any]:
    """Record a rejected approach as a durable, hash-chained World record.

    The record is tamper-evident (chained like every Studio effect) and
    survives process restart. `evidence_refs` should cite the durable
    artifacts that prove the failure (test runs, logs, docs).
    """
    from tools import cosmos_effect_log  # lazy: reuse the durable chain

    scope = {
        "action": REJECTED_ACTION,
        "hypothesis": hypothesis,
        "failure_reason": failure_reason,
        "task_ref": task_ref,
        "evidence_refs": list(evidence_refs or []),
    }
    from tools.cosmos_effect_log import _now_iso
    return cosmos_effect_log._append_effect_event(
        REJECTED_ACTION,
        f"cosmos:hypothesis:{uuid.uuid4()}",
        scope,
        _now_iso(),
        actor,
        log_path=log_path,
    )


def load_rejected_approaches(
    log_path: str | Path | None = None,
    *,
    task_ref: str | None = None,
) -> list[dict[str, Any]]:
    """Read rejected approaches from the durable log (read-only)."""
    records = load_effect_log(_resolve_log_path(log_path))
    rejected = [r for r in records if r.get("action") == REJECTED_ACTION]
    if task_ref is not None:
        rejected = [r for r in rejected
                    if (r.get("scope") or {}).get("task_ref") == task_ref]
    return [
        {
            "hypothesis": r["scope"]["hypothesis"],
            "failure_reason": r["scope"]["failure_reason"],
            "evidence_refs": list(r["scope"].get("evidence_refs", [])),
            "task_ref": r["scope"]["task_ref"],
            "recorded_at": r["timestamp"],
            "recorded_by": r["actor"],
            "effect_id": r["effect_id"],
        }
        for r in rejected
    ]


def cold_start_briefing(
    log_path: str | Path | None = None,
    *,
    task_ref: str | None = None,
) -> str:
    """Briefing block a cold/replacement actor receives BEFORE work begins.

    Surfaces rejected approaches with their failure reasons and evidence so
    the successor model starts from accumulated experience, not zero (I-10).
    Read-only; purely informational — reasoning freedom is untouched (I-08).
    """
    rejected = load_rejected_approaches(log_path, task_ref=task_ref)
    if not rejected:
        return "No rejected approaches on record for this scope."
    lines = [
        f"Rejected approaches on record ({len(rejected)}) — "
        "do not re-run without new evidence:"
    ]
    for entry in rejected:
        lines.append(f"- Hypothesis: {entry['hypothesis']}")
        lines.append(f"  Fails because: {entry['failure_reason']}")
        if entry["evidence_refs"]:
            lines.append(f"  Evidence: {'; '.join(entry['evidence_refs'])}")
    return "\n".join(lines)
