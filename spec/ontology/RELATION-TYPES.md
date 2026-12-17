# Cosmos Relation Type Registry

**Task:** P2.06  
**Status:** Normative core relation registry

## Relation type syntax

Core and extension relations use:

`<namespace>.<relation_name>`

Rules:
- lowercase namespace;
- snake_case relation name;
- `core.*` reserved for Cosmos;
- domain namespaces extend without changing core.

## Definition fields

Each relation definition has:
- `relation_type`
- `description`
- `source_node_types`
- `target_node_types`
- `symmetric`
- optional `inverse_display`
- `transitive`
- `unique_active_pair`

Transitivity defaults to false.

## Core relations

| relation_type | Source | Target | Symmetric | Inverse display | Meaning |
|---|---|---|---:|---|---|
| `core.owns` | actor/entity | any | no | owned_by | source owns/stewards target |
| `core.governed_by` | any | knowledge | no | governs | target Knowledge governs source |
| `core.depends_on` | any | any | no | dependency_of | source depends on target |
| `core.consumes` | entity/task/session | any | no | consumed_by | source consumes target |
| `core.produces` | entity/task/session/actor | artifact/knowledge/event | no | produced_by | source produces target |
| `core.supersedes` | knowledge/artifact/entity | same family | no | superseded_by | source replaces target for an applicable purpose |
| `core.contradicts` | knowledge | knowledge | yes | contradicts | assertions are incompatible in overlapping scope |
| `core.supports` | artifact/event/knowledge | knowledge/task | no | supported_by | source supports target |
| `core.contains` | entity/artifact | any | no | contained_by | source semantically contains target |
| `core.references` | any | any | no | referenced_by | source references target |
| `core.about` | artifact/event/knowledge/task/context_bundle | any | no | subject_of | source concerns target |
| `core.implemented_in` | entity/knowledge | artifact/entity | no | implements | source is implemented in target |
| `core.verifies` | artifact/event/task | any | no | verified_by | source verifies target |
| `core.changes` | task/event | any | no | changed_by | source changes/intends to change target |
| `core.requires` | any | any | no | required_by | source requires target |

Unless separately stated:
- `transitive = false`
- `unique_active_pair = true`

## Symmetric normalization

For symmetric relations such as `core.contradicts`, canonical endpoint order is lexicographic Cosmos ID order. This prevents A→B and B→A from becoming duplicate authority.

## Inverse traversal

`inverse_display` is presentation/query metadata only.

A reverse traversal does not create a second canonical Edge.

## Intrinsic projection relations

Some primitive fields contain defining references and may be exposed as derived traversal projections:

| Intrinsic field | Projection label |
|---|---|
| ContextBundle.task_ref | `core.bound_for` |
| Task.requested_by_ref | `core.requested_by` |
| Capability.grantee_refs | `core.granted_to` |
| Event.subject_refs | `core.event_about` |
| Session.actor_refs | `core.session_actor` |

These are not separately authoritative Edge records unless a future schema changes the authority model.

## Domain extensions

Examples:
- `finance.forecasts`
- `software.imports`
- `org.reports_to`

An extension must define the same metadata and must not:
- reuse `core`;
- redefine a core relation;
- disguise an inverse duplicate;
- assume transitivity without declaration.

## Cardinality

Core Cosmos defines structural endpoint constraints and duplicate-pair prevention, not business cardinalities.

Domain-specific one-to-one or one-to-many rules belong in extension definitions.

## Verification

**PASS:** inverse traversal does not duplicate authority.

**PASS:** core relation direction and endpoint classes are explicit.

**PASS:** domain relation namespaces extend the registry without modifying core.
