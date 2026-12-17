# Cosmos 1.6 P2.02 — DeepSeek Harness Context Plugin Verification

**Task:** P2.02 — Implement the Cosmos context plugin

**Verdict:** COMPLETE

**Date:** 2026-09-04

The additive `@cosmos-ai/dsh-context@0.1.0` plugin implements the narrow, read-only boundary between a DeepSeek Harness Agent and an already-bound Cosmos Task. It runs as the outer/final awaited `agent/pre-step` transformation, after downstream prompt contributions but before model dispatch, and appends one durable, source-attributed Cosmos snapshot.

The plugin does not bind context, ingest arbitrary graph records, grant capabilities, perform effects, or treat the Harness log as canonical World state. P2.03 remains responsible for creating and restoring the durable Session mapping. P2.04 remains responsible for exclusive effect mediation.

## Identity and failure boundary

Every Harness Session binding pins the Task, Episode, context revision, ContextBundle digest, selected-record snapshot digest, Binding Record ID, and Binding Record digest. The context-read client requires the response to match every pinned context identity and verifies:

- exact closed response and bundle-projection fields;
- Task, Episode, Harness Session, request, revision, bundle digest, Binding Record ID, and Binding Record digest agreement;
- a recomputed canonical SHA-256 over the complete Binding Record;
- a recomputed canonical SHA-256 over the Task, graph revision, ordered bundle items, and complete selected record bodies;
- exact ContextBundle/Binding Record item order, roles, and mandatory flags;
- exactly one returned record for every selected source reference and no additional record;
- mandatory-selection equality and exclusion of every omitted reference; and
- bounded transport and model-visible snapshot sizes.

Missing binding, non-ready or failed binding, malformed content, stale identity, invalid digest, selection disagreement, timeout, transport failure, or cancellation fails the pre-step before model dispatch. Non-loopback endpoints require HTTPS. Credentials are read from environment only and do not enter the request, Session header, snapshot, or error text.

The returned response is copy-isolated and recursively frozen. One read is cached per live Session and exact binding identity. A persisted prior snapshot is accepted only after its complete body/source digest is checked and its bytes are compared with a freshly trusted or live-session-cached response; forged, altered, missing-section, or duplicate snapshots fail stale. Compaction can recreate the same snapshot from the cached immutable result.

## Model-visible context

The deterministic `cosmos.harness-context-snapshot/1` payload includes only selected records in ContextBundle order, plus traceable binding identities. Selected records are preserved exactly; “must not bind” governs bundle membership and does not rewrite legitimate references inside selected records. The full diagnostic Binding Record is retained outside model context and addressed by digest. When execution is allowed with unresolved context, its diagnostics are required and rendered visibly. The snapshot explicitly states that context is evidence, not permission.

P2.02 covers the context portion of HC-014. World, Execution Stack Envelope, full invocation binding, composition-wide inventory of other operational material, and complete canonical record-schema validation at the trusted endpoint boundary remain explicitly deferred to P2.03/P2.06; this component does not claim full Harness Contract conformance in isolation. The plugin itself enforces record identity, content integrity, exact bundle membership, and the closed canonical ContextItem role vocabulary.

The transported runtime object is deliberately named `ContextBundleProjection`; it does not claim conformance to the full canonical `cosmos.context_bundle/1` Node envelope.

## Verification results

The parity fixture generator calls the existing reference binder blindly for the Personal, Developer, and Company fixture banks. Generated plugin fixtures matched the reference binder exactly:

- 3 of 3 mandatory records present (100% recall);
- 0 of 7 must-not-bind references selected or returned as context records; and
- 0% irrelevant inclusion.

The plugin was overlaid into a newly reproduced checkout of DeepSeek Harness commit `d347e703908d0406b7a7ef80e3a0e594d86b2215`. The real upstream plugin loader preserved its namespace exports, all 32 native Vitest cases passed across 3 files, TypeScript compilation passed, and the overlay was removed with upstream tracked source unchanged.

The complete Cosmos 1.6 focused suite passed 44 tests. The frozen Cosmos 1.5 release archive independently verified at tag `cosmos-v1.5.0` and release commit `9a2d9df2325048dbe91bd12b2efd5800112617ea`. Machine-readable evidence is recorded in `docs/verification/evidence/deepseek-harness-p2.02-context-plugin.json`.

P2.02 is complete. P2.03 is the only next approved Task. The plugin remains an Experimental component until continuity, exclusive effects, evidence export, and reference-composition certification are complete.
