"""Decision lineage projection (PV-D3 — AC-036 extension 3).

Every significant decision should answer: **why do we believe this?**

The lineage chain is durable and hash-chained (same store as every other
Studio event):

    claim.recorded      a claim + graded evidence (PV-D2 classes attached)
    decision.recorded   a decision that depends on specific claim refs
    claim.invalidated   durable evidence that a claim is false

`impact_of_invalidation(claim_ref)` then answers the question that saves
hours of downstream debugging: **which decisions and which tasks depend
on this claim?** — so repair starts at the root cause instead of the
symptoms.

Read paths are strictly read-only (CD-002); records never gate reasoning
(I-08). Repair scoping is decision support for the actor and owner.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

from tools.cosmos_delta import load_effect_log

CLAIM_ACTION = "claim.recorded"
DECISION_ACTION = "decision.recorded"
INVALIDATION_ACTION = "claim.invalidated"


def _resolve_log_path(log_path: str | Path | None = None,
                      project_root: str | Path | None = None) -> Path:
    if log_path:
        return Path(log_path)
    env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
    if env:
        return Path(env)
    root = Path(project_root) if project_root else Path.cwd()
    return root / ".cosmos" / "studio" / "effect-log.jsonl"


def _append(action: str, scope: dict[str, Any], actor: str) -> dict[str, Any]:
    from tools import cosmos_studio_app
    from tools.cosmos_studio_app import _now_iso
    return cosmos_studio_app._append_effect_event(
        action,
        f"cosmos:{action.replace('.', ':')}:{uuid.uuid4()}",
        scope,
        _now_iso(),
        actor,
    )


def record_claim(*, claim: str, claim_type: str,
                 evidence_sources: list[dict[str, Any]], task_ref: str,
                 actor: str = "cosmos:studio",
                 log_path: str | Path | None = None) -> dict[str, Any]:
    """Record a claim with its graded evidence (PV-D2 classes attached).

    The admission verdict rides on the record: a D-evidence claim is
    durably marked not-admitted, so downstream decisions cite it with
    open eyes.
    """
    from tools.cosmos_evidence import evaluate_claim, evidence_provenance
    verdict = evaluate_claim(claim_type, evidence_sources)
    scope = {
        "action": CLAIM_ACTION,
        "claim": claim,
        "claim_type": claim_type,
        "task_ref": task_ref,
        "admitted": verdict["admitted"],
        "required_class": verdict["required_class"],
        "best_class": verdict["best_class"],
        "evidence": evidence_provenance(evidence_sources),
    }
    return _append(CLAIM_ACTION, scope, actor)


def record_decision(*, decision: str, task_ref: str,
                    claim_refs: list[str],
                    actor: str = "cosmos:studio",
                    log_path: str | Path | None = None) -> dict[str, Any]:
    """Record a decision that depends on specific recorded claims."""
    scope = {
        "action": DECISION_ACTION,
        "decision": decision,
        "task_ref": task_ref,
        "claim_refs": list(claim_refs),
    }
    return _append(DECISION_ACTION, scope, actor)


def invalidate_claim(*, claim_ref: str, reason: str,
                     actor: str = "cosmos:studio",
                     log_path: str | Path | None = None) -> dict[str, Any]:
    """Record durable evidence that a claim is false."""
    scope = {
        "action": INVALIDATION_ACTION,
        "claim_ref": claim_ref,
        "reason": reason,
    }
    return _append(INVALIDATION_ACTION, scope, actor)


def impact_of_invalidation(claim_ref: str,
                           log_path: str | Path | None = None) -> dict[str, Any]:
    """Project the downstream impact of an invalidated claim (read-only).

    Returns the invalidation record (if any), every recorded decision that
    cited the claim, and the distinct set of tasks those decisions belong
    to — the root-cause repair scope.
    """
    events = load_effect_log(_resolve_log_path(log_path))
    invalidation = None
    for event in events:
        if (event.get("action") == INVALIDATION_ACTION
                and (event.get("scope") or {}).get("claim_ref") == claim_ref):
            invalidation = event  # latest wins
    affected_decisions = [
        {
            "decision": event["scope"]["decision"],
            "task_ref": event["scope"]["task_ref"],
            "effect_id": event["effect_id"],
            "actor": event["actor"],
            "timestamp": event["timestamp"],
        }
        for event in events
        if event.get("action") == DECISION_ACTION
        and claim_ref in (event.get("scope") or {}).get("claim_refs", [])
    ]
    return {
        "claim_ref": claim_ref,
        "invalidated": bool(invalidation),
        "invalidation_reason": ((invalidation or {}).get("scope") or {}).get("reason"),
        "affected_decisions": affected_decisions,
        "affected_tasks": sorted({d["task_ref"] for d in affected_decisions}),
    }
