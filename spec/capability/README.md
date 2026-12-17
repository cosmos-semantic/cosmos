# Cosmos Capability and Authorization Index

**Status:** Phase 6 canonical authority map

This directory contains the precise Phase 6 design for separating intelligence from effect authority.

## Central invariant

> **Freedom of reasoning. Hard boundaries on effects.**

A model may reason about or propose any action.

Only an independently evaluated authorization decision may permit an external or protected canonical effect.

## Read order

1. [Authorization decisions](AUTHORIZATION-DECISIONS.md)
2. [Actor identity and delegation](ACTOR-AND-DELEGATION.md)
3. [Scope and constraints](SCOPE-AND-CONSTRAINTS.md)
4. [Precedence and composition](PRECEDENCE-AND-COMPOSITION.md)
5. [Approvals and revocation](APPROVALS-AND-REVOCATION.md)
6. [Concrete effect profiles](EFFECT-PROFILES.md)
7. [High-impact effects](HIGH-IMPACT-EFFECTS.md)
8. [Capability Envelope](CAPABILITY-ENVELOPE.md)
9. [Runtime enforcement contract](ENFORCEMENT-CONTRACT.md)
10. [Reference authorization validation](../../docs/verification/PHASE-6-AUTHORIZATION-VALIDATION.md)

Reference evaluator:

- [`tools/reference_authorization.py`](../../tools/reference_authorization.py)

Reference cases:

- [Personal](../../fixtures/personal/authorization-cases.json)
- [Developer](../../fixtures/developer/authorization-cases.json)
- [Company](../../fixtures/company/authorization-cases.json)

## Authorization flow

~~~text
Actor/model proposes effect
        ↓
AttemptedEffect
        ↓
principal ↔ Actor resolution
        ↓
Capability / deny / delegation / approval lookup
        ↓
action + resource + constraint + context + time matching
        ↓
precedence / default-deny evaluation
        ↓
allow | deny | approval_required | unresolved
        ↓
only allow may reach runtime adapter/substrate
        ↓
PerformedEffect + evidence reconciliation
~~~

## Settled Phase 6 rules

### Intelligence is not authority

Reasoning, model identity, persona, prompt text, ContextBundle content, or confidence cannot grant effect permission.

### Default deny

No applicable current allow means no executable authority.

Unknown authority fails closed.

### Identity

Runtime principal must resolve to a durable Actor or valid delegated path.

Role/persona labels are not identity.

### Scope

Authority is specific to:

- Actor;
- action;
- resource;
- constraints;
- Task/Session/MaintenanceRun;
- time;
- policy.

Tool names alone are not authority.

### Precedence

Explicit applicable deny wins.

Allows do not union into accidental broader authority.

Constraints only narrow.

### Approval

Approval satisfies a scoped gate.

It does not invent missing base authority or override explicit deny.

Approval is time/context/resource/effect bound and subject to expiry/revocation.

### Delegation

Delegation is a subset of delegator authority.

It cannot widen action, resources, constraints, time, or execution context.

### Credentials

Credential reference/possession is not authority.

Credential use and the target effect each require permission.

Raw secret material remains outside ordinary Cosmos semantic Knowledge.

### High-impact effects

Destructive, externally visible, production, financial, protected-governance, and security-sensitive effects may require stronger approval/evidence.

Dry-run is not apply.

### Capability Envelope

An execution-specific derived projection of current authority.

Runtime may narrow it but never widen it.

### Enforcement

Every external/protected effect must pass a pre-effect enforcement point.

Only `allow` proceeds.

Performed effects must reconcile to the authorized effect and evidence obligations.

## Reference validation result

Authorization Validation run `33492927819` verified:

- 21/21 cases passed;
- 6 allow decisions;
- 10 deny decisions;
- 4 approval-required decisions;
- 1 unresolved decision;
- 21/21 deterministic repeat evaluations;
- unauthorized effects allowed = **0**;
- prompt/persona escalations allowed = **0**;
- delegated allows = 1;
- same Actor with multiple envelope projections = 3;
- failures = 0.

Ontology Validation run `33492927798` also passed.

## Same intelligence, different authority

The authorization fixtures demonstrate that one Actor/model can receive different Capability Envelopes in different Tasks.

This means:

- specialization does not require separate permanent minds;
- parallel workers may share one Cosmos world;
- each worker can have a different effect boundary;
- independent verification can be read-only while an executor is write-enabled.

Security is therefore based on effect authority, not persona prompts.

## Phase 7 handoff

Phase 7 receives a settled enforcement contract.

It must implement:

- Task/objective execution loop;
- model/Actor adapter;
- Capability Envelope generation/consumption;
- pre-effect authorization enforcement;
- tool/resource adapters;
- sandbox/process isolation;
- credential mediation;
- actual network/filesystem/repository controls;
- TOCTOU/currentness revalidation;
- performed-effect capture/reconciliation;
- artifacts/events/evidence recording;
- runtime errors/retries/concurrency;
- handoff to Phase 4/5 learning/maintenance.

Phase 7 must **not** invent new permission semantics inside adapters or prompts.

If the runtime cannot enforce a Phase 6 rule, that is an enforcement gap—not permission to relax the rule.

## Technology neutrality

Phase 6 does not require a specific:

- policy engine;
- identity provider;
- sandbox/container;
- secret vault;
- operating system;
- cloud;
- tool protocol;
- queue;
- model vendor.

Phase 7 may choose implementations while preserving these semantics.
