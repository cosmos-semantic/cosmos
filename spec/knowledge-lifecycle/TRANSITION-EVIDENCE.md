# Cosmos Lifecycle Transition Evidence

**Task:** P4.08  
**Status:** Normative Phase 4 audit contract

## Principle

Every durable lifecycle mutation must answer:

> What changed, from what state to what state, why, based on what evidence, and under whose semantic authority?

## LifecycleTransitionRecord

Logical structure:

~~~text
LifecycleTransitionRecord
- transition_id
- knowledge_ref
- from_state
- requested_to_state
- resulting_state
- result: allowed | denied | unresolved | no_change
- transition_kind
- policy_id/version
- evidence_refs[]
- validation_decision_ref
- approval_refs[]
- actor_refs[]
- owner_ref
- scope_refs[]
- source_revisions[]
- reason_codes[]
- decided_at
- effective_at
- expected_prior_state
- successor_ref
- predecessor_ref
~~~

Not every field applies to every transition.

This record is diagnostic/audit evidence, not a new core Phase 2 primitive.

## Transition kinds

Core values:

- `validation`
- `activation`
- `staleness`
- `reverification`
- `supersession`
- `rejection`
- `correction`
- `no_change_verification`

## Evidence preservation

A transition must never erase:

- original Knowledge provenance;
- earlier validation decisions;
- prior approvals;
- earlier verification timestamps from history;
- contradiction/supersession relations;
- previous transition records.

Current fields such as `lifecycle_state` and `temporal.verified_at` may change, but prior values remain reconstructable from transition evidence.

## Event representation

When persisted into the semantic graph, a lifecycle transition may be represented by an Event with:

- event_type such as `knowledge.lifecycle_transition`;
- occurred_at;
- subject_refs containing the Knowledge;
- actor_refs for transition participants;
- Artifact/structured payload reference containing the TransitionRecord.

The exact production persistence adapter belongs to Phase 7.

## Required evidence by transition

### candidate → validated

Requires:
- ValidationDecision;
- evidence refs;
- validator identity;
- validation policy version.

### validated → active

Requires:
- validation evidence;
- activation decision;
- scope;
- required approval/authority;
- effective time.

### active → stale

Requires:
- CurrencyResult/staleness trigger;
- currency policy version;
- trigger evidence.

### stale → active

Requires:
- ReverificationDecision pass;
- relevant authority;
- current scope/evidence;
- restoration evidence.

### active/stale → superseded

Requires:
- successor ref;
- supersession decision;
- authority/approval;
- effective time;
- `core.supersedes` relation evidence.

### rejection

Requires:
- candidate ref;
- rejection reason;
- deciding policy/actor;
- evidence set considered.

## Denied and unresolved attempts

Denied/unresolved transition attempts should be retained when:

- a mutation was requested;
- an approval was sought;
- a protected boundary was encountered;
- the failure is operationally/audit relevant.

This lets later actors distinguish:
- "nobody tried";
- "tried and denied";
- "tried but unresolved."

## Expected-state concurrency

Every mutation decision records `expected_prior_state`.

If current state differs when mutation is committed:

- result = denied/unresolved with reason `state_conflict`;
- no lifecycle mutation is applied;
- the stale decision remains audit evidence.

## Actor reasoning privacy

Transition evidence records:
- source facts;
- policy decisions;
- reason codes;
- short rationale where needed.

It does not require private chain-of-thought.

## Reproducibility

A reviewer should be able to reconstruct:

- the policy version;
- evidence/source revisions;
- actors/authority;
- state before;
- state after;
- effective time;
- successor/predecessor links;

without founding chat or one model session.

## Failure-mode protection

Protects:
- FM-04 stale knowledge;
- FM-07 provenance loss;
- FM-08 silent drift;
- FM-12 false completion;
- FM-13 self-maintenance corruption.

## Verification

**PASS:** every legal mutation has minimum audit evidence.

**PASS:** denied/unresolved protected attempts can remain inspectable.

**PASS:** prior lifecycle state/history can be reconstructed.

**PASS:** transition evidence is model-neutral and excludes private reasoning.
