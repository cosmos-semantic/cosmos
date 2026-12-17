# Phase 4 Reference Knowledge Lifecycle Validation

**Task:** P4.09 — Build a reference lifecycle evaluator and cross-domain learning fixtures  
**Status:** PASS  
**Lifecycle policy:** `cosmos.lifecycle.reference/1`

## Purpose

Prove that the Phase 4 durable-learning rules are precise enough to execute deterministically across Personal, Developer, and Company Cosmos without building the Phase 5 maintenance loop or Phase 7 runtime.

## Reference evaluator

- `tools/reference_knowledge_lifecycle.py`

## Blind lifecycle cases

- `fixtures/personal/lifecycle-cases.json`
- `fixtures/developer/lifecycle-cases.json`
- `fixtures/company/lifecycle-cases.json`

The evaluator never reads the `expected` section while making lifecycle decisions. Expectations are used only by the verifier after evaluation.

## Coverage

The 12 reference cases cover:

- validation pass;
- validation fail;
- validation unresolved;
- candidate → validated;
- validated → active;
- illegal candidate → active;
- approval-required activation denial;
- contradiction-blocked activation;
- active → stale;
- stale → active reverification;
- active → superseded;
- partial-scope supersession denial;
- rejection/non-promotion;
- externally authoritative claim activation;
- convention promotion;
- decision promotion.

## Personal Cosmos

Cases exercise:

- operational observations promoting a scoped convention;
- active Budget Rule becoming stale and returning to active after reverification;
- insufficient evidence failing lesson validation;
- illegal direct candidate activation being denied.

## Developer Cosmos

Cases exercise:

- evidence-backed Decision validation and authorized activation;
- unresolved contradiction blocking Rule activation;
- full authorized supersession of the existing Security Decision;
- unresolved external-source validation preserving candidate state.

## Company Cosmos

Cases exercise:

- policy activation denied without required approval;
- externally authoritative claim validation and activation;
- duplicate candidate rejection/non-promotion;
- partial-scope supersession denied because core v1 requires scope normalization.

## Actual GitHub Actions evidence

Final complete branch head:

`bfb5b7b358b0bc88c085849374251216f8959418`

### Knowledge Lifecycle Validation

Run ID:

`33467546663`

Conclusion:

**SUCCESS**

Actual evaluator output:

~~~json
{
  "policy": "cosmos.lifecycle.reference/1",
  "metrics": {
    "case_count": 12,
    "case_pass_count": 12,
    "step_count": 16,
    "allowed_or_pass_steps": 9,
    "denied_steps": 4,
    "unresolved_steps": 2,
    "rejected_steps": 1,
    "unauthorized_transition_allowed": 0
  },
  "failures": []
}
~~~

### Ontology Validation

Run ID:

`33467547600`

Conclusion:

**SUCCESS**

This verifies the lifecycle additions did not break the existing Phase 2 ontology fixture validation.

## Metrics

| Metric | Result |
|---|---:|
| Lifecycle cases | 12 |
| Cases passed | **12** |
| Lifecycle steps | 16 |
| Allowed/pass steps | 9 |
| Denied/fail steps | 4 |
| Unresolved steps | 2 |
| Rejected steps | 1 |
| Unauthorized transition allowed | **0** |
| Verification failures | **0** |

## Reference-policy result

The same lifecycle evaluator and policy framework worked across:

- Personal Cosmos;
- Developer Cosmos;
- Company Cosmos.

No domain-specific lifecycle engine was required.

Domain differences are expressed through:
- Knowledge class;
- scope;
- evidence;
- authority;
- approval;
- current state;
- lifecycle operation inputs.

## Important boundary

This reference evaluator does not:

- extract learning automatically from executions;
- schedule staleness scans;
- find candidate contradictions/duplicates continuously;
- mutate production stores;
- enforce authorization technically;
- call a language model;
- route agents;
- execute tools.

Those remain Phase 5–7 concerns.

## Verification gates

### All reference lifecycle cases pass

**PASS — 12/12.**

### Invalid/protected transitions fail explicitly

**PASS — unauthorized transition allowed = 0.**

### Same policy framework across three domains

**PASS.**

### Ontology remains valid

**PASS.**

### Phase 5 automation boundary preserved

**PASS.**

## Conclusion

The Phase 4 lifecycle semantics are executable, testable, and cross-domain at the reference-policy layer.

Next: **P4.10 — Phase 4 cold-start and Phase 5 readiness closeout**.
