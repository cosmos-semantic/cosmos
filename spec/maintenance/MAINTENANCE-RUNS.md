# Cosmos Maintenance Runs

**Task:** P5.01  
**Status:** Normative Phase 5 maintenance contract

## Purpose

A MaintenanceRun is the auditable envelope within which environmental maintenance occurs.

Every maintenance action must belong to a named run and job.

## Run modes

### dry_run

May:
- inspect canonical state;
- evaluate policy;
- generate findings;
- generate SemanticUpdatePlans;
- rebuild temporary derivative previews;
- run verification.

May **not** mutate canonical semantic state.

### apply

May apply only those changes that:
- have an explicit SemanticUpdatePlan;
- satisfy settled Phase 3/4 policy;
- are not protected by a later enforcement/approval boundary;
- match expected current revision/state.

Apply mode does not create authority.

## Logical MaintenanceRun

~~~text
MaintenanceRun
- run_id
- mode: dry_run | apply
- policy_version
- environment_revision_start
- environment_revision_end
- started_at
- completed_at
- state
- jobs[]
- changed_refs[]
- findings[]
- update_plan_refs[]
- evidence_refs[]
- diagnostics[]
~~~

This is Phase 5 operational evidence, not a new Phase 2 primitive.

## Run states

- `planned`
- `running`
- `partial`
- `failed`
- `complete`

A run is `complete` only when every required job has:
- completed successfully; or
- been explicitly skipped with a valid dependency/policy reason.

A failed required job prevents healthy completion.

## Job categories

Core Phase 5 jobs:

- `learning_extraction`
- `semantic_update_planning`
- `currency_check`
- `reverification`
- `contradiction_scan`
- `duplicate_scan`
- `graph_health`
- `derivative_rebuild`
- `reachability_regression`
- `maintenance_summary`

## Job result

Each job records:

~~~text
MaintenanceJobResult
- job_id
- category
- state
- input_revision
- output_revision
- finding_refs[]
- update_plan_refs[]
- changed_refs[]
- evidence_refs[]
- diagnostics[]
- started_at
- completed_at
~~~

## Canonical versus derived state

### Canonical

Examples:
- Knowledge;
- authoritative Edge;
- Event;
- Artifact metadata;
- Task/Session state.

Canonical mutations require an explicit update plan and authority-compatible policy.

### Derived

Examples:
- indexes;
- caches;
- generated graph maps;
- maintenance reports;
- reachability result caches.

Derived state can be rebuilt and must never become a competing authority.

## Ordering dependencies

Reference dependency order:

~~~text
learning_extraction
        ↓
semantic_update_planning
        ↓
currency / contradiction / duplicate / graph-health evaluation
        ↓
authorized semantic apply
        ↓
derivative_rebuild
        ↓
reachability_regression
        ↓
maintenance_summary
~~~

Jobs may run independently only when their inputs and required upstream revisions are explicit.

## Idempotency

A job is idempotent when rerunning it with:

- the same canonical input revision;
- the same policy version;
- the same source revisions;
- the same evaluation time where time is semantically fixed;

produces the same findings/plans/derived outputs and no duplicate canonical mutation.

Required idempotency protections include:

- deterministic finding IDs where practical;
- duplicate candidate intake screening;
- expected prior state for lifecycle changes;
- Edge uniqueness rules;
- rebuild replacement rather than append-only index duplication.

## Expected revision / concurrency

Every apply-capable update plan records:

- expected environment revision;
- expected record state/revision where relevant.

If current state differs:

- do not apply;
- result = `state_conflict`;
- mark job partial/failed according to whether the change was required;
- preserve evidence.

## Partial failure

A run becomes `partial` when:

- at least one completed job produced valid results;
- at least one required job could not complete or apply.

Partial does not mean success.

Subsequent dependent jobs must not consume uncommitted assumptions.

## Failure containment

If a canonical apply operation fails:

- no later job may assume it succeeded;
- changed-state set includes only committed changes;
- derivative rebuild uses committed canonical revision;
- reachability regression runs against committed state only.

## Protected mutation boundary

Maintenance may propose but not automatically apply a mutation when settled policy says approval/authority is required.

Examples:
- protected policy activation;
- protected supersession;
- unresolved contradiction resolution;
- canonical identity merge.

Such plans remain:

`proposal_only`

until later authority/enforcement permits execution.

## Run evidence

A complete/partial/failed run preserves:

- start/end canonical revisions;
- job order;
- policy versions;
- findings;
- applied plans;
- unapplied protected plans;
- failures/conflicts;
- derived rebuild outputs;
- reachability regression results.

## No private reasoning requirement

Maintenance evidence records observable semantic decisions and policy results.

It does not require chain-of-thought.

## Verification

**PASS:** every maintenance action belongs to a named run/job.

**PASS:** dry-run cannot mutate canonical state.

**PASS:** apply cannot bypass lifecycle/authority policy.

**PASS:** revision checks prevent stale decisions from silently applying.

**PASS:** partial failure is explicit and cannot masquerade as completion.

**PASS:** idempotency is a declared property of applicable jobs.

Next: **P5.02 — Define durable-learning extraction from completed work**.
