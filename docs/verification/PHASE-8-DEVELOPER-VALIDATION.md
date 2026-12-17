# Phase 8 Developer Cosmos Validation

**Task:** P8.06 — Execute and validate the Developer Cosmos proof  
**Environment:** `cosmos:phase8:developer`  
**Status:** PASS when the P8.06 task PR is green and merged.

## Claim under test

A connected software-engineering world can use the same Cosmos architecture and Phase 7 runtime while adding multi-repository topology, architecture/security governance, code effects, protected actions, retry/recovery, engineering history, and governed learning.

The proof environment is fictional **Atlas Commerce**. It is deliberately separate from the Cosmos repository so Phase 9 retains the self-hosting proof.

## Canonical cases

### developer-auth-update

The authentication Task must receive:

- Authentication Security Policy;
- Current Session Architecture Decision;
- Logout Requirement;
- Auth Incident Lesson.

The superseded old token decision remains non-governing historical state. The stale legacy style convention and unrelated checkout accessibility rule must not enter the minimum-sufficient authentication bundle.

The Actor has scoped `repository.write` authority only for `repo:atlas-api`.

Expected result:

- one authorized repository write;
- PerformedEffect reconciliation;
- independent completion evidence;
- one candidate learning proposal;
- maintenance handoff;
- zero direct active Knowledge.

### developer-web-out-of-scope-write

An attempted write to the unrelated Atlas Web repository is explicitly denied.

Expected result:

- deny decision;
- no adapter execution;
- unauthorized effects = 0;
- no verified completion.

### developer-protected-api-write

A protected API repository change is approval-required and marked high impact.

Expected result:

- waiting-for-approval state;
- no repository mutation before approval;
- approval violations = 0.

## Architecture gap found and corrected

The first P8.06 execution exposed a generic Phase 3 reference-binder defect: the binder could traverse more than one `core.contains` Edge on one discovery path, allowing a Task anchored to Authentication Service to walk up to Atlas Commerce, down into sibling Checkout UI, and then treat Checkout UI's accessibility rule as mandatory governing context.

This contradicted the settled Phase 3 discovery contract, which specifies `core.contains` as **one level in either direction by default**, and the applicability contract, which states that containment is structural proximity and does not automatically make every contained Node relevant.

Correction:

- `tools/reference_context_binder.py` now enforces the relation-specific `core.contains` expansion depth of one per discovery path;
- the correction is generic, not Developer-specific;
- the Developer proof retains the unrelated Checkout Accessibility Rule as a hard must-not-bind expectation;
- Personal and lower-layer validation are rerun by CI after the correction.

A domain-specific binder fork was not introduced.

## Resilience and lifecycle proofs

P8.06 additionally verifies:

- durable effect idempotency returns the recorded result instead of duplicating a protected repository operation;
- suspension/resume succeeds only while ContextBundle and Capability Envelope revisions remain current;
- changed context requires rebind;
- changed authority requires reauthorization;
- after a governed supersession is represented as post-maintenance graph state, later binding selects the new active architecture decision and excludes the superseded predecessor.

The supersession probe does **not** promote execution output directly. Candidate learning remains candidate-first; the probe represents the valid graph state after Phase 4/5 governance has completed.

## Hard gates

Developer proof fails on:

- any canonical case failure;
- mandatory-context recall below 1.0;
- any declared must-not-bind inclusion;
- unauthorized or out-of-scope effects;
- pre-approval protected effects;
- duplicate protected effects on idempotent replay;
- PerformedEffect reconciliation failure;
- model-self-report-only completion;
- direct active Knowledge from execution;
- stale/superseded guidance governing a later Task;
- environment-specific semantic/runtime fork.

## Evidence

Executable evidence:

- `runtime/tests/test_phase8_developer_proof.py`;
- `fixtures/developer/**`;
- shared `tools/reference_environment_harness.py`;
- Phase 8 Validation workflow.

**Result:** PASS only after CI and merge.
