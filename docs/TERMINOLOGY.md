# Cosmos Terminology

This file is the concise vocabulary index. The precise Phase 2 ontology is canonical in [`spec/ontology/README.md`](../spec/ontology/README.md) and the machine schemas in [`schemas/`](../schemas/).

## Cosmos

A Semantic Operating Environment for Interchangeable Intelligence.

## Cosmos Record

The shared schema envelope for every Node and Edge. It carries stable identity, schema identity, authority, provenance, temporal metadata, and optional namespaced extensions.

## Node

The base graph-addressable semantic object.

Core Node specializations are:

- Entity
- Actor
- Artifact
- Knowledge
- Task
- Capability
- ContextBundle
- Session
- Event

## Entity

The generic Node specialization for durable nouns that are not another core primitive, such as projects, teams, systems, processes, products, concepts, or locations.

## Edge

A first-class, directional, typed relationship assertion from one Node to another.

Reverse traversal does not create a second canonical inverse Edge.

## Actor

A Node representing a human, model, service, or system in its capacity to perform or participate in actions.

## Artifact

A Node representing an addressable work product or input. Its semantic identity is separate from payload location and external source authority.

## Knowledge

A Node representing a durable semantic assertion intended to inform or govern future work.

Knowledge classes include decisions, policies, rules, conventions, claims, lessons, and references.

## Task

A Node representing a bounded objective and its durable work state.

## Capability

A Node representing semantic authority over a bounded action/resource/effect.

Capability is not technical enforcement.

The precise Phase 6 authorization design is canonical in [`spec/capability/README.md`](../spec/capability/README.md).

## Attempted Effect

A normalized request for a specific Actor/principal to cause a specific action on a specific resource in a bounded execution context.

## Authorization Decision

Derived audit evidence classifying an Attempted Effect as `allow`, `deny`, `approval_required`, or `unresolved` under current capability policy.

## Capability Envelope

A task/execution-specific derived projection of current authority. It may be narrowed by runtime but never widened, and it cannot outlive its source Capability/approval/revocation state.

## Approval

Scoped, time/context-bound authority evidence satisfying an approval-required effect gate. Approval does not create unrelated authority or override explicit deny.

## Delegation

A governed transfer of a subset of one Actor's current usable authority to another Actor. Delegation cannot widen the delegator's authority.

## ContextBundle

A derived Node representing the task-specific context projection selected for an execution or decision.

A ContextBundle is not a canonical source of the knowledge it contains.

## Session

A Node representing a bounded execution or interaction episode.

## Event

An immutable Node representing that a semantic occurrence happened at a particular time.

## Cosmos ID

An immutable identifier in the form:

`cosmos:<uuidv7>`

Identity is independent of display name, path, model provider, and storage engine.

## CosmosRef

An internal reference to a Cosmos Record by immutable Cosmos ID.

## ExternalLocator

A structured locator for an object whose authoritative identity/state remains outside Cosmos.

## Authority

Metadata stating whether the represented semantic state is Cosmos-authoritative, externally authoritative, or a derived projection.

## Provenance

Structured metadata describing how a record or assertion came from its source/evidence/actor.

## Semantic Graph

The network of Nodes connected by typed Edge assertions.

## Relation Type

The namespaced semantic meaning of an Edge, such as `core.governed_by`, `core.depends_on`, or `core.produces`.

## Context Binding

The process of discovering applicable semantic state and producing the minimum sufficient ContextBundle for a Task.

The precise Phase 3 binding design is canonical in [`spec/context-binding/README.md`](../spec/context-binding/README.md).

## Binding Record

Derived diagnostic evidence explaining how a Task was anchored, what was discovered, how candidates were classified, why items were selected or omitted, and what reached the ContextBundle.

A Binding Record is not canonical Knowledge and does not contain private chain-of-thought.

## Reachability

The property that expected semantic state can traverse the full binding pipeline and actually appear in the Task's ContextBundle.

Reachability is stronger than discoverability.

## Knowledge Lifecycle

The governed handling of Knowledge states such as candidate, validated, active, stale, and superseded.

Phase 2 defines the representation. The precise Phase 4 lifecycle policy is canonical in [`spec/knowledge-lifecycle/README.md`](../spec/knowledge-lifecycle/README.md).

## Lifecycle Transition Record

Derived audit evidence showing a Knowledge lifecycle decision: prior state, requested/resulting state, policy, evidence, authority/approval, scope, reason, and time.

It preserves transition history without becoming a competing Knowledge authority.

## Environmental Maintenance

The governed maintenance loop that keeps the semantic environment useful over time through learning extraction, explicit update planning, currency checks, contradiction/duplicate scans, derivative rebuilding, and context-reachability regression.

The precise Phase 5 maintenance design is canonical in [`spec/maintenance/README.md`](../spec/maintenance/README.md).

## Maintenance Run

A bounded, evidence-backed environmental-maintenance episode with an input canonical revision, named jobs, dry-run/apply mode, changed-state set, final revision, and health result.

## Semantic Update Plan

A reviewable maintenance proposal describing a requested canonical or derived change, its evidence, expected prior state/revision, authority requirements, and whether it is auto-apply eligible or proposal-only.

## Derived Index

A rebuildable, non-authoritative navigation/search/map projection generated from canonical Cosmos state.

## Interchangeable Intelligence

The property that different capable Actors/models can enter Cosmos and continue work without requiring one persistent model identity to hold the system together.
