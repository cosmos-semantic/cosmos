# Phase 4 — Design Durable Learning

**Status:** COMPLETE  
**Phase objective:** Define the governed lifecycle by which observations and candidate learning may become durable Knowledge, remain trustworthy over time, become stale, be contradicted, be superseded, or be rejected without turning learning into silent semantic drift.  
**Execution mode:** Lifecycle semantics, evidence/validation policy, authority/ownership rules, reference evaluation, fixtures, and verification. No continuous maintenance jobs, automatic extraction loop, capability enforcement, or production runtime.  
**Approved:** 2026-08-31

This file is the canonical Phase 4 decomposition.

## Central question

> What information is Cosmos allowed to remember as durable Knowledge, why is it trusted, who may change its lifecycle state, and how does it stop governing when it is no longer current?

Reference lifecycle:

~~~text
observation / candidate learning
          ↓
candidate
          ↓
validation evaluation
          ↓
validated
          ↓
activation decision
          ↓
active
          ↓
currency / contradiction evaluation
       ↙      ↘
    stale    superseded
~~~

A candidate may also be rejected or not promoted. Rejection is an evaluation outcome and must not force the candidate into active Knowledge.

## Core principle

Durable learning is governed semantic change.

A new statement does not become durable Knowledge merely because a model generated it.

Durable learning requires provenance, evidence, authority, scope, lifecycle rules, responsible ownership, contradiction/supersession handling, and traceable transition evidence.

## Phase 4 scope boundary

Phase 4 owns:
- exact lifecycle-state semantics;
- legal lifecycle transitions;
- candidate intake requirements;
- validation/evidence classes and policies;
- validation thresholds;
- confidence semantics where used;
- activation requirements;
- ownership/stewardship;
- transition authorization semantics;
- specially governed Knowledge categories;
- staleness/reverification policy;
- contradiction evaluation;
- duplicate/overlap treatment at the policy layer;
- supersession;
- rejection/non-promotion;
- transition evidence and audit requirements;
- reference lifecycle evaluation across the three approved domains.

Phase 4 does not:
- automatically extract candidate learning from every execution — Phase 5;
- continuously scan for stale, duplicate, or contradictory Knowledge — Phase 5;
- schedule reverification jobs or rebuild indexes — Phase 5;
- technically enforce transition permissions — Phase 6;
- implement model routing, queues, orchestration, tools, sandboxes, or production lifecycle services — Phase 7;
- claim real-world learning proof — Phase 8.

## Settled inputs

Phase 4 may rely on:
- Knowledge and lifecycle_state representation;
- authority, provenance, and time;
- Event, Artifact, Actor, Task, Edge;
- core.supports, core.contradicts, core.supersedes, and governance relations;
- ContextBundle and Binding Record;
- Phase 3 applicability/binding semantics;
- Phase 1 invariants and failure modes.

Phase 4 must not silently redefine those structures.

---

## P4.01 — Define lifecycle semantics and legal state transitions

**Status:** COMPLETE — verified by `spec/knowledge-lifecycle/LIFECYCLE-SEMANTICS.md`

**Purpose:** Turn the conceptual lifecycle into an exact governed state machine.

**Required work:**
- define candidate, validated, active, stale, and superseded precisely;
- define rejection/non-promotion;
- define legal and illegal transitions;
- define whether any transitions may skip states;
- define semantic preconditions;
- define transition-failure behavior;
- preserve immutable history.

**Expected artifacts:**
- spec/knowledge-lifecycle/LIFECYCLE-SEMANTICS.md
- consistency update to spec/KNOWLEDGE-LIFECYCLE.md

**Verification gate:**
- every state has one meaning;
- every legal transition has explicit preconditions;
- illegal/silent transitions are detectable;
- supersession never erases historical identity.

---

## P4.02 — Define candidate intake, provenance, and evidence attachment

**Status:** COMPLETE — verified by `spec/knowledge-lifecycle/CANDIDATE-INTAKE.md`

**Purpose:** Define the minimum requirements for information to enter lifecycle evaluation as a Knowledge candidate.

**Required work:**
- define Candidate Intake Record semantics;
- require statement, scope, source, and provenance;
- attach evidence through Artifacts, Events, Knowledge, or external locators;
- distinguish observation, inference, assertion, and proposed durable rule/decision;
- define source-revision requirements;
- define malformed or under-sourced intake failure;
- define duplicate-intake behavior before semantic validation.

**Expected artifact:**
- spec/knowledge-lifecycle/CANDIDATE-INTAKE.md

**Verification gate:**
- no candidate enters validation without traceable origin;
- model generation alone never makes a candidate authoritative;
- external authority remains distinguishable.

---

## P4.03 — Define validation evidence classes and threshold policies

**Status:** COMPLETE — verified by `spec/knowledge-lifecycle/VALIDATION-POLICY.md`

**Purpose:** Define what validated means without assuming every Knowledge class needs the same proof.

**Required work:**
- define evidence classes: authoritative-source observation, deterministic test/verification, human attestation, corroborated evidence, derived analysis, operational observation;
- define validation profiles by Knowledge class;
- define minimum evidence requirements;
- define source freshness/revision requirements;
- define pass, fail, and unresolved results;
- define deterministic versus judgment-based validation.

**Expected artifact:**
- spec/knowledge-lifecycle/VALIDATION-POLICY.md

**Verification gate:**
- validated always refers to a declared evidence policy;
- model confidence cannot self-validate a claim;
- different Knowledge classes may use different validation profiles without changing the core ontology.

---

## P4.04 — Define ownership, transition authority, and specially governed Knowledge

**Status:** COMPLETE — verified by `spec/knowledge-lifecycle/AUTHORITY-AND-OWNERSHIP.md`

**Purpose:** Define semantic authority over lifecycle changes before Phase 6 implements technical enforcement.

**Required work:**
- define Knowledge owner/steward;
- define evidence producer, validator, approver, and owner as distinct roles;
- define transition-authority semantics;
- define Knowledge categories/scopes requiring explicit approval;
- define which transitions may be eligible for autonomous policy decisions;
- preserve external-authority constraints;
- define owner-unavailable behavior.

**Expected artifact:**
- spec/knowledge-lifecycle/AUTHORITY-AND-OWNERSHIP.md

**Verification gate:**
- specially governed Knowledge cannot activate or be superseded without required semantic authority;
- producing evidence does not automatically grant transition authority;
- technical enforcement remains Phase 6.

---

## P4.05 — Define activation, scope, confidence, and governing eligibility

**Status:** COMPLETE — verified by `spec/knowledge-lifecycle/ACTIVATION-AND-SCOPE.md`

**Purpose:** Define when validated Knowledge may become active and eligible to govern future binding.

**Required work:**
- define activation preconditions;
- define scope requirements and partial-scope activation;
- define governing eligibility by Knowledge class;
- define activation effective time;
- define confidence semantics when used;
- prevent missing scope from being interpreted as universal;
- distinguish externally authoritative observations from Cosmos-owned rules/decisions.

**Expected artifact:**
- spec/knowledge-lifecycle/ACTIVATION-AND-SCOPE.md

**Verification gate:**
- validated does not automatically mean active;
- active does not automatically mean global;
- confidence never replaces evidence or authority.

---

## P4.06 — Define staleness, reverification, and currency policy

**Status:** COMPLETE — verified by `spec/knowledge-lifecycle/STALENESS-AND-REVERIFICATION.md`

**Purpose:** Define how Knowledge stops behaving as unquestionably current.

**Required work:**
- define staleness triggers: verification age, source revision, dependency/version change, explicit review, contradictory evidence, domain expiry;
- define stale-after policies by profile;
- define reverification results;
- define stale-to-active recovery;
- define stale Knowledge behavior in context binding;
- define unknown-freshness behavior;
- preserve history.

**Expected artifact:**
- spec/knowledge-lifecycle/STALENESS-AND-REVERIFICATION.md

**Verification gate:**
- staleness is policy-driven and explainable;
- stale Knowledge cannot silently govern as current truth;
- reverification may restore currency without erasing history.

---

## P4.07 — Define contradiction and duplicate/overlap evaluation

**Status:** COMPLETE — verified by `spec/knowledge-lifecycle/CONTRADICTIONS-AND-DUPLICATES.md`

**Purpose:** Govern conflicts, duplicates, and partial overlaps between new and existing Knowledge.

**Required work:**
- define direct, scope, temporal, authority/source, and implementation-versus-policy contradiction categories;
- define duplicate and semantic-overlap categories;
- define contradiction evidence requirements;
- define unresolved-conflict behavior;
- define when activation must be blocked;
- distinguish true conflict from different valid scope/time;
- define consolidation decision semantics without automating cleanup.

**Expected artifact:**
- spec/knowledge-lifecycle/CONTRADICTIONS-AND-DUPLICATES.md

**Verification gate:**
- conflicting current Knowledge cannot be silently resolved by arbitrary model choice;
- scope/time distinctions prevent false contradictions;
- duplicate detection never silently merges canonical identities.

---

## P4.08 — Define supersession, rejection, and lifecycle transition evidence

**Status:** COMPLETE — verified by `spec/knowledge-lifecycle/SUPERSESSION-AND-REJECTION.md` and `TRANSITION-EVIDENCE.md`

**Purpose:** Define replacement or non-promotion while preserving provenance and history.

**Required work:**
- define supersession preconditions;
- define core.supersedes lifecycle meaning;
- define effective-time behavior;
- define full versus partial-scope supersession;
- define rejection/non-promotion;
- distinguish correction from supersession;
- define lifecycle transition Event/evidence requirements;
- define reversal/rollback semantics where appropriate;
- preserve prior identities/history.

**Expected artifacts:**
- spec/knowledge-lifecycle/SUPERSESSION-AND-REJECTION.md
- spec/knowledge-lifecycle/TRANSITION-EVIDENCE.md

**Verification gate:**
- supersession changes governing status without deleting history;
- rejected candidates remain traceable without becoming active Knowledge;
- every lifecycle mutation is auditable to authority, evidence, and reason.

---

## P4.09 — Build a reference lifecycle evaluator and cross-domain learning fixtures

**Status:** COMPLETE — verified by `docs/verification/PHASE-4-LIFECYCLE-VALIDATION.md`

**Purpose:** Prove the lifecycle policy is precise enough to execute deterministically across Personal, Developer, and Company Cosmos without building the Phase 5 maintenance loop.

**Required work:**
- build a storage-neutral reference lifecycle evaluator;
- add cases for validation pass/fail/unresolved, activation, staleness, reverification, contradiction, supersession, approval-required transition, and rejection;
- use all three approved domains;
- verify expected state transitions;
- verify provenance, evidence, authority, and history preservation;
- verify invalid transitions fail explicitly;
- record ambiguities and repair specs before passing.

**Expected artifacts:**
- tools/reference_knowledge_lifecycle.*
- fixtures/*/lifecycle-cases.*
- docs/verification/PHASE-4-LIFECYCLE-VALIDATION.md

**Verification gate:**
- all reference cases pass;
- the same lifecycle framework works across all three domains;
- invalid/approval-required transitions fail explicitly when requirements are absent;
- this remains a reference evaluator, not Phase 5 automation or Phase 7 runtime.

---

## P4.10 — Phase 4 cold-start and Phase 5 readiness closeout

**Status:** COMPLETE — verified by `docs/verification/PHASE-4-CLOSEOUT.md`

**Purpose:** Close Phase 4 only when durable learning is coherent, testable, traceable, and ready for automation.

**Required work:**
- verify P4.01–P4.09 artifacts and evidence;
- verify lifecycle reference cases;
- verify provenance, authority, and history preservation;
- verify contradiction and supersession behavior;
- verify no silent promotion path exists;
- run a cold-start lifecycle walk;
- verify Phase 5 can automate candidate extraction, staleness checks, contradiction scans, duplicate detection, and lifecycle evaluation without redefining Phase 4 policy;
- produce closeout evidence.

**Expected artifact:**
- docs/verification/PHASE-4-CLOSEOUT.md

**Verification gate:**
- every Phase 4 task is independently evidenced;
- reference lifecycle validation passes;
- a cold Actor can reconstruct lifecycle policy from repository state;
- Phase 5 can begin later without undocumented lifecycle assumptions.

---

## Approved execution order

~~~text
P4.01 Lifecycle semantics / transitions
   ↓
P4.02 Candidate intake / provenance
   ↓
P4.03 Validation policy / evidence thresholds
   ↓
P4.04 Authority / ownership
   ↓
P4.05 Activation / scope / confidence
   ↓
P4.06 Staleness / reverification
   ↓
P4.07 Contradictions / duplicates
   ↓
P4.08 Supersession / rejection / transition evidence
   ↓
P4.09 Reference evaluator + fixtures
   ↓
P4.10 Cold-start + Phase 5 readiness
~~~

## Key Phase 4 invariants

1. **Generated is not validated.**
2. **Observed is not automatically authoritative.**
3. **Validated is not automatically active.**
4. **Active is not automatically global.**
5. **Confidence never replaces evidence or authority.**
6. **Governed Knowledge cannot be silently rewritten.**
7. **Contradictions must be represented, not hidden.**
8. **Stale Knowledge must not silently govern as current truth.**
9. **Supersession preserves history.**
10. **Every durable lifecycle transition is traceable.**
11. **Learning policy is separate from maintenance automation.**
12. **Phase 4 governs semantic change; Phase 5 later automates evaluation and maintenance.**

## Phase closeout

**Phase 4 is COMPLETE.**

All P4.01–P4.10 verification gates pass.

Phase 5 remains PLANNED and has not been decomposed or started.

The next governance gate is Phase 5 decomposition and approval.
