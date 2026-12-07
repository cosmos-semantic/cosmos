# Cosmos Validation Policy

**Task:** P4.03  
**Status:** Normative Phase 4 lifecycle contract

## Purpose

Validation answers:

> Does this candidate satisfy the declared evidence policy for its Knowledge class and scope?

Validation does not activate Knowledge.

## Evidence classes

### E1 — authoritative_source_observation

Direct observation from a source that is authoritative for the asserted fact.

Examples:
- repository commit/ref for code state;
- CRM/API record for operational source truth;
- approved policy document for policy content.

### E2 — deterministic_verification

A repeatable deterministic check whose pass/fail semantics are declared.

Examples:
- test suite result;
- schema validation;
- hash/parity check;
- reproducible query.

### E3 — authorized_human_attestation

An identified human Actor with the declared authority attests/approves the assertion.

### E4 — corroborated_sources

Two or more independent source/evidence items support the same assertion under a declared corroboration rule.

### E5 — derived_analysis

A reasoned/derived conclusion produced from source evidence.

This is useful evidence but cannot self-promote to authority without a policy that explicitly accepts derived analysis.

### E6 — operational_observation

Observed repeated behavior/outcome from execution or operations.

Operational observations may support lessons/conventions but are not automatically universal facts.

## Evidence properties

Every evidence item used in validation records:

- evidence class;
- source ref;
- source authority;
- source revision or observation time where relevant;
- scope;
- collected_at / observed_at;
- validator interpretation;
- validity/freshness result.

## Validation Policy Profile

Logical structure:

~~~text
ValidationPolicy
- policy_id
- applies_to_knowledge_classes[]
- scope_conditions
- minimum_evidence_requirements[]
- freshness_rules[]
- independence_rules
- required_validator_role
- deterministic: true | false
- result_rule
- version
~~~

Validation policies are durable policy artifacts/Knowledge later; Phase 4 defines their semantics.

## Core reference profiles

The following profiles are used by the Phase 4 reference evaluator.

### VP-CLAIM

For `claim` and `reference`.

Pass if either:
- one E1 authoritative-source observation is current and scope-matched; or
- two independent E4 corroborating source items satisfy the declared corroboration rule.

Derived analysis alone does not pass.

### VP-DECISION

For `decision`.

Pass requires:
- at least one source/evidence item documenting the decision basis; and
- E3 authorized human/system attestation from a role allowed by P4.04.

Validation confirms the decision record is legitimate; activation remains separate.

### VP-POLICY-RULE

For `policy` and `rule`.

Pass requires:
- authoritative policy source or E3 authorized approval; and
- scope explicitly identified;
- current source revision/effective version.

A model-generated rule cannot pass solely on derived reasoning.

### VP-CONVENTION

For `convention`.

Pass requires either:
- E3 authorized attestation; or
- corroborated E6 operational observations meeting a declared minimum count and scope.

Reference default operational threshold:
- at least 2 independent observations.

This number is a reference policy value, not a universal Cosmos invariant.

### VP-LESSON

For `lesson`.

Pass requires:
- at least one E6 operational observation or E2 deterministic outcome; and
- evidence that the lesson statement is scoped to the observed situation;
- a validator decision that the proposed generalization does not exceed the evidence.

## Validation results

### pass

All policy requirements are satisfied.

The Knowledge may transition:

~~~text
candidate → validated
~~~

### fail

Evidence definitively does not satisfy the policy or contradicts the proposed statement.

The candidate remains `candidate`.

A rejection/non-promotion decision may be recorded.

### unresolved

Evidence is incomplete, stale, ambiguous, conflicting, or authority/validator identity cannot be resolved.

The candidate remains `candidate`.

## No confidence-only validation

Candidate `confidence` may be diagnostic only when its interpretation is declared.

This is prohibited:

~~~text
model confidence = 0.98
therefore validation = pass
~~~

Confidence cannot substitute for:
- provenance;
- evidence;
- source authority;
- approval.

## Freshness and revision

If validation depends on mutable external state, the policy must specify one of:

- exact source revision required;
- maximum observation age;
- latest-authoritative revision check;
- no freshness condition because assertion is historical/immutable.

A stale evidence item may remain evidence for history without satisfying current validation.

## Independence

Corroborated evidence is independent only when the declared independence rule says the evidence does not merely copy the same underlying source.

Two summaries of one source do not count as two independent sources.

## Deterministic versus judgment-based validation

### Deterministic

A policy is deterministic when the evidence and rules fully determine pass/fail/unresolved.

Example:
- schema/test result.

### Judgment-based

A policy requires an identified validator/approver to interpret evidence.

Example:
- whether an operational lesson generalizes appropriately.

Judgment-based validation must preserve:
- validator identity;
- authority;
- decision reason;
- evidence reviewed.

## Validation Record

Logical output:

~~~text
ValidationDecision
- knowledge_ref
- policy_id/version
- result: pass | fail | unresolved
- evidence_refs[]
- validator_ref
- evidence_evaluations[]
- reason_codes[]
- decided_at
~~~

This is transition evidence, not a new core ontology primitive.

## Transition coupling

Only `pass` under the applicable validation policy permits:

~~~text
candidate → validated
~~~

Validation does not permit:
- candidate → active;
- validated → active without P4.05 activation requirements.

## Failure-mode protection

Protects:
- FM-04 stale knowledge;
- FM-07 provenance loss;
- FM-08 silent drift;
- FM-13 maintenance corruption;
- FM-14 external-authority capture.

## Verification

**PASS:** validation is always policy/evidence backed.

**PASS:** different Knowledge classes may use different evidence thresholds.

**PASS:** confidence and model generation cannot self-validate.

**PASS:** pass/fail/unresolved behavior is explicit.

Next: **P4.04 — Define ownership, transition authority, and specially governed Knowledge**.
