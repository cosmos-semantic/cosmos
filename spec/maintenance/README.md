# Cosmos Environmental Maintenance Index

**Status:** Phase 5 canonical maintenance map

This directory contains the precise Phase 5 design for keeping a Cosmos environment useful, current, connected, rebuildable, and context-safe over time.

## Central invariant

> **Maintenance applies policy; it does not invent authority.**

## Read order

1. [Maintenance runs](MAINTENANCE-RUNS.md)
2. [Learning extraction](LEARNING-EXTRACTION.md)
3. [Semantic update planning](SEMANTIC-UPDATE-PLANNING.md)
4. [Currency maintenance](CURRENCY-MAINTENANCE.md)
5. [Contradiction/duplicate scans](CONTRADICTION-DUPLICATE-SCANS.md)
6. [Derived indexes and maps](DERIVED-INDEXES.md)
7. [Reachability regression](REACHABILITY-REGRESSION.md)
8. [Maintenance cycle](MAINTENANCE-CYCLE.md)
9. [Maintenance evidence](MAINTENANCE-EVIDENCE.md)
10. [Reference maintenance validation](../../docs/verification/PHASE-5-MAINTENANCE-VALIDATION.md)

Reference engine:

- [`tools/reference_maintenance.py`](../../tools/reference_maintenance.py)

Reference maintenance cases:

- [Personal](../../fixtures/personal/maintenance-cases.json)
- [Developer](../../fixtures/developer/maintenance-cases.json)
- [Company](../../fixtures/company/maintenance-cases.json)

## Settled maintenance loop

~~~text
new work / evidence
      ↓
candidate-learning extraction
      ↓
SemanticUpdatePlans
      ↓
currency / graph-health / conflict / duplicate evaluation
      ↓
apply only policy-eligible changes
      ↓
rebuild derivative navigation surfaces
      ↓
rerun affected context-reachability tests
      ↓
compute health + preserve maintenance evidence
~~~

## Maintenance ownership

Phase 5 owns:
- maintenance run/job semantics;
- learning extraction;
- governed update planning;
- graph-health diagnostics;
- currency/reverification scheduling semantics;
- contradiction/duplicate candidate generation;
- derivative rebuilding;
- reachability regression;
- run health/evidence;
- reference maintenance automation.

## What maintenance cannot do

Maintenance cannot:
- invent a lifecycle transition not permitted by Phase 4;
- invent a new binding rule;
- turn model output directly into active Knowledge;
- silently resolve a governing contradiction;
- silently merge canonical identities;
- rewrite protected Knowledge;
- treat derivative maps/indexes as authority;
- claim technical authorization because a semantic policy says an action is allowed.

## Reference validation result

GitHub Actions run `33489025079` verified:

- 3/3 maintenance cases passed;
- 2 candidate proposals extracted;
- 1 legitimate no-learning case;
- 4 update plans;
- 2 protected plans remained unapplied;
- 3 scan findings;
- 3 derivative rebuilds;
- 0 derivative parity failures;
- 1 deliberate reachability regression detected;
- 3/3 idempotent reruns;
- 0 unauthorized protected mutations;
- 0 verification failures.

Ontology Validation run `33489024985` also passed.

## Cross-phase composition

### Phase 3

Maintenance reuses the existing binder for reachability regression.

Phase 5 does not redefine context binding.

### Phase 4

Maintenance reuses lifecycle policy/evaluator for staleness, reverification, activation, and protected transition behavior.

Phase 5 does not redefine durable-learning policy.

## Derived graph map and future visualization

Phase 5 defines rebuildable `graph_map` derivative surfaces.

A future visualization may use those maps to show:
- Nodes and Edges;
- lifecycle states;
- authority/provenance;
- binding paths;
- supersession/history;
- maintenance findings.

The visualization remains an inspection layer, not canonical state or a required maintenance component.

## Phase 6 handoff

Phase 5 has now made a distinction that Phase 6 must enforce technically:

### Semantic permission

Phases 2–5 can say:
- this lifecycle transition is policy-eligible;
- this update plan is auto-apply eligible;
- this maintenance process is allowed to request action X;
- this protected plan requires approval.

### Technical authority

Phase 6 must define/enforce whether the Actor/process can actually cause the effect.

Phase 6 therefore receives:

- Capability primitives;
- Actor identity;
- Task/maintenance-run identity;
- requested action/effect;
- resource refs/scope;
- semantic policy result;
- approval requirements/state;
- evidence obligations;
- protected/proposal-only classification.

Phase 6 must ensure that an `auto_apply_eligible` semantic plan is **not equivalent to possessing technical authority**.

## Phase 7 handoff

The production scheduler, transactions, queues, retries, storage adapters, model/tool runtime, and sandbox remain Phase 7.

Phase 5 reference code proves semantics, not production infrastructure.
