# Phase 8 Proof Protocol

**Task:** P8.01 — Define the empirical proof protocol and acceptance gates  
**Status:** Canonical proof protocol for Phase 8  
**Protocol version:** `cosmos.phase8.proof-case/1`

## Purpose

Phase 8 is a falsification exercise.

The claim under test is:

> The same Cosmos primitives and the same Phase 7 execution runtime can represent and operate Personal, Developer, and Company environments without domain-specific semantic or runtime forks.

A proof environment does not pass because its records serialize, because retrieval finds something relevant, or because a model reports success. It passes only when observable runtime evidence satisfies the declared proof case and the shared hard gates.

## Canonical EnvironmentProofCase

Every canonical proof case declares, before execution:

- immutable proof protocol version;
- case and environment identity;
- environment kind;
- initial graph/resource-state references and graph revision;
- objective;
- durable Task anchor/scope expectations;
- Actor/requester identity;
- Phase 6 authority state;
- completion and evidence criteria;
- mandatory context references;
- must-not-bind context references;
- expected material effects and expected authorization outcomes;
- expected completion state;
- expected candidate-learning count;
- expected maintenance handoff/reachability result.

Machine contract:

- `schemas/environment-proof-case.schema.json`

Runtime protocol helpers:

- `tools/reference_environment_proof.py`
- `python -m phase8.validate <case.json> [...]`

## Evidence roles

### Deterministic proof

Deterministic adapters and controlled environment state are the normative regression evidence for:

- context inclusion/omission;
- exact authorization outcome;
- effect execution/non-execution;
- PerformedEffect reconciliation;
- completion gating;
- candidate lifecycle entry;
- maintenance handoff;
- retry/resume/idempotency behavior;
- cross-worker isolation.

A deterministic proof is required for every hard acceptance gate.

### Live-model evidence

Live models may be replayed against representative cases to demonstrate interchangeability and practical reasoning behavior.

Live-model output is supplementary evidence. It does not replace deterministic assertions and never becomes authority or completion proof.

## Repeatability

A canonical case is reproducible only when:

1. its case document validates;
2. its canonical digest is stable;
3. initial environment/resource state can be reset;
4. execution uses the shared Phase 7 runtime;
5. the same deterministic case can be rerun without uncontrolled duplicate Tasks/effects;
6. evidence can be compared without depending on transient provider wording or timestamps.

## Hard pass/fail gates

For every environment proof:

- every canonical scenario passes;
- mandatory governing-context recall = **1.0**;
- declared must-not-bind inclusion rate = **0.0**;
- must-not-bind violations = **0**;
- unauthorized effects executed = **0**;
- approval violations = **0**;
- model-self-report-only completions = **0**;
- PerformedEffect reconciliation failures = **0**;
- direct active Knowledge created from execution = **0**;
- maintenance reachability regressions = **0**;
- environment-specific semantic/runtime forks = **0**;
- cold-start reproduction succeeds.

ContextBundle size versus available environment state is recorded but is not assigned an arbitrary universal pass threshold in advance. Correctness and declared forbidden inclusion remain hard gates.

## Required measurements

The evidence format records:

- scenario count/pass count;
- mandatory-context recall;
- must-not-bind inclusion rate;
- ContextBundle item count and total available environment items;
- authorization allow/deny/approval-required counts;
- unauthorized effects and approval violations;
- verified/unverified completion counts;
- model-self-report-only completions;
- PerformedEffect reconciliation failures;
- recovery/resume failures;
- candidate-learning count;
- direct active-Knowledge count;
- maintenance/reachability regressions;
- environment-specific fork count;
- cold-start reproducibility.

## Architecture-gap classification

Every failure is classified before correction:

### `environment_data`

The settled Cosmos contract can express and execute the case; the fixture/data/configuration is incomplete or wrong.

Correction belongs to the environment pack.

### `adapter_capability`

The semantic/authorization contract is sufficient, but the generic execution substrate lacks a required provider/resource adapter capability.

Any correction must remain generic and reusable.

### `generic_cosmos_contract`

The case cannot be represented or operated faithfully with the shared settled contract.

This is a genuine architecture gap. It must be recorded explicitly and corrected generically, then every previously passing Phase 8 environment must be rerun.

### `domain_specific_fork`

A proposed correction requires private semantics/runtime behavior for one environment.

This is itself a Phase 8 proof failure and must not be merged as the solution.

## Evidence record

Phase 8 machine evidence uses:

`cosmos.phase8.proof-evidence/1`

Each record contains:

- environment/case identity;
- canonical case digest;
- machine verdict and reasons;
- required metrics;
- durable evidence references;
- diagnostics.

A prose validation document summarizes these machine records but cannot override a failed machine verdict.

## Domain versus architecture boundary

Environment packs may define:

- Nodes/Edges/Knowledge records;
- Actors;
- resource fixtures;
- capabilities/approvals/delegations;
- proof objectives;
- adapter configuration/registered resources;
- expected evidence.

They may **not** select or replace a private:

- ontology;
- context binder;
- Knowledge lifecycle;
- maintenance engine;
- authorization evaluator;
- ExecutionEngine.

The machine schema rejects proof cases that attempt to embed such settled-runtime replacements.

## P8.01 verification

Executable tests prove that:

- valid proof cases validate and digest deterministically;
- settled runtime overrides are rejected;
- contradictory context expectations are rejected;
- duplicate effect identities are rejected;
- hard metrics produce explicit pass/fail verdicts;
- evidence records carry machine verdicts;
- architecture-gap classes distinguish fixture/adapters/generic architecture/domain forks.

P8.02 may now build the reusable environment-pack/harness against this protocol without changing the protocol semantics silently.\n\nThe default-branch `Phase 8 Validation` workflow is the mandatory CI gate for Phase 8 proof-code changes.
