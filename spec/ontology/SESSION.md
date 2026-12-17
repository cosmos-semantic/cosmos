# Session Primitive

**Task:** P2.05  
**Schema identity:** `cosmos.session/1`  
**Base:** Node

## Meaning

Session represents a bounded execution or interaction episode. Runtime scratch state is not part of the durable Session record unless promoted as evidence/artifact.

## Required fields

| Field | Type |
|---|---|
| `node_type` | literal `session` |
| `session_type` | namespaced string |
| `session_state` | enum |
| `started_at` | timestamp |
| `actor_refs` | non-empty unique Actor CosmosRefs |

Core `session_state`:
- `open`
- `completed`
- `failed`
- `cancelled`

## Optional fields

- `ended_at`: timestamp; required when state is not `open`.
- `task_refs`: unique Task CosmosRefs.
- `environment_ref`: CosmosRef to the represented execution environment if modeled.
- `summary`: concise durable handoff summary.

## Constraints

1. `ended_at >= started_at`.
2. Session record is durable evidence/continuity metadata, not hidden model memory.
3. Temporary buffers, chain-of-thought, caches, and sandbox scratch are not required Session fields.
4. A Session may involve multiple Actors without making them one persistent agent identity.

## Verification

**PASS:** Session preserves episode identity/evidence without turning ephemeral execution state into canonical memory.
