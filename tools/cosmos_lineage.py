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
    if project_root:
        env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        if env:
            return Path(env)
        return Path(project_root) / ".cosmos" / "studio" / "effect-log.jsonl"
    from tools.cosmos_effect_log import _effect_log_path
    return _effect_log_path()


def _append(action: str, scope: dict[str, Any], actor: str,
            log_path: str | Path | None = None) -> dict[str, Any]:
    from tools import cosmos_effect_log
    from tools.cosmos_effect_log import _now_iso
    return cosmos_effect_log._append_effect_event(
        action,
        f"cosmos:{action.replace('.', ':')}:{uuid.uuid4()}",
        scope,
        _now_iso(),
        actor,
        log_path=log_path,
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
    return _append(CLAIM_ACTION, scope, actor, log_path)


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
    return _append(DECISION_ACTION, scope, actor, log_path)


def invalidate_claim(*, claim_ref: str, reason: str,
                     actor: str = "cosmos:studio",
                     log_path: str | Path | None = None) -> dict[str, Any]:
    """Record durable evidence that a claim is false."""
    scope = {
        "action": INVALIDATION_ACTION,
        "claim_ref": claim_ref,
        "reason": reason,
    }
    return _append(INVALIDATION_ACTION, scope, actor, log_path)


def impact_of_invalidation(claim_ref: str,
                           log_path: str | Path | None = None,
                           *,
                           root: Path | str | None = None) -> dict[str, Any]:
    """Project the downstream impact of an invalidated claim (read-only).

    Returns the invalidation record (if any), every recorded decision that
    cited the claim, and the distinct set of tasks those decisions belong
    to — the root-cause repair scope.

    Each real computation fires one best-effort ``effect:invalidation-impact``
    trigger record (LC1.33 G3) through ``record_trigger`` →
    ``.cosmos/triggers/decision-lineage-invalidation-impact.jsonl`` (schema
    ``cosmos.trigger-record/1``: ``head_sha`` = repository HEAD at fire time,
    ``result="impact-computed"``, detail = claim_ref + affected decision/task
    counts). The record is a side effect only — it never raises into the
    caller and never changes the projection shape. ``root`` is the repository
    the record binds (the invalidation production path passes it explicitly);
    by default it derives from the resolved effect log's location.
    """
    events = load_effect_log(_resolve_log_path(log_path, project_root=root))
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
    result = {
        "claim_ref": claim_ref,
        "invalidated": bool(invalidation),
        "invalidation_reason": ((invalidation or {}).get("scope") or {}).get("reason"),
        "affected_decisions": affected_decisions,
        "affected_tasks": sorted({d["task_ref"] for d in affected_decisions}),
    }
    _record_impact_trigger(claim_ref, result, log_path=log_path, root=root)
    return result


def _impact_root(log_path: str | Path | None, root: Path | str | None) -> Path:
    """Repository root for the firing record (derived, never raises)."""
    if root is not None:
        return Path(root)
    resolved = Path(_resolve_log_path(log_path))
    try:
        resolved = resolved.resolve()
    except OSError:
        resolved = resolved.absolute()
    parts = resolved.parts
    if ".cosmos" in parts:
        return Path(*parts[:parts.index(".cosmos")])
    return resolved.parent


def _record_impact_trigger(claim_ref: str, result: dict[str, Any], *,
                           log_path: str | Path | None = None,
                           root: Path | str | None = None) -> None:
    """Append one firing record (LC1.33 G3 — best-effort, never raises).

    Contract (LP3 handoff row "Decision lineage & invalidation impact")::

        record_trigger(root, 'decision-lineage-invalidation-impact',
                       'effect:invalidation-impact', 'impact-computed',
                       source='tools/cosmos_lineage.py impact_of_invalidation',
                       detail={'claim_ref': ..., 'affected_decisions': n,
                               'affected_tasks': n})
    """
    try:
        from tools.cosmos_session_start import record_trigger
        record_trigger(
            _impact_root(log_path, root),
            "decision-lineage-invalidation-impact",
            "effect:invalidation-impact",
            "impact-computed",
            source="tools/cosmos_lineage.py impact_of_invalidation",
            detail={
                "claim_ref": claim_ref,
                "affected_decisions": len(result.get("affected_decisions") or []),
                "affected_tasks": len(result.get("affected_tasks") or []),
            },
        )
    except Exception:  # noqa: BLE001 - a firing record is best-effort by contract
        return
