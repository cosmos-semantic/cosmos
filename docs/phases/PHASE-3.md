# Phase 3 — Solve Context Binding

**Status:** COMPLETE  
**Phase objective:** Define how Cosmos discovers potentially relevant semantic state, determines applicability, selects the minimum sufficient context, binds it to a Task, and proves that governing knowledge actually reaches the Actor when needed.  
**Execution mode:** Context-binding semantics, algorithms, reference evaluation, fixtures, and verification. No knowledge-lifecycle engine, capability enforcement, production runtime, model routing, or sandbox implementation.  
**Approved:** 2026-08-31

This file is the canonical Phase 3 decomposition.

## Central Phase 3 question

> **Does the right knowledge reach the right task at the moment it becomes relevant?**

Phase 3 must distinguish:

~~~text
task understanding / anchoring
        ↓
candidate discovery
        ↓
applicability
        ↓
governing / mandatory context
        ↓
relevance + sufficiency
        ↓
minimum sufficient selection
        ↓
ContextBundle construction
        ↓
reachability / omission verification
~~~

## Architectural constraint — bind context, do not script reasoning

Phase 3 decides **what semantic state reaches the Actor and why**.

It does not prescribe private chain-of-thought, fixed reasoning steps, role-playing behavior, or model-specific internal cognition.

The binding contract may provide:

- objective;
- governing Knowledge;
- constraints;
- relevant Artifacts;
- dependencies;
- prior decisions;
- history;
- source authority;
- provenance;
- Capability semantics.

The Actor remains free to reason within that environment.

This preserves:

> **Freedom of reasoning. Hard boundaries on effects.**

## Phase 3 scope boundary

Phase 3 owns:

- Task anchoring into the semantic graph;
- graph candidate discovery rules;
- applicability evaluation;
- scope matching;
- governing/mandatory-context determination;
- conflict/precedence behavior during binding;
- relevance and ranking semantics;
- minimum-sufficient-context selection;
- context-budget behavior at the semantic layer;
- ContextBundle construction rules;
- Binding Record / traceability requirements;
- context-reachability testing;
- omission detection;
- reproducibility requirements for a binding decision;
- cross-domain reference binding validation.

Phase 3 does **not**:

- validate/promote candidate Knowledge or define lifecycle transitions — Phase 4;
- automatically maintain indexes/graphs or continuously test environment health — Phase 5;
- technically enforce Capability boundaries — Phase 6;
- build production model routing, sandboxing, queues, connectors, retries, or orchestration — Phase 7;
- claim real-world system proof — Phase 8.

## Settled Phase 2 inputs

Phase 3 may rely on:

- Task;
- Knowledge;
- Edge;
- ContextBundle;
- Capability;
- Actor;
- Artifact;
- Session;
- Event;
- stable Cosmos IDs / refs;
- external locators;
- authority/provenance/time;
- relation semantics;
- ontology integrity rules.

Phase 3 must not silently redefine these schemas.

---

## Task sequence

### P3.01 — Define binding semantics and success criteria

**Status:** COMPLETE — verified by `spec/context-binding/BINDING-SEMANTICS.md`

**Purpose:** Fix the exact meaning of discovery, applicability, relevance, governing context, sufficiency, binding, omission, and reachability before defining algorithms.

**Required work:**
- Define the Context Binding vocabulary precisely.
- Define the distinction between:
  - discoverable;
  - candidate;
  - applicable;
  - governing/mandatory;
  - relevant;
  - selected;
  - bound;
  - omitted;
  - unreachable.
- Define what a successful binding must prove.
- Define failure classes for over-binding, under-binding, wrong-authority binding, stale/superseded inclusion, and missing mandatory knowledge.
- Update the Phase 1 conceptual contract only where needed to point to the precise Phase 3 semantics.

**Expected artifacts:**
- `spec/context-binding/BINDING-SEMANTICS.md`
- consistency update to `spec/CONTEXT-BINDING.md`

**Verification gate:**
- Every later Phase 3 algorithm term has one unambiguous definition.
- "Finding" and "binding" remain explicitly different.
- Success/failure can be evaluated without inspecting private model reasoning.

---

### P3.02 — Define Task anchoring and semantic seed resolution

**Status:** COMPLETE — verified by `spec/context-binding/TASK-ANCHORING.md`

**Purpose:** Determine how a Task identifies the graph region from which context discovery should begin.

**Required work:**
- Define Task anchor/seed concepts.
- Define how objective text, explicit Task relationships, Task scope, requested Artifact targets, and governing relations establish seeds.
- Define explicit versus inferred anchors.
- Define ambiguous/no-anchor behavior.
- Define how external references become graph-addressable starting points without pretending Cosmos owns external truth.
- Define deterministic seed evidence for later Binding Records.

**Expected artifact:**
- `spec/context-binding/TASK-ANCHORING.md`

**Verification gate:**
- Representative Tasks can produce an explicit seed set or an explicit unresolved-anchor failure.
- Seed resolution does not depend on one model's hidden memory.
- Anchoring does not yet rank/select final context.

---

### P3.03 — Define candidate discovery and graph traversal

**Status:** COMPLETE — verified by `spec/context-binding/CANDIDATE-DISCOVERY.md`

**Purpose:** Specify how Cosmos expands from Task seeds to potentially relevant semantic state.

**Required work:**
- Define allowed traversal directions.
- Define relation-type traversal semantics.
- Distinguish canonical Edges from intrinsic-reference projections.
- Define depth/hop controls.
- Define cycle handling.
- Define authority/provenance-aware traversal.
- Define relation-specific expansion behavior.
- Define discovery stopping conditions.
- Define how derived/index surfaces may accelerate discovery without becoming authority.

**Expected artifact:**
- `spec/context-binding/CANDIDATE-DISCOVERY.md`

**Verification gate:**
- The same Task/graph state produces an explainable candidate set.
- Traversal does not require loading the full environment.
- Discovery preserves canonical-source and authority rules.

---

### P3.04 — Define applicability and scope evaluation

**Status:** COMPLETE — verified by `spec/context-binding/APPLICABILITY.md`

**Purpose:** Determine which discovered Knowledge/Artifacts/relationships actually apply to the current Task.

**Required work:**
- Define applicability dimensions:
  - direct semantic scope;
  - Task/project/system scope;
  - temporal validity;
  - authority class;
  - lifecycle representation;
  - relation path;
  - explicit governing relationships.
- Define scope intersection and mismatch.
- Define active versus stale/superseded treatment without implementing Phase 4 transitions.
- Define external-authority observation applicability.
- Define "unknown applicability" behavior.
- Define deterministic applicability evidence.

**Expected artifact:**
- `spec/context-binding/APPLICABILITY.md`

**Verification gate:**
- Candidate Knowledge can be classified as applicable, not applicable, or unresolved.
- Phase 4 lifecycle policy is not absorbed.
- Applicability is independent from relevance ranking.

---

### P3.05 — Define governing context, precedence, and conflict handling

**Status:** COMPLETE — verified by `spec/context-binding/GOVERNING-CONTEXT.md`

**Purpose:** Ensure critical rules and constraints cannot be displaced by merely high-relevance optional context.

**Required work:**
- Define mandatory/governing context classes.
- Define how `core.governed_by`, policy/rule/decision Knowledge, Task constraints, and Capability semantics contribute.
- Define precedence between:
  - mandatory versus optional context;
  - canonical versus derived;
  - Cosmos-authoritative versus external observations;
  - current versus explicitly superseded/stale Knowledge.
- Define contradiction/conflict surfacing.
- Define unresolved-conflict behavior.
- Define rules preventing ranking/budget pressure from dropping mandatory context.

**Expected artifact:**
- `spec/context-binding/GOVERNING-CONTEXT.md`

**Verification gate:**
- Mandatory governing Knowledge cannot be silently excluded by ranking or budget.
- Conflicts remain visible rather than arbitrarily resolved.
- Phase 4 contradiction-resolution policy remains separate.

---

### P3.06 — Define relevance, ranking, and minimum-sufficient selection

**Status:** COMPLETE — verified by `spec/context-binding/SELECTION-AND-SUFFICIENCY.md`

**Purpose:** Select the smallest useful optional context after mandatory context is secured.

**Required work:**
- Define relevance signals from:
  - relation type/path;
  - semantic distance;
  - Task anchors;
  - scope match;
  - authority;
  - recency/effective time;
  - Artifact/Knowledge role;
  - prior verified use where available.
- Define mandatory-versus-optional partition.
- Define ranking/tie behavior.
- Define redundancy/deduplication at selection time without changing canonical Knowledge.
- Define semantic context-budget behavior.
- Define sufficiency criteria and stopping conditions.
- Define what happens when mandatory context alone exceeds budget.

**Expected artifact:**
- `spec/context-binding/SELECTION-AND-SUFFICIENCY.md`

**Verification gate:**
- Selection is deterministic/explainable given the same scored inputs.
- Minimum-sufficient selection can be evaluated separately from model output quality.
- Budget controls never silently discard mandatory context.

---

### P3.07 — Define ContextBundle construction and Binding Record traceability

**Status:** COMPLETE — verified by `spec/context-binding/BUNDLE-CONSTRUCTION.md` and `BINDING-RECORD.md`

**Purpose:** Turn the selected context into the precise derived record consumed by later execution and preserve evidence of why each item was bound.

**Required work:**
- Map Phase 3 semantics to the Phase 2 ContextBundle schema.
- Define required ContextItem roles.
- Define binding-source revision behavior.
- Define Binding Record contents.
- Define per-item reason/evidence.
- Define bundle ordering/render-neutral semantics.
- Define reproducibility requirements.
- Define distinction between semantic ContextBundle and model-specific prompt rendering.
- Define authority/provenance requirements for bundles.

**Expected artifacts:**
- `spec/context-binding/BUNDLE-CONSTRUCTION.md`
- `spec/context-binding/BINDING-RECORD.md`

**Verification gate:**
- A reviewer can explain why every bound item is present.
- The bundle does not become a second canonical source.
- Equivalent semantic bundles can later be rendered for different model providers.

---

### P3.08 — Define context-reachability and omission verification

**Status:** COMPLETE — verified by `spec/context-binding/REACHABILITY-TESTING.md`

**Purpose:** Make "finding is not binding" testable.

**Required work:**
- Define context-reachability tests.
- Define expected-governor test cases:
  - given Task X, Knowledge Y must bind;
  - given Task X, irrelevant Knowledge Z must not bind.
- Define high-confidence omission as a critical failure class.
- Define false-positive over-binding checks.
- Define diagnostic output:
  - expected path;
  - actual candidate path;
  - applicability result;
  - selection result;
  - omission reason;
  - confidence/diagnostic severity where defined.
- Define minimal structural-fix guidance without automating maintenance.

**Expected artifact:**
- `spec/context-binding/REACHABILITY-TESTING.md`

**Verification gate:**
- Missing mandatory knowledge is detectable independently of final model behavior.
- Over-binding is measurable.
- Verification output identifies where the binding pipeline failed.

---

### P3.09 — Build a reference binder and cross-domain binding fixtures

**Status:** COMPLETE — verified by `docs/verification/PHASE-3-BINDING-VALIDATION.md`

**Purpose:** Prove the Phase 3 rules are precise enough to execute deterministically on the Phase 2 fixtures without building the production runtime.

**Required work:**
- Build a storage-neutral reference binding evaluator.
- Use Personal, Developer, and Company ontology fixtures.
- Add representative Task binding cases with expected:
  - anchors;
  - candidates;
  - applicable items;
  - mandatory items;
  - selected optional items;
  - final ContextBundle contents;
  - omission/reachability expectations.
- Run the reference binder.
- Repair specification ambiguities found by execution.
- Record binding metrics such as:
  - mandatory recall;
  - irrelevant inclusion;
  - selected item count;
  - graph paths used.

**Expected artifacts:**
- `tools/reference_context_binder.*`
- `fixtures/*/binding-cases.*`
- `docs/verification/PHASE-3-BINDING-VALIDATION.md`

**Verification gate:**
- All reference cases produce the expected semantic bundles.
- Required governing Knowledge has 100% recall in the approved fixtures.
- The same binding rules work across all three domains.
- This remains a reference evaluator, not the Phase 7 production runtime.

---

### P3.10 — Phase 3 cold-start and Phase 4 readiness closeout

**Status:** COMPLETE — verified by `docs/verification/PHASE-3-CLOSEOUT.md`

**Purpose:** Close Phase 3 only when context binding is coherent, testable, traceable, and leaves durable-learning ownership to Phase 4.

**Required work:**
- Verify P3.01–P3.09 artifacts/evidence.
- Verify all internal references.
- Verify the reference binder and binding cases.
- Verify mandatory-context reachability tests pass.
- Verify ContextBundle construction preserves Phase 2 authority/provenance rules.
- Verify no model-specific hidden-memory dependency.
- Run a cold-start context-binding walk.
- Verify Phase 4 can consume execution/binding outcomes without needing to redefine binding semantics.
- Produce closeout evidence.
- Mark Phase 3 COMPLETE only after all gates pass.

**Expected artifact:**
- `docs/verification/PHASE-3-CLOSEOUT.md`

**Verification gate:**
- Every Phase 3 task is independently evidenced.
- Reference binding validation passes.
- A cold Actor can understand and reproduce the binding design from repository state.
- Phase 4 can begin later without undocumented context-binding assumptions.

---

## Approved execution order

~~~text
P3.01 Binding semantics
   ↓
P3.02 Task anchoring
   ↓
P3.03 Candidate discovery
   ↓
P3.04 Applicability
   ↓
P3.05 Governing context / conflicts
   ↓
P3.06 Relevance / minimum sufficiency
   ↓
P3.07 Bundle + binding trace
   ↓
P3.08 Reachability / omission tests
   ↓
P3.09 Reference binder + fixtures
   ↓
P3.10 Cold-start + Phase 4 readiness
~~~

## Key Phase 3 invariants

1. **Finding is not binding.**
2. **Mandatory context cannot be ranked away.**
3. **Context selection does not create authority.**
4. **The ContextBundle is derived, never canonical Knowledge.**
5. **Binding decisions must be explainable from durable state.**
6. **The same semantic bundle must be usable by interchangeable Actors.**
7. **Context policy guides information exposure, not private reasoning.**
8. **More context is not automatically better.**
9. **Omission is a first-class failure mode.**
10. **Production execution remains Phase 7.**

## Phase closeout

**Phase 3 is COMPLETE.**

All P3.01–P3.10 verification gates pass.

Phase 4 remains PLANNED and has not been decomposed or started.

The next governance gate is Phase 4 decomposition and approval.
