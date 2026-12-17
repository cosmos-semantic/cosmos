# Cosmos Deterministic Maintenance Cycle

**Task:** P5.08  
**Status:** Normative Phase 5 maintenance contract

## Purpose

The Maintenance Cycle composes Phase 5 jobs into one repeatable environmental-health process.

## Reference cycle

~~~text
1. establish run baseline
2. learning extraction
3. semantic update planning
4. currency / contradiction / duplicate / graph-health evaluation
5. apply auto-eligible canonical plans
6. checkpoint canonical revision
7. rebuild derivative surfaces
8. run reachability regression
9. compute health
10. write maintenance summary/evidence
~~~

## Cycle modes

### dry_run

Runs steps 1–4 and may preview 7–9 against simulated state.

No canonical mutation.

### apply_incremental

Uses ChangedStateSet / new work to select affected jobs and tests.

### apply_full

Evaluates the configured full maintenance domain and rebuilds selected derivative surfaces completely.

## Dependency rule

A downstream job must declare which upstream revision/results it consumes.

It cannot consume:
- uncommitted plan assumptions;
- stale derivative output;
- a failed job's hypothetical result.

## Parallelism

Jobs may run in parallel when they have no semantic dependency and consume the same immutable baseline.

Examples:
- independent currency checks across disjoint Knowledge sets;
- duplicate and graph-health pair generation against same baseline.

Canonical apply is serialized/transactionally governed by expected-state checks.

Parallelism is an execution optimization, not semantic reordering.

## Checkpoints

Reference checkpoints:

- `baseline_captured`
- `evaluation_complete`
- `canonical_apply_complete`
- `derivatives_rebuilt`
- `reachability_verified`
- `summary_written`

Each checkpoint records:
- environment revision;
- completed jobs;
- pending jobs;
- changed refs;
- evidence refs.

## Resume

A partial run may resume only if:
- canonical revision still equals expected checkpoint revision; or
- policy explicitly recomputes invalidated upstream jobs.

If environment changed independently:
- old pending decisions are not blindly resumed;
- run becomes stale/partial and a new/rebased run is required.

## Retry eligibility

Semantic retry is allowed for transient/unavailable operations when:
- inputs remain valid;
- expected revision still matches;
- policy result is not a definitive denial.

Examples:
- external source temporarily unavailable;
- derivative build transient failure.

Do not retry as if transient:
- approval denied;
- illegal lifecycle transition;
- confirmed state conflict;
- critical reachability regression.

Production retry queues/backoff belong to Phase 7.

## Failure containment

### Evaluation failure

No canonical change from that finding/job.

Independent jobs may continue if policy permits.

### Canonical apply failure

Stop dependent derivative/reachability stages until final committed revision is known.

### Derivative rebuild failure

Canonical state remains valid.

Health is degraded/failed; do not publish derivative as current.

### Reachability regression

Canonical state may already have changed.

Run health fails and emits corrective finding/update proposal.

No false "healthy" completion.

## Changed-state propagation

After each canonical apply batch:

~~~text
ChangedStateSet
- created_refs[]
- updated_refs[]
- removed_edge_refs[]
- lifecycle_changed_refs[]
- affected_scope_refs[]
- derivative_invalidations[]
~~~

This set drives:
- incremental scans;
- derivative rebuild;
- selective reachability regression.

## Post-maintenance health

Reference states:

- `healthy`
- `healthy_with_warnings`
- `degraded`
- `failed`

### healthy

All required jobs passed; no unresolved critical/error finding; derivatives current; reachability passes.

### healthy_with_warnings

No critical/error failure; warnings remain.

### degraded

Core canonical state remains usable but one or more important maintenance functions failed/unresolved.

### failed

Critical condition such as:
- mandatory reachability regression;
- unauthorized/protected mutation applied;
- integrity corruption;
- required canonical apply inconsistency.

## Idempotent cycle

Given unchanged canonical/source/test/policy state, a second reference maintenance cycle must:

- produce no duplicate candidate/update;
- produce no duplicate canonical Edge;
- not repeat lifecycle mutation already applied;
- rebuild identical derivative surfaces;
- produce same reachability result;
- report zero new canonical changes.

## Full versus incremental parity

When both are run from the same initial state to the same final canonical state:

- derivative semantic output must match;
- findings within incremental impact scope must match;
- reachability results for affected tests must match.

## Verification

**PASS:** job dependencies are explicit.

**PASS:** canonical apply precedes derivative rebuild and reachability verification.

**PASS:** partial runs are checkpointed and cannot resume against an unknown changed baseline.

**PASS:** failure modes produce honest degraded/failed health rather than false completion.

**PASS:** idempotent rerun semantics are explicit.

Next: **P5.09 — Build a reference maintenance engine and cross-domain maintenance fixtures**.
