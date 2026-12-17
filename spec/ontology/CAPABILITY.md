# Capability Primitive

**Task:** P2.05  
**Schema identity:** `cosmos.capability/1`  
**Base:** Node

## Meaning

Capability represents semantic authority over a bounded action/effect. It does not itself enforce the effect.

## Required fields

| Field | Type |
|---|---|
| `node_type` | literal `capability` |
| `action` | namespaced action string |
| `decision` | enum |
| `grantee_refs` | non-empty unique Actor CosmosRefs |
| `resources` | non-empty array of ResourceRef |

Core `decision`:
- `allow`
- `deny`
- `approval_required`

`ResourceRef` is either:
- a CosmosRef; or
- an ExternalLocator.

Examples of `action`:
- `filesystem.read`
- `repository.write`
- `network.request`
- `deployment.execute`
- `knowledge.modify`

## Optional fields

- `constraints`: namespaced map whose interpretation must be defined by the enforcing layer.
- `evidence_requirements`: unique namespaced strings.
- `valid_from`, `valid_until`: capability-specific validity timestamps.
- `approval_ref`: CosmosRef when an explicit approval record is relevant.

## Constraints

1. Roles do not grant authority unless a Capability relationship/rule says so.
2. Possessing credentials is not equivalent to Capability authority.
3. ContextBundle cannot enlarge a Capability.
4. Technical enforcement belongs to Phases 6–7.
5. `valid_until > valid_from` when both are present.

## Verification

**PASS:** Capability precisely represents semantic authorization while leaving technical enforcement unresolved.
