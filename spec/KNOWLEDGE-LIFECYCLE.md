# Cosmos Knowledge Lifecycle Contract

**Task:** P1.06  
**Status:** Phase 1 conceptual interface  
**Detailed lifecycle owner:** Phase 4 — COMPLETE; canonical design: `spec/knowledge-lifecycle/README.md`

## Responsibility

The Knowledge Lifecycle contract defines the boundary between information that is merely observed or proposed and knowledge that Cosmos is allowed to treat as durable, active, governing state.

Its purpose is to let Cosmos learn without turning accumulation into silent drift.

## Conceptual inputs

| Input | Source | Meaning |
|---|---|---|
| Candidate learning | Execution or maintenance output | Potentially durable information discovered during work |
| Evidence/artifacts/events | Evidence and Artifact Recorder / external authorities | Support for evaluating a candidate |
| Existing active knowledge | Semantic State Authority | Current canonical state that a candidate may support, refine, contradict, or supersede |
| Provenance | Source records | Explains where the candidate/evidence originated |
| Approval/validation signals | Authorized human/system actor | Evidence that a governed transition is allowed where required |

## Conceptual lifecycle states

The approved founding plan uses the conceptual progression:

~~~text
candidate
   ↓
validated
   ↓
active
   ↓
stale
   ↓
superseded
~~~

The exact Phase 4 state machine and legal transition rules are defined in `spec/knowledge-lifecycle/LIFECYCLE-SEMANTICS.md`.

### Candidate
Information proposed for durable consideration. It must not govern future work merely because it was generated.

### Validated
Information for which the required validation/evidence threshold has been met.

### Active
Knowledge currently permitted to inform or govern tasks within its scope.

### Stale
Knowledge whose currency or validity is in doubt and must not silently behave as unquestionably current.

### Superseded
Historical knowledge replaced by a newer authoritative state while remaining traceable when history matters.

Phase 4 has defined the exact transition, validation, authority, activation, staleness, contradiction, supersession, rejection, and audit policy. See `spec/knowledge-lifecycle/README.md`.

## Conceptual outputs

Lifecycle processing may produce:
- a proposed knowledge record;
- validation evidence;
- an activation decision;
- a staleness marker;
- a contradiction record;
- a supersession relationship;
- a rejected/not-promoted candidate;
- a lifecycle event/provenance update.

Accepted durable changes are written through the Semantic State Authority.

## Trust boundary

The lifecycle must preserve these boundaries:

1. **Generated is not validated.**
2. **Observed is not necessarily authoritative.**
3. **Validated is not automatically globally applicable.**
4. **Maintenance is not allowed to silently rewrite protected canonical truth.**
5. **Supersession does not erase history.**
6. **Provenance must survive promotion and lifecycle changes.**
7. **External systems retain their source authority unless an explicit architectural decision says otherwise.**

## Authoritative state

The Semantic State Authority owns durable knowledge and its lifecycle status.

Environmental Maintenance may discover, evaluate, or propose changes, but it does not become a second knowledge authority.

Execution may produce candidate learning, but the execution harness does not activate canonical knowledge by itself.

## Scope and applicability

Knowledge may be valid only within a scope:
- project;
- domain;
- process;
- system/version;
- time period;
- organization;
- task class.

The exact scope schema is Phase 2/Phase 4 work.

The lifecycle contract requires only that "active" must not be interpreted as "universally applicable."

## Relationship to other P1.06 contracts

- Context Binding should prefer/apply knowledge according to lifecycle and scope rather than treating every stored statement equally.
- Execution emits evidence and candidate learning into this boundary.
- Capability rules may require approvals for certain knowledge transitions.
- Maintenance performs later staleness/contradiction work under this lifecycle.

## Explicitly deferred

Phase 1 does not decide:
- validation thresholds;
- confidence model;
- state-transition table;
- automatic versus human validation;
- stale-time policies;
- contradiction-resolution policy;
- merge/deduplication mechanics;
- protected knowledge classes;
- approval workflow;
- lifecycle schema;
- versioning/storage mechanics.

Those details belong primarily to Phase 4, with primitive/schema work in Phase 2 and automation in Phase 5.

## P1.06 interface check

**PASS:** responsibility, inputs, outputs, trust boundary, authoritative state, and later owner are explicit.
