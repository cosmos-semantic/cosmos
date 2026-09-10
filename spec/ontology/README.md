# Cosmos Ontology Index

**Status:** Phase 2 canonical ontology map

This directory contains the precise logical ontology defined in Phase 2.

## Type model

Cosmos has two first-class record categories:

~~~text
Cosmos Record
├── Node
│   ├── Entity
│   ├── Actor
│   ├── Artifact
│   ├── Knowledge
│   ├── Task
│   ├── Capability
│   ├── ContextBundle
│   ├── Session
│   └── Event
└── Edge
~~~

All founding primitives except Edge are Node specializations. Edge is the separate typed relationship assertion.

## Read order

1. [Ontology model](ONTOLOGY-MODEL.md)
2. [Identity and references](IDENTITY-AND-REFERENCES.md)
3. [Provenance, authority, and time](PROVENANCE-AUTHORITY-TIME.md)
4. Semantic-content primitives:
   - [Node](NODE.md)
   - [Actor](ACTOR.md)
   - [Artifact](ARTIFACT.md)
   - [Knowledge](KNOWLEDGE.md)
5. Work/execution-boundary primitives:
   - [Task](TASK.md)
   - [Session](SESSION.md)
   - [Capability](CAPABILITY.md)
   - [Context Bundle](CONTEXT-BUNDLE.md)
   - [Event](EVENT.md)
6. Relationships:
   - [Edge](EDGE.md)
   - [Relation type registry](RELATION-TYPES.md)
7. [Ontology integrity rules](INTEGRITY-RULES.md)
8. [Serialization profile](SERIALIZATION.md)
9. Machine schemas:
   - [Cosmos record schema](../../schemas/cosmos-record.schema.json)
   - [Relation definition schema](../../schemas/relation-type.schema.json)
10. Validation evidence:
   - [Phase 2 ontology validation](../../docs/verification/PHASE-2-ONTOLOGY-VALIDATION.md)

## Canonical responsibility

These files define the logical schema and semantic constraints.

They do not define:
- context-selection algorithms — Phase 3;
- knowledge lifecycle transition policy — Phase 4;
- maintenance automation — Phase 5;
- capability enforcement — Phase 6;
- execution/model-routing runtime — Phase 7.

## Phase 3 handoff

Phase 3 may rely on the following as settled ontology:

- Task is a Node with stable identity/objective/state/evidence fields.
- Knowledge is a Node with class, statement, lifecycle representation, scope refs, authority, provenance, and time.
- Edge is a directional relationship record using the core relation registry.
- ContextBundle is a derived Node tied to a Task and source items.
- Capability is semantic authority and is separate from technical enforcement.
- Actor, Artifact, Session, and Event have precise graph-addressable representations.
- Cosmos IDs and internal references are stable and independent of names/paths/models.
- authority/provenance/time blocks are common across records.
- JSON is canonical interchange and machine schemas exist.

Phase 3 should not redefine these facts while designing binding/reachability.
