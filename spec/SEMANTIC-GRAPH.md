# Cosmos Semantic Graph Contract

**Task:** P1.04 — Establish the conceptual semantic graph contract  
**Parent phase:** Phase 1 — Establish the Architecture  
**Status:** Phase 1 architectural contract  
**Precise ontology/schema:** deferred to Phase 2

## Purpose

The Cosmos semantic graph is the durable relationship model that allows interchangeable intelligence to navigate an environment by meaning instead of loading the entire environment into context.

Its job is to answer questions such as:

- What is this thing?
- What governs it?
- What does it depend on?
- What produces or consumes it?
- Who or what owns it?
- What evidence supports it?
- What changed?
- What else may be affected if it changes?
- What knowledge is relevant to the current task?

The graph is not itself a claim that Cosmos must use a graph database.

"Graph" describes the semantic structure: identifiable things connected by typed relationships.

## Conceptual primitives

The founding vocabulary contains the following conceptual primitives.

### Node

A **Node** is a durable semantic referent: a noun that can be identified and related to other things.

Examples include a project, person, team, system, policy, decision, concept, or product.

Phase 2 will decide whether all other durable primitives are represented as node subtypes, separate record types, or another schema arrangement.

### Edge

An **Edge** is a typed relationship assertion connecting semantic referents.

Examples:

~~~text
Project A --governed-by--> Security Policy
Sales Forecast --depends-on--> Pipeline
Finance --owns--> Cashflow Process
Decision B --supersedes--> Decision A
~~~

The relationship type carries meaning. An unlabeled connection is insufficient.

### Artifact

An **Artifact** is an addressable work product or input that is produced, consumed, reviewed, edited, or referenced through work.

Examples include a specification, source code, a report, a dataset, a design, a generated output, or a decision record.

An artifact may live inside Cosmos-managed storage or in an external system of record. Cosmos must be able to preserve its identity, authoritative location, relationships, and provenance.

The exact relationship between Artifact and Node is a Phase 2 schema decision.

### Event

An **Event** represents that something happened.

Events provide temporal evidence and history.

Examples include task started, file changed, approval granted, knowledge validated, deployment completed, or decision superseded.

An event should not be confused with current state. Current state may be derived from or linked to events, but historical events remain historical facts.

The event representation and temporal schema belong to Phase 2.

### Task

A **Task** is a bounded objective with work state.

Tasks connect intent to the graph. They provide the anchor around which Cosmos can determine relevant context, capabilities, artifacts, and evidence.

The precise task schema and lifecycle are deferred.

### Capability

A **Capability** represents semantic authority to perform or request an action over a bounded resource or effect.

Examples include reading repository X, writing folder Y, invoking tool Z, requesting external research, or deploying after approval.

A capability is not the same as the runtime mechanism that enforces it.

### Knowledge

**Knowledge** is durable information intended to inform or govern future work.

It may include rules, conventions, validated claims, constraints, lessons learned, decisions, and reference knowledge.

Durable knowledge must be associated with provenance and lifecycle concepts, but the exact representation belongs to Phase 2 and Phase 4.

### Context Bundle

A **Context Bundle** is a task-specific projection of authoritative state selected for a particular execution or decision.

It is not a second source of truth.

A context bundle points to or carries selected authoritative information for use by an actor, and its binding evidence may be retained for reproducibility.

The exact selection algorithm belongs to Phase 3.

### Session

A **Session** is a bounded execution episode involving one or more actors and tools.

Session-local scratch state may be ephemeral. Durable session evidence exists only where needed to reconstruct work, provenance, or continuity.

The precise session schema belongs to later design.

### Actor

An **Actor** is an entity capable of performing or participating in an action.

Examples include a human, Claude, GPT, Gemini, a local model, or a deterministic service.

The exact relation between Actor and Node is a Phase 2 schema decision.

## Conceptual distinctions

### Durable noun versus relationship

A node answers:

> What thing are we talking about?

An edge answers:

> How is one thing related to another?

Do not encode a meaningful relationship only by folder proximity, naming coincidence, or prose when the relationship must be traversable.

### Artifact versus semantic fact

An artifact is a work product or source.

A semantic fact is a claim or relationship about the world.

For example:

~~~text
Artifact: docs/security-policy.md
Semantic relationship: Project A --governed-by--> Security Policy
~~~

The graph should reference authoritative artifacts rather than requiring facts to be duplicated into many places.

### Event versus state

An event says:

> This happened.

State says:

> This is currently true.

A historical event must not be overwritten simply because current state changed.

### Knowledge versus context

Knowledge is durable and potentially relevant to many future tasks.

Context is selected for a specific task.

Therefore:

> Knowledge can exist without being bound. Context is knowledge or state that has been selected for use now.

### Capability versus action

A capability describes what an actor is authorized or permitted to do.

An action is an attempted or completed effect.

Possessing a capability definition does not prove an action occurred, and an action must not be considered allowed merely because a prompt instructed it.

## Relationship directionality

Cosmos relationships are conceptually directional.

An edge should read as:

~~~text
SOURCE --RELATION--> TARGET
~~~

Examples:

~~~text
Project A --governed-by--> Security Policy
Research Report --supports--> Decision D
Decision D --supersedes--> Decision C
Process X --produces--> Artifact Y
Team A --owns--> Process X
~~~

### Direction rules

1. The relation name must make sense when read from source to target.
2. Reverse traversal may be supported without pretending the inverse relation has identical semantics.
3. If an inverse relation has independent meaning, that meaning must be explicit rather than guessed.
4. Direction must not be inferred only from file location.
5. A relationship assertion should retain provenance sufficient to explain why the relation exists when that provenance matters.

Exact edge fields, inverse-edge representation, cardinality, and validation constraints are Phase 2 decisions.

## Canonical-source expectations

### One home per durable fact

A durable fact or rule should have one authoritative home.

Other records should point to it rather than becoming competing canonical copies.

### Link beats copy

The graph should connect to authoritative content instead of replicating full content into every related object.

### External authority stays external

When an external system is authoritative, the graph records the relationship and provenance without pretending Cosmos became the source of truth for the external datum.

### Derived indexes are not authority

Indexes, routing tables, caches, and projections may be regenerated.

They point toward authority; they do not replace it.

### Context bundles are not authority

A bound context may contain a snapshot or excerpt needed for one task.

That snapshot must not silently become a new canonical source.

## What the graph must enable

The Cosmos semantic graph must eventually support, at minimum:

### 1. Progressive orientation

An actor can start from a small entry surface and discover deeper context only as needed.

### 2. Task-relevant traversal

Given a task, Cosmos can identify connected knowledge, policies, artifacts, dependencies, actors, and capabilities relevant to the task.

### 3. Provenance traversal

A claim, decision, artifact, or relationship can be traced back to supporting evidence or authoritative source where applicable.

### 4. Dependency and impact traversal

Cosmos can answer:

> If this changes, what should be inspected next?

without requiring the entire environment to be loaded.

### 5. Governance traversal

Cosmos can identify what rules, policies, approvals, and authority boundaries govern a task or object.

### 6. Temporal/history traversal

Cosmos can distinguish current truth from historical events, superseded decisions, and earlier states.

### 7. Contradiction and staleness analysis

Later maintenance mechanisms can locate potentially conflicting, duplicated, or stale knowledge by following semantic relationships.

### 8. Context reachability testing

Cosmos can eventually test whether a governing piece of knowledge is actually reachable from a task through the routing/binding path that matters.

### 9. Cross-domain reuse

The same graph concepts should be capable of representing Personal, Developer, and Company Cosmos environments without inventing a new semantic model for each.

## Graph boundaries

The graph must not be treated as:

- a requirement to store every byte as a node;
- a substitute for source files or external systems;
- a reason to model every incidental relationship;
- an excuse to duplicate content;
- a claim that all context should be loaded;
- a security boundary;
- a hidden ontology that only one model understands.

The graph exists to improve semantic reachability, inspectability, continuity, and context selection.

## Phase 2 questions explicitly deferred

Phase 1 does **not** answer the following.

### Primitive representation
- Are Artifact, Event, Task, Capability, Knowledge, Session, and Actor all node types?
- Which primitives are first-class records versus semantic subtypes?
- What minimum fields are required for each primitive?
- What identifier scheme is used?
- How are human-readable names separated from stable identities?

### Edge schema
- What fields does an edge require?
- Are edge types closed, extensible, or namespaced?
- How are inverses represented?
- How are cardinality and uniqueness constrained?
- How are temporal relationships represented?
- Can edges themselves carry provenance/evidence?
- How are edge assertions versioned or superseded?

### Provenance schema
- What is the minimum source/evidence representation?
- How are observations distinguished from validated knowledge?
- How are external authoritative sources identified?
- How is confidence represented, if at all?

### Temporal model
- Which records are immutable events?
- Which records represent current state?
- How are effective dates, observation dates, and verification dates represented?

### Canonical-source mechanics
- How is authoritative ownership encoded?
- How are derived views marked?
- How are aliases/name collisions resolved?

### Storage and serialization
- Which representation formats are canonical?
- How does Markdown/YAML relate to any machine index or database?
- What is generated versus hand-authored?
- What validation format or schema language is used?

These questions are owned by **Phase 2 — Define the Cosmos primitives**.

## Phase 2 resolution map

The questions above remain as the historical Phase 1 handoff, but Phase 2 has now resolved them as follows:

| Phase 1 question area | Phase 2 resolution |
|---|---|
| Primitive representation/type hierarchy | `spec/ontology/ONTOLOGY-MODEL.md` |
| Stable identifiers, names, aliases, internal/external refs | `spec/ontology/IDENTITY-AND-REFERENCES.md` |
| Provenance, external authority, derived authority, time | `spec/ontology/PROVENANCE-AUTHORITY-TIME.md` |
| Node/Actor/Artifact/Knowledge fields | primitive specs in `spec/ontology/` |
| Task/Session/Capability/ContextBundle/Event fields | primitive specs in `spec/ontology/` |
| Edge fields, inverse representation, relation names, uniqueness | `spec/ontology/EDGE.md` and `RELATION-TYPES.md` |
| Structural integrity/canonical-authority rules | `spec/ontology/INTEGRITY-RULES.md` |
| Canonical representation and schema language | `spec/ontology/SERIALIZATION.md` and `schemas/` |
| Cross-domain structural fit | `docs/verification/PHASE-2-ONTOLOGY-VALIDATION.md` |

Phase 4 still owns lifecycle transition policy; Phase 3 still owns applicability and context-binding algorithms.

## P1.04 verification

### Gate 1 — Architectural purpose is clear

**PASS.** The graph is defined as the durable typed relationship structure used for semantic navigation, context reachability, provenance, governance, dependency, and continuity.

### Gate 2 — No field-level schema is claimed

**PASS.** No primitive field list, identifier scheme, cardinality model, storage format, or edge schema is fixed.

### Gate 3 — Deferred ontology questions are explicit

**PASS.** The Phase 2 question set above records unresolved representation, edge, provenance, temporal, authority, and serialization decisions.

## Conclusion

The conceptual semantic graph contract is sufficient for Phase 1.

The next approved task is **P1.05 — Harden invariants and define failure modes**.
