# Cosmos Architecture

This document defines the initial architecture approved at project creation. It is a living architectural specification. The immutable original plan is in `ORIGINAL-PLAN.md`.

## Architectural thesis

Cosmos moves memory, specialization, workflow state, organizational knowledge, and much of orchestration out of model identity and into a durable semantic environment.

A model execution is temporary. The environment is durable.

## Core equation

**Intelligence = Model + Bound Context + Capabilities + Current Objective**

## Initial layers

### 1. Durable semantic environment

The durable environment holds:

- semantic graph;
- knowledge;
- artifacts;
- events;
- decisions;
- history;
- provenance;
- task state;
- capability definitions;
- execution evidence.

It must be inspectable by humans and traversable by models.

### 2. Semantic graph

The graph expresses durable nouns and typed relationships.

Initial graph concepts include:

- nodes;
- edges;
- artifacts;
- events;
- tasks;
- capabilities;
- knowledge;
- context bundles;
- sessions;
- actors.

Phase 2 has now defined the precise ontology and machine schemas. The canonical ontology map is [`spec/ontology/README.md`](../spec/ontology/README.md), with JSON Schema validators in [`schemas/`](../schemas/).

## Ontology status

Phase 2 fixed the structural semantic model:

- all founding primitives except Edge are graph-addressable Node specializations;
- Edge is the separate typed directional relationship assertion;
- records use immutable Cosmos IDs independent of names, paths, models, or storage engines;
- authority, provenance, and temporal metadata are explicit;
- JSON is canonical interchange and YAML is an allowed human-authoring profile when it round-trips to the same data model;
- machine schemas and cross-domain fixtures validate the ontology.

The ontology does not decide Phase 3 context-selection logic, Phase 4 lifecycle transition policy, Phase 6 enforcement, or Phase 7 runtime implementation.

### 3. Context binding

The central Cosmos problem is not simply retrieval.

The critical question is:

> Does the right knowledge reach the intelligence at the moment that knowledge becomes relevant?

The intended progression is:

```text
find knowledge
    ↓
determine applicability
    ↓
bind it to the task
    ↓
present the minimum sufficient context
```

Phase 3 has now defined the precise context-binding semantics and reference evaluator. The canonical map is [`spec/context-binding/README.md`](../spec/context-binding/README.md).

The settled binding pipeline separates anchoring, bounded discovery, applicability, mandatory governance, optional minimum-sufficient selection, bundle construction, and reachability verification. Binding controls what semantic state reaches intelligence; it does not prescribe private reasoning.

### 4. Intelligence

Models reason inside the environment.

Cosmos should define goals, relevant context, available capabilities, constraints, and evidence requirements without unnecessarily prescribing private reasoning procedures.

### 5. Capability boundary

Semantic instructions are not security boundaries.

The runtime must eventually enforce what an actor can actually do through scoped capabilities such as:

- filesystem access;
- repository access;
- network access;
- credentials;
- tools;
- destructive operations;
- approval-gated actions.

This preserves freedom of reasoning while maintaining hard boundaries on effects.

Phase 6 has now defined and validated the precise capability/authorization semantics. The canonical map is [`spec/capability/README.md`](../spec/capability/README.md).

The settled model separates AttemptedEffect, Actor/principal identity, scoped Capability/deny/approval/delegation state, deterministic authorization decisions, task-bound Capability Envelopes, and a Phase 7 enforcement contract. The same intelligence can therefore operate under different authority envelopes without persona-based security.

### 6. Execution runtime

The eventual runtime is expected to support the following conceptual flow:

```text
User objective
      ↓
Task interpretation
      ↓
Graph traversal
      ↓
Context binding
      ↓
Model selection
      ↓
Capability assignment
      ↓
Sandboxed execution
      ↓
Artifacts and events
      ↓
Learning extraction
      ↓
Graph maintenance
```

The exact runtime design is not yet approved. It must be derived during the corresponding roadmap phases.

### 7. Environmental maintenance

Phase 4 has now defined the governed Knowledge lifecycle that maintenance must obey. The canonical map is [`spec/knowledge-lifecycle/README.md`](../spec/knowledge-lifecycle/README.md).

Durable learning now has explicit candidate intake, evidence-based validation, activation authority/scope, staleness and reverification, contradiction/duplicate handling, supersession/rejection, and transition audit semantics.

Phase 5 has now defined and validated the environmental-maintenance loop that applies these policies. The canonical map is [`spec/maintenance/README.md`](../spec/maintenance/README.md). Maintenance includes candidate extraction, governed update planning, currency checks, contradiction/duplicate scans, derivative rebuilding, and reachability regression. It may apply settled policy, but it may not invent authority.

Cosmos must not merely accumulate files.

It must eventually maintain the health of its durable environment by supporting:

- provenance;
- validation;
- staleness detection;
- contradiction detection;
- supersession;
- duplicate detection;
- generated indexes;
- context-reachability testing;
- reviewable knowledge updates.

## Component model

The canonical Phase 1 component ownership model is defined in [`spec/ARCHITECTURAL-COMPONENTS.md`](../spec/ARCHITECTURAL-COMPONENTS.md).

At a high level, Cosmos separates:

- durable semantic state and provenance;
- routing/index projections;
- durable task/continuity state;
- context binding;
- capability authority;
- ephemeral execution;
- actor/tool adapters;
- evidence/artifact recording;
- environmental maintenance.

These are **architectural responsibilities**, not a requirement that each become a separate service. One implementation may combine components physically while preserving their logical ownership boundaries.

See [`docs/SYSTEM-BOUNDARY.md`](SYSTEM-BOUNDARY.md) for what remains outside Cosmos.

## Architectural constraint

Do not turn Cosmos into a collection of named role-playing agents by default.

Specialized context or capabilities may make a general model behave as a specialist without requiring a permanently named agent.

Separate agents remain valid when there is an actual architectural reason such as parallelism, isolation, independent verification, or different capability boundaries.

## Self-hosting principle

Cosmos must progressively use its own architecture to build Cosmos.

The repository should become increasingly capable of restoring project state to a cold model without depending on conversation memory.
