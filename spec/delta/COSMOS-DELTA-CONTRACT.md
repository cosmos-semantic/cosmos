# Cosmos Delta Projection Contract

**Contract:** `cosmos.delta-report/1`

**Introduced:** Cosmos 1.6.x — Productization & Visibility (Task PV-C1)

**Current semantics (2026-09-08):** the T1.3/T4.3 additive correction below supersedes the original actor-switch definition and qualifies unavailable measurements. Original schema and historical definition are retained for compatibility and provenance.

Normative **MUST** / **MUST NOT** / **SHOULD** per RFC 2119/8174.

## 1. Purpose

The Cosmos Delta answers one question per Task/World/period:

> **What did Cosmos do that the underlying AI did not?**

It is a read-only projection over existing durable records — the Studio durable effect log, the Cosmos World graph, and (from PV-C2 onward) runtime stores. It exists because Cosmos's value events (denied rogue effects, excluded stale facts, corrected claims, recalled failed approaches, verified completions, attributed model dispatches) are recorded but invisible. The Delta makes them legible and attributable, per the owner-recorded product principle in `docs/versions/COSMOS-1.6.x-PRODUCTIZATION.md`.

## 2. Normative rules

### Sources and truth
- **CD-001:** Every counter in a Delta report MUST be backed 1-to-1 by durable records. A counter with no backing record MUST NOT be emitted. Reconciliation tests MUST prove agreement between report values and direct counts over the sources.
- **CD-002:** The projection MUST be strictly read-only. It MUST NOT write to any source (effect log, world graph, runtime store) or to any canonical location. Derived views do not become authority (invariant I-12).
- **CD-003:** The projection MUST NOT fabricate: absence of evidence yields zero or `null`, never a plausible filler value.

### Authority boundaries
- **CD-004:** Delta output is decision support and evidence display. It MUST NOT gate, route, or deny anything by itself. Comparative model reports MUST NOT become a routing authority (invariant I-02); actor performance output MUST NOT silently become a revocation or denial basis.
- **CD-005:** The Delta MUST NOT become a parallel canonical source for any fact it projects (I-12, I-05). The durable records remain the only authority; the report cites its sources.
- **CD-006:** Trigger/reaction integrations built on Delta output MUST cross the existing authorization path like any other actor (AC-035 boundary).

### Visibility
- **CD-007:** The default presentation SHOULD be calm (counts + expandable evidence references); the full underlying records MUST remain inspectable (I-09).
- **CD-008:** Visibility MAY be tiered (free local tier: honest core attribution; Team/Cloud: depth) per the P7.04 billing policy — no local World paywall.

## 3. Report schema (`cosmos.delta-report/1`)

```json
{
  "schema": "cosmos.delta-report/1",
  "generated_at": "<UTC ISO-8601>",
  "subject": { "world_ref": "…|null", "task_ref": "…|null", "note": "…" },
  "attribution": {
    "effects_submitted":   { "count": N },
    "effects_denied":      { "count": N },
    "effects_executed":    { "count": N },
    "effects_failed":      { "count": N },
    "model_dispatches_attributed": { "count": N },
    "stale_knowledge_records":     { "count": N },
    "active_knowledge_records":    { "count": N }
  },
  "actor_contribution": {
    "actors": [
      { "actor_ref": "…", "events": N, "outcomes_failed": N,
        "error_rate": float|null }
    ],
    "model_dispatch_share": { "<model>": N },
    "agent_switches": [
      { "from": "…", "to": "…", "at": "…",
        "resumption": "cold_start|bound_resume|unclassified" }
    ]
  },
  "sources": ["studio.durable_effect_log", "cosmos.world_graph.knowledge"]
}
```

Field semantics:

- **effects_*** — from the Studio durable effect log actions (`submitted`, `denied`, `completed`, `failed`).
- **model_dispatches_attributed** — `chat.dispatch` records; each carries model/harness attribution in its scope (AC-034 feed).
- **stale/active_knowledge_records** — `cosmos.knowledge/1` records in the World graph by `lifecycle_state` (`stale`/`superseded`/`contradicted` vs `active`).
- **actor_contribution.actors** — per-actor event share and outcome failure ratio from recorded outcomes; `null` error_rate when the actor has no recorded outcomes (never fabricated, CD-003).
- **agent_switches (historical definition; superseded 2026-09-08)** — originally consecutive log events with differing actors. This incorrectly counted human approvals and system outcomes as agent handoffs. Consumers MUST use the corrected semantics in §6; this paragraph preserves the historical definition, not current behavior.
- **sources** — identifiers of the durable sources actually read.

## 4. Reconciliation invariant

For any report R over source set S, for each counter c: `R.attribution.c.count == |{records in S matching c's definition}|`. This is the testable form of CD-001 and is enforced per fixture in `runtime/tests/test_cosmos_delta.py`.

## 5. Non-goals

- No new authority, no gating, no routing influence (CD-004).
- No writes to canonical state (CD-002).
- No claim verification, lineage, or hypothesis memory in this contract — those are AC-036 extensions (PV-D) that will add attribution dimensions, not change this schema's authority rules.

## 6. Evidence-semantic correction — 2026-09-08 (T1.3/T4.3)

This is an additive, scope-preserving correction under the owner-approved enterprise visibility refinement. No runtime authority or closed 1.6 contract changes. `cosmos.delta-report/1` and legacy keys remain, with the following truthful meanings:

- `epistemic.rejected_approaches_recorded.count` counts `hypothesis.rejected` records. Rejection is neither recall into a successor context nor avoidance of an approach.
- `epistemic.rejected_approaches_recalled.count` is `null`, with `status: "not_observed"`. This compatibility key MUST NOT reuse the rejection count. No current source producer supplies a recall-delivery receipt.
- `actor_contribution.agent_switches` is an empty list with `handoff_status: "not_observed"` until an explicit supported handoff source is integrated. Empty here MUST NOT be displayed as a verified zero handoff count.
- `actor_contribution.observed_agent_transitions` separately lists changes in identified agent activity within one explicit task and World/project partition. Each is marked `derived: true`, `resumption: "unclassified"`; unknown actors and human/system events do not create a transition. These observations do not prove successful handoff or preserved context.
- `actor_contribution.actors[].outcomes_recorded` exposes the denominator for the existing `error_rate`: failed outcome records / completed-or-failed outcome records attributed to the recording actor. No outcomes means `null`, not perfect quality. Recording actor need not be the proposing model.
- `model_dispatch_share` remains the legacy name for per-model **dispatch counts**, not project contribution, quality, cost, or percentage of work completed.
- Knowledge counters are an inventory of the supplied World graph, not task-specific binding exclusions. Event filters do not filter graph inventory; the report's `metric_semantics` states this scope explicitly.
- `sources` identifies supplied/read sources even when the selected event filter has no matches. Connection health, coverage, freshness and source authentication require separate evidence.

### Query and subject semantics

`build_delta_report(subject=...)` applies explicit `world_ref`, `project_ref`, `task_ref`, `session_id` and `model` identifiers as event filters; `project_root`, `project_name` and `note` remain descriptive metadata. `filters={...}` additionally supports actor/action/since/until/q; contradictory subject/filter identifiers or unsupported filter names fail rather than silently broadening scope. Missing explicit identity does not match an identity filter. No project or model is inferred from free-text event content.

`query_events` supports actor/action/task_ref/session_id/model/project_ref/world_ref, UTC-normalized since/until bounds, case-insensitive free text, and grouping by actor/action/task/session/model/project/World/day using their canonical field names. Date-only `until` includes the entire UTC day; naive legacy timestamps are interpreted as UTC, invalid/missing event timestamps do not match time filters. Invalid query dates/pagination fail explicitly.

Pagination is read-only: `limit`/`offset` plus `order` (default `desc`). Ordering is timestamp, event_id, sequence, digest and deterministic payload tie-breaker. `count`/`total` and groups describe all filtered matches, while `events` contains the requested page and `next_offset`/`pagination` describe continuation. Pagination is deterministic for an unchanged source snapshot; it does not claim cursor consistency across concurrent appends (the stream/snapshot integration owns that boundary).

CLI `cosmos delta` and `cosmos report` expose `--task-ref`, `--project-ref`, `--world-ref`, `--session-id`, `--model`, `--actor`, `--action`, `--since`, `--until`, and `--q`. Aggregate reports always count all selected events, not a paginated subset.

### Narrative limitations

A denial record does not prove that a protected resource was untouched outside that observed path. A completion record is a reported execution outcome, not independent outcome verification. A recorded hypothesis does not guarantee the next actor will read or obey it. Unknown admission verdicts remain unavailable, not rejected; approval narratives use the recorded actor instead of inventing a human approver.

Verification: `python -m unittest runtime.tests.test_cosmos_delta runtime.tests.test_cosmos_narrative runtime.tests.test_cosmos_delta_cli` covers source reconciliation, unavailable recall/handoff, human/system negative examples, task isolation, UTC boundaries, stable pagination and both CLI commands. This proves local projection behavior, not the outstanding live-source integration or GA gates.
