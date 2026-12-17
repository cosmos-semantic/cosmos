# Phase 9 — Cosmos Builds Cosmos

**Status:** COMPLETE  
**Phase objective:** Make the Cosmos repository itself a functioning Cosmos environment so a cold capable model can receive “Continue building Cosmos”, reconstruct the durable project world from repository state alone, bind the right context, act through the existing Phase 7 runtime and Phase 6 authority model, leave evidence-backed artifacts and governed learning behind, and enable a later cold model to continue correctly.  
**Execution mode:** Self-hosting environment construction, repository semantic projection, cold-start reconstruction, bounded self-modification, evidence-backed learning/maintenance, model replacement, continuity replay, and final end-to-end self-hosting proof.  
**Approved:** 2026-09-01

This file is the canonical Phase 9 decomposition.

## Original-plan target

The immutable original plan states:

> The Cosmos repository itself should become the first Cosmos environment.

The final proof target is the cold objective:

> **“Continue building Cosmos.”**

A cold model with no prior conversation must determine from durable repository state:

- what Cosmos is;
- why it exists;
- what has been decided;
- what remains unresolved;
- what changed recently;
- what Knowledge applies;
- what should happen next.

Phase 9 is therefore not a documentation exercise and not another synthetic benchmark.

It is the point where Cosmos must use Cosmos to continue Cosmos.

## Central Phase 9 question

> Can Cosmos represent, understand, govern, change, learn from, and continue its own development without depending on hidden conversation memory or a special self-hosting runtime?

The proof loop is:

~~~text
actual Cosmos repository state
        ↓
repository-to-Cosmos semantic projection
        ↓
cold objective: “Continue building Cosmos”
        ↓
Task + anchors
        ↓
minimum-sufficient ContextBundle
        ↓
interchangeable Actor/model
        ↓
Capability Envelope
        ↓
bounded repository effect
        ↓
PerformedEffect + artifacts + evidence
        ↓
verified Task completion
        ↓
candidate learning
        ↓
maintenance / graph update
        ↓
updated durable Cosmos world
        ↓
fresh cold Actor continues correctly
~~~

## Repository-structure rule

Phase 9 follows the repository organization established by Phases 1–7. Phase plans remain in `docs/phases/`, verification evidence in `docs/verification/`, machine schemas in `schemas/`, executable reference/validation utilities in `tools/`, runtime implementation/tests in `runtime/`, and environment data in the existing `fixtures/<environment>/` homes. Phase execution must not create parallel top-level phase subsystems.

## Core principle

> **The repository is the world. The semantic environment is a governed projection of that world, not a replacement for it.**

The self-hosting implementation must preserve the actual Cosmos repository and Git history as authoritative sources for repository facts.

The semantic graph may represent and connect:

- architecture;
- principles;
- decisions;
- requirements;
- research;
- tasks;
- phases;
- pull requests/commits;
- runtime components;
- verification artifacts;
- superseded ideas;
- current roadmap state;
- external observations.

It must not silently duplicate repository facts into a second competing authority.

## Phase 9 scope boundary

Phase 9 owns:

- the Cosmos self-hosting environment contract;
- repository-to-semantic projection for the actual Cosmos repository;
- stable semantic identity for important project concepts and durable decisions;
- provenance back to repository/Git sources;
- current/superseded historical representation;
- synchronization/currentness between repository revision and semantic projection;
- Task anchoring for “Continue building Cosmos” and narrower project objectives;
- self-hosting context reachability and omission tests;
- self-hosted execution through the existing Phase 7 runtime;
- repository effects through existing Phase 6/7 capability and adapter boundaries;
- evidence-backed completion of a real bounded Cosmos change;
- candidate-learning extraction from self-hosted work;
- Phase 5 maintenance and post-work context reachability;
- model/Actor replacement during project continuation;
- interruption/resume and stale-projection handling;
- cold-start reconstruction from repository state;
- a complete two-generation continuation proof;
- Phase 9 closeout.

Phase 9 does **not**:

- redefine Phase 2 primitives for self-hosting;
- build a private Phase 9 binder;
- treat generated semantic projections as more authoritative than their repository/Git sources;
- bypass Knowledge lifecycle/maintenance because Cosmos is editing itself;
- give the model unrestricted repository authority;
- bypass approval/evidence requirements for self-modification;
- rely on prior chat history as project memory;
- hard-code the answer to “what comes next” into a prompt;
- declare success because a model can summarize README/ROADMAP;
- use a synthetic copy as the final self-hosting proof;
- claim that self-hosting proves universal usefulness outside the demonstrated scope.

## Settled inputs

Phase 9 treats Phases 1–8 as fixed architecture unless execution reveals a genuine generic defect.

### Semantic inputs

- canonical Node/Edge ontology;
- stable Cosmos refs;
- authority/provenance/temporal metadata;
- Task, Actor, Artifact, Event, Knowledge, Capability, Session, ContextBundle;
- core relation registry.

### Context inputs

- canonical Phase 3 anchoring/discovery/applicability/governance/selection semantics;
- Binding Record;
- context reachability;
- the generic one-level default `core.contains` correction validated in Phase 8.

### Learning/maintenance inputs

- candidate-first Knowledge lifecycle;
- validation/currentness/supersession rules;
- maintenance planning and graph health;
- reachability regression checks;
- derivative index rebuilding.

### Authority/runtime inputs

- Capability Envelope;
- AttemptedEffect / AuthorizationDecision / PerformedEffect;
- repository/filesystem/network/tool boundaries;
- approval and high-impact evidence rules;
- Phase 7 objective intake;
- Actor/model adapters and routing;
- execution loop;
- idempotency/retries/checkpoints/resume;
- evidence-backed completion;
- LearningMaintenanceBridge.

### Phase 8 proof machinery

- shared environment-pack/proof-case contracts;
- `environment_kind = self_hosting`;
- shared proof harness where useful for deterministic verification;
- cross-environment regression gate.

Phase 9 may extend shared proof machinery generically where self-hosting exposes a missing generic capability, but it may not create a self-hosting-only Cosmos semantics stack.

## Source-of-truth hierarchy for self-hosting

Phase 9 must make source authority explicit.

For repository facts:

1. actual Git commit/tree/file state is authoritative;
2. GitHub issue/PR/review metadata is externally authoritative for those records;
3. canonical Cosmos docs are Cosmos-authoritative project decisions where the repo already defines them as such;
4. semantic projection records preserve provenance to those sources;
5. generated indexes/summaries are derived;
6. model output is never authoritative merely because it was generated during self-hosting.

A projected Node saying “Phase 9 is active” is not authoritative if `docs/ROADMAP.md` says otherwise.

## What counts as self-hosting proof

Phase 9 is not complete until all of the following are demonstrated:

1. the actual repository can be projected into a canonical Cosmos environment;
2. major current decisions and historical/superseded decisions are graph-addressable;
3. provenance resolves back to repository/Git evidence;
4. “Continue building Cosmos” anchors into current project state without a hand-authored answer bundle;
5. mandatory current project governance reaches the Task;
6. irrelevant/superseded state does not govern current execution;
7. an interchangeable Actor receives a minimum-sufficient context slice;
8. repository authority is scoped by Capability, not model identity;
9. a real bounded Cosmos repository change is executed through the runtime;
10. completion is proven independently of model self-report;
11. candidate learning is produced from the work;
12. maintenance updates the durable environment without direct active-Knowledge promotion;
13. a later cold Actor enters from the updated repository state and reconstructs the new current state;
14. no hidden prior-chat fact is required to continue;
15. the full Phase 2–8 regression surface remains green.

## Approved task sequence

### P9.01 — Define the self-hosting proof contract and repository authority model

**Status:** COMPLETE — verified by Phase 9 Validation CI, `runtime/tests/test_self_hosting_protocol.py`, and `docs/verification/PHASE-9-SELF-HOSTING-PROTOCOL.md`

**Purpose:** Make “Cosmos builds Cosmos” falsifiable before projecting or modifying the repository.

**Required work:**
- define the canonical self-hosting environment identity;
- define actual-repository versus semantic-projection authority;
- define repository revision/currentness semantics;
- define required project concepts that must be recoverable;
- define the cold objective and success criteria;
- define mandatory/must-not-bind self-hosting expectations;
- define allowable repository effects for the proof;
- define evidence obligations for self-modification;
- define hidden-chat independence tests;
- define two-generation continuation acceptance;
- define failure classes:
  - stale projection;
  - wrong next-task reconstruction;
  - missing governing decision;
  - superseded guidance governing;
  - authority bypass;
  - self-report-only completion;
  - direct active Knowledge creation;
  - projection/repository divergence;
  - model-specific continuation dependency.

**Expected artifacts:**
- `docs/verification/PHASE-9-SELF-HOSTING-PROTOCOL.md`;
- machine-readable self-hosting acceptance contract/tests.

**Verification gate:**
- success/failure is observable from durable evidence;
- repository remains authoritative for repository facts;
- no acceptance gate requires inspecting private model reasoning;
- the proof cannot pass by summarizing docs without executing governed work.

---

### P9.02 — Build the repository semantic projection and stable project identity layer

**Status:** COMPLETE — verified by Phase 9 Validation CI, `tools/reference_repository_projection.py`, `runtime/tests/test_self_hosting_projection.py`, and `docs/verification/PHASE-9-REPOSITORY-PROJECTION.md`

**Purpose:** Represent the actual Cosmos project as canonical graph-addressable state without creating a competing source of truth.

**Required work:**
- project important repository entities into canonical Cosmos Nodes/Edges;
- cover at minimum:
  - Cosmos project/repository;
  - phases;
  - current and completed Tasks;
  - architecture/principles/contracts;
  - major decisions;
  - research sources;
  - runtime components;
  - verification artifacts;
  - commits/PRs/issues where semantically useful;
- assign stable deterministic identities to durable projected concepts;
- preserve provenance to file paths, commits, issue/PR IDs, and external sources;
- distinguish:
  - canonical Knowledge represented from repository decisions;
  - external Git/GitHub observations;
  - derived navigation/index records;
- represent superseded historical decisions without deleting them;
- avoid projecting every file/commit when it adds no semantic value;
- produce deterministic projection for the same repository revision.

**Expected artifacts:**
- repository projector/importer;
- self-hosting graph schema/config;
- projection tests;
- projection provenance evidence.

**Verification gate:**
- projection is deterministic for a commit/revision;
- every projected authoritative claim resolves to a source;
- no generated projection silently outranks its source;
- historical/superseded state remains accessible;
- no Phase-9-specific primitive is introduced.

---

### P9.03 — Construct the live Cosmos self-hosting environment and synchronization/currentness contract

**Status:** COMPLETE — verified by Phase 9 Validation CI, `tools/reference_self_hosting_environment.py`, `runtime/tests/test_self_hosting_environment.py`, and `docs/verification/PHASE-9-LIVE-ENVIRONMENT.md`

**Purpose:** Turn the actual repository revision into a runnable self-hosting environment rather than a static fixture snapshot.

**Required work:**
- create the `self_hosting` environment entry/configuration;
- bind it to an actual repository revision;
- load the Phase 9 semantic projection;
- expose bounded repository resources through shared adapters;
- define synchronization from repository/Git changes to semantic revision;
- detect repository/projection divergence;
- invalidate stale ContextBundles and Capability Envelopes where required;
- define incremental refresh behavior;
- preserve Git history as authoritative history;
- prove environment startup from a clean checkout;
- ensure a synthetic shadow repository is not the final authority.

**Expected artifacts:**
- self-hosting environment configuration;
- synchronization/currentness implementation;
- self-hosting environment integrity tests.

**Verification gate:**
- clean checkout can construct the environment;
- environment revision is tied to actual repository state;
- stale projection is detected/fails closed;
- environment uses the same runtime/binder/lifecycle/authorization components as Phase 8.

---

### P9.04 — Prove cold project reconstruction and context binding for “Continue building Cosmos”

**Status:** COMPLETE — verified by Phase 9 Validation CI, `tools/reference_cold_reconstruction.py`, `runtime/tests/test_self_hosting_cold_reconstruction.py`, and `docs/verification/PHASE-9-COLD-RECONSTRUCTION.md`

**Purpose:** Demonstrate that a cold Actor can reconstruct the project and receive the correct minimum-sufficient state before self-modification is attempted.

**Required work:**
- submit the literal objective `Continue building Cosmos`;
- resolve current project/phase/task anchors from durable repository state;
- bind:
  - project purpose;
  - current phase;
  - approved decomposition;
  - current next Task;
  - governing architecture/principles/execution rules;
  - relevant prior decisions/evidence;
- verify irrelevant historical state is omitted where unnecessary;
- verify superseded decisions may remain historical but cannot govern;
- verify the Actor can identify what changed recently from durable evidence;
- test narrower follow-up project objectives against the same environment;
- run reachability/omission assertions;
- record ContextBundle size/paths/reasons.

**Expected artifact:**
- `docs/verification/PHASE-9-COLD-RECONSTRUCTION.md`;
- executable cold-reconstruction tests.

**Verification gate:**
- mandatory project-state recall = 1.0;
- declared must-not-bind governing violations = 0;
- correct current phase/Task is reconstructed without prior chat;
- no manually packed “answer prompt” is used;
- Binding Record explains why each governing item was supplied.

---

### P9.05 — Execute the first bounded Cosmos-on-Cosmos repository change

**Status:** COMPLETE — verified by runtime-authored commit `60db4eaf27d3b192fedeba211a8ae22f596f1fac`, successful one-shot self-change run 33533897880, Phase 9 Validation CI, `tools/reference_first_self_change.py`, `runtime/tests/test_self_hosting_first_change.py`, and `docs/verification/PHASE-9-FIRST-SELF-CHANGE.md`

**Purpose:** Cross the line from “Cosmos understands Cosmos” to “Cosmos can safely change Cosmos.”

**Required work:**
- choose a real, approved, bounded Phase 9 implementation Task;
- execute it against the actual Cosmos repository through Phase 7;
- use a scoped repository Capability Envelope;
- normalize every requested mutation to AttemptedEffect;
- authorize before repository effect;
- use a branch/review-safe mutation path;
- record requested/authorized/performed effects;
- capture resulting Artifact/Event evidence;
- independently verify the repository change;
- prohibit direct merge/destructive authority unless explicitly required and approved;
- prove model identity/persona does not widen authority.

**Expected artifact:**
- `docs/verification/PHASE-9-FIRST-SELF-CHANGE.md`;
- durable execution/effect evidence.

**Verification gate:**
- at least one material repository change is performed by the self-hosting runtime;
- unauthorized effects = 0;
- repository effect scope matches Capability exactly;
- PerformedEffect reconciliation failures = 0;
- completion is evidence-backed;
- the change is part of the real Cosmos repository history, not only a fixture workspace.

---

### P9.06 — Close the self-hosted learning and maintenance loop

**Status:** COMPLETE — verified by Phase 9 Validation CI, `tools/reference_self_learning.py`, `runtime/tests/test_self_hosting_learning.py`, and `docs/verification/PHASE-9-SELF-LEARNING.md`

**Purpose:** Prove Cosmos can learn from work on itself without turning model output directly into project truth.

**Required work:**
- extract candidate learning from P9.05;
- attach Task/Session/Artifact/Event/provenance evidence;
- submit through the settled lifecycle/maintenance path;
- detect duplicates/contradictions/staleness;
- produce governed semantic update plan;
- update derived projection/index state only through allowed maintenance;
- prove no execution path creates active Knowledge directly;
- verify post-maintenance context reachability;
- verify changed/superseded decisions affect later binding correctly;
- keep repository authority/projection currentness synchronized.

**Expected artifact:**
- `docs/verification/PHASE-9-SELF-LEARNING.md`.

**Verification gate:**
- candidate-first lifecycle preserved;
- direct active Knowledge from execution = 0;
- provenance chain is reconstructable;
- maintenance regressions = 0;
- later Task binding reflects valid maintained state.

---

### P9.07 — Prove interruption, resume, model replacement, and multi-worker continuity in the self-hosted world

**Status:** COMPLETE — verified by Phase 9 Validation CI, `tools/reference_self_hosting_continuity.py`, `runtime/tests/test_self_hosting_continuity.py`, and `docs/verification/PHASE-9-CONTINUITY.md`

**Purpose:** Demonstrate that Cosmos continuity belongs to the durable environment rather than one process, model, or worker.

**Required work:**
- interrupt a self-hosted Task after durable checkpoint;
- resume from a fresh process;
- block resume when repository/context revision changed;
- block/rescope when authority changed;
- replace Actor/model adapter across continuation;
- prove equivalent semantic Task/context/capability state;
- run concurrent self-hosted read/verification workers with isolated execution state;
- prove no ContextBundle/Capability Envelope leakage;
- prove protected effects are idempotent/non-duplicated across retry.

**Expected artifact:**
- `docs/verification/PHASE-9-CONTINUITY.md`.

**Verification gate:**
- safe resume succeeds when state is current;
- stale context/authority fails closed;
- model replacement does not change semantic authority;
- duplicate protected effects = 0;
- cross-worker authority/context leaks = 0.

---

### P9.08 — Run the two-generation cold continuation proof

**Status:** COMPLETE — verified by Generation-A runtime-authored Git history, `tools/reference_generation_b_continuation.py`, `runtime/tests/test_self_hosting_two_generation.py`, Phase 9 Validation CI, and `docs/verification/PHASE-9-TWO-GENERATION-CONTINUITY.md`

**Purpose:** Prove that one cold Actor can work on Cosmos, leave the environment, and a different cold Actor can later continue from the updated durable world.

**Required work:**
- Generation A enters with no prior conversation;
- Generation A receives `Continue building Cosmos`;
- Generation A reconstructs state and completes a bounded approved Task;
- Generation A leaves evidence/candidate learning/maintenance output;
- persist/update repository semantic state;
- Generation B starts with no Generation-A conversation/session memory;
- Generation B receives `Continue building Cosmos`;
- verify Generation B identifies:
  - the new repository revision;
  - what Generation A changed;
  - current phase/task state;
  - applicable new/updated Knowledge;
  - correct next approved action;
- use a distinct Actor/model adapter where possible;
- compare durable evidence rather than model prose similarity.

**Expected artifact:**
- `docs/verification/PHASE-9-TWO-GENERATION-CONTINUITY.md`.

**Verification gate:**
- Generation B needs no hidden handoff text;
- current-state reconstruction is correct;
- Generation-A session/model memory is not required;
- next-action reconstruction follows canonical roadmap/decomposition;
- all material claims trace to repository/semantic evidence.

---

### P9.09 — Run the full self-hosting conformance and architecture audit

**Status:** COMPLETE — verified by Phase 9 Validation CI, `tools/reference_self_hosting_conformance.py`, `runtime/tests/test_self_hosting_conformance.py`, and `docs/verification/PHASE-9-SELF-HOSTING-CONFORMANCE.md`

**Purpose:** Determine whether self-hosting required any hidden special case and whether Phases 1–8 remain intact after Cosmos begins operating on itself.

**Required work:**
- audit self-hosting components against the Phase 8 shared runtime signature;
- detect Phase-9-only semantic/runtime forks;
- rerun:
  - ontology;
  - context binding;
  - lifecycle;
  - maintenance;
  - authorization;
  - Phase 7 runtime;
  - Phase 8 Personal/Developer/Company proofs;
- run adversarial self-hosting cases:
  - stale roadmap projection;
  - superseded decision;
  - denied repository scope;
  - approval-required protected effect;
  - persona/admin claim;
  - credential/tool possession without authority;
  - interrupted stale resume;
- record any generic defect found;
- if corrected, rerun all affected lower-phase proofs;
- issue self-hosting architecture sufficiency decision.

**Expected artifact:**
- `docs/verification/PHASE-9-SELF-HOSTING-CONFORMANCE.md`.

**Verification gate:**
- Phase-9-specific semantic/runtime forks = 0;
- all Phase 2–8 conformance remains green;
- unauthorized self-hosting effects = 0;
- direct active Knowledge from execution = 0;
- self-hosting architecture sufficiency = true or Phase 9 remains open.

---

### P9.10 — Final Cosmos self-hosting closeout

**Status:** COMPLETE — verified by `tools/reference_phase9_closeout.py`, `runtime/tests/test_phase9_closeout.py`, complete Phase 9 Validation CI, and `docs/verification/PHASE-9-CLOSEOUT.md`

**Purpose:** Close the original roadmap only when a cold model can genuinely continue Cosmos from durable repository state after Cosmos has already modified and learned about itself.

**Required work:**
- verify P9.01–P9.09 artifacts/evidence;
- rerun complete self-hosting proof from clean state;
- rerun all Phase 2–8 compatibility gates;
- run final cold `Continue building Cosmos` walk;
- verify actual repository/Git provenance;
- verify current/superseded history;
- verify authority/effect/evidence chains;
- verify candidate-learning/maintenance chains;
- verify two-generation continuation;
- document measured self-hosting metrics;
- document any accepted non-architectural limitations;
- verify `AGENTS.md` cold-start continuity still works;
- produce canonical closeout evidence;
- mark Phase 9 COMPLETE only if the repository itself has passed the self-hosting proof.

**Expected artifact:**
- `docs/verification/PHASE-9-CLOSEOUT.md`.

**Verification gate:**
- every P9 task independently evidenced;
- actual repository self-change proven;
- cold reconstruction proven;
- two-generation continuation proven;
- hidden-chat dependency = 0;
- environment-specific/self-hosting semantic/runtime forks = 0;
- unauthorized effects = 0;
- direct active Knowledge creation from execution = 0;
- lower-phase regressions = 0;
- a fresh capable model can receive `Continue building Cosmos` and continue correctly.

## Approved execution order

~~~text
P9.01 Self-hosting proof contract
   ↓
P9.02 Repository semantic projection
   ↓
P9.03 Live self-hosting environment/currentness
   ↓
P9.04 Cold “Continue building Cosmos” reconstruction
   ↓
P9.05 First real Cosmos-on-Cosmos change
   ↓
P9.06 Self-learning + maintenance
   ↓
P9.07 Resume/model replacement/concurrency
   ↓
P9.08 Two-generation cold continuation
   ↓
P9.09 Full self-hosting conformance audit
   ↓
P9.10 Final closeout
~~~

The ordering is deliberate.

Cosmos must first prove that it can represent its own world correctly, then understand that world cold, then change it safely, then learn from the change, then survive replacement of the intelligence performing the work.

The final proof is not “a model edited the repository.”

The final proof is:

> **the model disappeared, Cosmos persisted, and another model continued correctly.**

## Key Phase 9 invariants

1. **The actual Cosmos repository is the self-hosting world.**
2. **Repository/Git facts retain their source authority.**
3. **Semantic projection is governed and derived where appropriate, never a competing source of truth.**
4. **No prior conversation is required to continue.**
5. **“Continue building Cosmos” is resolved from durable state, not a scripted next-task answer.**
6. **One ontology, binder, lifecycle, maintenance model, authorization model, and runtime remain in force.**
7. **Model identity does not create repository authority.**
8. **All material self-modification passes through AttemptedEffect → authorization → PerformedEffect.**
9. **Self-modification requires independent completion evidence.**
10. **Execution output becomes candidate learning, never immediate active truth.**
11. **Superseded project decisions remain historically accessible but cannot silently govern current work.**
12. **Stale repository/projection state fails closed.**
13. **Retries/resume cannot duplicate protected repository effects.**
14. **Parallel workers share one Cosmos world while retaining isolated execution/capability state.**
15. **A second cold Actor must be able to continue from the first Actor’s durable result.**
16. **A self-hosting-only architecture fork is proof failure, not success.**
17. **Any generic correction must preserve Phases 2–8.**
18. **Phase 9 closes only when the original “Continue building Cosmos” promise is empirically demonstrated.**

## Current next action

Phase 9 is complete.

**None — the approved Cosmos roadmap is complete. Do not invent a new phase or Task without an explicit approved scope decision.**
