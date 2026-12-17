# Phase 9 Cold Project Reconstruction

**Task:** P9.04 — Prove cold project reconstruction and context binding for `Continue building Cosmos`  
**Executable reference:** `tools/reference_cold_reconstruction.py`  
**Tests:** `runtime/tests/test_self_hosting_cold_reconstruction.py`

## Proof boundary

The proof starts from a clean checkout and the literal objective:

`Continue building Cosmos`

No previous conversation, model memory, handoff paragraph, or manually assembled answer prompt is supplied.

The live P9.03 environment constructs the deterministic P9.02 semantic projection and resolves semantic anchor IDs from that projection's current state.

## Durable anchor resolution

The cold resolver derives:

- the Cosmos Project;
- the Cosmos Repository;
- the current Phase;
- the current next approved Task;
- the current recent-change projection.

The Phase and Task IDs are computed from `projection.current_phase` and `projection.current_next_task`. They are not hard-coded next-action answers.

The runtime Task stores those IDs as explicit scope/target anchors. The canonical Phase 3 binder performs discovery, applicability, mandatory classification, selection, omission recording, and ContextBundle construction.

## Projection prerequisite corrections

P9.04 exposed two genuine generic gaps.

First, P9.02's approved minimum coverage included runtime components and research sources, but the executable projector did not yet project either. The projection now includes:

- the canonical `runtime/README.md` surface;
- the canonical `research/README.md` provenance surface;
- the shared Phase 7 ContextBindingService, AuthorizationGateway, ExecutionEngine, LearningMaintenanceBridge, CheckpointManager, and RepositoryAdapter components.

Second, cold project reconstruction requires durable semantic representations of project state rather than requiring a model to open a manually curated file list. The projector now exposes, with Git provenance:

- Cosmos purpose;
- the approved Phase 9 decomposition;
- the Cosmos execution protocol;
- recent committed changes;
- a documented current/superseded process-isolation decision pair.

These records remain derived projections of repository authority.

## Generic binding corrections

Self-hosting exposed two reference-binder cases that are valid under the Phase 3 contracts but were not exercised by the original Personal/Developer/Company fixtures:

1. a durable Task may itself be Task-relevant context;
2. superseded Knowledge reached through an explicit supersession/conflict path may be eligible as `history`, while remaining ineligible as current governance.

The reference binder now supports both generically.

It also supports an opt-in `require_explicit_anchors` sufficiency policy. When enabled, explicit semantic Task targets survive into the bundle as required context. This is a general Phase 3 sufficiency rule, not a self-hosting-only primitive.

All lower-layer binding and Phase 8 proofs remain part of Phase 9 CI.

## Required cold context

The full cold binding requires and verifies:

- project identity and purpose;
- repository identity;
- current Phase;
- approved Phase 9 decomposition;
- current next Task;
- architectural thesis;
- governing principles and governance rules;
- execution protocol;
- current process-isolation rule;
- recent repository changes;
- relevant prior verification evidence;
- one historically superseded decision when useful to explain current state.

Superseded history may be visible only with role `history`; it cannot appear as `governing`.

## Measured gates

The executable proof computes:

- `mandatory_project_state_recall`;
- `must_not_bind_governing_violations`;
- ContextBundle units used/available;
- selected refs;
- anchor refs;
- Binding Record discovery/applicability/mandatory/optional/omission traces;
- narrower follow-up bundle size.

Acceptance requires:

- mandatory project-state recall = **1.0**;
- superseded/stale governing violations = **0**;
- current Phase/Task equal the live repository projection;
- every selected item explainable from the Binding Record;
- a narrower Task on the same environment yields a smaller semantic bundle.

## Narrow follow-up

The same live environment receives:

`Inspect the current approved Cosmos task definition`

This follow-up anchors only the current Task, uses a one-hop discovery bound, requires the Task plus relevant Artifact evidence, and produces a smaller bundle.

This demonstrates that the cold proof is not achieved by loading a fixed project-wide prompt for every request.

## Verification conclusion

P9.04 passes when Phase 9 Validation is green.

The proof is evaluated from durable graph state, ContextBundle membership, Binding Record evidence, lifecycle roles, and repository revision. Model prose quality and private reasoning are not acceptance criteria.
