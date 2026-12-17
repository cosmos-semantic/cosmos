# Edge Primitive

**Task:** P2.06  
**Schema identity:** `cosmos.edge/1`

## Meaning

Edge is a first-class, directional semantic relationship assertion between two Node records.

Edge is not a Node.

## Required fields

Common Record envelope plus:

| Field | Type | Constraint |
|---|---|---|
| `record_type` | literal | `edge` |
| `relation_type` | namespaced string | registered core or extension relation |
| `source` | CosmosRef | must resolve to Node |
| `target` | CosmosRef | must resolve to Node |

## Optional fields

- `qualifiers`: namespaced map for relation-specific structured qualifiers.
- `confidence`: optional `[0,1]` only when a producing process defines its meaning.

Authority, provenance, and temporal semantics come from the common Record envelope.

## Direction

An Edge is read:

~~~text
SOURCE --RELATION_TYPE--> TARGET
~~~

The relation type definition specifies the meaning of that direction.

## One canonical assertion

Reverse traversal never requires a second inverse Edge.

For example:

~~~text
Project A --core.governed_by--> Policy X
~~~

A query may display the reverse as:

~~~text
Policy X <--governs-- Project A
~~~

but this is a view over the same Edge identity.

Creating both `governed_by` and a second authoritative `governs` Edge for the same semantic assertion is prohibited unless the registry explicitly defines them as distinct semantics rather than inverses.

## Symmetric relations

A relation type may be declared symmetric.

For a symmetric relation, source/target order has no semantic meaning, but the stored assertion remains directional structurally.

To prevent duplicate authority, symmetric core edges use canonical endpoint ordering:

~~~text
source ID lexicographically < target ID
~~~

Example: `core.contradicts`.

## Intrinsic references versus semantic Edges

Some primitive schemas contain **intrinsic structural references**, for example:

- ContextBundle `task_ref`;
- Task `requested_by_ref`;
- Capability `grantee_refs` and `resources`;
- Event `subject_refs`;
- Session `actor_refs`.

These fields are part of the primitive's defining structure.

If a graph/index materializes equivalent Edge views for traversal, those Edge views are **derived projections** and must not become a second canonical authority.

All other graph-traversable semantic relationships should be represented as canonical Edge records.

## Edge identity

Each Edge has its own immutable Cosmos ID.

Edge identity is not derived from source/target/type because:
- provenance may differ;
- temporal validity may differ;
- multiple distinct assertions may exist historically.

Integrity rules prevent invalid duplicate active assertions where semantics require uniqueness.

## Source and target constraints

A relation registry entry may constrain allowed Node types.

A schema validator can reject an Edge when source/target structural Node types are incompatible with the relation definition.

Domain-specific semantic constraints may be stricter than core structural constraints.

## Temporal relationships

Edge common `temporal.effective_from` / `effective_until` may represent the validity interval of a relationship assertion.

Historical edges remain addressable after their effective interval ends.

Phase 4 owns governed supersession/staleness transitions; Phase 2 only defines representation.

## Qualifiers

`qualifiers` are for relation-specific scalar/structured details that do not deserve independent Node identity.

Keys must be namespaced.

If a qualifier becomes independently governed, referenced, or provenance-bearing, model it as a Node instead.

## Constraints

1. Source and target must resolve to Nodes.
2. Source and target cannot be Edge IDs.
3. `relation_type` must resolve to a registered core or allowed namespaced extension definition.
4. A symmetric relation follows canonical endpoint ordering.
5. Derived inverse/projection edges cannot become independent authority.
6. Provenance must explain relationship origin according to P2.03 rules.
7. Edge payload must not duplicate large Node/Artifact content.

## Verification

**PASS:** Edge is a precise directional relationship assertion with one canonical identity and non-duplicative inverse traversal.
