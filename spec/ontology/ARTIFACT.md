# Artifact Primitive

**Task:** P2.04  
**Schema identity:** `cosmos.artifact/1`  
**Base:** Node

## Meaning

Artifact is an addressable work product or input whose payload may live inside or outside Cosmos.

Cosmos owns the Artifact's semantic identity/metadata according to its authority block; payload authority and location remain explicit.

## Required fields

| Field | Type |
|---|---|
| `node_type` | literal `artifact` |
| `artifact_type` | namespaced string |
| `locations` | non-empty array of ArtifactLocator |

Examples of `artifact_type`:
- `core.document`
- `core.dataset`
- `software.source_tree`
- `software.pull_request`
- `research.paper`
- `finance.forecast`

## Optional fields

- `media_type`: MIME/media type.
- `revision`: logical revision/version when distinct from locator revision.
- `content_hash`: object with `algorithm` and `value`.
- `size_bytes`: non-negative integer.
- `description`: human-readable description.

## Location rules

1. At least one retrievable or identifying location is required.
2. Multiple locations may represent mirrors/copies of the **same** Artifact identity.
3. If locations represent semantically different versions, they should be separate Artifact Nodes or explicitly versioned according to later policy.
4. External payload source authority is expressed by the common `authority` block.
5. A repository/file/document may remain authoritative externally while Cosmos owns the semantic reference to it.

## Hash rules

A content hash is evidence for payload identity/integrity, not semantic identity.

Changing payload may create a new revision or Artifact depending on domain policy; Phase 2 does not impose version-lifecycle policy.

## No content duplication rule

Artifact metadata should point to authoritative payload content rather than copying large payloads into semantic graph records.

Small inline excerpts may exist in derived views but are not the canonical Artifact payload.

## Verification

**PASS:** Artifact separates semantic identity from payload location and external source authority.
