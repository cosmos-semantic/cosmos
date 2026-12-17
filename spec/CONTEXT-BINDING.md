# Cosmos Context Binding Contract

**Task:** P1.06  
**Status:** Phase 1 conceptual interface  
**Detailed algorithm owner:** Phase 3 — COMPLETE; canonical design: `spec/context-binding/README.md`

## Responsibility

Context Binding determines which authoritative Cosmos knowledge, relationships, constraints, and task state apply to a specific task and packages the minimum sufficient context for an actor.

It solves the boundary question:

> What must reach this actor now so the task can be performed correctly?

It does not own the underlying facts it selects.

## Conceptual inputs

| Input | Authoritative owner | Purpose |
|---|---|---|
| Task objective and durable task state | Task and Continuity Authority | Defines what work is being attempted |
| Semantic entities and relationships | Semantic State Authority | Provides meaning, dependencies, governance, provenance, and reachability |
| Durable knowledge | Semantic State Authority | Supplies applicable rules, decisions, conventions, evidence, and references |
| Routing/index projections | Routing and Index Surface | Helps locate authoritative sources efficiently |
| Capability semantics and constraints | Capability Authority | Prevents the context package from implying authority the actor does not have |
| Actor/execution constraints | Execution boundary | Provides practical limits such as modality or context capacity without becoming canonical meaning |

## Conceptual outputs

### Context Bundle

A task-specific package containing or referencing the minimum sufficient information required for the actor.

A Context Bundle is a **projection**, not a source of truth.

### Binding Record

Durable evidence sufficient to reconstruct:
- which task the binding served;
- which authoritative sources governed the binding;
- which source versions/identities were used where relevant;
- which constraints/capability semantics applied;
- what was actually supplied to the execution at the architectural level.

The exact fields and serialization are not defined in Phase 1.

## Applicability boundary

Context Binding conceptually separates four concerns:

1. **Discovery** — what potentially relevant knowledge can be reached?
2. **Applicability** — which reached knowledge actually governs or informs this task?
3. **Selection** — what subset is necessary and sufficient?
4. **Binding** — what is delivered or referenced for this execution?

Phase 3 owns the algorithms and ranking/selection mechanics.

## Trust boundary

Context Binding must not:

- promote unvalidated candidate information into canonical knowledge;
- treat generated indexes as more authoritative than their sources;
- treat a previous Context Bundle as canonical merely because it was used before;
- enlarge an actor's capability authority;
- hide the authoritative source of a governing rule;
- silently omit a known mandatory governing constraint.

External observations retain their source-authority classification.

## Authoritative state

Context Binding owns **selection/binding evidence**, not the semantic truth it selected.

Canonical ownership remains:
- semantic truth/knowledge → Semantic State Authority;
- task state → Task and Continuity Authority;
- capability semantics → Capability Authority;
- artifacts/events → their owning durable authorities.

## Required architectural properties

1. Minimum sufficient context rather than environment-wide loading.
2. Governing knowledge is bindable and its absence can be detected in principle.
3. Source authority remains traceable through the bundle.
4. Bound snapshots do not become new canonical sources.
5. A different capable actor can receive an equivalent semantic package without requiring vendor-specific hidden memory.
6. Binding is reproducible enough to explain what governed a completed execution.

## Relationship to other P1.06 contracts

Context Binding produces the semantic package consumed by the Execution Model.

It consumes capability constraints from the Capability Model but cannot grant or enforce permissions.

It consumes active durable knowledge whose lifecycle is governed by the Knowledge Lifecycle contract.

## Explicitly deferred

Phase 1 does not decide:
- graph traversal algorithm;
- retrieval/ranking strategy;
- embedding/vector use;
- token budgeting algorithm;
- mandatory-versus-optional context scoring;
- conflict-resolution algorithm;
- context serialization;
- caching;
- model-specific prompt construction;
- automated reachability test implementation.

Those details belong primarily to Phase 3, with schemas from Phase 2.

## P1.06 interface check

**PASS:** responsibility, inputs, outputs, trust boundary, authoritative state, and later owner are explicit.


## Phase 3 precise semantics

The precise binding vocabulary and success/failure criteria are now defined in [`spec/context-binding/BINDING-SEMANTICS.md`](context-binding/BINDING-SEMANTICS.md).

The Phase 1 contract remains the conceptual interface. Phase 3 owns the exact discovery → applicability → mandatory/optional → selection → binding semantics.

A correct binding is judged from durable semantic inputs and ContextBundle contents, not from private model reasoning.
