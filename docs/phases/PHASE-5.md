# Phase 5 — Build the Maintenance Loop

**Status:** COMPLETE  
**Phase objective:** Define and implement environmental maintenance so Cosmos can continuously convert completed work into governed candidate learning, keep canonical semantic state healthy, rebuild derivative navigation surfaces, and verify that current governing Knowledge still reaches the Tasks that need it.  
**Execution mode:** Maintenance-job semantics, deterministic maintenance ordering, governed mutation planning, reference automation, cross-domain fixtures, and verification. No production model/tool runtime, no technical capability enforcement, and no silent lifecycle-policy invention.  
**Approved:** 2026-09-01

This file is the canonical Phase 5 decomposition.

## Central Phase 5 question

> How does Cosmos keep its world useful, current, connected, and trustworthy as work continues?

The maintenance loop must operationalize the already-settled Phase 3 and Phase 4 policies:

~~~text
new work / new evidence
        ↓
extract candidate learning
        ↓
prepare governed graph updates
        ↓
evaluate lifecycle / currency
        ↓
detect contradictions / duplicates
        ↓
rebuild derivative indexes
        ↓
rerun context-reachability tests
        ↓
record maintenance evidence
~~~

## Core principle

> **Maintenance may apply policy; it may not invent authority.**

Phase 5 may automate discovery, evaluation, rebuilding, and governed update application where existing policy permits.

Phase 5 must not silently:
- promote Knowledge outside Phase 4 lifecycle rules;
- merge canonical identities;
- resolve governing contradictions by model preference;
- rewrite protected Knowledge;
- treat derivative indexes as authority;
- bypass capability/approval requirements that belong to Phase 6/7.

## Phase 5 scope boundary

Phase 5 owns:

- maintenance-job semantics;
- maintenance run identity/state;
- maintenance ordering and dependency rules;
- candidate-learning extraction from completed work/evidence;
- Candidate Intake preparation;
- governed semantic-update planning;
- safe application of maintenance changes allowed by existing policy;
- graph-integrity and low-value/orphan diagnostics;
- staleness/currentness evaluation scheduling semantics;
- contradiction/duplicate candidate-pair generation and evaluation;
- derivative index/map rebuilding;
- rebuildability and source-traceability checks;
- context-reachability regression runs after maintenance changes;
- maintenance evidence/audit records;
- idempotency requirements;
- reference maintenance engine and cross-domain maintenance fixtures.

Phase 5 does **not**:

- redefine Knowledge lifecycle states or transition policy — Phase 4;
- invent new context-binding semantics — Phase 3;
- technically enforce capability or authorization boundaries — Phase 6;
- build the production objective → model → tool/sandbox execution runtime — Phase 7;
- claim final real-world proof — Phase 8;
- make visualization a critical dependency.

## Settled inputs from earlier phases

Phase 5 may rely on:

- ontology and semantic graph contracts from Phase 2;
- ContextBundle, Binding Record, and reachability semantics from Phase 3;
- Candidate Intake, validation, activation, staleness, contradiction, duplicate, supersession, rejection, and transition-evidence policy from Phase 4;
- authority/provenance/time;
- Task, Session, Event, Artifact, Knowledge, Edge, Actor, Capability;
- project invariants and failure modes.

Phase 5 must not silently redefine these.

## Non-critical visualization note

A future graph/second-brain visualization may render Nodes, Edges, provenance, lifecycle state, binding paths, and maintenance effects.

That visualization is useful for observability and communication, but it is **not** a Phase 5 architectural dependency.

Phase 5 may produce derivative graph/index data that such a visualization can consume later.

---

## P5.01 — Define maintenance run semantics, job model, and safety invariants

**Status:** COMPLETE — verified by `spec/maintenance/MAINTENANCE-RUNS.md`

**Purpose:** Define what a maintenance run is before automating any maintenance behavior.

**Required work:**
- define MaintenanceRun logical structure;
- define maintenance job categories;
- define run states and completion evidence;
- define dry-run versus apply semantics;
- define canonical-state versus derived-state ownership;
- define maintenance ordering/dependencies;
- define idempotency requirements;
- define expected-revision/concurrency behavior;
- define failure/partial-run behavior;
- define protected mutation boundary;
- define audit/evidence requirements.

**Expected artifact:**
- `spec/maintenance/MAINTENANCE-RUNS.md`

**Verification gate:**
- every maintenance action belongs to a named job/run;
- dry-run cannot mutate canonical state;
- apply mode cannot bypass lifecycle/authority policy;
- rerunning the same maintenance input is safe/idempotent where declared;
- partial failure is visible and does not masquerade as complete.

---

## P5.02 — Define durable-learning extraction from completed work

**Status:** COMPLETE — verified by `spec/maintenance/LEARNING-EXTRACTION.md`

**Purpose:** Define how completed Tasks, Sessions, Events, Artifacts, Binding Records, and outcomes generate **candidate learning proposals** without automatically creating active Knowledge.

**Required work:**
- define eligible extraction sources;
- define extraction trigger inputs;
- define observation versus inference extraction;
- define candidate statement/scope/source derivation;
- define provenance/evidence attachment;
- define suppression of low-value/transient observations;
- define extraction confidence only as diagnostic;
- define duplicate screening handoff;
- define no-learning outcome;
- define human/model-generated candidate boundaries.

**Expected artifact:**
- `spec/maintenance/LEARNING-EXTRACTION.md`

**Verification gate:**
- completed work can yield zero, one, or many candidate proposals;
- extraction output conforms to Phase 4 Candidate Intake requirements;
- extraction never directly activates Knowledge;
- transient chatter/output is not automatically promoted into durable memory.

---

## P5.03 — Define governed semantic update planning and graph-health maintenance

**Status:** COMPLETE — verified by `spec/maintenance/SEMANTIC-UPDATE-PLANNING.md`

**Purpose:** Turn maintenance findings into explicit, reviewable semantic update plans before canonical state changes.

**Required work:**
- define SemanticUpdatePlan;
- define supported update operations:
  - create candidate Knowledge;
  - attach provenance/evidence;
  - create/remove governed Edge;
  - request lifecycle transition;
  - record Event;
  - refresh external observation;
  - mark derivative surface for rebuild;
- define expected prior revision/state;
- define canonical-owner checks;
- define orphan/broken-reference diagnostics;
- define low-value Edge / graph-sprawl diagnostics;
- define apply versus propose-only operations;
- define rollback evidence for failed application;
- preserve one-authoritative-home rule.

**Expected artifact:**
- `spec/maintenance/SEMANTIC-UPDATE-PLANNING.md`

**Verification gate:**
- maintenance never mutates canonical state without an explicit update plan;
- update plans preserve provenance and authority;
- broken/orphan/low-value structures are diagnosed without destructive guessing;
- protected updates remain proposal-only unless policy already permits application.

---

## P5.04 — Define staleness and reverification maintenance jobs

**Status:** COMPLETE — verified by `spec/maintenance/CURRENCY-MAINTENANCE.md`

**Purpose:** Operationalize Phase 4 currency policy into repeatable maintenance checks.

**Required work:**
- define how Knowledge is selected for currency evaluation;
- define schedule/trigger descriptors without choosing production scheduler technology;
- define verification-age checks;
- define external-source revision checks;
- define dependency/version checks;
- define domain-expiry checks;
- define owner-review flags;
- define stale recommendation/application rules;
- define reverification job inputs/results;
- define unavailable-source behavior;
- define batch and incremental-check semantics.

**Expected artifact:**
- `spec/maintenance/CURRENCY-MAINTENANCE.md`

**Verification gate:**
- every stale/reverification result traces to a Phase 4 CurrencyPolicy;
- unavailable freshness does not become assumed currentness;
- deterministic stale transitions may be proposed/applied only where Phase 4 policy permits;
- scheduling mechanics remain implementation-neutral.

---

## P5.05 — Define contradiction, duplicate, and overlap maintenance scans

**Status:** COMPLETE — verified by `spec/maintenance/CONTRADICTION-DUPLICATE-SCANS.md`

**Purpose:** Operationalize Phase 4 contradiction/duplicate policy without silently resolving or merging semantic state.

**Required work:**
- define candidate-pair generation strategies;
- define scope/time/authority prefilters;
- define exact-duplicate detection;
- define probable-duplicate / overlap detection;
- define contradiction detection inputs;
- define implementation-versus-policy discrepancy detection;
- define unresolved-review queues;
- define safe auto-dismiss cases;
- define no-auto-merge/no-auto-resolution boundary;
- define evidence emitted for each finding.

**Expected artifact:**
- `spec/maintenance/CONTRADICTION-DUPLICATE-SCANS.md`

**Verification gate:**
- scans can find relevant candidate pairs without comparing the entire graph blindly;
- scope/time protections reduce false conflicts;
- confirmed findings remain governed Phase 4 decisions;
- no canonical identity is silently merged or deleted.

---

## P5.06 — Define derivative index, map, and navigation rebuilding

**Status:** COMPLETE — verified by `spec/maintenance/DERIVED-INDEXES.md`

**Purpose:** Keep navigation fast and inspectable without allowing generated surfaces to become canonical authority.

**Required work:**
- define derivative index classes;
- define rebuild inputs and source revisions;
- define deterministic rebuild requirements;
- define source-to-index traceability;
- define stale-index detection;
- define invalidation triggers;
- define full rebuild versus incremental rebuild;
- define generated graph/navigation maps;
- define edit prohibition on generated authority surfaces;
- define parity/rebuildability verification.

**Expected artifact:**
- `spec/maintenance/DERIVED-INDEXES.md`

**Verification gate:**
- every derivative entry traces to canonical source state;
- deleting/rebuilding an index loses no canonical Knowledge;
- stale derivative state is detectable;
- generated maps remain rebuildable and non-authoritative.

---

## P5.07 — Define context-reachability regression maintenance

**Status:** COMPLETE — verified by `spec/maintenance/REACHABILITY-REGRESSION.md`

**Purpose:** Ensure maintenance changes do not make governing Knowledge disappear from Tasks that require it.

**Required work:**
- define reachability test-bank ownership;
- define triggers after lifecycle/graph updates;
- define selective rerun based on changed Nodes/Edges/scopes;
- define mandatory-governor regression tests;
- define must-not-bind regression tests;
- define baseline comparison;
- define newly-unreachable / newly-overbound diagnostics;
- define failure severity;
- define maintenance gating behavior;
- define evidence linking a regression to the maintenance run that caused it.

**Expected artifact:**
- `spec/maintenance/REACHABILITY-REGRESSION.md`

**Verification gate:**
- a maintenance update that breaks mandatory context reachability is detectable before being considered healthy;
- regression diagnostics identify the changed semantic path;
- selective reruns are possible without always testing every Task;
- Phase 3 binding semantics remain unchanged.

---

## P5.08 — Define the deterministic maintenance cycle and maintenance evidence

**Status:** COMPLETE — verified by `spec/maintenance/MAINTENANCE-CYCLE.md` and `MAINTENANCE-EVIDENCE.md`

**Purpose:** Compose the individual maintenance jobs into one coherent, repeatable environmental-maintenance loop.

**Required work:**
- define canonical job order and dependencies;
- define which jobs may run independently;
- define incremental versus full maintenance cycles;
- define dry-run cycle;
- define apply cycle;
- define failure containment;
- define retry eligibility at the semantic level;
- define checkpoints/resume markers;
- define maintenance summary;
- define maintenance Event/evidence output;
- define changed-state set passed to subsequent jobs;
- define post-maintenance health status.

**Expected artifacts:**
- `spec/maintenance/MAINTENANCE-CYCLE.md`
- `spec/maintenance/MAINTENANCE-EVIDENCE.md`

**Verification gate:**
- the same input state + policy produces an explainable maintenance plan/result;
- dependency order prevents indexes/reachability tests from running against uncommitted semantic state;
- partial failure is resumable/inspectable;
- semantic retry rules do not pretend to be Phase 7 infrastructure.

---

## P5.09 — Build a reference maintenance engine and cross-domain maintenance fixtures

**Status:** COMPLETE — verified by `docs/verification/PHASE-5-MAINTENANCE-VALIDATION.md`

**Purpose:** Prove the full Phase 5 loop executes safely across Personal, Developer, and Company Cosmos.

**Required work:**
- build a storage-neutral reference maintenance engine;
- implement dry-run and controlled in-memory/apply simulation;
- add cross-domain maintenance cases covering:
  - candidate extraction;
  - no-learning outcome;
  - evidence/provenance attachment;
  - governed graph update planning;
  - stale detection;
  - reverification result;
  - contradiction finding;
  - duplicate/overlap finding;
  - derivative index rebuild;
  - reachability regression pass/fail;
  - idempotent rerun;
  - protected mutation remaining unapplied;
- reuse Phase 3 binder and Phase 4 lifecycle evaluator where appropriate;
- verify ontology remains valid;
- record actual CI metrics and ambiguities;
- repair specifications before task completion.

**Expected artifacts:**
- `tools/reference_maintenance.py`
- `fixtures/*/maintenance-cases.json`
- `.github/workflows/maintenance-validation.yml`
- `docs/verification/PHASE-5-MAINTENANCE-VALIDATION.md`

**Verification gate:**
- all approved maintenance cases pass;
- same maintenance framework works across all three domains;
- no unauthorized/protected canonical mutation occurs;
- derivative outputs remain non-authoritative;
- reachability regressions are detected;
- repeat runs are idempotent under the reference policy.

---

## P5.10 — Phase 5 cold-start and Phase 6 readiness closeout

**Status:** COMPLETE — verified by `docs/verification/PHASE-5-CLOSEOUT.md`

**Purpose:** Close Phase 5 only when Cosmos can maintain its semantic environment safely and the remaining authority/enforcement boundary is clear for Phase 6.

**Required work:**
- verify P5.01–P5.09 artifacts/evidence;
- verify reference maintenance CI;
- verify no silent lifecycle-policy invention;
- verify provenance/authority preservation;
- verify derivative rebuildability;
- verify contradiction/duplicate findings remain governed;
- verify reachability regressions are caught;
- verify idempotent repeat maintenance;
- run a cold-start maintenance walk;
- create canonical maintenance navigation;
- verify Phase 6 can enforce the semantic authority already represented by Phases 2–5 without redefining maintenance;
- produce closeout evidence.

**Expected artifact:**
- `docs/verification/PHASE-5-CLOSEOUT.md`

**Verification gate:**
- every Phase 5 task is independently evidenced;
- reference maintenance validation passes;
- a cold Actor can reconstruct and run the maintenance design from repository state;
- Phase 6 can begin without undocumented maintenance or authority assumptions.

---

## Approved execution order

~~~text
P5.01 Maintenance run / job semantics
   ↓
P5.02 Learning extraction
   ↓
P5.03 Semantic update planning / graph health
   ↓
P5.04 Currency / reverification maintenance
   ↓
P5.05 Contradiction / duplicate scans
   ↓
P5.06 Derivative indexes / maps
   ↓
P5.07 Reachability regression
   ↓
P5.08 Deterministic maintenance cycle
   ↓
P5.09 Reference engine + cross-domain fixtures
   ↓
P5.10 Cold-start + Phase 6 readiness
~~~

## Key Phase 5 invariants

1. **Maintenance applies policy; it does not invent policy.**
2. **Extraction produces candidates, not automatic truth.**
3. **Every canonical mutation has an explicit update plan.**
4. **Protected mutations remain protected.**
5. **Derived indexes/maps never become authority.**
6. **Contradiction detection is not contradiction resolution.**
7. **Duplicate detection is not identity merging.**
8. **Staleness checks use Phase 4 currency policy.**
9. **Maintenance must preserve provenance and history.**
10. **Reachability regressions are first-class maintenance failures.**
11. **Maintenance runs are evidence-backed and idempotent where declared.**
12. **Production capability enforcement remains Phase 6; production execution runtime remains Phase 7.**

## Phase closeout

**Phase 5 is COMPLETE.**

All P5.01–P5.10 verification gates pass.

Phase 6 remains PLANNED and has not been decomposed or started.

The next governance gate is Phase 6 decomposition and approval.
