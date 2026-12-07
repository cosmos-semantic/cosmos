# Cosmos Knowledge Lifecycle Semantics

**Task:** P4.01  
**Status:** Normative Phase 4 lifecycle contract

## Principle

A lifecycle state answers:

> What is Cosmos currently permitted to do with this Knowledge?

It does not measure truth in the abstract.

## States

### candidate

Proposed durable Knowledge under evaluation.

A candidate:
- has durable identity and provenance;
- may be inspected/evaluated;
- must not govern future work merely because it exists.

### validated

The candidate has satisfied its declared validation policy.

Validated means:
- evidence requirements passed;
- provenance/source requirements passed;
- the validation decision is recorded.

Validated does **not** mean active.

### active

Knowledge currently permitted to inform or govern tasks within its declared scope and effective time.

Activation requires a separate lifecycle decision after validation.

### stale

Previously active Knowledge whose currency is no longer sufficiently assured under its declared currency/reverification policy.

Stale Knowledge:
- remains addressable;
- does not silently govern as current truth;
- may be rebound as history/warning;
- may return to active after successful reverification.

### superseded

Knowledge that has been replaced for some or all of its former governing scope by newer authoritative Knowledge.

Superseded Knowledge:
- remains immutable as historical identity;
- remains discoverable for history/audit;
- does not govern the superseded scope as current truth.

## Rejected / not promoted

`rejected` is **not** a sixth value of `lifecycle_state`.

It is a lifecycle evaluation outcome recorded outside the core state enum.

A rejected candidate:
- remains `candidate`;
- has a recorded rejection decision/reason;
- is ineligible for promotion under that decision/evidence set;
- may be reevaluated only when new evidence/policy explicitly permits.

This preserves the Phase 2 schema while making non-promotion auditable.

## Legal core transitions

| From | To | Core legality | Required semantic precondition |
|---|---|---:|---|
| candidate | validated | yes | validation result = pass under declared policy |
| validated | active | yes | activation requirements and transition authority satisfied |
| active | stale | yes | declared staleness trigger/evaluation satisfied |
| stale | active | yes | reverification passes and activation/currentness requirements remain satisfied |
| active | superseded | yes | valid supersession decision + successor relation/evidence |
| stale | superseded | yes | valid supersession decision + successor relation/evidence |

## Core prohibited transitions

The following are illegal unless a future explicitly versioned lifecycle profile changes the contract:

- candidate → active
- candidate → stale
- candidate → superseded
- validated → stale
- validated → superseded
- active → validated
- active → candidate
- stale → validated
- stale → candidate
- superseded → active
- superseded → stale
- superseded → validated
- superseded → candidate

## No silent state skipping

The core promotion path does not permit:

~~~text
candidate → active
~~~

Validation and activation are separate decisions.

This is deliberate:
- evidence sufficiency and governing permission are different questions;
- a candidate may be validated but deliberately never activated.

## Terminal behavior

`superseded` is terminal for the original Knowledge identity under the core profile.

If a formerly superseded statement becomes true/current again:
- create or activate an appropriate new/current Knowledge assertion;
- preserve the superseded historical identity and relation history.

Do not resurrect the old superseded record by changing it back to active.

## Transition decision

Every attempted lifecycle transition produces a TransitionDecision:

~~~text
TransitionDecision
- knowledge_ref
- from_state
- requested_to_state
- result: allowed | denied | unresolved
- policy_version
- evidence_refs[]
- actor/authority evidence
- reason_codes[]
- decided_at
~~~

This is Phase 4 decision evidence, not a new core ontology primitive.

If persisted, later runtime may represent it as Artifact/Event evidence.

## Transition result

### allowed

All semantic preconditions pass. The state may be mutated through the Semantic State Authority and transition evidence must be preserved.

### denied

A declared requirement is not met.

The existing lifecycle state remains unchanged.

### unresolved

Required evidence, ownership, authority, or contradiction state cannot be determined.

The existing lifecycle state remains unchanged.

## Mutation rule

A successful transition may mutate the current `lifecycle_state` field, but must preserve:

- Knowledge Cosmos ID;
- prior provenance;
- prior lifecycle Event/decision evidence;
- effective/verification history;
- supersession relationships;
- previous state in transition evidence.

Lifecycle mutation is current-state mutation plus immutable history, never historical erasure.

## Concurrency rule

A transition request must state the expected current state.

If the canonical current state differs at commit time, transition fails with:

`state_conflict`

The evaluator must not silently apply a decision based on stale lifecycle state.

## State/time coupling

### candidate → validated

Set/update `temporal.verified_at` only if the validation policy says the decision constitutes verification.

### validated → active

Set `temporal.effective_from` when activation begins if not already semantically established.

### active → stale

Do not erase prior effective/history metadata.

Staleness evidence records when/why currentness became uncertain.

### active/stale → superseded

The supersession decision records the effective supersession time.

The predecessor remains addressable.

## Illegal transition handling

An illegal transition:

- returns `denied`;
- does not mutate Knowledge;
- records `illegal_transition`;
- must be auditable if a write was attempted.

## Repeated transition handling

Requesting transition from a state to the same state is not a lifecycle transition.

It may produce:
- `no_change`;
- a reverification/validation evidence update if appropriate.

## Failure-mode protection

This contract directly protects:

- FM-04 stale knowledge;
- FM-07 provenance loss;
- FM-08 silent semantic drift;
- FM-13 self-maintenance corruption.

## Verification

**PASS:** all five lifecycle states have distinct operational meaning.

**PASS:** legal transitions and preconditions are explicit.

**PASS:** rejection/non-promotion is auditable without changing the Phase 2 lifecycle enum.

**PASS:** supersession preserves identity/history and cannot be reversed silently.

Next: **P4.02 — Define candidate intake, provenance, and evidence attachment**.
