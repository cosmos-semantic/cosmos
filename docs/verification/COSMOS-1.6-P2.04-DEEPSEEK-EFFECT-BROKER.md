# Cosmos 1.6 P2.04 — DeepSeek Harness Effect Broker Verification

**Task:** P2.04 — Implement the Cosmos Effect Broker plugin

**Verdict:** COMPLETE

**Date:** 2026-09-04

The additive `@cosmos-ai/dsh-effects@0.1.0` plugin makes declared DeepSeek Harness tool calls untrusted effect proposals and routes their execution through the Cosmos-owned Effect Broker. Cosmos retains authority for normalization, current capability and approval evaluation, revocation, semantic idempotency, single-use permits, credential resolution, adapter dispatch, occurrence state, and reconciliation.

## Enforcement boundary

The plugin mounts inside awaited, unpublished Agent setup after the protected inventory and P2.03 continuity mapping exist. Each protected definition is shadowed in that Agent scope: its public tool contract is preserved, while its native body becomes a fail-closed stub and its final content transformation becomes Cosmos-owned. This closes both ordinary and PTC-nested execution paths without modifying the pinned upstream source.

Preparation requires a complete, bounded, lossless-JSON proposal that exactly matches the live tool call and an independently supplied continuity binding. Canonical `cosmos:<kind>:` World, Task, Session, Episode, Invocation, mapping, capability, workspace, and envelope handles from P2.03 compose directly. A current allow decision, atomic reservation, exact adapter binding, and unconsumed single-attempt permit are required before dispatch. Denial, approval-required, unresolved authority, currentness failure, drift, replay, collision, expiry, cancellation, or malformed data produces no adapter call.

Every dispatch receipt extends the effect-local receipt chain and binds the attempted effect, authorization decision, capability envelope, reservation, permit, adapter, dispatch occurrence, and timing. Every started dispatch is reconciled before success can be projected. Contradictory dispatch/performance lifecycles, substituted evidence, partial effects, indeterminate occurrence, post-dispatch transport failure, or malformed terminal evidence fence the Agent's protected-effect surface. A concurrent prepared permit rechecks the global fence after the native durability flush and is cancelled rather than dispatched when another call has made the outcome ambiguous.

Records use closed shapes, SHA-256 content digests, typed opaque references, aggregate structural and byte limits, secret-key normalization, known secret-pattern rejection, and an exact transport-credential canary. Credentials remain transport-only and never enter the proposal or durable record model.

## Durable proof and conformance

The separate-process SQLite reference broker proves atomic semantic reservation, one-owner permit issue, consume-before-adapter ordering, durable terminal receipts, collision detection, confirmed-success replay, and containment across abrupt failure before reservation, after permit consumption, and after adapter acceptance. Eight process tests passed, including a two-worker race with exactly one adapter dispatch and no automatic replay of partial or indeterminate effects.

The executable EB-N01–EB-N30 fixture set derives outcomes from structured preconditions rather than display labels. All thirty cases were unique, complete, ordered, fail closed, and performed at most one adapter attempt. Unauthorized, approval-required, revoked, out-of-scope, duplicate/collision, partial, and indeterminate paths met their declared zero-unauthorized-effect requirements.

## Verification results

The context, continuity, and effects packages were overlaid into a pristine checkout of DeepSeek Harness commit `d347e703908d0406b7a7ef80e3a0e594d86b2215`. Before overlay, the native ToolRuntime suite passed 390 tests across 12 files. The combined plugin suite then passed 101 tests across 12 files, including 36 effects tests, and all three TypeScript project graphs built cleanly. Overlay cleanup restored a pristine upstream tree.

The focused Cosmos 1.6 suite passed 68 tests. The frozen Cosmos 1.5 archive independently verified at tag `cosmos-v1.5.0` and release commit `9a2d9df2325048dbe91bd12b2efd5800112617ea`. Two independent P0/P1 reviews were required after remediation; their final disposition is recorded in the machine-readable evidence.

Machine-readable evidence is recorded in `docs/verification/evidence/deepseek-harness-p2.04-effects.json`.

P2.04 is complete. P2.05 is the only next approved Task. P2.05 owns canonical Cosmos Event registration plus portable Evidence, Artifact, model-route, and audit export. Process-wide hostile-model bypass resistance outside the declared ToolRuntime inventory remains P4.03. The reference composition remains Experimental until P2.06.
