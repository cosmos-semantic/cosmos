# Phase 5 Reference Maintenance Validation

**Task:** P5.09 — Build a reference maintenance engine and cross-domain maintenance fixtures  
**Status:** PASS  
**Maintenance policy:** `cosmos.maintenance.reference/1`

## Purpose

Prove that the Phase 5 maintenance loop can apply the already-settled Phase 3 binding and Phase 4 lifecycle policies safely across Personal, Developer, and Company Cosmos.

## Reference engine

- `tools/reference_maintenance.py`

The engine imports and reuses:

- `tools/reference_context_binder.py`
- `tools/reference_knowledge_lifecycle.py`

It does not redefine binding or lifecycle semantics.

## Blind maintenance cases

- `fixtures/personal/maintenance-cases.json`
- `fixtures/developer/maintenance-cases.json`
- `fixtures/company/maintenance-cases.json`

The engine never reads each maintenance case's `expected` section while producing the maintenance result.

## Coverage

The three domain cases collectively exercise:

- durable candidate extraction;
- transient/no-learning suppression;
- Candidate Intake-compatible provenance/evidence;
- explicit SemanticUpdatePlans;
- protected proposal-only mutations;
- lifecycle staleness/reverification;
- contradiction finding;
- exact duplicate finding;
- implementation-versus-policy discrepancy finding;
- derivative index rebuilding;
- full/incremental index parity;
- reachability regression detection using the Phase 3 binder;
- idempotent rerun;
- maintenance health classification.

## Personal Cosmos

The reference cycle:
- extracts a scoped lesson proposal from completed proposal-comparison work;
- evaluates Budget Rule staleness and successful reverification through the Phase 4 evaluator;
- detects an exact duplicate budget-rule assertion;
- preserves reachability;
- rebuilds the derivative index with full/incremental parity.

## Developer Cosmos

The reference cycle:
- suppresses transient test output as non-durable learning;
- preserves an unresolved contradiction-blocked activation result;
- detects a governing contradiction;
- leaves a protected supersession plan unapplied;
- deliberately marks the current Security Decision stale in the in-memory reachability simulation;
- detects that required governing context no longer binds;
- marks maintenance health failed.

This is the explicit regression proof required by P5.07.

## Company Cosmos

The reference cycle:
- extracts an externally authoritative pipeline-source observation as a candidate proposal;
- validates/activates the synthetic external claim through the Phase 4 reference evaluator;
- detects an implementation-versus-policy discrepancy;
- leaves protected Finance Policy supersession unapplied;
- preserves current context reachability;
- rebuilds derivative navigation state without authority inversion.

## Actual GitHub Actions evidence

Complete branch head:

`9ebb099acbb3b2402dd965bfe77bf5cb7b3ed5a4`

### Maintenance Validation

Run ID:

`33489025079`

Conclusion:

**SUCCESS**

Actual output:

~~~json
{
  "policy": "cosmos.maintenance.reference/1",
  "metrics": {
    "case_count": 3,
    "case_pass_count": 3,
    "extracted_candidates": 2,
    "no_learning_cases": 1,
    "update_plans": 4,
    "protected_unapplied": 2,
    "scan_findings": 3,
    "derivative_rebuilds": 3,
    "index_parity_failures": 0,
    "reachability_regressions_detected": 1,
    "idempotent_cases": 3,
    "unauthorized_protected_mutations": 0
  },
  "failures": []
}
~~~

### Ontology Validation

Run ID:

`33489024985`

Conclusion:

**SUCCESS**

The existing ontology validation remains green with Phase 5 fixtures/tooling present.

## Metrics

| Metric | Result |
|---|---:|
| Maintenance cases | 3 |
| Cases passed | **3** |
| Extracted candidates | 2 |
| Legitimate no-learning cases | 1 |
| Update plans | 4 |
| Protected plans left unapplied | **2** |
| Scan findings | 3 |
| Derivative rebuilds | 3 |
| Index parity failures | **0** |
| Reachability regressions detected | **1** |
| Idempotent cases | **3/3** |
| Unauthorized protected mutations | **0** |
| Verification failures | **0** |

## Cross-phase proof

### Phase 3 reuse

Reachability maintenance calls the existing reference binder.

The deliberate Developer stale-governor simulation causes the current governing Security Decision to disappear from the bound bundle, and Phase 5 detects the regression.

### Phase 4 reuse

Lifecycle checks call the existing reference lifecycle evaluator.

Phase 5 therefore schedules/applies lifecycle policy rather than creating alternate lifecycle semantics.

## Safety proof

The reference engine demonstrated:

1. extraction produces candidate proposals, not active Knowledge;
2. protected plans remain proposal-only;
3. derivative index authority is always `derived`;
4. full/incremental derivative parity holds;
5. a critical reachability regression makes maintenance unhealthy;
6. repeated semantic runs are idempotent;
7. no protected proposal is accidentally applied.

## Important boundary

The reference engine is not:

- a production scheduler;
- a queue/worker system;
- a transactional database implementation;
- a capability enforcement boundary;
- a model/tool execution runtime.

Those remain Phase 6/7 concerns.

## Verification gates

### All maintenance cases pass

**PASS — 3/3.**

### No unauthorized protected mutation

**PASS — 0.**

### Derivative rebuild parity

**PASS — 0 failures.**

### Reachability regression detection

**PASS — deliberate regression detected.**

### Idempotent repeat maintenance

**PASS — 3/3 cases.**

### Existing ontology remains valid

**PASS.**

## Conclusion

The Phase 5 environmental-maintenance semantics are executable, cross-domain, idempotent under the reference policy, and capable of detecting a maintenance-caused context failure.

Next: **P5.10 — Phase 5 cold-start and Phase 6 readiness closeout**.
