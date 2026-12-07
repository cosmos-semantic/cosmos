# Task Primitive

**Task:** P2.05  
**Schema identity:** `cosmos.task/1`  
**Base:** Node

## Meaning

Task represents a bounded objective whose durable state must survive actor/session replacement.

## Required fields

| Field | Type |
|---|---|
| `node_type` | literal `task` |
| `objective` | non-empty string |
| `task_state` | enum |
| `completion_evidence_refs` | array of CosmosRefs |

Core `task_state` values:
- `pending`
- `active`
- `blocked`
- `completed`
- `cancelled`

## Optional fields

- `result_summary`: concise outcome.
- `requested_by_ref`: Actor CosmosRef.
- `due_at`: timestamp.
- `priority`: namespaced or implementation-defined scalar whose interpretation must be documented.

## Constraints

1. `completed` requires at least one completion evidence reference unless a governed task class explicitly defines evidence-free completion.
2. Completion evidence references point to Artifact/Event/Knowledge/other records that objectively support completion.
3. Task relationships such as parent, depends-on, changes, governed-by, and assigned-to are represented by Edges rather than duplicated arrays.
4. Task state is structural; workflow transition policy is not defined here.

## Verification

**PASS:** Task has durable objective/state/evidence representation without becoming a workflow engine.
