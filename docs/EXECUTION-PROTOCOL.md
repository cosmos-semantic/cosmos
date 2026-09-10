# Cosmos Execution Protocol

This protocol governs how Cosmos is developed.

## Purpose

The repository must always make it possible to answer:

- Where did the project start?
- What was approved?
- What phase are we in?
- What exactly is being worked on?
- What has already been completed?
- What evidence proves it?
- What comes next?

## Hierarchy of work

```text
Original approved plan
        ↓
Stable roadmap phase
        ↓
Approved phase decomposition
        ↓
Subatomic task
        ↓
Branch / PR-sized change
        ↓
Verification against task specification
        ↓
Merge
        ↓
Roadmap/status update
```

## 1. Preserve the original plan

`ORIGINAL-PLAN.md` is an immutable historical record.

Do not rewrite it to match later implementation. If the project changes, record the new decision separately and update the living specifications while preserving the original premise.

## 2. Keep phases stable

Each phase defines an approved outcome.

Before executing a phase, decompose it into the critical steps required to satisfy that outcome.

Do not use decomposition to silently redefine the phase.

## 3. Use subatomic tasks

A task should be small enough that:

- its purpose is unambiguous;
- its expected artifacts are explicit;
- its completion can be verified;
- a reviewer can understand the change without reconstructing the whole project;
- failure can be corrected without destabilizing unrelated work.

## 4. Tie every implementation change to its parent task and phase

A later model must be able to trace:

```text
commit / PR
    → subatomic task
    → phase objective
    → original plan
```

## 5. Verify against the specification

Verification asks:

> Has the approved task actually been completed according to its specification?

Evidence may include tests, repository inspection, generated artifacts, schemas, behavioral checks, or other objective proof appropriate to the task.

Do not accept self-reported completion as proof.

## 6. Merge only verified work

Implementation work should proceed through reviewable changes and merge only after its task-level verification gate passes.

The project has not yet chosen a permanent merge strategy such as merge commits, squash merge, or rebase. Do not silently make that architectural/process choice on behalf of the project.

## 7. Update durable state after every completed task

After a task is merged, repository state must make the completion visible.

At minimum, update the appropriate roadmap/decomposition/tracker so the next actor can see exactly where work stopped.

## 8. Nothing critical lives only in chat

When a conversation produces a durable requirement, decision, architectural change, approved plan, task specification, verification result, or blocker, record it in the repository before relying on it.

## 9. Stop at approval boundaries

Do not continue into a new phase or unapproved task simply because the next step appears obvious.

The owner approves scope. Models execute and recommend; they do not silently redefine approved scope.

## 10. Cold-agent handoff is mandatory

At any interruption point, a replacement model should be able to:

1. read `AGENTS.md`;
2. recover the project premise;
3. locate the active phase;
4. locate the current or next approved task;
5. inspect prior evidence;
6. continue without needing the previous conversation.

Failure of this handoff is a defect in Cosmos project state.

## 11. Scope and intent governance (Four Change Classes)

Every engineering change belongs to one of four governed classes:

- **Class A (Implementation improvement):** A cleaner, more performant, more resilient, or safer internal way of satisfying authorized intent.  
  *Action:* Allow → verify → record → continue autonomously without user interruption.
- **Class B (Scope-preserving correction):** Bug fixes, syntax corrections, or test repair necessary to fulfill authorized intent.  
  *Action:* Fix → verify → continue autonomously. The user is not an error-routing system.
- **Class C (Capability or scope expansion):** Genuinely new capabilities or functional expansion beyond authorized intent.  
  *Action:* Identify → assess → seek explicit authorization when materially consequential.
- **Class D (Scope reduction or requirement weakening):** Bypassing, narrowing, or weakening an existing requirement or invariant for convenience or speed.  
  *Action:* Subject to heightened scrutiny. Never silently adopt even if casually approved by the user. Provide an informed choice with context and trade-offs.

## 12. Risk-adaptive assurance & verification continuum

Verification effort must be proportional to risk:

$$\text{Governance Cost} \propto \text{Impact} \times \text{Likelihood} \times \text{Uncertainty} \times \text{Reversibility}$$

Actors must prefer the cheapest reliable verification mechanism:

$$\text{Existing Evidence} \to \text{Local/Unit Check} \to \text{Targeted Deterministic Check} \to \text{Targeted Reasoning} \to \text{Deep Review}$$

Deterministic where appropriate, intelligent where necessary, evidence-driven throughout. Do not run monolithic expensive test suites or multi-model reviews for trivial, low-risk, reversible edits.

## 13. Informed escalation & vibe-coding safeguards

When user escalation is required, the user must receive:

$$\text{Context} \to \text{Consequence} \to \text{Alternatives} \to \text{Recommendation with Rationale} \to \text{Decision}$$

- **User approval is authorization, not validation.** A non-technical user may casually approve an agent recommendation without understanding that it degrades an invariant.
- **Intervention:** If an approved recommendation is detected to silently drop requirements, weaken security, or violate invariants, Cosmos must intervene with an informed explanation and alternative paths before proceeding.

## 14. Blocker isolation & autonomous self-repair

- **Repair before escalation:** If an issue can be safely corrected without requiring product judgment, repair it, verify the repair, and continue.
- **Isolate blockers:** If one task is blocked awaiting human judgment, hold the decision, record the blocker, and continue safe independent work on unrelated tasks. Never idle the entire project unnecessarily.

## 15. Observable work

When authorized work has a meaningful plan — multiple tasks, phases, or subatomic steps — the executing agent makes that plan and its live state visible to the operator using the best mechanism the host environment provides.

- **Expose the real plan** being executed (the approved decomposition), never a second display-only plan. Plan changes during execution become visible in the same stroke.
- **Represent actual state** for each unit — not started / in progress / completed / blocked-failed — and update the representation at state transitions, not only when everything finishes.
- **Synchronize with reality:** a unit is represented as complete only when its verification gate has objectively passed (§5). Representation drift is a defect.
- **Environment-adaptive presentation:** prefer host-native planning surfaces when available; a structured Markdown checklist is always sufficient. Lack of rich tooling never blocks work, and work must never depend on a presentation capability.
- **Proportionality:** trivial single-action work needs no artificial plan display; substantial work must not hide behind vague status messages.

The canonical agent-level procedure — state markers, the presentation ladder, and cycle linkage — lives in `skills-local/subatomic-planning/SKILL.md` §4 (Observable Work). Amendment authority: `docs/verification/COSMOS-OBSERVABLE-WORK-AMENDMENT-SPEC.md`.

## 16. Capability Registry maintenance

`docs/CAPABILITIES.md` is the single authoritative registry of what Cosmos can do: every capability, what it does, where it is implemented, and its verification lock (`VERIFIED` / `IN PROGRESS` / `PARTIAL` / `PENDING` / `FUTURE`) plus reveal grade (`consumer-value` / `internal` / `proprietary`). Executive decision 2026-09-08.

- Any task that adds, changes, or removes a user-visible capability MUST add or update its registry entry in the same PR, citing implementation paths and verification evidence (G-01, G-02).
- A stale registry is a defect. Reviewers should reject capability changes without registry updates.
- Reveal grading controls presentation: `proprietary` entries expose existence, never mechanism (owner redaction directive).

## 17. Blocker Reporting Gate (owner executive decision, 2026-09-08)

No agent may report a blocker to the user without durable evidence, enforced by `tools/cosmos_blocker_gate.py` (PV-G1):

1. **Evidence requirements:** at least three (3) DISTINCT approaches attempted and failed — each recorded with `record_attempt()` (what was tried, result, why it failed); at least three (3) sub-agents fanned out via `record_subagent_fanout()`; and the orchestrator's review of their results recorded via `record_fanout_review()`.
2. **Interception:** a blocker report submitted without complete evidence is REJECTED (`report_blocker()` returns `intercepted: true` with the missing-evidence directive). The agent MUST continue executing and record attempts as it works. Vague options presented to the user without evidence are a violation of this section.
3. **Success invalidates blockers:** if any recorded attempt or sub-agent outcome is `succeeded`, the blocker is invalid and the work continues.
4. **Approved reports:** assembled from the durable evidence — what was tried, what each sub-agent found, the orchestrator review conclusion, the specific blocker claim, and the specific decision needed from the user. No vague options.
5. **Durability:** all attempts, fan-outs, reviews, and approved blocker reports are hash-chained records in the durable effect log — auditable, tamper-evident, and feeding failed-hypothesis memory (PV-D1).

