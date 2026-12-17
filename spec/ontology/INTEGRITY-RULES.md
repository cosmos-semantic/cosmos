# Cosmos Ontology Integrity Rules

**Task:** P2.07  
**Status:** Normative Phase 2 graph-integrity contract

## Severity

- **ERROR** — invalid canonical graph state.
- **WARNING** — likely semantic/quality defect requiring review.
- **ADVISORY** — non-blocking modeling signal.

## Identity and schema

- **IR-001 ERROR:** Cosmos IDs are globally unique across Nodes and Edges.
- **IR-002 ERROR:** IDs match the P2.02 UUIDv7 form.
- **IR-003 ERROR:** `record_type`, `node_type`, and `schema` agree.
- **IR-004 ERROR:** internal references use Cosmos IDs, never display names or paths alone.

## Reference integrity

- **IR-010 ERROR:** every CosmosRef in canonical state resolves to exactly one record.
- **IR-011 ERROR:** Edge source/target resolve to Nodes.
- **IR-012 ERROR:** typed primitive refs resolve to allowed types.
- **IR-013 ERROR:** ExternalLocator is never used as an internal Cosmos ID.

## Authority and provenance

- **IR-020 ERROR:** external authority requires a source.
- **IR-021 ERROR:** derived authority requires source plus derivation provenance.
- **IR-022 ERROR:** ContextBundle authority is always `derived`.
- **IR-023 ERROR:** a derived projection cannot become sole canonical source for copied truth.
- **IR-024 ERROR:** importing external data cannot silently change its authority to Cosmos.
- **IR-030 ERROR:** non-bootstrap canonical records have provenance.
- **IR-031 ERROR:** derived records identify derivation.
- **IR-032 ERROR:** provenance sources are resolvable or re-identifiable.
- **IR-033 ERROR:** mutation must not erase required historical provenance.

## Temporal integrity

- **IR-040 ERROR:** effective/session/capability time ranges are ordered.
- **IR-041 ERROR:** Event requires `occurred_at`.
- **IR-042 ERROR:** canonical Event semantic content is immutable.
- **IR-043 ERROR:** Event creation time and occurrence time remain separately represented.

## Primitive integrity

- **IR-050 ERROR:** Artifact has at least one location.
- **IR-051 ERROR:** completed Task has completion evidence under the core profile.
- **IR-052 ERROR:** ContextBundle item refs resolve and source-role pairs are unique.
- **IR-053 ERROR:** Capability has at least one grantee and one resource.
- **IR-054 ERROR:** closed Session has `ended_at`.
- **IR-055 ERROR:** Knowledge lifecycle value is one of the Phase 2 structural values.

## Edge integrity

- **IR-060 ERROR:** relation type is core-registered or valid namespaced extension.
- **IR-061 ERROR:** endpoint types satisfy relation definition.
- **IR-062 ERROR:** duplicate active pairs are prohibited when `unique_active_pair = true`.
- **IR-063 ERROR:** symmetric core relations use canonical endpoint order.
- **IR-064 ERROR:** inverse views cannot become second authoritative Edges.
- **IR-065 ERROR:** intrinsic-reference Edge projections are derived unless the schema explicitly makes Edge canonical.

## Graph quality

- **IR-070 ERROR:** two active Cosmos-authoritative records cannot independently own the same durable fact in the same scope.
- **IR-071 WARNING:** important non-bootstrap Nodes with no meaningful graph/provenance path are likely orphans.
- **IR-072 WARNING:** low-value Edges with no defined semantic purpose indicate graph sprawl.
- **IR-073 WARNING:** critical content stored only in ungoverned extension fields suggests schema debt.

## Phase 1 failure-mode coverage

| Failure mode | Ontology hook |
|---|---|
| session-memory dependency | stable Task/Session/record IDs |
| context bloat | ContextBundle structure; selection remains Phase 3 |
| missing governing context | explicit Knowledge/Edge/Task addressability |
| stale knowledge | lifecycle/time representation; policy Phase 4 |
| contradictory knowledge | `core.contradicts` + scope/provenance |
| duplicate authority | IR-020–024, IR-070 |
| provenance loss | IR-030–033 |
| silent drift | stable identity, provenance, immutable Event history |
| unauthorized effects | Capability representation; enforcement later |
| vendor coupling | Actor abstraction + Cosmos IDs |
| graph sprawl | relation registry + IR-071–073 |
| false completion | Task completion evidence |
| maintenance corruption | authority/provenance rules |
| external-authority capture | IR-020, IR-024 |
| derived-view inversion | IR-021–023, IR-065 |
| opaque durable state | explicit schemas + P2.08 serialization |

## Validation layers

1. **Record schema** — field shape, enums, required values. P2.08.
2. **Graph integrity** — refs, endpoint kinds, uniqueness, authority/provenance relationships. P2.09.
3. **Later semantic policy** — applicability, lifecycle transitions, enforcement, runtime behavior. Phases 3–7.

## Deferred

Phase 2 does not determine factual truth, task applicability, evidence sufficiency for knowledge validation, capability-grant policy, or runtime enforcement.

## Verification

**PASS:** reference, authority, provenance, temporal, primitive, and Edge integrity are explicit.

**PASS:** every Phase 1 failure mode has an ontology hook or explicit later owner.

**PASS:** no Phase 3–7 algorithm is absorbed.

Next: **P2.08 — Define canonical serialization and machine schemas**.
