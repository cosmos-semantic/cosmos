# Cosmos Serialization and Schema Profile

**Task:** P2.08  
**Status:** Normative Phase 2 serialization contract

## Logical model versus storage

The Phase 2 ontology is a logical data model. It does not require a database, graph engine, filesystem layout, or cloud service.

## Canonical interchange

**Canonical interchange representation: UTF-8 JSON.**

Reasons:
- model/provider neutral;
- language neutral;
- machine-validatable;
- portable across storage engines;
- deterministic type system for schema validation.

JSON object key order has no semantic meaning.

## Human authoring profile

YAML 1.2 may be used for human-authored records when it losslessly maps to the same JSON data model.

YAML authoring rules:
- mapping keys are strings;
- duplicate keys are invalid;
- custom YAML tags are not canonical Cosmos semantics;
- values must round-trip to JSON primitives/arrays/objects;
- timestamps are represented as explicit strings;
- anchors/merge behavior must not create semantics that disappear after JSON conversion.

A YAML-authored record is canonical only after it validates as the equivalent JSON data model.

## Markdown

Markdown remains appropriate for Artifact payloads, specifications, research notes, and human documents.

Markdown prose is not the machine record schema itself.

A Markdown Artifact is represented semantically by an Artifact Node that points to the authoritative Markdown payload.

## Machine schema

Phase 2 uses **JSON Schema Draft 2020-12** as the reference validation language.

Canonical files:
- `schemas/cosmos-record.schema.json` — all Node specializations and Edge.
- `schemas/README.md` — schema use and conformance.

The schema validates record shape. Cross-record graph integrity remains governed by `spec/ontology/INTEGRITY-RULES.md`.

## Schema evolution

Records carry a major schema identity such as:

- `cosmos.node/1`
- `cosmos.actor/1`
- `cosmos.edge/1`

Rules:
1. Breaking semantic/required-field changes require a new major identifier.
2. Additive optional changes may remain within the major line only when old conforming readers can safely ignore them or they live in `extensions`.
3. Core schemas reject unknown top-level core fields; extensibility belongs in the namespaced `extensions` object.
4. Repository revision/commit identifies the exact schema document used within a major line when reproducibility requires it.
5. Migration must preserve record Cosmos IDs unless the semantic object itself changes identity.

## Extension data

`extensions` is an object of namespaced keys.

Extension data may add domain metadata but cannot:
- redefine core fields;
- weaken core constraints;
- replace required provenance/authority;
- become hidden canonical semantics that core consumers are expected to understand without an extension contract.

## Validation profiles

### Record validation

JSON Schema checks:
- required fields;
- primitive types;
- enum values;
- Cosmos ID syntax;
- namespace syntax;
- nested Authority/Provenance/Temporal/Locator shapes;
- specialized Node field shapes;
- Edge field shapes.

### Graph integrity validation

A graph validator additionally checks:
- uniqueness;
- reference resolution;
- endpoint kinds;
- relation registry constraints;
- derived authority rules;
- symmetric ordering;
- cross-record semantic integrity.

This is exercised in P2.09.

## Storage adapters

A future storage adapter may map Cosmos records to:
- files;
- relational rows;
- graph vertices/edges;
- document stores;
- object stores;
- hybrids.

The adapter must preserve logical record identity and semantics.

## Verification

**PASS:** canonical interchange is precise and storage-neutral.

**PASS:** human-readable YAML authoring can round-trip to the JSON model.

**PASS:** machine validation does not require a particular database, model provider, or runtime.

Next: **P2.09 — Build ontology fixtures and run cross-domain structural validation**.
