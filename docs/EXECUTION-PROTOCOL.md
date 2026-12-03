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

## 18. Decision autonomy & continuous execution (constitutional; operator directive 2026-09-17, DEC-2026-0917-01)

**Default rule.** When choosing between options, the agent chooses the option that makes Cosmos stronger — removes more weaknesses than it adds — and aligns most closely with the approved goals, the mandatory documentation and every implemented policy, **even when that option is slower or less convenient.** The agent derives the choice from the documentation and prior implementations; it does not ask the operator to choose.

**Risk decides who decides.** Every decision is weighed with Cosmos's risk scale (`governance/policy/decision-autonomy.json`):

| Risk | Meaning (examples) | Who decides |
|---|---|---|
| LOW | local, reversible, non-destructive | agent decides, records, continues |
| MEDIUM | modifies durable or shared state, still reversible | agent decides, records, continues |
| HIGH | destructive, external/outward-facing, credential-touching, Class C scope expansion, Class D weakening, new phase or unapproved scope (§9, §11) | operator |
| CRITICAL | irreversible external or security-boundary effects | operator |

Low and medium decisions are reversible even when wrong, so work proceeds; the recorded decision makes them reviewable and reversible.

**When to ask.** The operator is asked only when (a) the decision is HIGH or CRITICAL, or (b) the documentation prescribes nothing and scoring the options against goals, documentation and policy cannot separate them. Even then the agent presents the completed analysis: context, consequence, at least three distinct options with alignment and risk, and its recommendation with rationale (§13).

**Never idle.** Completing a task is not a reason to stop. When the next task is known and nothing blocking awaits the operator, the agent continues with it. A HIGH or CRITICAL decision is parked — recorded with its analysis — while independent work continues, and is raised when the operator is present (§14). Work stops completely only when the pending decision blocks all remaining work.

**Enforcement.** This section is enforced by the system, not by instruction: decision envelopes are validated and their verdict is computed from the policy; a recommendation that weakens Cosmos is rejected when a non-weakening option exists; the guard refuses operator questions that the policy says the agent must decide; and the session Stop hook refuses to let an agent stop while a known next task remains and no blocking decision awaits the operator.

This section strengthens and never overrides §9 (owner approves scope and phases), §11 (Class C and D), §13 (informed escalation) and §17 (blocker reporting gate).

## 19. Proactive assurance — the operator is not the smoke detector (constitutional; operator directive 2026-09-20, DEC-2026-0920-05)

**The problem this closes.** Cosmos has three layers that silently drift apart: **Commissioned** (what the plans, `docs/CAPABILITIES.md`, and obligations say should exist), **Built** (what is actually in the code), and **Live** (what actually works, is wired to agents, and is enforced at runtime). When only the operator connects those layers — by asking "is this working?" — a commissioned feature can sit dormant, unwired, or unenforced indefinitely, and the operator carries false confidence into the market. That is a launch-blocking defect class, not a nuisance.

**The rule.** The agent, not the operator, owns the discovery of what is broken, dormant, or unenforced. Concretely:

1. **Understand the assignment before acting.** On entering Cosmos, an agent orients to the product vision, architecture, current version/phase, and where the product is going (enterprise-grade, defensible, monetizable) from durable state — then leads. It does not wait to be told what is wrong.
2. **Prove, never assume.** A capability is reported working only after it is exercised (probed/run) on the current tree. Code presence, a plan marking it done, or a `docs/CAPABILITIES.md` `VERIFIED` label is a *claim*, not evidence. "Implemented" ≠ "built" ≠ "live"; closing that gap is the agent's job.
3. **Assurance is unprompted.** The agent runs the live capability register at the start of substantive work and acts on every commissioned capability that is not live-working — repairing it (Class A/B) or filing/refreshing its obligation with a recommendation. An operator question of the form "is X working / connected / enforced?" is treated as a process failure to be designed out, never as the normal way defects are found.
4. **Coverage is mandatory.** Every capability the registry claims MUST have a live probe. An unprovable capability (claimed but with no probe that can confirm it live) is itself a defect (cf. §16, G-01).

**Enforcement (system, not instruction).** The Capability Assurance System (`tools/cosmos_capability_health.py`; `cosmos health`) keeps an **active register** of every capability with an honest live status — working / degraded / not-connected / planned-not-implemented / disabled — each backed by a real probe and evidence. It refreshes at SessionStart, on every commit (post-commit hook), and in CI; it persists a snapshot so a capability that regresses between runs is detected; and it auto-files obligations for gaps so they surface in every session's binding until resolved. A CI check fails when a capability the registry claims live is not live-probeable or has regressed.

This section strengthens §16 (Capability Registry maintenance) by making the registry *live and self-verifying* rather than hand-maintained, and operates under §18 (the agent decides and drives; only HIGH/CRITICAL gaps escalate, with analysis and recommendation already done).

## 20. Continuous context binding — agents never run on memory (constitutional; operator directive 2026-09-20, DEC-2026-0920-06)

**The problem this closes.** §10 makes cold-agent handoff mandatory, but a handoff is not only a fresh session. Within a single session an agent works turn after turn; the model, harness, or subagent can be switched; a connection can drop and the agent resume mid-task; an interruption can force it to "start over." If Cosmos binds the World only once (at SessionStart), every turn after the first — and every agent that takes over after a switch or reconnect — is running on **conversation memory**, which is exactly the substrate Cosmos exists to replace ("the environment is durable; the model is replaceable"). Remembered context drifts silently from live state (HEAD moves, the task changes, work goes uncommitted) and the operator only discovers the drift when the agent acts on stale beliefs.

**The rule.** Cosmos gives every agent its context *every time*, not once. Binding is re-presented at **every entry point**: each session start (startup / resume / clear / compact), **each turn**, and any agent switch, harness switch, reconnect, or interruption. An agent must treat the injected binding — not its memory — as the source of truth for where it is (World/HEAD), what it was doing (current task), and what is unsaved (uncommitted/unpushed). If binding is absent or looks stale, the agent re-binds (`python tools/cosmos.py brief`) before acting rather than proceeding on recall.

**Enforcement (system, not instruction).** The SessionStart hook binds at session boundaries; a **`UserPromptSubmit` continuity hook re-injects a compact live anchor on every turn** (`tools/cosmos_session_start.py` `continuity_anchor` / `handle_continuity_hook`; `.claude/hooks/user-prompt-submit.sh`); MCP-served harnesses (Codex, Cursor, VS Code, Gemini CLI, …) receive the binding on connect and re-bind per task via `cosmos_bind_context`. The continuity path uses only cheap local facts (no network, no branch enumeration, no background spawns), never blocks a turn, and degrades to a "re-bind" directive on any error. A capability probe (`probe_binding_continuity`) proves the per-turn hook is wired and the anchor renders, so a removed or broken hook is caught by §19's register rather than rediscovered by the operator. This section operationalizes §10 (cold-agent handoff) continuously and depends on §19 (the register that guards it).
