# Cosmos Context-Reachability Regression Maintenance

**Task:** P5.07  
**Status:** Normative Phase 5 maintenance contract

## Purpose

Maintenance is unhealthy if it changes the environment such that required governing Knowledge no longer reaches the Tasks that require it.

Phase 5 therefore treats reachability as a regression test over semantic change.

## Source of truth

The reachability semantics remain Phase 3:

- must-bind;
- must-not-bind;
- path evidence;
- mandatory recall;
- over-binding diagnostics.

Phase 5 does not redefine binding.

## Regression trigger

Run selective reachability regression after committed changes affecting:

- Knowledge lifecycle state;
- governing Edge;
- scope;
- authority;
- Task anchor relation;
- supersession/contradiction relation;
- derivative index used by binding acceleration;
- semantic update that changes candidate discovery paths.

## Changed-state impact selection

Given ChangedStateSet, identify potentially affected tests by:

- test expected refs;
- Task anchors;
- expected relation paths;
- overlapping scope;
- governing neighbors;
- reverse dependency/index mapping.

Only affected tests need rerun for incremental maintenance.

A full maintenance run may rerun the whole bank.

## Baseline

Each reachability test has a previously accepted baseline:

~~~text
ReachabilityBaseline
- case_id
- policy_version
- graph_revision
- expected_status
- must_bind[]
- must_not_bind[]
- expected_path_classes[]
~~~

The expected semantic assertions remain governed test fixtures, not values inferred from the new result.

## Regression result

~~~text
ReachabilityRegressionResult
- case_id
- before_revision
- after_revision
- result: pass | regression | expected_change | unresolved
- newly_missing[]
- newly_present_forbidden[]
- path_changes[]
- binding_status_before
- binding_status_after
- maintenance_run_id
- causing_changed_refs[]
- severity
- diagnostics[]
~~~

## Regression classes

### RR-01 — mandatory governor lost

Previously required governing Knowledge no longer binds.

Severity: **CRITICAL**.

### RR-02 — required optional coverage lost

Declared required artifact/supporting coverage no longer binds.

Severity: **ERROR**.

### RR-03 — must-not-bind newly included

Previously prohibited/irrelevant context now binds.

Severity:
- ERROR when materially misleading;
- WARNING when low-value over-binding only.

### RR-04 — anchor/path break

Task anchor or expected semantic route disappears.

Severity depends on downstream effect; critical when mandatory context becomes unreachable.

### RR-05 — authority substitution

Canonical/external authoritative source is replaced in binding by inappropriate derived copy.

Severity: **CRITICAL** where governance/currentness is affected.

### RR-06 — stale/superseded governor still active in binding

Lifecycle maintenance changed currentness but binder still treats predecessor/stale record as current governor.

Severity: **CRITICAL**.

## Expected change

Not every changed bundle is a regression.

If an approved lifecycle/supersession change deliberately replaces Governor A with Governor B, the reachability test bank must be updated through a governed change.

A maintenance run may mark:

`expected_change`

only when:
- a traceable approved semantic transition explains it;
- the new must-bind expectation is explicit;
- old expectation is preserved in test history.

Maintenance cannot rewrite the test expectation merely to make a failure green.

## Gating behavior

Reference maintenance health:

- any CRITICAL reachability regression → maintenance health = failed;
- any ERROR → health = degraded/failed according to policy; reference profile fails;
- WARNING only → health may pass_with_warnings.

A run with failed reachability regression cannot report healthy completion.

## Causal evidence

Regression evidence links:
- maintenance run;
- update plan(s);
- changed refs;
- previous graph revision;
- final graph revision;
- failed binding stage/path.

This supports diagnosis of which semantic maintenance change caused the regression.

## Derivative-index interaction

If binder uses derivative indexes:

1. canonical changes commit;
2. derivative rebuild completes;
3. reachability regression runs;
4. if index result disagrees with canonical traversal, derivative surface is defective.

Canonical state remains authority.

## Idempotency

Rerunning regression on the same:
- canonical revision;
- binding policy;
- test-bank revision;

produces same semantic result.

## Selective rerun verification

The impact selector must be conservative:
- false positives (extra tests rerun) are acceptable;
- false negatives that skip an affected mandatory test are not.

Reference engine will expose selected test IDs.

## Maintenance rollback/proposal boundary

Phase 5 may:
- fail the maintenance run;
- propose corrective SemanticUpdatePlan;
- preserve regression evidence.

Phase 5 does not automatically undo protected semantic decisions unless a settled rollback policy authorizes that exact change.

## Verification

**PASS:** changed semantic state selects affected reachability tests.

**PASS:** newly missing mandatory context is a critical maintenance failure.

**PASS:** newly overbound must-not-bind context is detectable.

**PASS:** approved expected changes require explicit test expectation updates rather than self-healing tests.

**PASS:** Phase 3 binding semantics remain unchanged.

Next: **P5.08 — Define the deterministic maintenance cycle and maintenance evidence**.
