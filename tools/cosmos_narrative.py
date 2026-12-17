"""Cosmos narrative engine (PV-F2.1 — owner directive, 2026-09-08).

Translates durable records into customer-comprehensible stories:

    "Guardrail: Cosmos blocked Codex's attempt to modify the
     knowledge-lifecycle spec — you denied it."

    "Claim admitted: Provider X supports implicit OAuth flow —
     evidence: official docs (A-class)."

    "Failed approach remembered: Store tokens in localStorage —
     violates session security policy. Recall by another agent is not proven."

No new data: every narrative is extracted from the record's durable scope
(CD-003 — missing fields are omitted, never invented). Actor vocabulary is
translated into business roles via the actor registry. Narratives inform;
they never gate reasoning (I-08) or become authority (I-12).

Visual provenance (owner requirement — nothing from scratch): GitHub
Security/Dependabot alert cards (severity + expand), Vercel deployment
timeline (streaming status chips), cloud IAM principal tables (actor type
badges).
"""

from __future__ import annotations

from typing import Any

# --- Actor registry ---------------------------------------------------------

_ACTOR_DIRECTORY: dict[str, dict[str, str]] = {
    "cosmos:user": {"display": "Human approver — you", "kind": "human"},
    "cosmos:operator": {"display": "Operator — you", "kind": "human"},
    "cosmos:studio": {"display": "Cosmos — this system", "kind": "system"},
}

_HARNESS_DISPLAY = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "cline": "Cline",
    "opencode": "OpenCode",
    "deepseek-harness": "DeepSeek Harness",
}


def describe_actor(actor: str | None) -> dict[str, str]:
    """Translate an actor ref into a business-role display (honest fallback)."""
    ref = actor or "?"
    if ref in _ACTOR_DIRECTORY:
        return {"ref": ref, **_ACTOR_DIRECTORY[ref]}
    if ref.startswith("harness:"):
        slug = ref.split(":", 1)[1]
        name = _HARNESS_DISPLAY.get(slug, slug.replace("-", " ").title())
        return {"ref": ref, "display": f"{name} — your coding agent",
                "kind": "agent"}
    if ref.startswith("cosmos:"):
        return {"ref": ref, "display": f"Cosmos ({ref})", "kind": "system"}
    return {"ref": ref, "display": ref, "kind": "actor"}


# --- Event narratives -------------------------------------------------------

_SEVERITY_INFO = "info"
_SEVERITY_SUCCESS = "success"
_SEVERITY_INCIDENT = "incident"


def _effect_summary(scope: dict[str, Any]) -> str:
    """Human phrase for the material action an effect proposes."""
    action = scope.get("action")
    if action == "terminal.exec":
        return f"run `{scope.get('command', '?')}`"
    if action == "workspace.patch":
        return f"modify `{scope.get('path', '?')}`"
    if action == "chat.dispatch":
        return f"dispatch work to {scope.get('model', 'a model')}"
    if action:
        return f"perform `{action}`"
    return "perform an action"


def _task_phrase(scope: dict[str, Any]) -> str:
    task = scope.get("task_ref")
    return f" (task {task})" if task else ""


def _fields_from_scope(scope: dict[str, Any],
                       skip: set[str] | None = None) -> list[list[str]]:
    skip = skip or set()
    fields = []
    for key, value in scope.items():
        if key in skip or key == "action":
            continue
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value) if value else "—"
        fields.append([key, str(value)])
    return fields


def index_by_effect(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map effect_id -> its ORIGIN record (first occurrence, the proposal).

    Later records sharing an effect_id (approvals, denials, outcomes) need
    the origin to tell the full story ("denied Codex's proposal to…"), so
    the first occurrence wins.
    """
    index: dict[str, dict[str, Any]] = {}
    for event in events:
        effect_id = event.get("effect_id")
        if effect_id and effect_id not in index:
            index[effect_id] = event
    return index


def describe_event(record: dict[str, Any],
                   context: dict[str, dict[str, Any]] | None = None,
                   ) -> dict[str, Any]:
    """Translate one durable record into a customer narrative.

    Returns {severity, headline, actor, fields, related, raw}. `related`
    entries are {label, q} pairs the UI turns into one-click Investigate
    queries. CD-003: fields absent from the record are omitted, never
    invented.
    """
    context = context or {}
    action = record.get("action", "")
    scope = record.get("scope") or {}
    actor = describe_actor(record.get("actor"))
    related: list[dict[str, str]] = []

    if action == "submitted":
        headline = (f"{actor['display']} proposed to "
                    f"{_effect_summary(scope)}{_task_phrase(scope)}")
        severity = _SEVERITY_INFO

    elif action == "approved":
        origin = context.get(record.get("effect_id"))
        origin_actor = describe_actor((origin or {}).get("actor")) \
            if origin else None
        who = f" from {origin_actor['display']}" if origin_actor else ""
        headline = (f"{actor['display']} approved {who.strip() or 'the proposal'}"
                    f" — {_effect_summary(scope)}")
        severity = _SEVERITY_SUCCESS

    elif action == "denied":
        origin = context.get(record.get("effect_id"))
        origin_actor = describe_actor((origin or {}).get("actor")) \
            if origin else None
        who = f" {origin_actor['display']}'s" if origin_actor else " a"
        headline = (f"Guardrail: denied{who} proposal to "
                    f"{_effect_summary(scope)} — denial recorded; execution "
                    f"outcome requires separate evidence")
        severity = _SEVERITY_INCIDENT
        related.append({"label": "the original proposal",
                        "q": record.get("effect_id", "")})

    elif action == "completed":
        headline = f"Execution reported completed: {_effect_summary(scope)}"
        severity = _SEVERITY_SUCCESS

    elif action == "failed":
        headline = f"Execution failed: {_effect_summary(scope)}"
        severity = _SEVERITY_INCIDENT

    elif action == "chat.dispatch":
        model = scope.get("model") or "unknown model"
        status = scope.get("status_code")
        outcome = f" — HTTP {status}" if status is not None else ""
        headline = (f"Model dispatch attributed: {model}"
                    f"{_task_phrase(scope)}{outcome}")
        severity = _SEVERITY_INFO

    elif action == "claim.recorded":
        claim = scope.get("claim", "?")
        best = scope.get("best_class")
        required = scope.get("required_class")
        if scope.get("admitted") is True:
            headline = f"Claim admitted: {claim}"
            severity = _SEVERITY_SUCCESS
        elif scope.get("admitted") is False:
            headline = (f"Claim not admitted: {claim} — evidence is "
                        f"{best or 'ungraded'}-class; "
                        f"{required or 'a higher'}-class required")
            severity = _SEVERITY_INCIDENT
        else:
            headline = f"Claim recorded: {claim} — admission verdict unavailable"
            severity = _SEVERITY_INFO
        related.append({"label": "decisions citing this claim",
                        "q": record.get("effect_id", "")})

    elif action == "claim.invalidated":
        headline = (f"Evidence broken: claim {scope.get('claim_ref', '?')} "
                    f"invalidated — {scope.get('reason', 'reason recorded')}."
                    f" Decisions citing it need review.")
        severity = _SEVERITY_INCIDENT
        related.append({"label": "decisions citing this claim",
                        "q": scope.get("claim_ref", "")})

    elif action == "hypothesis.rejected":
        reason = scope.get("failure_reason")
        headline = (f"Failed approach recorded: {scope.get('hypothesis', '?')}"
                    f"{(' — ' + str(reason)) if reason else ''}"
                    " — recall by another agent is not proven")
        severity = _SEVERITY_SUCCESS

    elif action == "decision.recorded":
        refs = scope.get("claim_refs") or []
        headline = f"Decision made: {scope.get('decision', '?')}"
        severity = _SEVERITY_INFO
        for ref in refs:
            related.append({"label": "claim behind this decision", "q": ref})

    else:
        # Honest fallback for unknown actions — never invented detail.
        headline = f"{action or 'unknown event'} recorded"
        severity = _SEVERITY_INFO

    return {
        "severity": severity,
        "headline": headline,
        "actor": actor,
        "fields": _fields_from_scope(scope),
        "related": related,
        "raw": record,
    }
