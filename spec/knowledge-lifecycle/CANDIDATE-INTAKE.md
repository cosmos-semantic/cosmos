# Cosmos Candidate Intake

**Task:** P4.02  
**Status:** Normative Phase 4 lifecycle contract

## Purpose

Candidate Intake is the boundary between transient observations/output and durable Knowledge evaluation.

A model, execution, human, or external source may propose information.

That proposal does not become durable Knowledge until intake requirements are satisfied.

## Candidate Intake Record

Logical Phase 4 structure:

~~~text
CandidateIntake
- intake_id
- proposed_statement
- proposed_knowledge_class
- proposed_scope_refs[]
- source_kind
- source_refs[]
- evidence_refs[]
- authority_claim
- provenance_entries[]
- observed_at / source_revision
- proposed_by_ref
- intake_policy
- result
- diagnostics[]
~~~

The intake record is lifecycle evidence, not a new Phase 2 primitive.

When accepted, it may cause creation of a Knowledge Node with:

~~~text
lifecycle_state = candidate
~~~

## Required intake fields

Every accepted candidate requires:

1. non-empty proposed statement;
2. proposed Knowledge class;
3. explicit scope evidence or explicit `scope_unspecified` diagnostic;
4. at least one source reference;
5. at least one provenance entry;
6. source-kind classification;
7. authority classification;
8. proposing Actor/system identity when known;
9. intake timestamp;
10. declared intake policy/version.

## Source kinds

Core intake source kinds:

- `authoritative_observation`
- `execution_observation`
- `human_assertion`
- `model_inference`
- `deterministic_result`
- `derived_analysis`
- `imported_reference`

Source kind describes origin, not trust level.

## Observation versus inference versus assertion

### Observation

Records something directly observed from a source.

Example:
- external API reports version X;
- test produced result Y.

### Inference

A conclusion derived from source material.

Inference must identify its sources and cannot inherit their authority automatically.

### Assertion

A human/system/model explicitly claims a statement.

Assertion provenance identifies who asserted it.

### Proposed rule/decision

A proposed rule or decision may enter intake, but proposal itself is not activation authority.

## Authority preservation

### External authoritative source

If the source of truth remains external:
- candidate authority remains `external` or otherwise explicitly tied to the external source;
- Cosmos does not become owner merely because it stores the candidate.

### Derived candidate

If the statement is derived:
- authority class is `derived` until/unless a later governed decision creates a separate Cosmos-authoritative assertion;
- derivation provenance is required.

### Cosmos-owned proposed policy/decision

A proposed Cosmos rule/decision may eventually become Cosmos-authoritative only through validation + activation + transition authority.

Intake does not grant that authority.

## Evidence attachment

Evidence may reference:

- Artifact;
- Event;
- Knowledge;
- external locator;
- deterministic verification output;
- human approval/attestation record;
- source revision.

Evidence refs must be resolvable/re-identifiable.

Large source payloads remain in Artifacts or external systems rather than being copied into the candidate record.

## Provenance minimum

At least one provenance entry is mandatory.

The provenance must distinguish:

- created/asserted by;
- observed from;
- imported from;
- derived from;
- supported by;

as appropriate.

A model may be `created_by` or `asserted_by` without becoming factual authority.

## Source revision requirements

If candidate meaning depends on mutable external state and the source exposes a revision/version:

- record it.

If no source revision exists:
- record observation time;
- preserve the best available locator.

A candidate must not falsely imply reproducibility when the source itself is mutable and unversioned.

## Scope handling

A candidate may have:

- explicit Node scope refs;
- authority scope;
- both;
- unresolved scope.

Unresolved scope does not block intake by itself for informational candidates, but:
- it must be recorded;
- later validation/activation cannot assume global applicability.

Policies may require explicit scope before intake for high-impact Knowledge classes.

## Duplicate intake screening

Before creating a new candidate identity, intake performs identity/content screening against known canonical candidates/Knowledge.

Possible outcomes:

- `new_candidate`
- `possible_duplicate`
- `possible_overlap`
- `existing_candidate_update_evidence`

Duplicate detection at intake is conservative.

It must not:
- silently merge two identities;
- overwrite existing Knowledge;
- decide semantic equivalence solely from text similarity.

If the same semantic candidate already exists, new evidence may be attached to the existing candidate under governed provenance rules.

P4.07 defines deeper duplicate/overlap semantics.

## Intake rejection reasons

Core reasons:

- `missing_statement`
- `missing_source`
- `missing_provenance`
- `invalid_source_ref`
- `authority_unresolved`
- `unsupported_knowledge_class`
- `scope_required_by_policy`
- `malformed_evidence`
- `duplicate_requires_review`

Rejected intake does not create active or validated Knowledge.

Depending on policy, it may:
- create no Knowledge record;
- or preserve a candidate/intake evidence Artifact for audit.

## Accepted intake

Accepted intake creates or updates a candidate evaluation target with:

- lifecycle_state = candidate;
- original provenance preserved;
- source authority preserved;
- evidence refs attached/linked;
- intake decision recorded.

No accepted intake is automatically validated.

## Model-generated candidate rule

A model can propose Knowledge.

It cannot make that Knowledge authoritative merely by:
- confidence;
- eloquence;
- repetition;
- being the same model that will later consume it.

The model is provenance, not automatic authority.

## External-authority rule

If an external CRM, repository, calendar, API, policy store, or other system remains authoritative:

- the candidate must preserve that external authority;
- later validation confirms the observation/reference, not transfer ownership.

## Failure-mode protection

This contract protects:

- FM-06 duplicate authority;
- FM-07 provenance loss;
- FM-08 silent semantic drift;
- FM-14 external-authority capture;
- FM-15 derived-view authority inversion.

## Verification

**PASS:** no candidate enters validation without source + provenance.

**PASS:** source kind, authority, scope, evidence, and proposer are represented independently.

**PASS:** model-generated proposals remain proposals rather than self-authoritative Knowledge.

**PASS:** duplicate screening never silently merges canonical identities.

Next: **P4.03 — Define validation evidence classes and threshold policies**.
