# Knowledge Primitive

**Task:** P2.04  
**Schema identity:** `cosmos.knowledge/1`  
**Base:** Node

## Meaning

Knowledge is a durable semantic assertion intended to inform or govern future work.

Decisions and policies are Knowledge specializations, not parallel record families.

## Required fields

| Field | Type |
|---|---|
| `node_type` | literal `knowledge` |
| `knowledge_class` | core enum |
| `statement` | non-empty string |
| `lifecycle_state` | lifecycle-state enum |
| `scope_refs` | array of Cosmos Node refs, may be empty |

### knowledge_class

Core values:
- `decision`
- `policy`
- `rule`
- `convention`
- `claim`
- `lesson`
- `reference`

### lifecycle_state

Structural values reserved from the founding plan:
- `candidate`
- `validated`
- `active`
- `stale`
- `superseded`

Phase 2 defines representation only. Phase 4 defines legal transitions, validation thresholds, staleness policy, supersession mechanics, and automation.

## Optional fields

- `details_ref`: Artifact CosmosRef containing longer authoritative detail when the Knowledge statement is intentionally concise.
- `rationale`: human-readable rationale for decision/policy knowledge.
- `confidence`: optional numeric value in `[0,1]` only when a producing process has a defined interpretation; Phase 2 imposes no universal confidence semantics.

## Scope semantics

`scope_refs` identifies semantic objects to which the Knowledge directly applies.

An empty array means no Node-specific scope is asserted by this field; `authority.scope` and semantic Edges may still constrain applicability.

Scope does not solve Phase 3 context applicability.

## Evidence/provenance

Evidence belongs in the common provenance block and semantic Edges such as `supported-by`.

## Constraints

1. `statement` is the canonical concise semantic assertion for this Knowledge Node.
2. A decision/policy/rule has one Knowledge identity, not duplicate generic Node + Knowledge identities.
3. Candidate knowledge must not be assumed active merely because it exists.
4. `active` does not mean globally applicable; scope still matters.
5. Superseded Knowledge remains addressable for history.
6. ContextBundle copies/excerpts do not become Knowledge authority.

## Verification

**PASS:** Knowledge precisely represents durable semantic assertions while leaving lifecycle policy to Phase 4 and applicability algorithms to Phase 3.
