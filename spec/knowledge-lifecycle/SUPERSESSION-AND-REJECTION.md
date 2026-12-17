# Cosmos Supersession and Rejection

**Task:** P4.08  
**Status:** Normative Phase 4 lifecycle contract

## Purpose

Supersession replaces governing Knowledge without erasing the Knowledge it replaced.

Rejection records why a candidate was not promoted without inventing a new lifecycle state.

## Supersession direction

The canonical relationship is:

~~~text
SUCCESSOR --core.supersedes--> PREDECESSOR
~~~

The successor and predecessor remain separate immutable Cosmos identities.

## Full supersession preconditions

A predecessor may transition from `active` or `stale` to `superseded` only when:

1. a successor Knowledge record exists;
2. successor is validated and active for the replacement scope;
3. successor authority is valid for that scope;
4. required transition approval/ownership is satisfied;
5. semantic replacement is explicit;
6. effective supersession time is known;
7. `core.supersedes` Edge is or will be recorded;
8. transition evidence references predecessor, successor, scope, evidence, and decision authority.

## Atomic semantic operation

The reference lifecycle treats full supersession as one semantic transaction:

1. ensure successor is active;
2. create/verify `core.supersedes` relation;
3. mark predecessor `superseded`;
4. record transition Event/evidence.

If any required step fails, the operation does not report success.

Production atomicity belongs to Phase 7 storage/runtime implementation.

## Full-scope supersession

When successor replaces predecessor for all of predecessor's governing scope:

- predecessor lifecycle_state → `superseded`;
- predecessor remains addressable;
- predecessor's statement, ID, provenance, and history remain;
- successor governs after effective supersession time.

## Partial-scope supersession

Phase 2 gives one `lifecycle_state` per Knowledge Node.

Therefore core v1 does **not** allow one Knowledge Node to be simultaneously:
- active for scope A;
- superseded for scope B.

For partial supersession, scope must first be normalized into separately governable Knowledge identities.

Reference method:

1. preserve original predecessor as historical lineage evidence;
2. create/reuse scoped Knowledge records representing the still-current and replaced portions;
3. validate/activate those scoped records under normal policy;
4. supersede only the scoped Knowledge identity being replaced;
5. preserve provenance/lineage linking back to the original assertion.

Do not use a single `superseded` state to accidentally disable still-valid scope.

## Supersession versus contradiction

A contradiction does not imply supersession.

Supersession requires an explicit replacement decision.

Two conflicting active assertions may remain unresolved until authority/evidence decides the transition.

## Supersession versus correction

### Metadata correction

If the semantic statement remains unchanged and only non-semantic metadata is corrected, governed mutation may update the record while preserving correction provenance.

### Semantic correction

If the statement meaning changes:

- create a new Knowledge candidate;
- validate/activate it;
- supersede the incorrect prior assertion when authorized.

Do not rewrite the old statement in place and destroy the historical claim.

## Rejection / not promoted

Rejection applies to a candidate evaluation.

The candidate remains:

~~~text
lifecycle_state = candidate
~~~

and receives a RejectionDecision.

Core rejection reasons include:

- `validation_failed`
- `insufficient_evidence`
- `authority_unresolved`
- `duplicate_existing_knowledge`
- `blocking_contradiction`
- `scope_unresolved`
- `approval_denied`
- `no_longer_needed`
- `policy_ineligible`

## Rejection effect

Rejected candidate:

- cannot progress under the rejected decision/evidence set;
- does not govern;
- remains traceable;
- may be reevaluated only when policy permits and new evidence/authority/reason is recorded.

Rejection never deletes provenance.

## Duplicate rejection

If a candidate exactly duplicates existing canonical Knowledge:

- record `duplicate_existing_knowledge`;
- do not activate a second canonical copy;
- attach genuinely new evidence to the existing canonical record when permitted;
- preserve candidate/intake evaluation evidence.

## Effective time

Supersession decision records `effective_at`.

Rules:

- successor must not govern replacement scope before its own effective activation time;
- predecessor remains historically applicable before effective_at;
- after effective_at, predecessor is historical for the superseded scope.

## Rollback / reversal

Core lifecycle prohibits:

~~~text
superseded → active
~~~

If an organization wants to "roll back" to the substance of an earlier rule:

1. create a new candidate that reasserts the desired prior semantics;
2. validate and activate it;
3. supersede the currently active replacement as appropriate.

This creates an honest history:

~~~text
A → superseded by B → superseded by C
~~~

even when C has wording equivalent to A.

## Deleted successor

Deleting a successor does not reactivate its predecessor.

Canonical Knowledge identities/history should not be physically deleted as a lifecycle mechanism.

A governed corrective lifecycle decision is required.

## Context binding after supersession

Phase 3 treats:
- successor as current governing Knowledge when applicable;
- predecessor as history rather than current governance.

The `core.supersedes` relationship remains traversable for explanation/history.

## Verification

**PASS:** supersession requires an active authorized successor.

**PASS:** predecessor identity/history is retained.

**PASS:** partial-scope supersession does not abuse the single lifecycle_state field.

**PASS:** semantic corrections create new Knowledge rather than silently rewriting historical meaning.

**PASS:** rollback creates a new governed assertion rather than resurrecting superseded state.
