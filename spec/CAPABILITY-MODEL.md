# Cosmos Capability Model Contract

**Task:** P1.06  
**Status:** Phase 1 conceptual interface  
**Detailed semantic authority owner:** Phase 6 — COMPLETE; production enforcement owner: Phase 7

## Responsibility

The Capability Model expresses what effects an actor is semantically authorized to request or perform for a task.

It separates:

> what intelligence may reason about

from

> what effects it may cause.

The Capability Authority owns the semantic authority model. A runtime/execution substrate must eventually enforce it.

## Conceptual inputs

| Input | Source | Purpose |
|---|---|---|
| Task objective | Task and Continuity Authority | Establishes why authority is being requested |
| Actor identity/class | Actor boundary | Identifies who/what would exercise the capability |
| Requested action/effect | Execution planning | States the intended effect |
| Resource scope | Semantic/external references | Defines what the effect applies to |
| Policies/constraints | Semantic State Authority / Capability Authority | Governing authority rules |
| Approval state | Authorized actors/processes | Indicates whether gated authority has been granted |
| Evidence obligations | Capability Authority | Defines what proof must return with execution |

## Conceptual output: Capability Envelope

A Capability Envelope is the task/execution-specific semantic statement of authority.

Conceptually it may express:
- permitted capability classes;
- resource scope;
- read/write/effect limits;
- prohibited effects;
- approval-required effects;
- evidence obligations;
- actor/task association;
- temporal or execution scope where needed.

The precise Phase 6 authority design is canonical in `spec/capability/README.md`.

## Authority states

At the conceptual boundary, an attempted effect can be classified as:
- allowed within an approved capability;
- prohibited;
- requires approval/elevation;
- outside known authority and therefore not safe to assume.

Phase 6 has now defined precedence, default-deny, approval/elevation, revocation, scope matching, Capability Envelopes, and the runtime enforcement contract. See `spec/capability/README.md`.

## Trust boundary

1. A prompt or Context Bundle cannot grant technical authority by itself.
2. A model claiming it is authorized does not constitute authorization.
3. Credential possession does not automatically imply semantic permission.
4. Capability semantics must be tied to scope, not merely a tool name.
5. Approval-required effects remain gated until valid approval exists.
6. The execution record must be able to compare attempted/performed effects to the governing capability envelope.

## Authoritative state

The Capability Authority owns:
- capability definitions;
- semantic grants/revocations;
- resource/effect scope;
- approval requirements;
- evidence obligations.

The Execution Harness consumes this state.

The execution substrate enforces effects.

Secret material remains outside ordinary Cosmos semantic knowledge as defined in `docs/SYSTEM-BOUNDARY.md`.

## Relationship to other P1.06 contracts

- Context Binding may include capability descriptions/constraints so the actor knows the operating boundary.
- Execution consumes a Capability Envelope and returns evidence about attempted/completed effects.
- Knowledge Lifecycle may require elevated authority/approval for protected knowledge changes.
- Environmental Maintenance must operate under capabilities like any other actor/process.

## Explicitly deferred

Phase 1 does not decide:
- policy language;
- authorization engine;
- default-deny mechanics;
- RBAC/ABAC/capability-token design;
- identity provider;
- secret store;
- token/credential format;
- sandbox enforcement;
- syscall/network/filesystem controls;
- approval UX;
- revocation implementation;
- audit log technology.

Those details belong to Phase 6 and Phase 7.

## P1.06 interface check

**PASS:** responsibility, inputs, outputs, trust boundary, authoritative state, and later owner are explicit.
