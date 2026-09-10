# Cosmos Failure Modes

**Task:** P1.05 — Harden invariants and define failure modes  
**Parent phase:** Phase 1 — Establish the Architecture  
**Status:** Phase 1 architectural risk catalogue

## Purpose

Cosmos must make architectural failure visible before implementation choices hide it.

A failure mode in this catalogue includes:

- the promise being violated;
- observable symptoms;
- a detection principle;
- the architecture-level mitigation principle.

This file does not select implementation technology.

## Catalogue

### FM-01 — Session-memory dependency

**Failure:** Critical state exists only in a current model/session.

**Symptoms:**
- a replacement model cannot explain current state;
- work resumes only after a human pastes old chat;
- decisions disappear when a context window ends.

**Detectable in principle:** perform a cold-start continuity test with prior conversational context withheld.

**Mitigation principle:** promote required continuity state into the durable environment and route new actors to it.

**Related invariants:** I-01, I-10, G-01.

---

### FM-02 — Context bloat

**Failure:** Tasks receive excessive irrelevant context.

**Symptoms:**
- context bundles approach entire-repository size;
- actors repeatedly read unrelated domains;
- governing rules are buried in large payloads;
- token cost grows with environment size rather than task scope.

**Detectable in principle:** inspect context-bundle composition, relevance, size, and source paths for representative tasks.

**Mitigation principle:** progressive routing and minimum-sufficient context binding.

**Related invariants:** I-03.

---

### FM-03 — Missing governing context

**Failure:** Relevant policy, decision, constraint, or knowledge exists but does not reach the task when required.

**Symptoms:**
- correct rule is discoverable after failure but absent from task context;
- two actors perform the same task differently because one missed a governing source;
- violations occur despite relevant knowledge existing.

**Detectable in principle:** context-reachability tests from task to governing knowledge.

**Mitigation principle:** distinguish discovery from applicability and binding; make governing paths testable.

**Related invariants:** I-04.

---

### FM-04 — Stale knowledge

**Failure:** Outdated information remains active as if current.

**Symptoms:**
- superseded rules continue governing work;
- older API/process assumptions remain active;
- last verification age exceeds domain expectations.

**Detectable in principle:** lifecycle/status and verification-age checks, plus comparison with authoritative sources.

**Mitigation principle:** explicit knowledge lifecycle, verification metadata, and supersession relationships.

**Related invariants:** I-06, I-07.

---

### FM-05 — Contradictory knowledge

**Failure:** Multiple active claims or rules conflict without the conflict being represented.

**Symptoms:**
- different traversals yield incompatible instructions;
- actors choose arbitrarily between two active rules;
- the same subject has conflicting current-state assertions.

**Detectable in principle:** semantic contradiction checks over overlapping scope/authority.

**Mitigation principle:** represent contradictions explicitly, determine authority/scope, and resolve or preserve them as governed unresolved state.

**Related invariants:** I-05, I-07.

---

### FM-06 — Duplicate authority

**Failure:** The same durable fact or rule has multiple competing canonical homes.

**Symptoms:**
- updates require synchronized edits;
- copies diverge;
- actors cannot determine which record governs.

**Detectable in principle:** canonical-source and duplicate-content/meaning audits.

**Mitigation principle:** one authoritative home; references and relationships from other locations.

**Related invariants:** I-05, I-12.

---

### FM-07 — Provenance loss

**Failure:** Durable knowledge cannot be traced to its source, evidence, observation, or decision path.

**Symptoms:**
- claims exist with no origin;
- generated summaries become indistinguishable from source evidence;
- confidence/authority cannot be evaluated.

**Detectable in principle:** provenance completeness checks for knowledge classes that require evidence.

**Mitigation principle:** provenance is part of durable knowledge promotion, not optional annotation after the fact.

**Related invariants:** I-06.

---

### FM-08 — Silent semantic drift

**Failure:** The system changes meaning, scope, architecture, or canonical truth without an explicit traceable decision.

**Symptoms:**
- a later actor finds changed rules with no reason;
- phase objectives mutate during implementation;
- maintenance rewrites foundational documents as a side effect.

**Detectable in principle:** compare durable changes to authorized decisions/tasks and ownership boundaries.

**Mitigation principle:** governed change paths, explicit decision records, and owner approval at protected boundaries.

**Related invariants:** I-07, G-03.

---

### FM-09 — Unauthorized effects

**Failure:** An actor can perform effects outside its permitted authority.

**Symptoms:**
- read-only tasks modify state;
- a model accesses unrelated repositories or credentials;
- destructive actions occur without required approval.

**Detectable in principle:** compare attempted/actual actions against capability envelopes and execution evidence.

**Mitigation principle:** semantic capability boundaries plus technical enforcement at the runtime layer.

**Related invariants:** I-08.

---

### FM-10 — Model/vendor coupling

**Failure:** Durable state or behavior depends on one model's private memory, proprietary prompt format, or vendor-only semantics.

**Symptoms:**
- replacing the model breaks continuity;
- another model cannot interpret canonical state;
- core workflows require a vendor-specific hidden feature.

**Detectable in principle:** cold-run the same environment with a different capable actor/adapter.

**Mitigation principle:** vendor-neutral canonical semantics and adapters at the boundary.

**Related invariants:** I-01, I-02, I-09.

---

### FM-11 — Graph sprawl

**Failure:** The semantic graph accumulates low-value nodes/edges until traversal becomes noisy and unreliable.

**Symptoms:**
- many relationships have no operational meaning;
- graph growth greatly exceeds useful knowledge growth;
- common tasks traverse large irrelevant neighborhoods.

**Detectable in principle:** relationship utility/reachability audits and orphan/low-use analysis.

**Mitigation principle:** model relationships only when they support navigation, governance, provenance, dependency, history, capability, or other defined semantic value.

**Related invariants:** I-03, I-09.

---

### FM-12 — False completion state

**Failure:** Tasks or phases are marked complete without objective evidence.

**Symptoms:**
- checklists say complete but required artifacts are absent;
- verification gates were never run;
- status depends solely on an actor's assertion.

**Detectable in principle:** require completion records to resolve to inspectable evidence.

**Mitigation principle:** evidence-backed status transitions.

**Related requirements:** G-02.

---

### FM-13 — Self-maintenance corrupts canonical knowledge

**Failure:** Automated maintenance silently deletes, rewrites, merges, or activates knowledge incorrectly.

**Symptoms:**
- provenance disappears after cleanup;
- a generated process rewrites authoritative documents;
- contradiction resolution occurs with no review/decision trail.

**Detectable in principle:** audit maintenance-produced mutations against ownership and authorization rules.

**Mitigation principle:** maintenance proposes/evaluates changes and writes through canonical owners under governed rules; protected knowledge cannot be silently rewritten.

**Related invariants:** I-05, I-06, I-07.

---

### FM-14 — External-authority capture

**Failure:** Cosmos copies or observes external data and then treats its copy as more authoritative than the actual system of record.

**Symptoms:**
- stale copied CRM/repository/calendar state governs work;
- external corrections do not propagate;
- actors update a Cosmos copy instead of the authoritative source.

**Detectable in principle:** authority-classification audits and source freshness checks.

**Mitigation principle:** preserve explicit external authority and distinguish observations/references from Cosmos-owned truth.

**Related invariants:** I-11.

---

### FM-15 — Derived-view authority inversion

**Failure:** An index, summary, cache, generated map, or context bundle becomes a de facto canonical source.

**Symptoms:**
- actors edit generated indexes directly;
- source changes do not update a copied summary;
- downstream work cites a context snapshot instead of authority.

**Detectable in principle:** trace authoritative links from derived records and test rebuildability.

**Mitigation principle:** mark derived views clearly, keep one-way pointers to authority, and regenerate rather than independently maintain them.

**Related invariants:** I-05, I-12.

---

### FM-16 — Opaque durable state

**Failure:** Canonical Cosmos state becomes technically stored but not inspectable or intelligible to humans or replacement actors.

**Symptoms:**
- only one service/model can decode the state;
- humans cannot audit why a rule applies;
- migration requires reconstructing hidden semantics.

**Detectable in principle:** human/cold-actor walk tests over canonical state.

**Mitigation principle:** preserve interpretable canonical semantics and explicit schemas/contracts.

**Related invariants:** I-02, I-09, I-10.

## Promise-to-failure coverage

| Architectural promise | Failure modes |
|---|---|
| Environment survives model/session replacement | FM-01, FM-10, FM-16 |
| Minimum sufficient context | FM-02, FM-11 |
| Governing knowledge reaches the task | FM-03 |
| One authoritative home | FM-05, FM-06, FM-14, FM-15 |
| Provenance and safe learning | FM-04, FM-07, FM-08, FM-13 |
| Hard boundaries on effects | FM-09 |
| Human-readable, machine-traversable environment | FM-11, FM-16 |
| Evidence-backed development continuity | FM-12 |

Every critical Phase 1 architectural promise has at least one corresponding failure mode.

## Detection rule

Phase 1 does not require automated detectors yet.

It requires that each failure be **observable in principle** through an audit, traversal, consistency check, cold-start test, authority comparison, provenance check, capability comparison, or evidence check.

Automation belongs to later phases where appropriate.

## Mitigation boundary

The mitigation principles above intentionally do not select:

- a database;
- a vector store;
- a graph engine;
- a policy engine;
- a sandbox;
- a queue;
- a model;
- a cloud;
- a schema language.

They constrain what later implementations must preserve.

## P1.05 verification

### Gate 1 — Critical promises have failure coverage

**PASS.** The promise-to-failure table maps every critical Phase 1 promise to one or more named failure modes.

### Gate 2 — Every failure mode is detectable in principle

**PASS.** Each FM entry contains a detection principle.

### Gate 3 — Mitigations remain architectural

**PASS.** Mitigations specify semantic/governance properties rather than implementation products or technologies.

## Conclusion

The invariant set is hardened and the Phase 1 failure-mode catalogue is complete.

The next approved task is **P1.06 — Specify conceptual interfaces between major layers**.
