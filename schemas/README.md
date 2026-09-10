# Cosmos Machine Schemas

Phase 2 reference schemas.

## Files

- `cosmos-record.schema.json` — validates one Cosmos Entity/Actor/Artifact/Knowledge/Task/Session/Capability/ContextBundle/Event or Edge record.
- `relation-type.schema.json` — validates one relation-type registry definition.

## Validation boundary

JSON Schema validates record shape and local conditional rules.

Cross-record rules such as reference resolution, ID uniqueness, endpoint-kind compatibility, symmetric-edge normalization, and authority/provenance relationships are defined in `../spec/ontology/INTEGRITY-RULES.md` and exercised by Phase 2 fixtures.

## Interchange

JSON is canonical interchange. YAML 1.2 is an allowed human-authoring profile only when it losslessly converts to the same JSON structure.

## Versioning

Record `schema` fields carry the major semantic schema identity. Git revision can pin the exact schema document within a major line.

## Extension behavior

Core schemas reject unknown top-level fields. Domain additions belong inside namespaced `extensions` values or later governed schema revisions.
