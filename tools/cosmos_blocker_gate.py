"""Blocker Reporting Gate (PV-G1 — owner executive decision, 2026-09-08).

No agent may report a blocker to the user without durable evidence that
the work was genuinely exhausted:

  1. at least THREE DISTINCT approaches attempted and failed, each with
     what was tried, the result, and why it failed;
  2. at least THREE sub-agents fanned out to attempt resolution, each
     with an assignment and a result, and the ORCHESTRATOR reviewed
     their findings — the failure persisted.

The gate INTERCEPTS unevidenced blocker reports: they are rejected with
an explicit directive to continue attempting (recording every attempt
durably as it goes). Approved blocker reports are ASSEMBLED FROM THE
EVIDENCE — what was done, what the sub-agents found, why the failure
stands — plus the agent's specific blocker claim and the decision it
needs from the user. Vague options are not a decision point.

Any recorded SUCCESS (an attempt or a sub-agent) invalidates the blocker:
the work can proceed, and reporting a blocker then is itself a violation.

This is the enforcement mechanism for the escalation rules in
docs/EXECUTION-PROTOCOL.md §17 and AC-032/AC-033; it complements the
autonomous continuation engine (escalate is gated here) and feeds
failed-hypothesis memory (PV-D1). All records are hash-chained and
tamper-evident. Efficiency: attempts are recorded as part of doing the
work — not as ceremony.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

from tools.cosmos_delta import load_effect_log

ATTEMPT_ACTION = "attempt.recorded"
FANOUT_ACTION = "subagent.fanout"
REVIEW_ACTION = "subagent.review"

MIN_ATTEMPTED_APPROACHES = 3
MIN_SUBAGENT_FANOUT = 3

DIRECTIVE = (
    "BLOCKER REPORT REJECTED - INSUFFICIENT EVIDENCE. Do not report this "
    "blocker to the user yet. Continue executing the task and record your "
    "work as you go: (1) record each distinct approach you attempt with "
    "record_attempt() - what you tried, the result, and why it failed; "
    "(2) fan out at least {min_subagents} sub-agents with "
    "record_subagent_fanout() and record your review of their results with "
    "record_fanout_review(); (3) re-submit the blocker only when every "
    "requirement is satisfied. If any attempt or sub-agent SUCCEEDS, the "
    "blocker is invalid - continue the work."
)


def _resolve_log_path(log_path: str | Path | None = None) -> Path:
    if log_path:
        return Path(log_path)
    env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
    if env:
        return Path(env)
    return Path.cwd() / ".cosmos" / "studio" / "effect-log.jsonl"


def _append(action: str, scope: dict[str, Any], actor: str,
            log_path: str | Path | None = None) -> dict[str, Any]:
    from tools import cosmos_studio_app
    from tools.cosmos_studio_app import _now_iso
    return cosmos_studio_app._append_effect_event(
        action,
        f"cosmos:{action.replace('.', ':')}:{uuid.uuid4()}",
        scope,
        _now_iso(),
        actor,
    )


def record_attempt(*, task_ref: str, approach: str, outcome: str,
                   result: str = "", failure_reason: str = "",
                   evidence_refs: list[str] | None = None,
                   actor: str = "cosmos:agent",
                   log_path: str | Path | None = None) -> dict[str, Any]:
    """Record one attempted approach for a task (outcome: failed|succeeded).

    Call this AS YOU WORK — each distinct approach is a durable, hash-
    chained record that the gate will later require.
    """
    if outcome not in ("failed", "succeeded"):
        raise ValueError("outcome must be 'failed' or 'succeeded'")
    scope = {
        "action": ATTEMPT_ACTION,
        "task_ref": task_ref,
        "approach": approach,
        "outcome": outcome,
        "result": result,
        "failure_reason": failure_reason,
        "evidence_refs": list(evidence_refs or []),
    }
    return _append(ATTEMPT_ACTION, scope, actor, log_path)


def record_subagent_fanout(*, task_ref: str, subagent_ref: str,
                           assignment: str, outcome: str,
                           result_summary: str = "",
                           actor: str = "cosmos:orchestrator",
                           log_path: str | Path | None = None) -> dict[str, Any]:
    """Record one fanned-out sub-agent: assignment, result, outcome."""
    if outcome not in ("failed", "succeeded"):
        raise ValueError("outcome must be 'failed' or 'succeeded'")
    scope = {
        "action": FANOUT_ACTION,
        "task_ref": task_ref,
        "subagent_ref": subagent_ref,
        "assignment": assignment,
        "outcome": outcome,
        "result_summary": result_summary,
    }
    return _append(FANOUT_ACTION, scope, actor, log_path)


def record_fanout_review(*, task_ref: str, fanout_refs: list[str],
                         conclusion: str,
                         actor: str = "cosmos:orchestrator",
                         log_path: str | Path | None = None) -> dict[str, Any]:
    """Record the orchestrator's review of the sub-agent fan-out results."""
    scope = {
        "action": REVIEW_ACTION,
        "task_ref": task_ref,
        "fanout_refs": list(fanout_refs),
        "conclusion": conclusion,
    }
    return _append(REVIEW_ACTION, scope, actor, log_path)


def _task_events(events: list[dict[str, Any]], task_ref: str) -> list[dict[str, Any]]:
    return [e for e in events
            if (e.get("scope") or {}).get("task_ref") == task_ref
            and e.get("action") in (ATTEMPT_ACTION, FANOUT_ACTION,
                                    REVIEW_ACTION)]


def evaluate_blocker_report(
    task_ref: str,
    *,
    log_path: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate whether a blocker report for a task is evidence-backed.

    Read-only projection over the durable records: requirement scoreboard,
    blocker-invalidating successes, and the missing-evidence directive.
    """
    events = _task_events(load_effect_log(_resolve_log_path(log_path)),
                          task_ref)
    attempts = [e for e in events if e.get("action") == ATTEMPT_ACTION]
    fanouts = [e for e in events if e.get("action") == FANOUT_ACTION]
    reviews = [e for e in events if e.get("action") == REVIEW_ACTION]

    distinct_approaches: dict[str, dict[str, Any]] = {}
    for attempt in attempts:
        key = (attempt["scope"].get("approach") or "").strip().lower()
        distinct_approaches.setdefault(key, attempt)
    distinct_count = len(distinct_approaches)

    successes = [e for e in attempts + fanouts
                 if (e.get("scope") or {}).get("outcome") == "succeeded"]

    approaches_satisfied = distinct_count >= MIN_ATTEMPTED_APPROACHES \
        and not successes
    fanout_satisfied = len(fanouts) >= MIN_SUBAGENT_FANOUT and not successes
    review_satisfied = bool(reviews) and not successes

    missing: list[str] = []
    if successes:
        for success in successes:
            scope_detail = (
                success["scope"].get("approach")
                or success["scope"].get("assignment")
            )
            missing.append(
                "BLOCKER INVALID: a recorded "
                f"{success['scope'].get('action')} SUCCEEDED "
                f"({scope_detail}) — the work can "
                "proceed; reporting a blocker now is a violation."
            )
    if not approaches_satisfied and not successes:
        missing.append(
            f"attempted-approach evidence: {distinct_count} distinct failed "
            f"approach(es) recorded, {MIN_ATTEMPTED_APPROACHES} required — "
            "record each approach with record_attempt() as you try it")
    if not fanout_satisfied and not successes:
        missing.append(
            f"sub-agent fan-out evidence: {len(fanouts)} fanned out, "
            f"{MIN_SUBAGENT_FANOUT} required — assign sub-agents with "
            "record_subagent_fanout()")
    if not review_satisfied and not successes and fanouts:
        missing.append(
            "orchestrator review of sub-agent results not recorded — "
            "record it with record_fanout_review()")

    can_report = (not successes and approaches_satisfied
                  and fanout_satisfied and review_satisfied)
    return {
        "task_ref": task_ref,
        "can_report_blocker": can_report,
        "attempted_approaches": {
            "count": distinct_count,
            "required": MIN_ATTEMPTED_APPROACHES,
            "satisfied": approaches_satisfied},
        "subagent_fanout": {
            "count": len(fanouts),
            "required": MIN_SUBAGENT_FANOUT,
            "satisfied": fanout_satisfied},
        "orchestrator_review_recorded": review_satisfied,
        "successes_recorded": len(successes),
        "missing_evidence": missing,
        "directive": (DIRECTIVE.format(min_subagents=MIN_SUBAGENT_FANOUT)
                      if missing else ""),
    }


def report_blocker(
    task_ref: str,
    *,
    blocker_claim: str,
    decision_needed: str,
    actor: str = "cosmos:agent",
    log_path: str | Path | None = None,
) -> dict[str, Any]:
    """Submit a blocker report THROUGH the gate.

    Insufficient durable evidence -> INTERCEPTED (the agent must keep
    working). Complete evidence -> the gate assembles the required
    disclosure from the durable records and durably records the approved
    blocker report itself.
    """
    evaluation = evaluate_blocker_report(task_ref, log_path=log_path)
    if not evaluation["can_report_blocker"]:
        return {
            "intercepted": True,
            "verdict": "BLOCKER REPORT REJECTED — INSUFFICIENT EVIDENCE",
            **{k: evaluation[k] for k in (
                "attempted_approaches", "subagent_fanout",
                "orchestrator_review_recorded", "successes_recorded",
                "missing_evidence", "directive")},
        }
    events = _task_events(load_effect_log(_resolve_log_path(log_path)),
                          task_ref)
    attempts = [e["scope"] for e in events
                if e.get("action") == ATTEMPT_ACTION]
    fanouts = [e["scope"] for e in events
               if e.get("action") == FANOUT_ACTION]
    reviews = [e["scope"] for e in events
               if e.get("action") == REVIEW_ACTION]
    review = reviews[-1] if reviews else None
    record = _append(
        "blocker.reported",
        {
            "action": "blocker.reported",
            "task_ref": task_ref,
            "blocker_claim": blocker_claim,
            "decision_needed": decision_needed,
            "attempted_approaches": [
                {"approach": a.get("approach"),
                 "failure_reason": a.get("failure_reason")}
                for a in attempts],
            "subagent_fanout": [
                {"subagent_ref": f.get("subagent_ref"),
                 "assignment": f.get("assignment"),
                 "result_summary": f.get("result_summary")}
                for f in fanouts],
            "orchestrator_review": (review or {}).get("conclusion"),
        },
        actor,
        log_path,
    )
    return {
        "intercepted": False,
        "verdict": "BLOCKER REPORT APPROVED — full evidence on record",
        "record": record,
        "report": record["scope"],
    }

