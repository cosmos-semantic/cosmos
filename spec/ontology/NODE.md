# Node Primitive

**Task:** P2.04  
**Schema identity:** `cosmos.node/1`

## Meaning

Node is the base graph-addressable semantic object. Entity, Actor, Artifact, Knowledge, Task, Capability, ContextBundle, Session, and Event are Node specializations.

## Required logical fields

In addition to the common Record envelope:

| Field | Type | Constraint |
|---|---|---|
| `record_type` | literal | must be `node` |
| `node_type` | enum | `entity`, `actor`, `artifact`, `knowledge`, `task`, `capability`, `context_bundle`, `session`, `event` |

Optional:
- `summary`: short human-readable explanation.

## Entity specialization

`node_type = entity` adds:

| Field | Required | Meaning |
|---|---:|---|
| `entity_type` | yes | namespaced semantic type such as `core.project`, `org.team`, `software.repository` |
| `description` | no | human-readable description |

### Entity type syntax

Namespaced lower-case dot notation:

~~~text
<namespace>.<type>
~~~

Core examples:
- `core.project`
- `core.organization`
- `core.team`
- `core.system`
- `core.process`
- `core.product`
- `core.concept`
- `core.location`

Domain namespaces may extend this set without changing the Node schema.

## Constraints

1. Every Node has one immutable Cosmos ID.
2. `node_type` is structural and must match the specialization schema.
3. Domain-specific attributes belong in namespaced `extensions` unless promoted into a governed primitive schema.
4. Semantic relationships between Nodes belong in Edge records, not duplicated relationship arrays on each Node.
5. A Node can exist without any Edge, but an orphan may be flagged by later integrity/maintenance rules.
6. Display name is not identity.

## Multi-role rule

A semantic object should not receive multiple IDs merely because it plays multiple roles.

A human Actor may be related to teams/projects without a separate generic Entity copy. A system Actor may also be the target of architecture relationships as the same Node.

If two records genuinely represent distinct semantic objects, they receive distinct IDs and an explicit Edge.

## Verification

**PASS:** Node provides one graph-addressable base with extensible domain Entity types and no duplicate relationship authority.
