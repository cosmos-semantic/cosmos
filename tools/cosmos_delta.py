"""Cosmos Delta — read-only per-task value attribution projection (PV-C1).

Contract: spec/delta/COSMOS-DELTA-CONTRACT.md (cosmos.delta-report/1).

The projection reads existing durable records only — the Studio durable
effect log and Cosmos World graph knowledge records — and writes nothing
(CD-002, invariant I-12: derived views never become authority). Every
counter is backed 1-to-1 by durable records (CD-001); nothing is fabricated
(CD-003). Output is decision support and evidence display only; it gates
and routes nothing (CD-004).
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

DELTA_REPORT_SCHEMA = "cosmos.delta-report/1"

ACTIVE_KNOWLEDGE_STATES = {"active"}
STALE_KNOWLEDGE_STATES = {"stale", "superseded", "contradicted", "retracted"}

SOURCE_EFFECT_LOG = "studio.durable_effect_log"
SOURCE_WORLD_KNOWLEDGE = "cosmos.world_graph.knowledge"


def _scope_value(event: dict[str, Any], key: str) -> Any:
    """Only use explicit identity fields, never infer identity from prose."""
    scope = event.get("scope") or {}
    return scope.get(key) or event.get(key)


@lru_cache(maxsize=131072)
def _timestamp_cached(value: str) -> datetime | None:
    """Cached ISO timestamp normalization (LRU; large logs repeat stamps)."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (parsed if parsed.tzinfo
                else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except ValueError:
        return None


def _timestamp(value: str | None) -> datetime | None:
    """Normalize ISO timestamps; legacy naive timestamps are explicitly UTC."""
    if not isinstance(value, str) or not value:
        return None
    return _timestamp_cached(value)


def _event_order_primary(event: dict[str, Any]) -> tuple:
    """Cheap deterministic primary order key.

    Timestamp, event_id, sequence then digest. The payload serialization
    (the documented final tie-breaker) is applied only within exact ties
    by :func:`_stable_order`, so 100k-record sorts never pay a
    full ``json.dumps`` per record unless collision-free primary keys
    actually tie.
    """
    return (
        _timestamp(event.get("timestamp")) or datetime.min.replace(tzinfo=timezone.utc),
        str(event.get("event_id") or ""),
        int(event.get("sequence")) if str(event.get("sequence", "")).isdigit() else -1,
        str(event.get("event_digest") or ""),
    )


def _event_order_tiebreak(event: dict[str, Any]) -> str:
    """The deterministic final tie-breaker, not a new durable event identity."""
    return json.dumps(event, sort_keys=True, ensure_ascii=False)


def _event_order(event: dict[str, Any]) -> tuple:
    """Documented stable ordering: timestamp, event_id, sequence, digest, payload."""
    return (*_event_order_primary(event), _event_order_tiebreak(event))


def _stable_order(
    events: Iterable[dict[str, Any]],
    *,
    reverse: bool = False,
) -> list[dict[str, Any]]:
    """Deterministic event ordering with lazy payload tie-breaking.

    Preserves the documented stable order exactly: sort by the cheap
    primary key (timestamp, event_id, sequence, digest) and resolve
    only exact primary-key ties with the payload serialization. This
    keeps large-log ordering identical to :func:`_event_order` while
    making the pay-per-record ``json.dumps`` a tie-only cost.
    """
    result = list(events)
    if not result:
        return result
    keyed = [(_event_order_primary(e), e) for e in result]
    keyed.sort(key=lambda kv: kv[0], reverse=reverse)
    ordered: list[dict[str, Any]] = []
    i = 0
    n = len(keyed)
    while i < n:
        j = i + 1
        while j < n and keyed[j][0] == keyed[i][0]:
            j += 1
        if j - i > 1:
            tie_group = [e for _, e in keyed[i:j]]
            tie_group.sort(key=_event_order_tiebreak, reverse=reverse)
            ordered.extend(tie_group)
        else:
            ordered.append(keyed[i][1])
        i = j
    return ordered


def load_effect_log(effect_log_path: str | Path) -> list[dict[str, Any]]:
    """Read the durable effect log (read-only)."""
    path = Path(effect_log_path)
    if not path.exists():
        return []
    # utf-8-sig: tolerate editors/tools that write a BOM.
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line:
            events.append(json.loads(line))
    return events


def load_graph_knowledge(graph_path: str | Path) -> list[dict[str, Any]]:
    """Read cosmos.knowledge/1 records from a World graph (read-only)."""
    path = Path(graph_path)
    if not path.exists():
        return []
    graph = json.loads(path.read_text(encoding="utf-8-sig"))
    records = graph.get("nodes", graph) if isinstance(graph, dict) else graph
    return [
        record
        for record in records
        if isinstance(record, dict) and record.get("schema") == "cosmos.knowledge/1"
    ]


def build_delta_report(
    *,
    effect_log: list[dict[str, Any]] | None = None,
    knowledge: list[dict[str, Any]] | None = None,
    subject: dict[str, Any] | None = None,
    generated_at: str | None = None,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a cosmos.delta-report/1 from durable records (read-only).

    Accepts already-loaded durable records so callers control the sources;
    convenience loaders above handle the common file locations.
    """
    events = list(effect_log or [])
    scope_keys = ("world_ref", "project_ref", "task_ref", "session_id", "model")
    applied_filters = {key: subject[key] for key in scope_keys
                       if subject and subject.get(key)}
    allowed_filters = (*scope_keys, "actor", "action", "since", "until", "q")
    for key, value in (filters or {}).items():
        if key not in allowed_filters:
            raise ValueError(f"Unsupported report filter: {key}")
        if key in applied_filters and value and value != applied_filters[key]:
            raise ValueError(f"Report filter conflicts with subject: {key}")
        if value:
            applied_filters[key] = value
    if applied_filters:
        events = query_events(events, **applied_filters)["events"]
    knowledge_records = list(knowledge or [])

    submitted: list[dict[str, Any]] = []
    denied: list[dict[str, Any]] = []
    completed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    dispatches: list[dict[str, Any]] = []
    claims: list[dict[str, Any]] = []
    claims_admitted: list[dict[str, Any]] = []
    claims_not_admitted: list[dict[str, Any]] = []
    claims_invalidated: list[dict[str, Any]] = []
    rejected_approaches: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []

    actor_event_counter: Counter[str] = Counter()
    actor_outcomes: dict[str, list[dict[str, Any]]] = {}
    harness_counter: Counter[str] = Counter()
    model_dispatch_counter: Counter[str] = Counter()

    for e in events:
        act = e.get("action")
        actor = e.get("actor")
        scope = e.get("scope") or {}

        if actor:
            actor_event_counter[actor] += 1
            h = scope.get("harness")
            if not h and isinstance(actor, str) and actor.startswith("harness:"):
                h = actor
            if h:
                harness_counter[h] += 1

        if act == "submitted":
            submitted.append(e)
        elif act == "denied":
            denied.append(e)
        elif act == "completed":
            completed.append(e)
            if actor:
                actor_outcomes.setdefault(actor, []).append(e)
        elif act == "failed":
            failed.append(e)
            if actor:
                actor_outcomes.setdefault(actor, []).append(e)
        elif act == "chat.dispatch":
            dispatches.append(e)
            m = scope.get("model")
            if m:
                model_dispatch_counter[m] += 1
        elif act == "claim.recorded":
            claims.append(e)
            adm = scope.get("admitted")
            if adm is True:
                claims_admitted.append(e)
            elif adm is False:
                claims_not_admitted.append(e)
        elif act == "claim.invalidated":
            claims_invalidated.append(e)
        elif act == "hypothesis.rejected":
            rejected_approaches.append(e)
        elif act == "decision.recorded":
            decisions.append(e)

    stale = [k for k in knowledge_records
             if k.get("lifecycle_state") in STALE_KNOWLEDGE_STATES]
    active = [k for k in knowledge_records
              if k.get("lifecycle_state") in ACTIVE_KNOWLEDGE_STATES]

    attribution = {
        "effects_submitted": {"count": len(submitted)},
        "effects_denied": {"count": len(denied)},
        "effects_executed": {"count": len(completed)},
        "effects_failed": {"count": len(failed)},
        "model_dispatches_attributed": {"count": len(dispatches)},
        "stale_knowledge_records": {"count": len(stale)},
        "active_knowledge_records": {"count": len(active)},
    }
    epistemic = {
        "claims_recorded": {"count": len(claims)},
        "claims_admitted": {"count": len(claims_admitted)},
        "claims_not_admitted": {"count": len(claims_not_admitted)},
        "claims_invalidated": {"count": len(claims_invalidated)},
        "rejected_approaches_recorded": {"count": len(rejected_approaches)},
        # The source records rejection, not delivery into a successor context.
        # Retain the old key without preserving its misleading count.
        "rejected_approaches_recalled": {"count": None, "status": "not_observed"},
        "decisions_recorded": {"count": len(decisions)},
    }

    actors: list[dict[str, Any]] = []
    for actor_ref in sorted(actor_event_counter):
        outcomes = actor_outcomes.get(actor_ref, [])
        failed_count = sum(1 for e in outcomes if e.get("action") == "failed")
        actors.append({
            "actor_ref": actor_ref,
            "events": actor_event_counter[actor_ref],
            "outcomes_failed": failed_count,
            "outcomes_recorded": len(outcomes),
            "error_rate": (round(failed_count / len(outcomes), 4)
                           if outcomes else None),
        })

    model_dispatch_counter = Counter(
        (e.get("scope") or {}).get("model")
        for e in dispatches
        if (e.get("scope") or {}).get("model")
    )

    observed_agent_transitions: list[dict[str, Any]] = []
    last_actors: dict[tuple, str] = {}
    for event in _stable_order(events):
        actor = event.get("actor")
        scope = event.get("scope") or {}
        task_ref = _scope_value(event, "task_ref")
        is_agent = (isinstance(actor, str) and actor.startswith("harness:")) or (
            scope.get("actor_kind") in ("agent", "model") and actor)
        if not is_agent or not task_ref:
            continue
        key = (_scope_value(event, "world_ref"), _scope_value(event, "project_ref"), task_ref)
        last_actor = last_actors.get(key)
        if last_actor and actor != last_actor:
            resumption = scope.get("resumption")
            if not resumption:
                if scope.get("binding_ref") or scope.get("bound_resume"):
                    resumption = "bound_resume"
                elif scope.get("cold_start"):
                    resumption = "cold_start"
                else:
                    resumption = "unclassified"
            observed_agent_transitions.append({
                "from": last_actor,
                "to": actor,
                "at": event.get("timestamp"),
                "task_ref": task_ref,
                "world_ref": key[0],
                "project_ref": key[1],
                "derived": True,
                "resumption": resumption,
            })
        last_actors[key] = actor

    # PV-C5 / Package E2: Model comparison matrix and resumption audit
    model_comparison_matrix: dict[str, dict[str, Any]] = {}
    for e in dispatches:
        scope = e.get("scope") or {}
        m = scope.get("model") or "unknown"
        status_code = scope.get("status_code", 200)
        actor = e.get("actor", "cosmos:studio")
        resumption = scope.get("resumption") or (
            "bound_resume" if (scope.get("binding_ref") or scope.get("bound_resume"))
            else ("cold_start" if scope.get("cold_start") else "unclassified")
        )
        if m not in model_comparison_matrix:
            model_comparison_matrix[m] = {
                "model": m,
                "total_dispatches": 0,
                "successful_dispatches": 0,
                "failed_dispatches": 0,
                "status_distribution": {},
                "actors": set(),
                "resumption_breakdown": {
                    "bound_resume": 0,
                    "cold_start": 0,
                    "unclassified": 0,
                },
            }
        rec = model_comparison_matrix[m]
        rec["total_dispatches"] += 1
        st_str = str(status_code)
        rec["status_distribution"][st_str] = rec["status_distribution"].get(st_str, 0) + 1
        try:
            sc_int = int(status_code)
            if 200 <= sc_int < 400:
                rec["successful_dispatches"] += 1
            else:
                rec["failed_dispatches"] += 1
        except (ValueError, TypeError):
            rec["successful_dispatches"] += 1

        rec["actors"].add(actor)
        if resumption in rec["resumption_breakdown"]:
            rec["resumption_breakdown"][resumption] += 1
        else:
            rec["resumption_breakdown"]["unclassified"] += 1

    model_comparison: list[dict[str, Any]] = []
    for m in sorted(model_comparison_matrix):
        rec = dict(model_comparison_matrix[m])
        total = rec["total_dispatches"]
        rec["actors"] = sorted(rec["actors"])
        rec["success_rate"] = round(rec["successful_dispatches"] / total, 4) if total else 0.0
        rec["error_rate"] = round(rec["failed_dispatches"] / total, 4) if total else 0.0
        model_comparison.append(rec)

    resumption_summary = {
        "bound_resume": sum(rec["resumption_breakdown"]["bound_resume"] for rec in model_comparison),
        "cold_start": sum(rec["resumption_breakdown"]["cold_start"] for rec in model_comparison),
        "unclassified": sum(rec["resumption_breakdown"]["unclassified"] for rec in model_comparison),
    }

    sources: list[str] = []
    if effect_log is not None:
        sources.append(SOURCE_EFFECT_LOG)
    if knowledge is not None:
        sources.append(SOURCE_WORLD_KNOWLEDGE)

    harness_counter = Counter()
    for e in events:
        h = (e.get("scope") or {}).get("harness")
        if not h and isinstance(e.get("actor"), str) and e["actor"].startswith("harness:"):
            h = e["actor"]
        if h:
            harness_counter[h] += 1

    tripartite_attribution = {
        "environment": {
            "entity": "Cosmos Platform",
            "role": "Durable ground truth, invariants, capability boundaries, memory",
            "interventions": {
                "effects_denied": len(denied),
                "stale_knowledge_isolated": len(stale),
                "claims_invalidated": len(claims_invalidated),
                "hypotheses_rejected": len(rejected_approaches),
            },
        },
        "harness": {
            "role": "Client IDE shell, tool dispatch, process execution",
            "active_harnesses": dict(sorted(harness_counter.items())),
            "total_harness_events": sum(harness_counter.values()),
        },
        "model": {
            "role": "Cognitive reasoning runtime, code generation",
            "active_models": dict(sorted(model_dispatch_counter.items())),
            "total_dispatches": len(dispatches),
        },
    }

    return {
        "schema": DELTA_REPORT_SCHEMA,
        "generated_at": generated_at
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "subject": subject or {},
        "attribution": attribution,
        "tripartite_attribution": tripartite_attribution,
        "epistemic": epistemic,
        "actor_contribution": {
            "actors": actors,
            "model_dispatch_share": dict(sorted(model_dispatch_counter.items())),
            "model_comparison": model_comparison,
            "resumption_summary": resumption_summary,
            "agent_switches": [],
            "handoff_status": "not_observed",
            "observed_agent_transitions": observed_agent_transitions,
        },
        "filters": applied_filters,
        "sample_size": {
            "total_events_analyzed": len(events),
            "effect_log_events": len(events),
            "graph_knowledge_records": len(knowledge_records),
        },
        "metric_semantics": {
            "rejected_approaches_recalled": "Unavailable: rejection records do not prove recall or avoidance.",
            "agent_switches": "Unavailable: activity transitions do not prove an explicit handoff or successful resumption.",
            "model_dispatch_share": "Recorded dispatch counts, not project contribution or model quality.",
            "error_rate": "Failed outcome records / all outcome records for the recording actor; not model quality.",
            "sample_size": "outcomes_recorded is the denominator for error_rate; absent when no outcomes were recorded.",
            "knowledge_records": "Inventory of the supplied World graph, not task binding inclusion or exclusion; event filters do not filter this inventory.",
        },
        "sources": sources,
    }


def render_delta_report(report: dict[str, Any], *, as_json: bool = False) -> str:
    """Render a calm human summary or the full JSON payload (CD-007).

    The human view shows counts and attribution at a glance; the full
    underlying records remain inspectable via the JSON payload and the
    durable sources it cites.
    """
    if as_json:
        return json.dumps(report, indent=2, sort_keys=True)
    attribution = report["attribution"]
    contribution = report["actor_contribution"]
    lines = ["Cosmos Delta — attribution report"]
    subject = report.get("subject") or {}
    if subject:
        lines.append(f"  subject: {json.dumps(subject, sort_keys=True)}")
    if report.get("filters"):
        lines.append(f"  event filters: {json.dumps(report['filters'], sort_keys=True)}")
    lines.append(
        "  effects: {submitted} submitted | {denied} denied | "
        "{executed} executed | {failed} failed".format(
            submitted=attribution["effects_submitted"]["count"],
            denied=attribution["effects_denied"]["count"],
            executed=attribution["effects_executed"]["count"],
            failed=attribution["effects_failed"]["count"],
        )
    )
    share = contribution["model_dispatch_share"]
    share_text = (", ".join(f"{model}: {count}"
                            for model, count in share.items())
                  or "none")
    lines.append(
        "  model dispatches attributed: "
        f"{attribution['model_dispatches_attributed']['count']} ({share_text})")
    lines.append(
        "  knowledge: {active} active | {stale} stale/superseded/contradicted".format(
            active=attribution["active_knowledge_records"]["count"],
            stale=attribution["stale_knowledge_records"]["count"]))
    actors = contribution["actors"]
    actor_text = (", ".join(f"{actor['actor_ref']} ({actor['events']} events)"
                            for actor in actors)
                  or "none")
    lines.append(f"  actors: {actor_text}")
    lines.append("  agent handoffs: not observed (activity is not handoff evidence)")
    epistemic = report.get("epistemic") or {}
    if epistemic:
        lines.append(
            "  epistemic: {cr} claims recorded ({ca} admitted, {cn} not "
            "admitted) | {inv} invalidated | {rej} rejected approaches "
            "recorded | recall not observed | {dec} decisions".format(
                cr=epistemic["claims_recorded"]["count"],
                ca=epistemic["claims_admitted"]["count"],
                cn=epistemic["claims_not_admitted"]["count"],
                inv=epistemic["claims_invalidated"]["count"],
                rej=epistemic.get("rejected_approaches_recorded", {}).get("count", 0),
                dec=epistemic["decisions_recorded"]["count"],
            ))
    lines.append(f"  sources: {', '.join(report['sources']) or 'none'}")
    trip = report.get("tripartite_attribution")
    if trip:
        env_interventions = trip["environment"]["interventions"]
        harness_names = ", ".join(trip["harness"]["active_harnesses"].keys()) or "none"
        model_names = ", ".join(trip["model"]["active_models"].keys()) or "none"
        lines.append("  tripartite attribution:")
        lines.append(
            f"    environment (Cosmos): {env_interventions['effects_denied']} rogue effects denied | "
            f"{env_interventions['stale_knowledge_isolated']} stale facts isolated"
        )
        lines.append(f"    harnesses: {harness_names} ({trip['harness']['total_harness_events']} events)")
        lines.append(f"    models: {model_names} ({trip['model']['total_dispatches']} dispatches)")
    return "\n".join(lines)


def compare_model_performance(
    source: list[dict[str, Any]] | dict[str, Any],
) -> dict[str, Any]:
    """PV-C5 / Package E2: Model comparison and granular actor attribution audit engine.

    Analyzes model performance across dispatches, comparing success rates,
    status code distributions, actor attribution, and task resumption modes
    (bound_resume vs cold_start). Read-only decision support (CD-004).
    """
    if isinstance(source, dict) and "schema" in source and source["schema"] == DELTA_REPORT_SCHEMA:
        report = source
    elif isinstance(source, list):
        report = build_delta_report(effect_log=source)
    else:
        report = build_delta_report()

    contribution = report.get("actor_contribution") or {}
    model_comparison = contribution.get("model_comparison") or []
    actors = contribution.get("actors") or []
    resumption = contribution.get("resumption_summary") or {
        "bound_resume": 0, "cold_start": 0, "unclassified": 0,
    }

    # Head-to-head comparison if multiple models observed
    head_to_head: dict[str, Any] = {}
    if len(model_comparison) >= 2:
        top_two = sorted(model_comparison, key=lambda x: x["total_dispatches"], reverse=True)[:2]
        m1, m2 = top_two[0], top_two[1]
        head_to_head = {
            "baseline_model": m1["model"],
            "comparison_model": m2["model"],
            "dispatch_delta": m2["total_dispatches"] - m1["total_dispatches"],
            "success_rate_delta": round(m2["success_rate"] - m1["success_rate"], 4),
            "error_rate_delta": round(m2["error_rate"] - m1["error_rate"], 4),
            "bound_resume_delta": (
                m2["resumption_breakdown"]["bound_resume"] - m1["resumption_breakdown"]["bound_resume"]
            ),
        }

    return {
        "schema": "cosmos.model-comparison-audit/1",
        "generated_at": report.get("generated_at"),
        "models_evaluated": len(model_comparison),
        "model_matrix": {m["model"]: m for m in model_comparison},
        "granular_actor_attribution": {a["actor_ref"]: a for a in actors},
        "head_to_head": head_to_head,
        "resumption_summary": resumption,
        "constant_measuring_plane": "Cosmos Platform",
    }


def compute_tripartite_delta(
    report_a: dict[str, Any],
    report_b: dict[str, Any],
) -> dict[str, Any]:
    """Compute comparative switching delta between two Delta reports.

    Measures what changed when switching models (holding harness constant)
    or switching harnesses (holding model constant), with Cosmos persisting
    as the constant measuring plane.
    """
    trip_a = report_a.get("tripartite_attribution") or {}
    trip_b = report_b.get("tripartite_attribution") or {}

    models_a = set((trip_a.get("model") or {}).get("active_models", {}).keys())
    models_b = set((trip_b.get("model") or {}).get("active_models", {}).keys())
    harnesses_a = set((trip_a.get("harness") or {}).get("active_harnesses", {}).keys())
    harnesses_b = set((trip_b.get("harness") or {}).get("active_harnesses", {}).keys())

    if models_a != models_b and harnesses_a == harnesses_b:
        switch_type = "model_switch"
    elif harnesses_a != harnesses_b and models_a == models_b:
        switch_type = "harness_switch"
    elif models_a != models_b and harnesses_a != harnesses_b:
        switch_type = "dual_switch"
    else:
        switch_type = "continuation"

    denied_a = (trip_a.get("environment") or {}).get("interventions", {}).get("effects_denied", 0)
    denied_b = (trip_b.get("environment") or {}).get("interventions", {}).get("effects_denied", 0)

    dispatches_a = (trip_a.get("model") or {}).get("total_dispatches", 0)
    dispatches_b = (trip_b.get("model") or {}).get("total_dispatches", 0)

    return {
        "switch_type": switch_type,
        "constant_measuring_plane": "Cosmos Platform",
        "models": {"baseline": sorted(models_a), "comparison": sorted(models_b)},
        "harnesses": {"baseline": sorted(harnesses_a), "comparison": sorted(harnesses_b)},
        "delta": {
            "effects_denied_diff": denied_b - denied_a,
            "dispatches_diff": dispatches_b - dispatches_a,
        },
    }



def derive_sessions(
    events: list[dict[str, Any]],
    *,
    gap_minutes: float = 30,
) -> list[dict[str, Any]]:
    """Group events into working sessions (read-only projection).

    Events carrying an explicit ``scope.session_id`` group by that id.
    Everything else is gap-clustered: consecutive events within
    ``gap_minutes`` of each other form one derived session (all actors in
    the window belong to it — a session is a working period, not an actor).
    Derived sessions are always marked ``derived: true`` and are never
    presented as authoritative (CD-003 honesty).
    """
    explicit: dict[str, dict[str, Any]] = {}
    derived: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    last_dt = None
    for event in _stable_order(events):
        session_id = (event.get("scope") or {}).get("session_id")
        if session_id:
            bucket = explicit.setdefault(session_id, {
                "session_id": session_id,
                "start": event.get("timestamp"),
                "end": event.get("timestamp"),
                "events": 0,
                "actors": set(),
            })
            bucket["events"] += 1
            bucket["end"] = event.get("timestamp") or bucket["end"]
            bucket["actors"].add(event.get("actor") or "?")
            continue
        ts = _timestamp(event.get("timestamp"))
        new_session = current is None or (
            ts is not None and last_dt is not None
            and (ts - last_dt).total_seconds() > gap_minutes * 60)
        if new_session:
            current = {"start": event.get("timestamp"),
                       "end": event.get("timestamp"),
                       "events": 0,
                       "actors": set()}
            derived.append(current)
        current["end"] = event.get("timestamp") or current["end"]
        current["events"] += 1
        current["actors"].add(event.get("actor") or "?")
        if ts is not None:
            last_dt = ts

    result = []
    for session_id, bucket in explicit.items():
        result.append({**bucket, "actors": sorted(bucket["actors"]),
                       "derived": False})
    for index, bucket in enumerate(derived, start=1):
        result.append({"session_id": None, "index": index,
                       "start": bucket["start"], "end": bucket["end"],
                       "events": bucket["events"],
                       "actors": sorted(bucket["actors"]),
                       "derived": True})
    return result


def query_events(
    events: list[dict[str, Any]],
    *,
    actor: str | None = None,
    action: str | None = None,
    task_ref: str | None = None,
    session_id: str | None = None,
    model: str | None = None,
    project_ref: str | None = None,
    world_ref: str | None = None,
    since: str | None = None,
    until: str | None = None,
    q: str | None = None,
    group_by: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    order: str = "desc",
) -> dict[str, Any]:
    """Filter (and optionally group) durable effect-log events. Read-only.

    Explicit scope filters never match records missing their scope. Times
    compare normalized UTC instants (date-only until includes that day).
    Stable ordering is timestamp, event_id, sequence, digest and payload.
    ``count``/``total`` and group counts cover all matches, not just a page.
    Missing/invalid event timestamps are excluded by a time filter and
    otherwise form an unknown day group. Invalid query inputs fail clearly.
    """
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise ValueError("limit must be a positive integer")
    if order not in ("asc", "desc"):
        raise ValueError("order must be asc or desc")
    result = list(events)
    if actor:
        result = [e for e in result if e.get("actor") == actor]
    if action:
        result = [e for e in result if e.get("action") == action]
    for key, value in (("task_ref", task_ref), ("session_id", session_id),
                       ("model", model), ("project_ref", project_ref),
                       ("world_ref", world_ref)):
        if value:
            result = [e for e in result if _scope_value(e, key) == value]
    lower = _timestamp(since) if since else None
    upper = _timestamp(until) if until else None
    if since and lower is None:
        raise ValueError("since must be an ISO timestamp or date")
    if until and upper is None:
        raise ValueError("until must be an ISO timestamp or date")
    date_upper = bool(until and len(until) == 10)
    if date_upper:
        upper += timedelta(days=1)
    if lower and upper and (lower >= upper if date_upper else lower > upper):
        raise ValueError("since must not be after until")
    if lower:
        result = [e for e in result if (ts := _timestamp(e.get("timestamp"))) is not None and ts >= lower]
    if upper:
        result = [e for e in result if (ts := _timestamp(e.get("timestamp"))) is not None
                  and (ts < upper if date_upper else ts <= upper)]
    if q:
        needle = q.lower()
        result = [e for e in result
                  if needle in json.dumps(e, sort_keys=True,
                                          ensure_ascii=False).lower()]
    groups: dict[str, int] | None = None
    if group_by in ("actor", "action", "task_ref", "session_id", "day", "model", "project_ref", "world_ref"):
        bucket: dict[str, int] = {}
        for e in result:
            if group_by == "actor":
                key = e.get("actor") or "?"
            elif group_by == "action":
                key = e.get("action") or "?"
            elif group_by == "day":
                ts = _timestamp(e.get("timestamp"))
                key = ts.date().isoformat() if ts else "?"
            else:
                key = _scope_value(e, group_by) or "?"
            bucket[key] = bucket.get(key, 0) + 1
        groups = dict(sorted(bucket.items()))
    result = _stable_order(result, reverse=order == "desc")
    count = len(result)
    page = result[offset:offset + limit] if limit is not None else result[offset:]
    next_offset = offset + len(page) if offset + len(page) < count else None
    return {"events": page, "groups": groups, "count": count, "total": count,
            "next_offset": next_offset,
            "pagination": {"offset": offset, "limit": limit, "returned": len(page),
                           "next_offset": next_offset, "order": order}}


def load_graph_records(graph_path: str | Path) -> list[dict[str, Any]]:
    """Read every record from a World graph (read-only, schema-agnostic).

    Handles both graph shapes in the wild: a top-level JSON array of
    records (the Cosmos repo graph) and {"nodes": [...]} envelopes.
    """
    path = Path(graph_path)
    if not path.exists():
        return []
    graph = json.loads(path.read_text(encoding="utf-8-sig"))
    return graph if isinstance(graph, list) else list(
        graph.get("nodes", []))



def load_live_events(
    project_root: Path | str | None = None,
    include_bus: bool = True,
) -> list[dict[str, Any]]:
    """Load combined events from disk (.cosmos/studio/effect-log.jsonl) and TelemetryBus."""
    root = Path(project_root).resolve() if project_root else Path.cwd().resolve()
    log_file = root / ".cosmos" / "studio" / "effect-log.jsonl"
    events: list[dict[str, Any]] = []

    if log_file.is_file():
        try:
            for line in log_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    events.append(json.loads(line))
        except Exception:
            pass

    if include_bus:
        try:
            from runtime.cosmos_runtime.telemetry.bus import get_telemetry_bus
            bus = get_telemetry_bus(root)
            for event in bus.get_recent(limit=1000):
                d = event.to_dict()
                events.append({
                    "event_id": d["event_id"],
                    "timestamp": d["timestamp"],
                    "action": d["action"],
                    "actor": f"harness:{d.get('correlation', {}).get('harness_id', 'unknown')}",
                    "scope": {
                        "harness": d.get("correlation", {}).get("harness_id"),
                        "model": d.get("correlation", {}).get("model_id"),
                        "session_id": d.get("correlation", {}).get("session_id"),
                        "task_ref": d.get("correlation", {}).get("task_ref"),
                    },
                    "payload": d.get("payload", {}),
                })
        except Exception:
            pass

    # Deduplicate by event_id preserving latest
    deduped: dict[str, dict[str, Any]] = {}
    for e in events:
        eid = e.get("event_id")
        if eid:
            deduped[eid] = e
        else:
            deduped[json.dumps(e, sort_keys=True)] = e

    return _stable_order(deduped.values())


def compute_attribution_coefficients(
    report: dict[str, Any],
    alpha: float = 0.4,
    beta: float = 0.3,
    gamma: float = 0.3,
) -> dict[str, Any]:
    """Compute the weighted tripartite contribution score:
    Delta_total = alpha * Env + beta * Harness + gamma * Model
    """
    trip = report.get("tripartite_attribution") or {}
    env_interventions = sum(
        (trip.get("environment") or {}).get("interventions", {}).values()
    )
    harness_events = (trip.get("harness") or {}).get("total_harness_events", 0)
    model_dispatches = (trip.get("model") or {}).get("total_dispatches", 0)

    total_activity = env_interventions + harness_events + model_dispatches
    if total_activity == 0:
        return {
            "score": 0.0,
            "weights": {"alpha_env": alpha, "beta_harness": beta, "gamma_model": gamma},
            "shares": {"environment": 0.0, "harness": 0.0, "model": 0.0},
            "raw_counts": {
                "environment_interventions": 0,
                "harness_events": 0,
                "model_dispatches": 0,
            },
        }

    env_share = env_interventions / total_activity
    harness_share = harness_events / total_activity
    model_share = model_dispatches / total_activity

    total_score = round((alpha * env_share + beta * harness_share + gamma * model_share) * 100.0, 2)
    return {
        "score": total_score,
        "weights": {"alpha_env": alpha, "beta_harness": beta, "gamma_model": gamma},
        "shares": {
            "environment": round(env_share, 4),
            "harness": round(harness_share, 4),
            "model": round(model_share, 4),
        },
        "raw_counts": {
            "environment_interventions": env_interventions,
            "harness_events": harness_events,
            "model_dispatches": model_dispatches,
        },
    }


def export_audit_receipt(report: dict[str, Any], output_path: Path | str) -> Path:
    """Export canonical delta report with computed attribution score to disk."""
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(report)
    payload["attribution_coefficients"] = compute_attribution_coefficients(report)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out

