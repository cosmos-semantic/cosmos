# Cosmos Semantic Update Planning and Graph Health

**Task:** P5.03  
**Status:** Normative Phase 5 maintenance contract

## Purpose

Maintenance findings never mutate canonical state directly.

They first become an explicit **SemanticUpdatePlan**.

## SemanticUpdatePlan

Logical structure:

~~~text
SemanticUpdatePlan
- plan_id
- maintenance_run_id
- operation
- target_refs[]
- proposed_payload
- expected_environment_revision
- expected_record_states[]
- authority_requirements[]
- provenance_refs[]
- evidence_refs[]
- protection_class
- application_mode
- status
- diagnostics[]
~~~

## Supported operations

Reference operations:

- `create_candidate_knowledge`
- `attach_provenance`
- `attach_evidence`
- `create_edge`
- `remove_edge`
- `request_lifecycle_transition`
- `record_event`
- `refresh_external_observation`
- `mark_derived_rebuild_required`
- `no_change`

## Application modes

### auto_apply_eligible

May be applied by Phase 5 reference maintenance when:
- policy explicitly permits it;
- no protected approval is required;
- expected revision/state still matches.

### proposal_only

Must not be applied automatically.

Examples:
- protected policy activation;
- protected policy supersession;
- contradiction resolution;
- canonical identity consolidation;
- ambiguous authority change.

### derived_only

Affects derivative surfaces only.

## Expected-state protection

Every canonical plan records:
- expected environment revision;
- expected lifecycle state where relevant;
- expected source revision where relevant.

Mismatch produces:
- `state_conflict`;
- no mutation;
- preserved plan/evidence.

## Canonical-owner checks

Before apply, resolve:
- authority.class;
- authority.owner_ref;
- source-of-truth location;
- applicable transition authority policy.

Maintenance cannot claim ownership merely because it discovered the issue.

## Provenance rule

Every create/update plan that introduces durable semantic state requires provenance/evidence sufficient for the target operation.

A plan without required provenance is:
- invalid; or
- proposal_only pending evidence.

## One authoritative home

Maintenance must preserve I-05.

Before creating Knowledge or authority-bearing Edge:
- screen for existing canonical record;
- prefer reference/relationship to duplicate copy;
- never create a second canonical home merely for convenience.

## Graph-health diagnostics

### Broken reference

A CosmosRef cannot resolve.

Finding:
`broken_reference`

Default:
- proposal only;
- never delete the referring record automatically unless a specific governed policy says it is disposable derivative state.

### Orphan

A non-bootstrap Node lacks meaningful semantic/provenance connectivity.

Finding:
`probable_orphan`

An orphan is diagnostic, not automatically invalid.

### Low-value Edge

An Edge has no clear navigation, governance, provenance, dependency, history, capability, or defined semantic utility.

Finding:
`low_value_edge`

Default action:
- review/proposal;
- no automatic deletion of canonical Edge unless deterministic policy proves it is duplicate/invalid.

### Duplicate Edge

Same relation/source/target/qualifiers violates relation uniqueness.

If ontology rules deterministically identify the duplicate:
- removal plan may be auto-apply eligible only when provenance/history remains intact and policy permits.

## Remove-edge safety

Removing a canonical Edge requires:
- evidence that relation is invalid/duplicate/expired under policy;
- confirmation that removal does not erase sole provenance/authority lineage;
- reachability regression after apply when relation may affect context.

## External observations

Refreshing an externally authoritative observation:
- preserves external authority;
- records source revision/time;
- never rewrites the external system itself.

## Rollback evidence

If an apply transaction partially fails, record:
- operations committed;
- operations not committed;
- compensating plan if needed;
- resulting canonical revision.

Phase 5 reference engine simulates atomic apply; production transaction mechanics remain Phase 7.

## Changed-state set

Successful apply produces:

~~~text
ChangedStateSet
- created_refs[]
- updated_refs[]
- removed_edge_refs[]
- lifecycle_changed_refs[]
- affected_scope_refs[]
- derivative_invalidations[]
~~~

This becomes input to P5.06/P5.07.

## Graph-health versus semantic truth

Graph-health maintenance can detect structural concerns.

It does not decide factual truth solely because:
- a Node is old;
- an Edge is rarely traversed;
- a record has low similarity/use frequency.

## Verification

**PASS:** every canonical maintenance mutation requires an explicit plan.

**PASS:** protected changes remain proposal_only.

**PASS:** provenance/authority checks precede apply.

**PASS:** graph-health diagnostics do not destructively guess.

**PASS:** changed-state output is explicit for downstream rebuild/regression jobs.

Next: **P5.04 — Define staleness and reverification maintenance jobs**.
