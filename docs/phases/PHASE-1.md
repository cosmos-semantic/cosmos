# Phase 1 — Establish the Architecture

**Status:** COMPLETE  
**Phase objective:** Establish the durable architectural foundation for Cosmos before any runtime implementation.  
**Execution mode:** Documentation, architectural contracts, examples, and verification only. No runtime code.  
**Approved:** 2026-08-31

This file is the canonical Phase 1 decomposition. It translates the stable Phase 1 objective from `docs/ORIGINAL-PLAN.md` and `docs/ROADMAP.md` into PR-sized, independently verifiable tasks.

## Phase 1 scope boundary

Phase 1 establishes what Cosmos is, where its boundaries are, what its major architectural parts are responsible for, how those parts relate conceptually, what can go wrong, and what later phases must define in detail.

Phase 1 does **not**:

- implement the Cosmos runtime;
- choose production storage, database, queue, graph engine, sandbox, or deployment technologies;
- define the precise primitive ontology or field-level schemas owned by Phase 2;
- solve the context-binding algorithm owned by Phase 3;
- define the full durable-learning lifecycle owned by Phase 4;
- implement the maintenance loop owned by Phase 5;
- implement capability enforcement owned by Phase 6;
- implement model routing or execution infrastructure owned by Phase 7;
- claim the three-environment proof owned by Phase 8.

Where Phase 1 creates files that later phases will deepen, it defines only the architectural boundary, responsibility, inputs/outputs, and unresolved questions required to prevent drift.

---

## Task sequence

### P1.01 — Foundation audit and traceability

**Status:** COMPLETE — verified by `docs/audits/PHASE-1-FOUNDATION-AUDIT.md`

**Purpose:** Verify that the current foundation accurately represents the approved original plan and identify any omissions, contradictions, premature assumptions, or drift before building on it.

**Required work:**
- Compare `README.md`, `AGENTS.md`, `CLAUDE.md`, and all current `docs/` foundation files against `docs/ORIGINAL-PLAN.md`.
- Map every Phase 1 founding requirement to its canonical repository home.
- Identify material that belongs to later phases but has been accidentally treated as settled.
- Identify missing Phase 1 artifacts from the approved target structure.
- Resolve straightforward documentation inconsistencies; record unresolved design questions rather than invent answers.

**Expected artifact:**
- `docs/audits/PHASE-1-FOUNDATION-AUDIT.md`

**Verification gate:**
- Every Phase 1 requirement in the original plan is mapped to a repository artifact or an explicit remaining task.
- No later-phase detail is falsely marked as settled.
- No contradiction between foundation documents remains unrecorded.

---

### P1.02 — Define the Cosmos system boundary

**Status:** COMPLETE — verified by `docs/SYSTEM-BOUNDARY.md`

**Purpose:** Make it unambiguous what Cosmos is responsible for and what it is not.

**Required work:**
- Define the Cosmos boundary relative to the model, user, application/UI, external tools, repositories, knowledge sources, execution environments, and infrastructure.
- Distinguish durable environment state from ephemeral execution state.
- Define what Cosmos owns versus what it observes, references, delegates, or constrains.
- Record explicit non-goals and out-of-scope responsibilities.
- Define the model/vendor-neutrality boundary.

**Expected artifact:**
- `docs/SYSTEM-BOUNDARY.md`

**Verification gate:**
- A cold reviewer can classify representative responsibilities as inside Cosmos, outside Cosmos, or crossing the boundary.
- The boundary does not depend on one model vendor or one application surface.
- No runtime technology is selected prematurely.

---

### P1.03 — Define the architectural component model

**Status:** COMPLETE — verified by `spec/ARCHITECTURAL-COMPONENTS.md`

**Purpose:** Turn the high-level architecture into a coherent set of named responsibilities without yet implementing them.

**Required work:**
- Define the major architectural components and each component's responsibility.
- Define how the durable semantic environment, semantic graph, context binding, knowledge lifecycle, capability boundary, execution runtime, environmental maintenance, and external actors fit together.
- Define which components are durable versus ephemeral.
- Define authoritative ownership of state and handoffs between components.
- Update `docs/ARCHITECTURE.md` where necessary so it remains the canonical high-level architecture.

**Expected artifacts:**
- `spec/ARCHITECTURAL-COMPONENTS.md`
- Any approved consistency updates to `docs/ARCHITECTURE.md`

**Verification gate:**
- Every major responsibility has one clear architectural owner.
- There are no circular ownership definitions.
- Component boundaries can be understood without implementation code.

---

### P1.04 — Establish the conceptual semantic graph contract

**Status:** COMPLETE — verified by `spec/SEMANTIC-GRAPH.md`

**Purpose:** Define the architectural role of primitives and relationships while preserving Phase 2 as the owner of the precise ontology.

**Required work:**
- Describe why Cosmos uses nodes, edges, artifacts, events, tasks, capabilities, knowledge, context bundles, sessions, and actors.
- Define the conceptual distinction between durable nouns, typed relationships, work artifacts, and temporal events.
- Define relationship directionality and canonical-source expectations at the architectural level.
- Define what the semantic graph must enable later phases to do.
- Explicitly list ontology/schema questions deferred to Phase 2.

**Expected artifact:**
- `spec/SEMANTIC-GRAPH.md`

**Verification gate:**
- The document is sufficient to explain the graph's architectural purpose.
- It does not define field-level schemas or pretend Phase 2 is complete.
- Every deferred ontology question is explicit.

---

### P1.05 — Harden invariants and define failure modes

**Status:** COMPLETE — verified by `docs/FAILURE-MODES.md` and `docs/PRINCIPLES.md`

**Purpose:** Make architectural failure visible before implementation choices hide it.

**Required work:**
- Review the existing project principles and separate true invariants from preferences.
- Define failure modes including, at minimum:
  - context bloat;
  - missing governing context;
  - stale knowledge;
  - contradictory knowledge;
  - duplicate authority;
  - provenance loss;
  - silent semantic drift;
  - unauthorized effects;
  - model/vendor coupling;
  - graph sprawl;
  - false completion state;
  - self-maintenance corrupting canonical knowledge.
- Define observable symptoms and the architectural mitigation principle for each failure mode.
- Update `docs/PRINCIPLES.md` only where required by the audit.

**Expected artifacts:**
- `docs/FAILURE-MODES.md`
- Any approved consistency updates to `docs/PRINCIPLES.md`

**Verification gate:**
- Each critical architectural promise has at least one corresponding failure mode.
- Each failure mode is detectable in principle.
- Mitigations remain architectural rather than prematurely selecting implementation technology.

---

### P1.06 — Specify conceptual interfaces between major layers

**Status:** COMPLETE — verified by `spec/CONTEXT-BINDING.md`, `spec/KNOWLEDGE-LIFECYCLE.md`, `spec/CAPABILITY-MODEL.md`, and `spec/EXECUTION-MODEL.md`

**Purpose:** Define what the major architectural areas must exchange without solving the later-phase internals.

**Required work:**
- Establish the Phase 1 architectural contracts for:
  - context binding;
  - knowledge lifecycle;
  - capability model;
  - execution model.
- For each contract, define responsibility, conceptual inputs, conceptual outputs, trust boundary, authoritative state, and explicit later-phase ownership.
- Ensure these documents describe **what must be true at the boundary**, not how the later implementation must work.

**Expected artifacts:**
- `spec/CONTEXT-BINDING.md`
- `spec/KNOWLEDGE-LIFECYCLE.md`
- `spec/CAPABILITY-MODEL.md`
- `spec/EXECUTION-MODEL.md`

**Verification gate:**
- The four specifications connect without contradictory ownership.
- Each clearly states what is intentionally deferred.
- No spec dictates a runtime implementation that belongs to Phases 2–7.

---

### P1.07 — Create three architecture reference scenarios

**Status:** COMPLETE — verified by `examples/README.md` and the three reference scenarios

**Purpose:** Test whether the Phase 1 architecture can be explained consistently across the three intended domains without claiming the full Phase 8 proof.

**Required work:**
- Write one short architecture walkthrough for:
  - Personal Cosmos;
  - Developer Cosmos;
  - Company Cosmos.
- For each, show representative durable nouns, relationships, task entry, relevant context, capability boundary, artifacts/events, and environmental updates.
- Use the scenarios to expose architectural ambiguity, not to declare the architecture validated.

**Expected artifacts:**
- `examples/README.md`
- `examples/personal-cosmos.md`
- `examples/developer-cosmos.md`
- `examples/company-cosmos.md`

**Verification gate:**
- All three scenarios use the same high-level architectural language.
- No scenario requires inventing a separate Cosmos architecture.
- Any ambiguity discovered is routed back to the appropriate Phase 1 spec.

**Phase boundary note:** Phase 8 owns empirical proof that the same primitives actually work across all three environments. P1.07 is only an architectural sanity check.

---

### P1.08 — Establish the research provenance surface

**Status:** COMPLETE — verified by `research/README.md`

**Purpose:** Ensure external ideas can inform Cosmos without becoming indistinguishable from Cosmos decisions.

**Required work:**
- Define how research sources, external architectures, papers, community ideas, observations, and derived conclusions are recorded.
- Distinguish:
  - external claim;
  - Cosmos interpretation;
  - Cosmos decision;
  - unresolved hypothesis.
- Define minimum citation/provenance expectations.
- Make clear that research material is evidence/input, not automatically canonical architecture.

**Expected artifact:**
- `research/README.md`

**Verification gate:**
- A new source can be added without confusing external claims with approved Cosmos design.
- A reviewer can trace a Cosmos conclusion back to its evidence when evidence exists.

---

### P1.09 — Run the Phase 1 cold-start architecture walk test

**Status:** COMPLETE — verified by `docs/verification/PHASE-1-COLD-START.md`

**Purpose:** Verify the central continuity promise before Phase 1 is allowed to close.

**Required work:**
- Evaluate the repository from the perspective of a capable model with no founding-chat context.
- Test whether it can determine:
  - what Cosmos is;
  - why it exists;
  - the approved original premise;
  - the current architecture;
  - system boundaries;
  - invariants;
  - component responsibilities;
  - what is settled versus deferred;
  - current phase and status;
  - what task comes next.
- Record failures as defects and repair them before passing the gate.

**Expected artifact:**
- `docs/verification/PHASE-1-COLD-START.md`

**Verification gate:**
- Every continuity question above can be answered from repository state alone with exact source paths.
- No founding-chat-only dependency remains for Phase 1 architecture.

---

### P1.10 — Phase 1 closeout and Phase 2 readiness gate

**Status:** COMPLETE — verified by `docs/verification/PHASE-1-CLOSEOUT.md`

**Purpose:** Close Phase 1 only after the architecture is internally consistent, inspectable, and ready for precise ontology work.

**Required work:**
- Verify all P1.01–P1.09 tasks and evidence.
- Verify internal links and canonical-source relationships.
- Verify there are no unrecorded contradictions or open Phase 1 blockers.
- Confirm Phase 2 owns precise primitive ontology and schema work.
- Produce a concise Phase 1 completion report.
- Update `docs/ROADMAP.md` only after the closeout gate passes.

**Expected artifact:**
- `docs/verification/PHASE-1-CLOSEOUT.md`

**Verification gate:**
- Every Phase 1 task is complete and independently evidenced.
- The cold-start test passes.
- Phase 2 can begin without relying on undocumented assumptions.
- `docs/ROADMAP.md` can truthfully mark Phase 1 **COMPLETE**.

---

## Approved execution order

```text
P1.01 Foundation audit
   ↓
P1.02 System boundary
   ↓
P1.03 Architectural components
   ↓
P1.04 Conceptual semantic graph contract
   ↓
P1.05 Invariants + failure modes
   ↓
P1.06 Conceptual interfaces
   ↓
P1.07 Reference scenarios
   ↓
P1.08 Research provenance
   ↓
P1.09 Cold-start walk test
   ↓
P1.10 Closeout + Phase 2 readiness
```

Tasks should normally execute in this order because later tasks depend on earlier architectural clarification. A change in order requires an explicit recorded reason.

## PR/task discipline

For each task:

1. Create or identify the task's branch/PR-sized change.
2. State the parent task ID in the PR or commit description.
3. Implement only the approved task scope.
4. Verify against that task's verification gate.
5. Record evidence in the repository.
6. Merge only verified work.
7. Update the Phase 1 tracker/status before beginning the next task.

## Phase closeout

**Phase 1 is COMPLETE.**

All P1.01–P1.10 verification gates pass. Phase 2 remains PLANNED and has not been decomposed or started. The next governance gate is Phase 2 decomposition and approval.
