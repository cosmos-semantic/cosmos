# Phase 1 Cold-Start Architecture Walk Test

**Task:** P1.09 — Run the Phase 1 cold-start architecture walk test  
**Parent phase:** Phase 1 — Establish the Architecture  
**Baseline tested:** repository state after P1.08 merge, before P1.09 changes  
**Founding conversation available to test:** NO  
**Result:** PASS after entry-routing repair described below

## Test rule

The walk test treats the repository as the only durable project memory.

The evaluator begins at `AGENTS.md` and follows repository paths. No claim below requires the founding conversation.

## Entry walk

### Step 1 — Canonical entry

`AGENTS.md` identifies itself as the mandatory cold-start route and requires reading:
- `README.md`;
- `docs/ORIGINAL-PLAN.md`;
- `docs/VISION.md`;
- `docs/ROADMAP.md`;
- the current phase decomposition routed by the roadmap;
- `docs/ARCHITECTURE.md`;
- `docs/PRINCIPLES.md`;
- `docs/TERMINOLOGY.md`;
- `docs/EXECUTION-PROTOCOL.md`.

### Step 2 — Current phase

`docs/ROADMAP.md` identifies Phase 1 as the active phase and routes to:

- `docs/phases/PHASE-1.md`

The phase decomposition lists completed tasks, their canonical artifacts, verification gates, and the next task.

### Step 3 — Deeper architecture

`docs/ARCHITECTURE.md` routes to:
- `docs/SYSTEM-BOUNDARY.md`;
- `spec/ARCHITECTURAL-COMPONENTS.md`.

`docs/phases/PHASE-1.md` identifies the remaining/completed Phase 1 architectural artifacts, including:
- `spec/SEMANTIC-GRAPH.md`;
- `docs/FAILURE-MODES.md`;
- `spec/CONTEXT-BINDING.md`;
- `spec/KNOWLEDGE-LIFECYCLE.md`;
- `spec/CAPABILITY-MODEL.md`;
- `spec/EXECUTION-MODEL.md`;
- `examples/README.md`;
- `research/README.md`.

A cold actor can therefore move from catalog → phase → relevant contract without guessing from chat.

## Required continuity questions

### Q1 — What is Cosmos?

**Answer recoverable:** Cosmos is a Semantic Operating Environment for Interchangeable Intelligence: a durable world/state layer that capable models or actors can enter, use, and leave for later actors.

**Canonical sources:**
- `README.md`
- `docs/VISION.md`
- `docs/TERMINOLOGY.md`

**PASS**

### Q2 — Why does Cosmos exist?

**Answer recoverable:** To move durable context, knowledge, relationships, state, provenance, capabilities, and learning out of one model session so intelligence can be interchangeable and context can be bound selectively.

**Canonical sources:**
- `docs/VISION.md`
- `README.md`

**PASS**

### Q3 — What is the approved original premise?

**Answer recoverable:** The immutable founding premise, nine-phase plan, core equation, initial Phase 1 structure, and intended Personal/Developer/Company proof are preserved verbatim.

**Canonical source:**
- `docs/ORIGINAL-PLAN.md`

**PASS**

### Q4 — What is the current architecture?

**Answer recoverable:** The architecture separates durable semantic state, routing/index projections, continuity/task authority, context binding, capability authority, temporary execution, actor/tool adapters, evidence recording, and environmental maintenance.

**Canonical sources:**
- `docs/ARCHITECTURE.md`
- `spec/ARCHITECTURAL-COMPONENTS.md`
- `spec/SEMANTIC-GRAPH.md`
- the four interface contracts in `spec/`

**PASS**

### Q5 — Where is the Cosmos system boundary?

**Answer recoverable:** Cosmos owns durable semantic/control meaning and continuity while models, UIs, tools, external operational systems, execution substrates, credentials, and infrastructure are boundary participants or external authorities.

**Canonical source:**
- `docs/SYSTEM-BOUNDARY.md`

**PASS**

### Q6 — What invariants govern the architecture?

**Answer recoverable:** The environment is durable/model replaceable; intelligence is interchangeable; context is selectively bound; finding is not binding; durable facts have one authority; provenance precedes accretion; learning cannot drift silently; reasoning remains free while effects are bounded; state is human-readable/machine-traversable; cold-start recovery is required; external authority and derived views remain distinguishable.

**Canonical sources:**
- `docs/PRINCIPLES.md`
- failure consequences in `docs/FAILURE-MODES.md`

**PASS**

### Q7 — Who owns each major responsibility?

**Answer recoverable:** The authoritative-state matrix assigns semantic truth, routing projections, task continuity, binding evidence, capability semantics, temporary execution state, artifact/evidence registration, and maintenance updates to explicit architectural owners.

**Canonical source:**
- `spec/ARCHITECTURAL-COMPONENTS.md`

**PASS**

### Q8 — What is settled and what is deferred?

**Answer recoverable:** Phase 1 settles architectural purpose, boundaries, ownership, conceptual interfaces, invariants, failure modes, research provenance, and reference scenarios. Precise primitive schemas are Phase 2; context algorithms Phase 3; lifecycle mechanics Phase 4; maintenance automation Phase 5; capability enforcement Phase 6; runtime implementation Phase 7; empirical cross-environment proof Phase 8; full self-hosting Phase 9.

**Canonical sources:**
- `docs/phases/PHASE-1.md`
- deferred sections in `spec/SEMANTIC-GRAPH.md`
- `spec/CONTEXT-BINDING.md`
- `spec/KNOWLEDGE-LIFECYCLE.md`
- `spec/CAPABILITY-MODEL.md`
- `spec/EXECUTION-MODEL.md`

**PASS**

### Q9 — What phase is active and what is its status?

**Answer recoverable:** Phase 1 is the active architecture phase and its current task completion/status is recorded explicitly.

**Canonical sources:**
- `docs/ROADMAP.md`
- `docs/phases/PHASE-1.md`

**PASS**

### Q10 — What task comes next?

At the tested baseline, the roadmap and phase decomposition identify P1.09 as the current task.

After this verified task is merged, they are updated to identify:

**P1.10 — Phase 1 closeout and Phase 2 readiness gate.**

**Canonical sources:**
- `docs/ROADMAP.md`
- `docs/phases/PHASE-1.md`

**PASS**

## Founding-chat dependency check

| Required knowledge | Repository source exists? | Chat required? |
|---|---:|---:|
| Cosmos definition | Yes | No |
| Original premise | Yes | No |
| Phase map | Yes | No |
| Current phase/task | Yes | No |
| System boundary | Yes | No |
| Component ownership | Yes | No |
| Semantic graph purpose | Yes | No |
| Invariants/failure modes | Yes | No |
| Interface contracts | Yes | No |
| Deferred phase ownership | Yes | No |
| Research distinction | Yes | No |
| Example architecture | Yes | No |

**Result: no Phase 1 architectural dependency requires founding chat.**

## Defect discovered — duplicated current-state routing

### Before repair

The repository had one avoidable future-staleness hazard:

- `README.md` stated the active phase directly;
- `AGENTS.md` included a hard-coded "currently `docs/phases/PHASE-1.md`" route;
- `docs/ROADMAP.md` was already intended to be the canonical current-state source.

At the current moment these copies agreed, so cold start worked. But after a phase transition they could diverge and create a duplicate-authority failure.

This maps to:
- I-05 — one authoritative home per durable fact;
- I-12 — derived views do not become authority;
- FM-06 — duplicate authority;
- FM-15 — derived-view authority inversion.

### Repair

P1.09 changes the entry routing so:

- `docs/ROADMAP.md` is the single canonical source for current phase/status;
- `AGENTS.md` instructs the actor to follow the current phase decomposition from the roadmap without hard-coding a phase path;
- `README.md` points to the roadmap for current state instead of independently declaring the active phase.

This is a routing repair, not an architecture change.

## Walk-test result

### Gate 1 — All continuity questions answerable with exact repository paths

**PASS.**

### Gate 2 — No founding-chat-only Phase 1 architecture dependency

**PASS.**

### Gate 3 — Routing defect repaired

**PASS** once the associated `README.md` and `AGENTS.md` changes are present on the P1.09 branch.

## Conclusion

The Phase 1 cold-start architecture walk passes after eliminating duplicated current-state routing.

The next approved task is:

**P1.10 — Phase 1 closeout and Phase 2 readiness gate.**
