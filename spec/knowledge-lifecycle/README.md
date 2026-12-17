# Cosmos Knowledge Lifecycle Index

**Status:** Phase 4 canonical durable-learning map

This directory contains the precise Phase 4 policy for governed durable learning.

## Central invariant

> **Learning is governed semantic change, not accumulation.**

A model, human, execution, or external source may propose information. Cosmos decides whether that information may become durable/current Knowledge through explicit provenance, evidence, authority, scope, lifecycle, and transition rules.

## Read order

1. [Lifecycle semantics](LIFECYCLE-SEMANTICS.md)
2. [Candidate intake](CANDIDATE-INTAKE.md)
3. [Validation policy](VALIDATION-POLICY.md)
4. [Authority and ownership](AUTHORITY-AND-OWNERSHIP.md)
5. [Activation and scope](ACTIVATION-AND-SCOPE.md)
6. [Staleness and reverification](STALENESS-AND-REVERIFICATION.md)
7. [Contradictions and duplicates](CONTRADICTIONS-AND-DUPLICATES.md)
8. [Supersession and rejection](SUPERSESSION-AND-REJECTION.md)
9. [Transition evidence](TRANSITION-EVIDENCE.md)
10. [Reference lifecycle validation](../../docs/verification/PHASE-4-LIFECYCLE-VALIDATION.md)

Reference evaluator:

- [`tools/reference_knowledge_lifecycle.py`](../../tools/reference_knowledge_lifecycle.py)

Reference cases:

- [Personal lifecycle cases](../../fixtures/personal/lifecycle-cases.json)
- [Developer lifecycle cases](../../fixtures/developer/lifecycle-cases.json)
- [Company lifecycle cases](../../fixtures/company/lifecycle-cases.json)

## Settled lifecycle

~~~text
observation / candidate learning
          ↓
candidate
          ↓ validation policy passes
validated
          ↓ activation authority/scope passes
active
      ↙        ↘
   stale     superseded
      ↓
reverification
      ↓
    active
~~~

A candidate may also be rejected/not promoted while remaining historically traceable.

## Settled Phase 4 rules

### Candidate intake

No candidate enters validation without traceable source/provenance.

Model generation is provenance, not automatic authority.

### Validation

Validation is tied to a named evidence policy.

Confidence does not replace evidence.

### Activation

Validated does not automatically mean active.

Active does not automatically mean global.

### Authority

Evidence producer, validator, approver, owner, and transition executor are distinct semantic roles.

Technical enforcement remains later.

### Staleness

Staleness means currentness is insufficiently assured under policy, not necessarily that the statement is false.

Unknown required freshness is not silently treated as current.

### Contradictions

Conflicting governing Knowledge is represented and resolved through authority/scope/time/evidence rather than arbitrary model preference.

### Duplicates

Duplicate detection never silently merges canonical identities.

Derived copies remain non-authoritative.

### Supersession

Successor Knowledge explicitly supersedes predecessor Knowledge.

History is preserved.

Superseded Knowledge is not silently reactivated.

### Transition evidence

Every lifecycle mutation is traceable to:
- prior state;
- requested/resulting state;
- policy;
- evidence;
- authority/approvals;
- scope;
- reason;
- time.

## Reference validation result

GitHub Actions run `33467546663` verified:

- 12 lifecycle cases;
- 12/12 passed;
- 16 lifecycle steps;
- unauthorized transition allowed = **0**;
- verification failures = **0**.

The existing ontology validation also passed on the same complete lifecycle fixture branch.

## Phase boundaries

Phase 4 defines **what lifecycle decisions mean and when they are semantically allowed**.

Phase 4 does not:
- continuously discover new learning;
- schedule stale checks;
- scan all Knowledge pairs for contradictions/duplicates;
- automatically run lifecycle evaluation;
- technically enforce transition permissions;
- implement production persistence/orchestration.

## Phase 5 handoff

Phase 5 may rely on these policies as settled.

It should automate environmental maintenance such as:

1. extract/propose candidate learning from new work;
2. create Candidate Intake inputs with provenance/evidence;
3. schedule currency/staleness checks;
4. generate contradiction/duplicate candidate pairs;
5. invoke lifecycle evaluations using Phase 4 policies;
6. propose/record governed graph updates;
7. regenerate derivative indexes;
8. rerun context-reachability tests.

Phase 5 must **not** invent new lifecycle meaning while automating these jobs.

If a maintenance job needs a lifecycle decision not covered here, that is a policy gap to resolve explicitly—not permission for automation to improvise.

## Phase 6/7 handoff

Phase 4 transition authority is semantic policy.

Phase 6/7 must later enforce:
- who can mutate lifecycle state;
- approval authenticity;
- storage concurrency;
- transaction atomicity;
- runtime permissions.

