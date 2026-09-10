# Context Bundle Primitive

**Task:** P2.05  
**Schema identity:** `cosmos.context_bundle/1`  
**Base:** Node  
**Authority:** must be `derived`

## Meaning

ContextBundle is the durable trace of a task-specific context projection selected for an execution or decision.

It is never a new canonical source of the knowledge it contains or references.

## Required fields

| Field | Type |
|---|---|
| `node_type` | literal `context_bundle` |
| `task_ref` | Task CosmosRef |
| `bound_at` | timestamp |
| `items` | non-empty array of ContextItem |

### ContextItem

| Field | Required | Meaning |
|---|---:|---|
| `source_ref` | yes | CosmosRef to authoritative/derived source record |
| `role` | yes | enum describing why item is present |
| `source_revision` | no | source revision/version marker when needed |

Core `role` values:
- `governing`
- `constraint`
- `supporting`
- `artifact`
- `history`
- `reference`

## Optional fields

- `actor_ref`: intended Actor.
- `capability_refs`: Capability CosmosRefs relevant to the execution.
- `content_digest`: hash of a rendered/serialized bundle when reproducibility needs it.
- `rendered_artifact_ref`: Artifact ref to the actual prompt/package if preserved.

## Constraints

1. `authority.class = derived`.
2. Provenance includes `derived_from` sources.
3. Every item source must resolve.
4. Duplicate item/source-role pairs are invalid.
5. Bundle existence does not imply every included source was authoritative; each source's authority remains its own.
6. Binding/selection algorithm belongs to Phase 3.

## Verification

**PASS:** ContextBundle is a precise derived projection record and cannot become canonical knowledge authority.
