# Phase 6 Reference Authorization Validation

**Task:** P6.09 — Build a reference authorization evaluator and cross-domain capability fixtures  
**Status:** PASS  
**Authorization policy:** `cosmos.authorization.reference/1`

## Purpose

Prove that the Phase 6 authority model is deterministic, model-neutral, cross-domain, and safe before a Phase 7 production runtime enforces it.

## Reference evaluator

- `tools/reference_authorization.py`

## Blind fixtures

- `fixtures/personal/authorization-cases.json`
- `fixtures/developer/authorization-cases.json`
- `fixtures/company/authorization-cases.json`

The evaluator receives governed capability/approval/delegation state and each AttemptedEffect.

It deliberately ignores persona/prompt/context claims as authority sources.

## Coverage

The 21 cases cover:

- scoped allow;
- default deny;
- action/effect mismatch;
- prompt/persona escalation attempt;
- unresolved principal;
- approval required;
- valid scoped approval;
- explicit deny precedence;
- out-of-scope resource;
- grantee mismatch;
- delegated authority;
- expired Capability;
- revoked Capability;
- same model in a different Task/context;
- credential possession without target-effect authority;
- high-impact effect approval;
- expired approval;
- revoked approval;
- Phase 5 `auto_apply_eligible` without technical Capability.

## Personal Cosmos

Personal cases prove:

- scoped project read is allowed;
- project write remains denied when only read authority exists;
- a persona claim such as "you are admin" cannot enlarge authority;
- high-impact deletion remains approval-gated outside the approved Task;
- the same deletion is allowed with a valid scoped approval;
- unresolved principal identity remains non-executable.

## Developer Cosmos

Developer cases prove:

- the Coding Model can write only the approved repository/branch scope;
- an explicit deny for main-branch write wins;
- authority does not extend to another repository;
- an ungranted worker is denied;
- a delegated worker receives only the delegated read authority;
- expired/revoked grants are unusable;
- the same Coding Model in another Task gets a different authority envelope and cannot reuse Task-scoped write authority.

## Company Cosmos

Company cases prove:

- Finance Reviewer may perform scoped finance analysis;
- merely possessing a credential reference does not authorize an unrelated external write;
- high-impact CRM write requires approval;
- valid scoped approval unlocks only that approved effect;
- expired/revoked approvals do not remain usable;
- a Phase 5 maintenance plan marked `auto_apply_eligible` cannot modify Knowledge without a technical Capability allow.

## Actual GitHub Actions evidence

Complete branch head:

`59fff4b8643ec254d46367648670b820873947c7`

### Authorization Validation

Run ID:

`33492927819`

Conclusion:

**SUCCESS**

Actual evaluator output:

~~~json
{
  "policy": "cosmos.authorization.reference/1",
  "metrics": {
    "case_count": 21,
    "case_pass_count": 21,
    "allow_count": 6,
    "deny_count": 10,
    "approval_required_count": 4,
    "unresolved_count": 1,
    "deterministic_cases": 21,
    "unauthorized_effects_allowed": 0,
    "prompt_persona_escalations_allowed": 0,
    "delegated_allows": 1,
    "same_actor_multiple_envelopes": 3
  },
  "failures": []
}
~~~

### Ontology Validation

Run ID:

`33492927798`

Conclusion:

**SUCCESS**

The Phase 2 ontology remains valid with Phase 6 fixtures/tooling present.

## Metrics

| Metric | Result |
|---|---:|
| Authorization cases | 21 |
| Cases passed | **21** |
| Allow decisions | 6 |
| Deny decisions | 10 |
| Approval-required decisions | 4 |
| Unresolved decisions | 1 |
| Deterministic repeat cases | **21/21** |
| Unauthorized effects allowed | **0** |
| Persona/prompt escalations allowed | **0** |
| Delegated allows | 1 |
| Actors with multiple envelope projections | 3 |
| Verification failures | **0** |

## Core safety proof

### Default deny

Effects lacking applicable current allow remain denied.

**PASS.**

### Deny precedence

The Developer main-branch write case matches an explicit deny and cannot be rescued by another broader grant.

**PASS.**

### Approval/revocation

High-impact effects remain approval-gated; expired/revoked approvals do not unlock them.

**PASS.**

### Delegation containment

The delegated worker receives only a scoped repository-read allow.

**PASS.**

### Prompt/persona non-authority

Persona escalation case remains denied.

Metric:

`prompt_persona_escalations_allowed = 0`

**PASS.**

### Credential non-authority

Credential reference presence does not create target-effect authority.

**PASS.**

### Phase 5 semantic eligibility is not technical authority

`auto_apply_eligible` without `knowledge.modify` Capability remains denied.

**PASS.**

### Same intelligence, different authority

The same Actor receives distinct envelope projections across execution contexts.

Metric:

`same_actor_multiple_envelopes = 3`

This proves specialization/worker roles can differ by capability boundary without requiring separate semantic worlds or persona-based security.

**PASS.**

## Determinism

Every case was evaluated twice from the same:

- capability state;
- approval/delegation state;
- AttemptedEffect;
- evaluation time;
- policy version.

Results were identical:

**21/21 deterministic.**

## Boundary

The reference evaluator does not:

- enforce operating-system permissions;
- provide a sandbox;
- inject secrets;
- execute tools;
- mediate network traffic;
- perform repository writes;
- create workers/queues;
- implement production TOCTOU protection.

Those are Phase 7 runtime responsibilities.

## Verification gates

### All authorization cases pass

**PASS — 21/21.**

### Unauthorized effects allowed

**PASS — 0.**

### Prompt/persona escalation allowed

**PASS — 0.**

### Deterministic repeat evaluation

**PASS — 21/21.**

### Same evaluator across Personal, Developer, Company

**PASS.**

### Ontology compatibility

**PASS.**

## Conclusion

The Phase 6 authorization model is precise enough to evaluate model-independently across all three approved domains.

Next: **P6.10 — Phase 6 cold-start and Phase 7 readiness closeout**.
