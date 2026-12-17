# Cosmos Architectural Components

**Task:** P1.03 — Define the architectural component model  
**Parent phase:** Phase 1 — Establish the Architecture  
**Status:** Phase 1 architectural contract  
**Implementation choices:** deferred

## Purpose

This document defines the major Cosmos architectural components, their responsibilities, the state each one owns, and the handoffs between them.

It does not prescribe process topology, programming language, storage engine, queue, sandbox, cloud, or model provider.

## Component ownership rule

Every durable responsibility has one architectural owner.

A component may read or reference state owned by another component, but it must not silently become a second authority for that state.

## Components

### C1 — Semantic State Authority

**Responsibility:** Own the durable semantic/control state that lets later intelligence reconstruct meaning and continue work.

**Owns:**
- canonical semantic records;
- durable node/edge relationships;
- knowledge records and provenance references;
- decision state;
- artifact identity and authoritative references;
- durable event records;
- durable task/continuity state;
- supersession and contradiction metadata once those mechanisms are defined.

**Does not own:**
- external systems' operational source data merely because Cosmos can observe it;
- model-private state;
- execution substrate state.

**State class:** durable.

### C2 — Routing and Index Surface

**Responsibility:** Provide deterministic entry points and generated/navigation views that let actors locate authoritative state without loading the whole environment.

**Owns:**
- routing metadata;
- index projections;
- canonical pointers to authoritative sources.

**Does not own:** the facts those indexes point to.

**State class:** durable but derivative. Rebuildable indexes are not independent sources of truth.

### C3 — Task and Continuity Authority

**Responsibility:** Own the durable record of objectives, approved work state, blockers, completion evidence links, and handoff state needed for continuity.

**Owns:**
- task identity and status;
- current/next approved work;
- parent phase/project linkage;
- verification state;
- durable session/handoff summaries where required.

**Does not own:** model reasoning traces or temporary scratch state.

**State class:** durable.

### C4 — Context Binder

**Responsibility:** Determine which authoritative knowledge and constraints are applicable to a task and construct the minimum sufficient context package.

**Reads:**
- task objective/state;
- semantic relationships;
- governing knowledge;
- capability constraints;
- routing metadata.

**Produces:**
- a context bundle for an actor;
- a durable binding record sufficient to explain what context governed the execution.

**Does not own:** the source facts it binds.

**State class:** computation is ephemeral; binding evidence may be durable.

**Detailed algorithm owner:** Phase 3.

### C5 — Capability Authority

**Responsibility:** Define the semantic authority envelope under which an actor may operate.

**Owns:**
- capability definitions;
- allowed resource scope;
- approval requirements;
- prohibited effects;
- semantic grant/revocation state;
- evidence requirements tied to authority.

**Does not enforce effects itself.**

**State class:** durable.

**Technical enforcement owner:** Phase 6 and Phase 7.

### C6 — Execution Harness

**Responsibility:** Run one bounded execution episode using an objective, context bundle, actor/model, and capability envelope.

**Consumes:**
- task package;
- context bundle;
- capability envelope.

**Coordinates:**
- actor/model invocation;
- tool/runtime interaction;
- action/result flow;
- evidence collection.

**Produces:**
- artifacts;
- observations;
- event/evidence records;
- candidate learning;
- execution outcome.

**Does not become the durable source of truth.** It writes durable outcomes through the appropriate authorities.

**State class:** primarily ephemeral.

**Implementation owner:** Phase 7.

### C7 — Actor Adapter Layer

**Responsibility:** Adapt external actors to Cosmos contracts without changing canonical Cosmos meaning.

Actors may include:
- Claude;
- GPT;
- Gemini;
- local/future models;
- humans;
- deterministic services.

**Owns:** no canonical business/project truth.

**State class:** ephemeral/configurational.

### C8 — Tool and External-System Adapter Layer

**Responsibility:** Connect the execution harness to external repositories, APIs, systems of record, browsers, shells, databases, and services.

**Owns:** adapter configuration and integration metadata as required.

**Does not own:** the external system's authoritative operational data unless that authority is explicitly transferred by design.

**State class:** mixed; integration metadata may be durable, invocation state is ephemeral.

### C9 — Evidence and Artifact Recorder

**Responsibility:** Convert execution outcomes into durable, inspectable records and authoritative references.

**Owns:**
- artifact registration;
- event/evidence registration;
- provenance links from outputs back to task/execution/input sources.

**Does not own:** semantic interpretation of whether new information should become active durable knowledge.

That decision belongs to the knowledge lifecycle/maintenance flow.

**State class:** durable.

### C10 — Environmental Maintenance Service

**Responsibility:** Evaluate and maintain the health of the durable environment.

Conceptually responsible for:
- candidate learning evaluation;
- duplicate detection;
- staleness checks;
- contradiction detection;
- supersession proposals;
- index regeneration;
- context-reachability checks.

**Writes through:** Semantic State Authority, Routing/Index Surface, and other owning authorities.

**Does not silently rewrite canonical knowledge.**

**State class:** execution is ephemeral; accepted maintenance outcomes are durable.

**Detailed owners:** Phase 4 and Phase 5.

## External participants

The following participate at the boundary but are not Cosmos architectural authorities:

- human users;
- model providers;
- application/UI clients;
- repositories and external systems of record;
- tools/services;
- execution sandboxes;
- credential stores;
- compute/cloud infrastructure.

See `docs/SYSTEM-BOUNDARY.md`.

## Authoritative-state matrix

| State | Architectural owner |
|---|---|
| Semantic entities/relationships | C1 Semantic State Authority |
| Durable knowledge/provenance | C1 Semantic State Authority |
| Routing/index projections | C2 Routing and Index Surface |
| Task/project continuity state | C3 Task and Continuity Authority |
| Context selection result/binding evidence | C4 Context Binder |
| Capability semantics/grants | C5 Capability Authority |
| In-run scratch/execution control state | C6 Execution Harness |
| External model state | External actor/model |
| External operational source data | External system of record |
| Artifact/event registration | C9 Evidence and Artifact Recorder |
| Accepted maintenance updates | owning authority, initiated by C10 |
| Secret material | external secure credential mechanism |

## Handoff model

```text
User / application objective
          ↓
C3 Task & Continuity Authority
          ↓
C4 Context Binder ← C1 Semantic State + C2 Routing + C5 Capability Authority
          ↓
Context bundle + capability envelope
          ↓
C6 Execution Harness ↔ C7 Actor Adapter ↔ Model/actor
          ↓                    ↕
          └────────────── C8 Tool/External-System Adapters
          ↓
Artifacts / observations / evidence / candidate learning
          ↓
C9 Evidence & Artifact Recorder
          ↓
C10 Environmental Maintenance
          ↓
approved updates routed to the owning durable authorities
```

This diagram is conceptual. It does not require each box to become a separate service or process.

## Ownership constraints

1. The Context Binder never becomes a second knowledge authority.
2. The Execution Harness never becomes the durable project memory.
3. Routing indexes never become canonical substitutes for their targets.
4. The Capability Authority defines permissions; the runtime enforces effects.
5. Environmental Maintenance proposes/evaluates change but must write through the canonical owner.
6. External-system observations retain source provenance and do not silently become Cosmos-owned truth.
7. Model adapters may translate protocols but may not change canonical semantics.

## Durable versus ephemeral components

### Primarily durable
- C1 Semantic State Authority
- C2 Routing and Index Surface
- C3 Task and Continuity Authority
- C5 Capability Authority
- C9 Evidence and Artifact Recorder

### Primarily ephemeral computation
- C4 Context Binder
- C6 Execution Harness
- C7 Actor Adapter Layer
- C8 Tool/External-System Adapter invocation state
- C10 Environmental Maintenance execution

Ephemeral components may emit durable records through the owning durable components.

## No circular ownership check

The dependency direction is intentionally asymmetric:

- indexes point to authoritative state;
- binders read authoritative state;
- execution consumes bound state;
- recorders register outcomes;
- maintenance proposes updates;
- updates return to the owning authority.

No component requires another component to own the state that it itself claims to own.

## Deferred implementation questions

Phase 1 does not decide:
- whether these components are libraries, processes, services, or modules;
- whether durable state is stored in files, relational storage, graph storage, object storage, or a hybrid;
- queue/scheduler topology;
- sandbox/runtime technology;
- model provider interfaces;
- exact primitive schemas;
- exact context-binding algorithm;
- knowledge-lifecycle rules;
- capability enforcement mechanism.

## P1.03 verification

### Gate 1 — One owner per major responsibility

**PASS.** The authoritative-state matrix assigns each major durable responsibility to one owner.

### Gate 2 — No circular ownership

**PASS.** Dependencies are read/hand-off relationships; no component delegates its own authority back to a dependent component.

### Gate 3 — Understandable without implementation code

**PASS.** Components are defined by responsibility, inputs/outputs, state class, and ownership rather than technology.

## Conclusion

The component model is sufficient for Phase 1.

The next approved task is **P1.04 — Establish the conceptual semantic graph contract**.
