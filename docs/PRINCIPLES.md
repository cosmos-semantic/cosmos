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
