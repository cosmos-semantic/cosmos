# Event Primitive

**Task:** P2.05  
**Schema identity:** `cosmos.event/1`  
**Base:** Node

## Meaning

Event is an immutable record that a semantic occurrence happened.

## Required fields

| Field | Type |
|---|---|
| `node_type` | literal `event` |
| `event_type` | namespaced string |
| `occurred_at` | timestamp |
| `subject_refs` | non-empty unique Node CosmosRefs |

## Optional fields

- `actor_refs`: unique Actor refs involved in the occurrence.
- `payload`: namespaced structured map containing event-specific small data.
- `summary`: concise human-readable description.

## Constraints

1. Event semantic content is immutable after creation.
2. Corrections are new Event/Edge records; history is not silently rewritten.
3. `occurred_at` is distinct from record `created_at`.
4. Event payload must not become a substitute for large Artifact payloads.
5. Causal, produced-by, about, and other graph-traversable relationships belong in Edges when semantically important.

## Verification

**PASS:** Event preserves immutable temporal history without confusing occurrence time with current state.
