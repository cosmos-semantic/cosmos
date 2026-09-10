# Cosmos Context Binding Index

**Status:** Phase 3 canonical context-binding map

This directory contains the precise Phase 3 design for turning a Task and semantic graph into a minimum sufficient, traceable ContextBundle.

## Central invariant

> **Finding is not binding.**

A required item succeeds only if it survives:

~~~text
Task anchoring
   ↓
candidate discovery
   ↓
applicability
   ↓
mandatory / optional classification
   ↓
selection
   ↓
ContextBundle delivery
~~~

## Read order

1. [Binding semantics](BINDING-SEMANTICS.md)
2. [Task anchoring](TASK-ANCHORING.md)
3. [Candidate discovery](CANDIDATE-DISCOVERY.md)
4. [Applicability](APPLICABILITY.md)
5. [Governing context and conflicts](GOVERNING-CONTEXT.md)
6. [Selection and minimum sufficiency](SELECTION-AND-SUFFICIENCY.md)
7. [ContextBundle construction](BUNDLE-CONSTRUCTION.md)
8. [Binding Record](BINDING-RECORD.md)
9. [Reachability testing](REACHABILITY-TESTING.md)
10. [Reference binding validation](../../docs/verification/PHASE-3-BINDING-VALIDATION.md)

Reference evaluator:

- [`tools/reference_context_binder.py`](../../tools/reference_context_binder.py)

Reference binding cases:

- [Personal](../../fixtures/personal/binding-cases.json)
- [Developer](../../fixtures/developer/binding-cases.json)
- [Company](../../fixtures/company/binding-cases.json)

## Settled Phase 3 pipeline

### 1. Task anchoring

Resolve explicit durable Task relationships or declared semantic targets into a reproducible seed set.

No trustworthy seed → explicit `failed_anchor`.

### 2. Candidate discovery

Traverse only declared semantic relationships with bounded hops/candidate count, cycle protection, and authority-preserving index/projection use.

### 3. Applicability

Classify discovered state as:

- applicable;
- not applicable;
- unresolved.

Scope, time, lifecycle representation, authority, and relation-path semantics participate.

### 4. Governing context

Applicable mandatory context is protected before optional ranking.

Unresolved governing conflicts are surfaced, not silently ranked away.

### 5. Optional relevance and minimum sufficiency

Optional candidates use a deterministic versioned policy.

Mandatory context consumes budget first.

The reference policy selects the minimum semantic coverage needed by the Task case.

### 6. ContextBundle construction

Selected state maps into the Phase 2 `ContextBundle` schema.

The bundle is always derived and never becomes canonical Knowledge authority.

### 7. Binding traceability

Binding Record evidence explains:

- seeds;
- paths;
- applicability;
- mandatory classification;
- scoring;
- selection;
- omissions;
- bundle contents.

No private chain-of-thought is required.

### 8. Reachability verification

Must-bind and must-not-bind tests detect:

- missing governors;
- over-binding;
- wrong authority;
- conflict suppression;
- selected-not-delivered defects.

## Reference-policy validation result

GitHub Actions run `33465492576` verified:

- 3 cross-domain cases;
- mandatory recall = **100%**;
- must-not-bind violations = **0/7**;
- irrelevant inclusion rate = **0%**;
- failures = **0**.

See `docs/verification/PHASE-3-BINDING-VALIDATION.md`.

## Phase boundaries

Phase 3 does **not** define:

- how candidate Knowledge becomes validated/active/stale/superseded — Phase 4;
- automated graph/environment maintenance — Phase 5;
- technical Capability enforcement — Phase 6;
- production prompt rendering, model routing, sandboxing, tools, retries, queues, or orchestration — Phase 7.

## Phase 4 handoff

Phase 4 may rely on Phase 3 as settled:

- ContextBundle is a derived semantic projection.
- Binding Record identifies what was used and why.
- Candidate/applied/omitted context can be inspected after execution.
- Knowledge lifecycle representation influences current binding but Phase 3 never mutates lifecycle state.
- Stale/superseded/conflicting Knowledge can be surfaced as history or unresolved context without Phase 3 deciding lifecycle transitions.

Phase 4 therefore owns the question:

> What newly observed information should become durable Knowledge, under what evidence, authority, lifecycle, ownership, contradiction, staleness, and supersession rules?
