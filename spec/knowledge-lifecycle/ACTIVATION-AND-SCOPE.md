# Cosmos Activation, Scope, Confidence, and Governing Eligibility

**Task:** P4.05  
**Status:** Normative Phase 4 lifecycle contract

## Purpose

Activation answers:

> This Knowledge is validated—but is Cosmos now allowed to treat it as current, usable Knowledge, and within what scope?

Validation and activation are separate decisions.

## Activation preconditions

The core profile permits:

~~~text
validated → active
~~~

only when all required conditions pass:

1. current lifecycle state is `validated`;
2. applicable validation policy result is `pass`;
3. required activation authority/approval is satisfied;
4. scope is explicit enough for the Knowledge profile;
5. activation effective time is defined;
6. no blocking contradiction remains;
7. no source/currentness requirement is unresolved;
8. requested state matches canonical current state at mutation time.

## ActivationDecision

Logical evidence:

~~~text
ActivationDecision
- knowledge_ref
- result: allowed | denied | unresolved
- validation_decision_ref
- scope_refs[]
- authority_scope
- effective_from
- governing_eligibility
- confidence_profile
- approval_refs[]
- contradiction_check
- reason_codes[]
- decided_at
~~~

## Scope

### Node scope

`scope_refs` identifies Nodes to which the Knowledge directly applies.

### Authority scope

`authority.scope` may identify a broader authority domain.

### Effective scope

The activation decision derives an effective scope from:

- declared scope refs;
- authority scope;
- policy profile;
- explicit governance relationships.

The effective scope must be reproducible from durable state.

## Empty scope is not global

An empty `scope_refs` array does not mean universal applicability.

If a Knowledge profile requires explicit scope and no scope can be established:

- activation result = `unresolved` or `denied` according to policy;
- never infer global scope by default.

A deliberately global rule must declare global authority/scope explicitly through governed policy.

## Partial-scope activation

One Knowledge assertion may be valid for only a subset of originally proposed scope.

The reference policy permits partial-scope activation when:

- the statement remains semantically identical;
- evidence supports only the approved subset;
- effective scope is recorded explicitly;
- unsupported scope is not implied.

If the statement itself changes for the subset, create a distinct Knowledge assertion rather than hiding a semantic rewrite inside scope mutation.

## Governing eligibility

Activation makes Knowledge eligible for use, but whether it can govern depends on class and policy.

### policy / rule

Active + correctly scoped + authoritative → eligible as governing context.

### decision

Active + scoped to the relevant object/process/system → eligible as governing context for that decision domain.

### convention

Active → may inform or govern only if domain policy explicitly gives conventions governing force.

Reference default: informative/constraint context, not hard governance.

### claim / reference

Active → eligible as current informational/reference context.

Reference default: not a Cosmos governance rule merely because active.

### lesson

Active → eligible as supporting/advisory context unless a separate policy promotes it into a rule/convention.

## External-authoritative Knowledge

An externally authoritative observation/reference may become active when validation/currentness rules pass.

Activation means Cosmos accepts the external-authority record as current/useable within scope.

It does not mean:
- Cosmos owns the external truth;
- the copied value becomes a Cosmos policy;
- Cosmos can modify the external system of record.

## Cosmos-authoritative Knowledge

A Cosmos-owned rule/decision/policy becomes active only after:

- validation;
- semantic transition authority;
- explicit scope;
- effective time;
- contradiction checks.

## Effective time

Activation records `effective_from`.

Rules:
- effective_from may be the activation time;
- it may reflect an authoritative historical effective date if evidence supports that date.

The reference profile does not mark future-effective Knowledge active before its effective time.

Therefore:

~~~text
effective_from <= activation decision time
~~~

for `active` under the reference profile.

## Confidence semantics

Confidence is optional.

It may only be used when a named profile defines:

- what the number estimates;
- how it is produced;
- calibration/interpretation;
- whether it affects validation or selection;
- valid range.

Reference interpretation:

~~~text
confidence = estimated support strength for an already evidence-backed claim
range = [0,1]
~~~

Confidence never:
- replaces validation;
- grants activation authority;
- overrides source authority;
- resolves contradiction by itself.

If no confidence profile exists, omit confidence rather than invent a number.

## Confidence and governing Knowledge

For policy/rule/decision:
- governing eligibility is based on authority, validation, activation, scope, and policy;
- not on a high confidence number.

## Blocking contradictions

Before activation, the lifecycle evaluator checks known contradictions/overlaps.

If a blocking unresolved contradiction exists within overlapping scope/time:

- result = `unresolved`;
- activation does not proceed.

P4.07 defines contradiction classes in detail.

## Activation mutation

Allowed activation:

- lifecycle_state becomes `active`;
- temporal.effective_from is recorded;
- activation evidence is appended;
- prior provenance remains;
- scope is preserved/explicit.

## Context-binding handoff

Phase 3 may treat `active` Knowledge as eligible according to applicability and governing rules.

Phase 4 does not directly insert Knowledge into every task.

Activation is permission to participate as current Knowledge, not guaranteed relevance to every Task.

## Verification

**PASS:** validated and active remain separate.

**PASS:** empty scope never implies global scope.

**PASS:** confidence is optional and cannot replace evidence or authority.

**PASS:** governing eligibility depends on class/scope/policy, not merely lifecycle state.

**PASS:** external activation does not transfer source authority.

Next: **P4.06 — Define staleness, reverification, and currency policy**.
