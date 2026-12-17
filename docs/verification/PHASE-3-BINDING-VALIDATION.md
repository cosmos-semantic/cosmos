# Phase 3 Reference Binding Validation

**Task:** P3.09 — Build a reference binder and cross-domain binding fixtures  
**Status:** PASS  
**Binding policy:** `cosmos.binding.reference/1`

## Purpose

Prove that the Phase 3 binding rules are precise enough to execute deterministically across the Personal, Developer, and Company Phase 2 fixtures without building the Phase 7 production runtime.

## Implementation

Reference evaluator:

- `tools/reference_context_binder.py`

Blind binding cases:

- `fixtures/personal/binding-cases.json`
- `fixtures/developer/binding-cases.json`
- `fixtures/company/binding-cases.json`

Automation:

- `.github/workflows/context-binding-validation.yml`

The binder code receives the Task, graph, binding-policy inputs, semantic budget, explicit anchors where needed, and coverage requirements.

It does **not** read the `expected` answer-key section while making binding decisions.

The verifier reads expectations only after the binder has produced its result.

## Reference cases

### Personal Cosmos

Task: Compare Proposals.

Anchoring:
- Task `core.about` Home Renovation → Home Renovation anchor.

Expected semantic bundle:
- Budget Rule — `governing`, mandatory.
- Contractor Proposal — `artifact`, optional required coverage.

Negative expectations include:
- Home Renovation anchor itself does not need to occupy final context.
- Existing old ContextBundle is not rebound as authority.

### Developer Cosmos

Task: Update Authentication.

Explicit semantic anchor:
- Authentication Subsystem.

Expected semantic bundle:
- Security Decision — `governing`, mandatory.
- Application Repository — `artifact`, optional required coverage.

Negative expectations include:
- Authentication Test Result is discoverable but not required once minimum artifact coverage is satisfied.
- Anchor Entity itself is not retained merely because it is a seed.

### Company Cosmos

Task: Prepare Quarterly Forecast.

Explicit semantic anchor:
- Quarterly Forecast Process.

Expected semantic bundle:
- Finance Assumptions — `governing`, mandatory.
- Sales Pipeline Snapshot — `artifact`, optional required coverage.

Negative expectations include:
- Finance Team, Process anchor, and Forecast Draft do not remain when they are unnecessary for minimum sufficiency.

## Actual GitHub Actions evidence

Workflow:

**Context Binding Validation**

Run ID:

`33465492576`

Commit tested:

`8399a3cb47e54b240df3806eae6edde76d268046`

Job:

`validate` — **SUCCESS**

The runner executed:

~~~text
python tools/reference_context_binder.py
~~~

Actual output:

~~~json
{
  "policy": "cosmos.binding.reference/1",
  "metrics": {
    "case_count": 3,
    "mandatory_expected": 3,
    "mandatory_present": 3,
    "mandatory_recall": 1.0,
    "must_not_bind_expected": 7,
    "must_not_bind_present": 0,
    "irrelevant_inclusion_rate": 0.0
  },
  "failures": []
}
~~~

## Metrics

| Metric | Result |
|---|---:|
| Reference cases | 3 |
| Cases passed | 3 |
| Mandatory expected | 3 |
| Mandatory present | 3 |
| Mandatory recall | **100%** |
| Must-not-bind expectations | 7 |
| Must-not-bind violations | **0** |
| Irrelevant inclusion rate | **0%** |
| Verification failures | **0** |

## Binding properties exercised

The reference evaluator exercised:

- Task anchor resolution;
- bounded semantic graph traversal;
- direct governing paths;
- scoped governing Knowledge;
- lifecycle-aware applicability for active Knowledge;
- external versus Cosmos authority preservation;
- mandatory-before-optional selection;
- deterministic optional scoring;
- semantic budget;
- minimum optional coverage;
- ContextItem role assignment;
- must-bind verification;
- must-not-bind verification.

## Cross-domain result

The same binding evaluator and policy worked across:

- Personal Cosmos;
- Developer Cosmos;
- Company Cosmos.

No domain-specific binder implementation was required.

Domain differences are represented in graph content and explicit binding inputs rather than in separate context-binding architectures.

## Important boundary

This validator is intentionally a **reference semantic evaluator**.

It does not implement:

- model selection;
- prompt rendering;
- model invocation;
- token-window management;
- sandboxing;
- tool execution;
- retries;
- orchestration;
- technical Capability enforcement.

Those remain later-phase concerns, especially Phase 7.

## Verification gates

### All reference cases produce expected bundles

**PASS.**

### Governing Knowledge recall

**PASS — 100%.**

### Same rules across three domains

**PASS.**

### Production-runtime boundary preserved

**PASS.**

## Conclusion

The Phase 3 binding semantics are executable and testable on the approved reference graphs.

Next: **P3.10 — Phase 3 cold-start and Phase 4 readiness closeout**.
