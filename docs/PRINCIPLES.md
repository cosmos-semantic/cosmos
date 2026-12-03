# Cosmos Principles

This document distinguishes **architectural/product invariants** from **project-governance requirements** and **program milestones**.

An invariant is a property Cosmos must preserve across implementations. Changing one requires explicit owner approval and a recorded architectural decision.

A governance requirement controls how this repository is developed. It is important, but it is not automatically a universal property of every future Cosmos deployment.

A program milestone is an outcome the project must eventually prove.

Implementation preferences are deliberately excluded from the invariant set unless explicitly promoted by an approved decision.

## Architectural and product invariants

### I-01 — The environment is durable; the model is replaceable

No critical semantic, control, or continuity state may depend on one model session remaining alive.

### I-02 — Interchangeable intelligence

Cosmos must not require one model vendor, model family, or persistent agent identity to remain coherent.

### I-03 — Bind context; do not stuff context

Provide the minimum sufficient context for the current task. More context is not automatically better.

### I-04 — Finding is not binding

Knowledge being discoverable is insufficient. Applicable governing knowledge must reach the task at the time it matters.

### I-05 — One authoritative home per durable fact

Durable facts and rules must not have multiple competing canonical homes.

Prefer relationships and references over canonical duplication. Historical superseded records may remain when clearly marked as historical.

### I-06 — Provenance before durable accretion

Cosmos may learn from work, but information promoted into durable knowledge must retain sufficient provenance to explain where it came from and why it is trusted or used.

### I-07 — Learning must not become silent drift

Models and maintenance processes must not silently redefine foundational scope, invariants, authority, or canonical knowledge.

Change to durable truth must be traceable.

### I-08 — Freedom of reasoning, hard boundaries on effects

Cosmos should not prescribe unnecessary private reasoning procedures.

Real authority limits must be expressed semantically and eventually enforced by the runtime/capability boundary.

### I-09 — Human-readable, machine-traversable

The durable environment must remain inspectable by humans and structured enough for reliable machine traversal.

A hidden representation that only one model or opaque service can interpret is not sufficient.

### I-10 — Cold-start recoverability

At meaningful checkpoints, a capable replacement actor with no private prior-session memory must be able to orient from durable environment state and continue correctly.

### I-11 — External authority remains distinguishable

When an external system is authoritative for operational data, Cosmos must preserve that distinction rather than silently claiming ownership of the source truth.

### I-12 — Derived views do not become authority

Indexes, caches, context bundles, generated summaries, and routing projections must not silently become competing canonical sources.

## Project-governance requirements

These govern the Cosmos repository and development program.

### G-01 — Repository over conversation

Critical requirements, decisions, state, evidence, plans, and progress for building Cosmos must not live only in chat.

### G-02 — Evidence-backed completion

A task is not complete because an actor reports that it is complete. Completion requires inspectable evidence appropriate to the task.

### G-03 — Phases are stable anchors

Each approved roadmap phase preserves its objective. Implementation work is decomposed beneath the phase rather than silently redefining it.

### G-04 — Subatomic execution

Approved phases are broken into small, reviewable, independently verifiable tasks.

### G-05 — Feature-first (owner decision, 2026-10-11)

**Every pull request states what a user can do now that they couldn't before, or which user-visible failure it removes. Safety that protects a feature ships with it; hardening, ceremony, admin and peripherals wait until the features are complete, or until a real failure demands them.**

Enforced, not advisory. Incoming work is first broken down into features and failure modes in `docs/backlog.json`. The merge gate refuses any PR that lacks `Backlog:`, `Now possible:` and `Proof:`. It also refuses peripheral items while feature or failure items remain open, unless the owner approves an exception. Only the gate marks an item done. Details: `AGENTS.md`, "Feature-first rule".

### G-06 — AI never checks or certifies itself (owner decision, 2026-10-11)

AI agents have full freedom to reason, design and build. Whether work is tested, passed and merged is decided only by deterministic gates. No agent may change a gate's rules, holdout or approvals. A change that weakens a gate is refused by default, with an explanation and a safer alternative. Enforced by the merge gate's owner-approved profile hash. The tamper-proof local vault is planned (backlog F-009).

### G-07 — Never take the screen from the user (owner decision, 2026-10-11)

Cosmos and every agent working on it run headless. Nothing may open a window, flash a console or steal focus. Enforced by the single hidden process launcher (`tools/cosmos_proc.py`), a static check that fails on any bypass, and the required popup check (`python -m tools.cosmos_popup_check`), whose detector is proven by a positive control.

### G-08 — No rule without a gate (owner decision, 2026-10-11)

Every policy, constitutional rule or way of working that Cosmos adopts must state, when it is adopted:
- **how it is enforced:** which deterministic gate check detects a violation;
- **where that check lives:** which gate runs it and on what event;
- **how bypass is prevented:** what stops an agent from skipping or weakening it;
- **a positive control:** a test proving the check catches a real violation.

A rule without a gate is not a rule. It is recorded as **advisory**, with the reason it cannot yet be enforced. Every rule and its checks are listed in `docs/enforcement.json`. The merge gate refuses any change that adds or edits a rule in `docs/PRINCIPLES.md` or `AGENTS.md` without a matching registry entry whose checks exist in the owner-approved gate profile.

Honest limit, recorded: until the Cosmos Vault (backlog F-009) exists, the gate's rules are protected by an owner-approved hash (tamper-evident). With the vault they become tamper-proof.

### G-09 — Cosmos governs itself; agents lose power with every merge (owner decision, 2026-10-11)

Cosmos must keep running when every agent is removed. It must dispatch work from the backlog, prove it, merge it, learn from it and repair itself. AI agents are interchangeable workers: they reason, design and build. Running Cosmos is not their job.

So any duty an agent performs to run Cosmos (choosing the next task, verifying, merging, monitoring, recording lessons, repairing installs) is temporary scaffolding.
- **The ledger.** Each such duty is listed in `docs/handover.json`, with:
  - the gate, service or check that will take it over;
  - the backlog item that builds the replacement.
- **Power only moves one way.** A duty handed over to Cosmos never comes back. A duty on the ledger is never deleted or renamed; it leaves the agents' hands only by being handed over.
- **Disclosure is never punished; hiding is the violation.** Recording a newly discovered agent duty is always allowed when it names its replacement and an open backlog item.
- **The number is visible.** "Agent-held duties: N of M" is reported on every gate run and in `cosmos scorecard now`.
- **Only the gate hands a duty over.** Its own bookkeeping PR marks a duty handed over once the replacement check is in the owner-approved profile.

Handing a duty over is feature work under G-05, not ceremony: each handover lets Cosmos prove, on real work, that it handles what an agent used to do. The owner remains the root of trust and approves the gate's rules. That is authority, not a duty the system performs, and it is not handed to any agent.

### G-10 — Models reason; Cosmos drives; the owner decides only what is theirs (owner decision, 2026-10-11)

A language model's job in Cosmos is reasoning: understanding, designing, writing code, proposing. Everything that can be done deterministically (dispatching, checking, approving, merging, recording, repairing) is done by Cosmos, not by a model and not by the owner. The owner is interrupted only for decisions that are genuinely theirs: weakening a gate, changing the rule that decides what counts as weaker, or a choice with no deterministic answer. Duties still held by the owner are listed in `docs/handover.json` beside the agents' duties, each with the deterministic replacement that will take it over. Example: the owner approves every gate profile change today (H-18). The replacement: Cosmos approves a profile change itself when a deterministic comparison proves it is not weaker than the last approved one, and only a weakening reaches the owner.

### G-11 — Nobody overrides Cosmos (owner directive, 2026-10-13)

An agent never suggests or performs a non-compliant action, and never offers a non-compliant option to the owner. The owner may proceed with a non-compliant action only through a red alert: a ledgered override that shows the numbered conflicting rules, their citations and consequences, and the compliant alternatives, and that the owner confirms explicitly. The rule files (this file, AGENTS.md, and docs/enforcement.json) change only through the trust path, with the owner's approval for the exact commit.

## Program milestone

### M-01 — Cosmos must eventually build Cosmos

This repository is the first long-lived environment on which Cosmos must prove its own continuity architecture.

The eventual milestone is that a cold capable actor can enter the repository, recover the project state, and continue work correctly without requiring the founding conversation.

This is the Phase 9 proof target, not a claim that full self-hosting already exists.

## What is not an invariant

The following kinds of decisions are implementation choices unless later promoted through an explicit architectural decision:

- a particular programming language;
- a particular model provider;
- files versus relational versus graph storage;
- a particular database;
- a particular queue or scheduler;
- a particular sandbox/container technology;
- a particular cloud;
- Markdown as the only possible canonical serialization;
- a specific repository merge strategy;
- a specific UI;
- a requirement that each logical component be a separate service.

These may be useful choices. They must not be mistaken for Cosmos itself.

## Change rule

Any proposed change to I-01 through I-12 requires:

1. an explicit statement of which invariant changes;
2. why the existing invariant is insufficient or incorrect;
3. what failure mode the new rule prevents or accepts;
4. owner approval;
5. an updated durable decision record.

Project-governance requirements may evolve separately, but they also must not be changed silently.
