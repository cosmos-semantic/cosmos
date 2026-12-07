# Cosmos Provenance, Authority, and Time

**Task:** P2.03  
**Status:** Normative Phase 2 ontology contract

## Purpose

Every Cosmos record must be able to answer three independent questions:

1. **Authority:** who or what is the authoritative source for this semantic state?
2. **Provenance:** where did this record/claim/relationship come from?
3. **Time:** when was the record created, observed, effective, verified, or occurred?

These concerns are related but must not be conflated.

## Authority block

Every Node and Edge has a required `authority` object.

### authority.class

Required enum:

- `cosmos` — Cosmos owns the canonical semantic/control assertion.
- `external` — an external system/source remains authoritative; Cosmos records an observation/reference.
- `derived` — the record is a projection/computation derived from authoritative sources and is not itself canonical source truth.

### authority.source

Required when `class = external` or `class = derived`.

It is one of:
- a CosmosRef;
- an ExternalLocator.

For `derived`, multiple sources are represented in provenance; `authority.source` identifies the principal authority or governing source when one exists.

For `cosmos`, `authority.source` is optional because the record itself is the canonical Cosmos assertion.

### authority.owner_ref

Optional CosmosRef to the Actor/Entity responsible for stewardship of the semantic assertion.

Stewardship is not the same thing as source authority.

### authority.scope

Optional namespaced string describing the authority domain when needed, for example:

~~~text
project.cosmos
org.finance
system.github.repository
~~~

Exact business policy for authority precedence is outside Phase 2.

## Authority constraints

| authority.class | source required? | Record may be treated as canonical semantic truth? |
|---|---:|---|
| `cosmos` | no | yes, within declared scope |
| `external` | yes | only as a Cosmos record of externally authoritative truth; external source remains authority |
| `derived` | yes | no; derived projection must point to authority |

A derived ContextBundle, summary, index, or projection cannot use `authority.class = cosmos` merely because Cosmos generated it.

## Provenance block

Every record has a required `provenance` array.

The array may be empty only for bootstrapped/system-defined schema fixtures explicitly allowed by validation policy.

Each ProvenanceEntry has:

| Field | Required | Type | Meaning |
|---|---:|---|---|
| `relation` | yes | enum/string | how the record came from the source |
| `source` | yes | CosmosRef or ExternalLocator | source/evidence/actor/artifact |
| `observed_at` | no | timestamp | when source information was observed |
| `evidence_ref` | no | CosmosRef | evidence Artifact/Event when separately modeled |
| `note` | no | string | short human explanation, not canonical payload |

### Core provenance relations

Reserved core values:

- `created_by`
- `observed_from`
- `imported_from`
- `derived_from`
- `asserted_by`
- `supported_by`
- `verified_by`
- `corrected_from`

Domain extensions use namespaced values.

The provenance relation does not replace a semantic Edge when the relationship itself must be graph-traversable. Provenance is record-origin metadata; semantic graph relationships remain Edges.

## Provenance rules

1. A source must be stable enough to re-identify where the information came from.
2. External claims should use version/revision locators where source state matters.
3. Generated/derived records must identify at least one source.
4. Copying a value from an external system does not change its authority class.
5. A model/Actor may be provenance (`created_by`, `asserted_by`) without becoming authority for the factual source.
6. Provenance is appendable; prior provenance must not be silently erased when a record is updated.

Exact lifecycle rules for when provenance is sufficient to validate knowledge belong to Phase 4.

## Temporal block

Every record has a required `temporal` object.

### Common temporal fields

| Field | Required | Meaning |
|---|---:|---|
| `created_at` | yes | when the Cosmos record identity was created |
| `updated_at` | no | last semantic record mutation time |
| `observed_at` | no | when external/current state was observed |
| `effective_from` | no | when represented semantic state begins applying |
| `effective_until` | no | when represented semantic state stops applying |
| `verified_at` | no | most recent explicit verification time, if such verification occurred |

All timestamps use RFC 3339 date-time semantics and must include a timezone offset. Canonical serialization normalizes timestamps to UTC `Z`.

### Event temporal fields

Event adds required:

- `occurred_at` — when the represented occurrence happened.

An Event is historical. Its `occurred_at` is immutable.

If an event time was recorded incorrectly, correction is represented by a new correcting record/event relationship; history is not silently rewritten.

### Created time is not event time

`created_at` is when the Cosmos record was created.

`occurred_at` is when an Event happened.

`observed_at` is when an external fact was seen.

`effective_from` is when semantic state applies.

These timestamps may differ and must not be collapsed.

## Temporal validity

When both are present:

~~~text
effective_from < effective_until
~~~

An omitted `effective_until` means the ontology does not assert an end time; it does not prove permanent validity.

Phase 4 decides how staleness, supersession, and lifecycle transitions affect these fields.

## Current state versus history

Cosmos represents current semantic state with mutable Node/Edge records where appropriate and preserves historical occurrence through Events and explicit relationships.

Rules:

1. Event occurrence history is immutable.
2. Current-state Node/Edge records may change under governed mutation.
3. A changed current state must not erase evidence/history required for provenance.
4. Superseded knowledge may remain addressable even after it no longer governs current work.
5. Phase 4 defines the transition mechanics; Phase 2 defines only the representation hooks.

## Derived records

For `authority.class = derived`:

- provenance must include `derived_from` or equivalent source relations;
- authoritative source references must be resolvable;
- derived content cannot silently claim a newer effective truth than its sources without a separate authoritative assertion.

This directly applies to ContextBundle and generated indexes/summaries.

## External observations

For `authority.class = external`:

- `authority.source` must be an ExternalLocator or a CosmosRef to a Node that itself resolves to an external authority;
- `temporal.observed_at` is required when the record is a snapshot/observation of changing external state;
- a revision/version locator should be provided when reproducibility requires it.

## Common envelope after P2.03

The common Record envelope is now logically:

~~~yaml
id: cosmos:<uuidv7>
schema: cosmos.<type>/<major>
record_type: node | edge
display_name: optional string
aliases: optional unique strings
authority:
  class: cosmos | external | derived
  source: optional CosmosRef | ExternalLocator
  owner_ref: optional CosmosRef
  scope: optional namespaced string
provenance:
  - relation: core or namespaced provenance relation
    source: CosmosRef | ExternalLocator
    observed_at: optional timestamp
    evidence_ref: optional CosmosRef
    note: optional string
temporal:
  created_at: timestamp
  updated_at: optional timestamp
  observed_at: optional timestamp
  effective_from: optional timestamp
  effective_until: optional timestamp
  verified_at: optional timestamp
extensions: optional namespaced map
~~~

Primitive-specific tasks add their fields.

## Deferred to Phase 4

Phase 2 does not decide:

- what evidence threshold makes Knowledge `validated`;
- whether verification can be automatic;
- stale-after durations;
- lifecycle transition authorization;
- contradiction resolution;
- supersession transition rules;
- confidence calculations;
- knowledge promotion policy.

## Verification

### Gate 1 — Source traceability

**PASS.** Authority and provenance independently identify source authority and record origin.

### Gate 2 — External authority cannot be mistaken for Cosmos ownership

**PASS.** `authority.class = external` requires an authoritative source reference.

### Gate 3 — Time semantics are distinct

**PASS.** creation, observation, effective, verification, and event occurrence timestamps have separate meanings.

### Gate 4 — Phase 4 remains intact

**PASS.** Transition policy and validation mechanics remain explicitly deferred.

## Conclusion

Cross-cutting authority, provenance, and temporal representation is fixed.

Next: **P2.04 — Define semantic-content primitives**.
