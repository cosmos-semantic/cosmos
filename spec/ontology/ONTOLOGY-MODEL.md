# Cosmos Ontology Model

**Task:** P2.01 — Fix the ontology axioms and type hierarchy  
**Status:** Normative Phase 2 ontology contract

## Decision

Cosmos uses two first-class graph record categories:

1. **Node** — a stable, graph-addressable semantic object.
2. **Edge** — a stable, typed relationship assertion from one Node to another.

Every founding primitive other than Edge is represented as a specialized **Node**.

This gives Cosmos one identity/reference model for semantic objects while keeping relationship assertions distinct.

## Core type hierarchy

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

`Cosmos Record` is a schema envelope, not a founding semantic primitive. It supplies common identity/version/provenance/authority metadata to Node and Edge records.

## Mapping of the founding primitives

| Founding primitive | Ontology placement | Meaning |
|---|---|---|
| Node | Base semantic object | Graph-addressable durable referent |
| Edge | Separate first-class record | Typed directional relationship assertion |
| Artifact | Node specialization | Addressable work product/input/reference |
| Event | Node specialization | Immutable recorded occurrence |
| Task | Node specialization | Bounded objective and durable work state |
| Capability | Node specialization | Semantic authority over an effect/resource |
| Knowledge | Node specialization | Durable claim/rule/decision/policy/convention/reference knowledge |
| Context Bundle | Node specialization | Derived task-specific context projection |
| Session | Node specialization | Bounded execution episode record |
| Actor | Node specialization | Human/model/service/system capable of action |

## Why every non-Edge primitive is a Node

A first-class primitive needs:
- stable identity;
- provenance/authority;
- graph relationships;
- references from tasks/events/evidence;
- human/machine navigation;
- the ability to survive actor replacement.

Representing them all as Node specializations means an Edge can connect any first-class semantic object to any other without creating parallel identity systems.

Examples:

~~~text
Task --governed-by--> Knowledge
Actor --performed--> Task
Session --produced--> Artifact
Event --about--> Task
ContextBundle --bound-for--> Task
Capability --authorizes--> Actor
~~~

The exact allowed relation constraints are defined later in Phase 2.

## Entity

`Entity` is the generic Node specialization for durable nouns that are not one of the other core primitive kinds.

Examples:
- project;
- team;
- organization;
- system;
- process;
- product;
- concept;
- location;
- customer;
- dataset identity when represented semantically rather than as an Artifact payload.

Entity uses a namespaced `entity_type` so domain-specific nouns do not require changing the Cosmos core schema.

## Knowledge absorbs semantic decision/policy classes

A decision or policy is still a Node, but its structural specialization is `Knowledge`.

Examples:
- `knowledge_class = decision`
- `knowledge_class = policy`
- `knowledge_class = rule`
- `knowledge_class = convention`
- `knowledge_class = claim`
- `knowledge_class = lesson`
- `knowledge_class = reference`

This prevents duplicate structural representations such as "Decision Node" and "Knowledge record describing the same decision."

## Actor versus Entity

A human, model, service, or system is an Actor only when represented in its capacity to perform actions.

An organization/team/project is normally an Entity.

A technical system that executes actions may be an Actor; a system described only as an architectural object may be an Entity. If both roles matter, Cosmos uses one canonical semantic object with explicit role/type semantics rather than two independent identities for the same thing. The exact multi-role encoding is defined in the primitive schema tasks.

## Event

Event is a Node specialization so that events can participate directly in provenance and causal/history relationships.

Event content is immutable as a historical assertion. A correction is represented by a new Event/relationship that corrects or supersedes the prior assertion rather than silently rewriting history.

## ContextBundle

ContextBundle is a Node specialization for traceability, but it is explicitly **derived**.

It never becomes a canonical authority for the knowledge it contains or references.

## Edge

Edge is not a Node.

It is a relationship assertion with:
- its own stable record identity;
- one source Node;
- one relation type;
- one target Node;
- provenance/authority/time metadata as required.

An Edge can therefore be audited, superseded, or sourced without turning the relationship itself into a semantic noun.

## Ontology axioms

### A1 — One canonical identity per semantic object

A semantic object has one Cosmos identity even when it has many names, locations, representations, or roles.

### A2 — Every first-class semantic object is graph-addressable

Every founding primitive except Edge is a Node specialization and can be the source/target of typed relationships.

### A3 — Relationships are explicit records

A relationship that Cosmos must traverse/govern/audit is represented as an Edge, not merely inferred from folder location, prose adjacency, or naming.

### A4 — Edge is not duplicated to encode reverse traversal

One canonical directional Edge assertion exists. Reverse traversal is an index/query capability or relation metadata, not a second authoritative inverse copy.

### A5 — Type is not identity

Changing a display name, alias, path, or allowed type refinement does not create a new object identity.

### A6 — Core kinds are closed; domain Entity types are extensible

The core Node kinds listed above are governed Cosmos ontology types.

Domain-specific nouns are expressed through namespaced Entity types or approved extension namespaces rather than adding ad hoc core kinds.

### A7 — Specialized primitives inherit the common Node envelope

Actor, Artifact, Knowledge, Task, Capability, ContextBundle, Session, Event, and Entity inherit the common identity/reference/provenance/authority structure.

### A8 — Derived Node kinds cannot become authority by copying

ContextBundle and other derived projections must identify their authoritative sources and remain non-canonical projections.

### A9 — External authority remains explicit

An Artifact/Entity/Knowledge observation may reference an external source of truth; storing its Cosmos Node does not transfer external authority automatically.

### A10 — Storage is not ontology

Node/Edge semantics do not require a graph database, relational database, filesystem, or any specific persistence engine.

## Core discriminators

The logical model uses:

- `record_type`: `node` or `edge`
- for Node records, `node_type`: one of:
  - `entity`
  - `actor`
  - `artifact`
  - `knowledge`
  - `task`
  - `capability`
  - `context_bundle`
  - `session`
  - `event`

Subtypes such as `entity_type`, `actor_type`, and `knowledge_class` refine semantics without changing record identity.

Exact fields are defined by later Phase 2 tasks.

## Extension rule

Domain extensions may introduce namespaced subtype values such as:

~~~text
entity_type: org.project
entity_type: finance.forecast
entity_type: software.repository
~~~

A domain extension must not:
- redefine a reserved core Node kind;
- change common identity semantics;
- create a second canonical identity for an existing object;
- weaken provenance/authority rules.

## Deferred to later P2 tasks

- exact ID syntax and references — P2.02;
- provenance/authority/time fields — P2.03;
- exact primitive fields — P2.04/P2.05;
- Edge schema and relation registry — P2.06;
- integrity constraints — P2.07;
- machine serialization/schema — P2.08.

## Verification

### Gate 1 — Every founding primitive has one place

**PASS.** All non-Edge founding primitives are explicit Node specializations; Edge is the separate relationship-record category.

### Gate 2 — Graph traversal does not duplicate identity

**PASS.** One identity model covers every semantic object, and relationships are separate explicit assertions.

### Gate 3 — Domain extension does not require core changes

**PASS.** Generic Entity plus namespaced subtype values allows domain nouns without creating new core kinds.

## Conclusion

The Cosmos ontology hierarchy is fixed for Phase 2.

The next task is **P2.02 — Define stable identity, references, and the common record envelope**.
