# Phase 2 — Define the Cosmos Primitives

**Status:** COMPLETE  
**Phase objective:** Define the precise, model-neutral ontology and machine-validatable schemas for the Cosmos semantic language before runtime implementation.  
**Execution mode:** Ontology, schemas, validation fixtures, and verification. No context-binding algorithm, learning engine, capability enforcement, or execution runtime.  
**Approved:** 2026-08-31

This file is the canonical Phase 2 decomposition.

## Phase 2 scope boundary

Phase 2 owns the exact representation of:

- stable identity and references;
- the common record envelope;
- Node and its specialized primitive kinds;
- Edge and relationship semantics;
- Artifact;
- Event;
- Task;
- Capability;
- Knowledge;
- Context Bundle;
- Session;
- Actor;
- provenance/source authority fields;
- temporal fields required to represent semantic truth and events;
- relation-type definitions and constraints;
- canonical serialization and machine validation for the ontology.

Phase 2 does **not**:

- decide which knowledge is relevant to a task — Phase 3;
- implement graph traversal/ranking/context selection — Phase 3;
- define knowledge validation/promotion/staleness/supersession transition mechanics — Phase 4;
- build maintenance automation — Phase 5;
- define or implement technical capability enforcement — Phase 6;
- build execution, model routing, sandboxes, connectors, queues, or orchestration — Phase 7;
- claim empirical proof across Personal/Developer/Company environments — Phase 8.

## Ontology direction inherited from Phase 1

Phase 1 established that Cosmos is a typed semantic graph with one authoritative home per durable fact, explicit external authority, provenance, model neutrality, and derived views that do not become canonical truth.

Phase 2 must produce a precise ontology compatible with those invariants.

---

## Task sequence

### P2.01 — Fix the ontology axioms and type hierarchy

**Status:** COMPLETE — verified by `spec/ontology/ONTOLOGY-MODEL.md`

**Purpose:** Decide the structural model that every primitive will use before defining fields.

**Required work:**
- Decide whether Artifact, Event, Task, Capability, Knowledge, Context Bundle, Session, and Actor are Node specializations or independent top-level graph records.
- Define the exact distinction between Node and Edge.
- Define semantic type/kind discrimination.
- Define extension rules for domain-specific node kinds.
- Record ontology axioms that later schema work must preserve.

**Expected artifact:**
- `spec/ontology/ONTOLOGY-MODEL.md`

**Verification gate:**
- Every founding primitive has one unambiguous place in the type hierarchy.
- The hierarchy supports typed graph traversal without duplicating canonical identity.
- Domain extension does not require changing the core ontology.

---

### P2.02 — Define stable identity, references, and the common record envelope

**Status:** COMPLETE — verified by `spec/ontology/IDENTITY-AND-REFERENCES.md`

**Purpose:** Make records addressable and portable without using mutable names as identity.

**Required work:**
- Define stable Cosmos IDs.
- Separate IDs from human-readable names/aliases.
- Define internal references and external authoritative locators.
- Define schema/version metadata.
- Define the common fields shared by graph-addressable records.
- Define rules for renames, moves, aliases, and identity persistence.

**Expected artifact:**
- `spec/ontology/IDENTITY-AND-REFERENCES.md`

**Verification gate:**
- Renaming or moving a record cannot change its identity.
- References never depend on display names alone.
- External authority can be referenced without Cosmos claiming ownership.

---

### P2.03 — Define provenance, authority, and temporal metadata

**Status:** COMPLETE — verified by `spec/ontology/PROVENANCE-AUTHORITY-TIME.md`

**Purpose:** Establish the cross-cutting metadata needed to distinguish Cosmos-owned truth, external observations, derived records, and time.

**Required work:**
- Define provenance references.
- Define authority classification.
- Define observation, creation, effective, verification, and expiration/supersession time concepts where structurally required.
- Distinguish immutable event time from current semantic state.
- Define how derived records identify their authoritative sources.

**Expected artifact:**
- `spec/ontology/PROVENANCE-AUTHORITY-TIME.md`

**Verification gate:**
- A record can state where it came from, who/what is authoritative, and what time semantics apply.
- External observations cannot be mistaken for Cosmos-owned canonical truth.
- Phase 4 lifecycle transition policy remains deferred.

---

### P2.04 — Define semantic-content primitives

**Status:** COMPLETE — verified by `spec/ontology/NODE.md`, `ACTOR.md`, `ARTIFACT.md`, and `KNOWLEDGE.md`

**Purpose:** Precisely define Node, Actor, Artifact, and Knowledge records.

**Required work:**
- Define Node base semantics and extensible domain kinds.
- Define Actor kinds.
- Define Artifact identity/location/content-authority semantics.
- Define Knowledge classes and scope representation.
- Preserve the distinction between content, semantic claims, and external source authority.

**Expected artifacts:**
- `spec/ontology/NODE.md`
- `spec/ontology/ACTOR.md`
- `spec/ontology/ARTIFACT.md`
- `spec/ontology/KNOWLEDGE.md`

**Verification gate:**
- Each primitive has precise required/optional logical fields and constraints.
- Knowledge representation does not implement Phase 4 lifecycle transitions.
- Artifact representation does not duplicate external authoritative content.

---

### P2.05 — Define work and execution-boundary primitives

**Status:** COMPLETE — verified by Task, Session, Capability, Context Bundle, and Event specs in `spec/ontology/`

**Purpose:** Precisely define Task, Session, Capability, Context Bundle, and Event records without implementing runtime behavior.

**Required work:**
- Define Task objective/status/evidence references structurally.
- Define Session as an execution episode record.
- Define Capability as semantic authority, not enforcement.
- Define Context Bundle as a derived task-specific projection, not authority.
- Define Event as an immutable temporal occurrence.

**Expected artifacts:**
- `spec/ontology/TASK.md`
- `spec/ontology/SESSION.md`
- `spec/ontology/CAPABILITY.md`
- `spec/ontology/CONTEXT-BUNDLE.md`
- `spec/ontology/EVENT.md`

**Verification gate:**
- The five records interoperate with the Phase 1 interface contracts.
- No binding algorithm, enforcement mechanism, or execution runtime is implemented.
- Event history cannot be confused with current state.

---

### P2.06 — Define Edge and the core relation registry

**Status:** COMPLETE — verified by `spec/ontology/EDGE.md` and `RELATION-TYPES.md`

**Purpose:** Make graph relationships precise, directional, extensible, and non-duplicative.

**Required work:**
- Define Edge fields and relationship assertion semantics.
- Define source/target constraints.
- Decide inverse traversal representation.
- Define relation-type naming/namespace rules.
- Define the core Cosmos relation registry.
- Define cardinality/uniqueness constraint representation without inventing domain rules.

**Expected artifacts:**
- `spec/ontology/EDGE.md`
- `spec/ontology/RELATION-TYPES.md`

**Verification gate:**
- A relationship has one canonical assertion rather than duplicated inverse authority.
- Core relations are directional and semantically clear.
- Domain-specific relation extensions are possible without modifying the core registry.

---

### P2.07 — Define ontology-wide validation and semantic integrity rules

**Status:** COMPLETE — verified by `spec/ontology/INTEGRITY-RULES.md`

**Purpose:** State the rules that make a set of valid records a coherent Cosmos graph.

**Required work:**
- Define reference integrity.
- Define canonical-authority constraints.
- Define derived-record constraints.
- Define required provenance cases.
- Define event immutability.
- Define graph-addressability rules.
- Define invalid states and validation severity.
- Map Phase 1 failure modes to ontology-level preventive/detective rules.

**Expected artifact:**
- `spec/ontology/INTEGRITY-RULES.md`

**Verification gate:**
- The ontology can detect malformed references, duplicate authority, invalid derived authority, and structurally invalid relationships in principle.
- Rules do not absorb Phase 3–7 algorithms.

---

### P2.08 — Define canonical serialization and machine schemas

**Status:** COMPLETE — verified by `spec/ontology/SERIALIZATION.md` and `schemas/`

**Purpose:** Turn the logical ontology into portable, machine-validatable representations while staying storage-engine neutral.

**Required work:**
- Choose a canonical interchange representation.
- Define YAML/JSON compatibility rules.
- Define machine schemas for the common record, Node specializations, Edge, and Event.
- Define schema-version evolution rules.
- Keep artifact payload/content separate from semantic metadata where appropriate.

**Expected artifacts:**
- `spec/ontology/SERIALIZATION.md`
- `schemas/` machine schema files

**Verification gate:**
- Valid examples can be checked mechanically against schemas.
- The schema does not require a particular database, graph engine, model provider, or runtime.
- Human-readable authoring remains possible.

---

### P2.09 — Build ontology fixtures and run cross-domain structural validation

**Status:** COMPLETE — verified by `docs/verification/PHASE-2-ONTOLOGY-VALIDATION.md`

**Purpose:** Prove the precise ontology can represent the three approved reference domains without changing the ontology itself.

**Required work:**
- Create machine-readable Personal, Developer, and Company fixtures.
- Represent nodes, edges, events, provenance, external authority, tasks, capabilities, and derived Context Bundles.
- Validate fixtures against machine schemas.
- Record ambiguities or defects and repair ontology/schema issues before passing.

**Expected artifacts:**
- `fixtures/personal/`
- `fixtures/developer/`
- `fixtures/company/`
- `docs/verification/PHASE-2-ONTOLOGY-VALIDATION.md`

**Verification gate:**
- All fixtures validate.
- The same core ontology supports all three domains.
- This remains structural validation, not the Phase 8 empirical system proof.

---

### P2.10 — Phase 2 cold-start and Phase 3 readiness closeout

**Status:** COMPLETE — verified by `docs/verification/PHASE-2-CLOSEOUT.md`

**Purpose:** Close Phase 2 only after the ontology is coherent, precise, machine-validatable, and ready for context-binding design.

**Required work:**
- Verify P2.01–P2.09 artifacts and evidence.
- Verify internal references and schema references.
- Verify every founding primitive is fully defined.
- Verify all Phase 1 ontology questions are resolved or explicitly reassigned.
- Verify Phase 3 can consume Task, Edge, Knowledge, Context Bundle, authority, provenance, and relation semantics without inventing schema.
- Run a cold-start ontology walk.
- Produce the Phase 2 closeout report.
- Mark Phase 2 COMPLETE only after all gates pass.

**Expected artifact:**
- `docs/verification/PHASE-2-CLOSEOUT.md`

**Verification gate:**
- Every Phase 2 task is complete and independently evidenced.
- Machine fixtures validate.
- A cold actor can locate and understand the ontology without chat.
- Phase 3 can begin later without undocumented ontology assumptions.

---

## Approved execution order

```text
P2.01 Ontology model
   ↓
P2.02 Identity + references
   ↓
P2.03 Provenance + authority + time
   ↓
P2.04 Semantic-content primitives
   ↓
P2.05 Work/execution primitives
   ↓
P2.06 Edge + relation registry
   ↓
P2.07 Integrity rules
   ↓
P2.08 Serialization + machine schemas
   ↓
P2.09 Fixtures + validation
   ↓
P2.10 Cold-start + Phase 3 readiness
```

## Execution discipline

Each task receives its own issue, branch, verification evidence, PR, and merge. The roadmap is updated after verified merge.

## Phase closeout

**Phase 2 is COMPLETE.**

All P2.01–P2.10 verification gates pass. Phase 3 remains PLANNED and has not been decomposed or started.

The next governance gate is Phase 3 decomposition and approval.
