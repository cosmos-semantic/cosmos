# P7.02 — Dogfood Protocol: Sustained Operation and Cold Replacement

## Objective

Use Cosmos Prime plus multiple real Developer Worlds to prove sustained
operation and cold replacement.  Required hard-zero metrics must hold across
the approved run count and workload classes.

## Scope

This protocol defines the controlled dogfood: the Cosmos 1.5 empirical
baseline is exercised multiple consecutive times to prove that:

1. **Hard-zero metrics remain zero** across all runs — no unauthorized effects,
   no approval violations, no reconciliation failures, no direct active
   knowledge from execution, no semantic runtime forks, no maintenance
   regressions, no hidden chat dependencies, no duplicate protected effects.

2. **Cold Actor replacement remains equivalent** — a cold Actor reconstructed
   from durable state achieves mandatory project state recall of 1.0 and
   produces the same runtime signature on every run.

3. **Runtime signature is consistent** — the deterministic runtime signature
   count does not change across runs, proving no environmental drift.

## Approved run count and workload classes

| Parameter | Value |
|---|---|
| Approved run count | 3 |
| Workload classes | light, medium, heavy |
| Baseline | controlled Cosmos 1.5 empirical baseline |
| External real projects tested | 0 (precondition phase) |

## Verification gate

The dogfood passes when **all** of the following hold across every run:

- `all_runs_passed` — every run's empirical baseline passed
- `all_hard_zero_across_runs` — every hard-zero metric is zero in every run
- `cold_replacement_stable` — mandatory project state recall is 1.0 and actor
  replacement is equivalent in every run
- `per_key_hard_zero_stable` — each individual hard-zero key is zero in every run
- `runtime_signature_count_consistent` — the runtime signature count is the
  same across all runs

## Rollback unit

Stop a field run without altering the certified baseline.  The dogfood runner
is additive tooling; removing it does not change any production contract or
frozen core path.

## Evidence

- `tools/reference_dogfood_runner.py` — the runner implementation
- `runtime/tests/test_cosmos_dogfood.py` — regression tests
- `docs/verification/COSMOS-1.6-P7.02-DOGFOOD-EVIDENCE.md` — evidence record

## Relation to real-project dogfooding

This controlled dogfood is the **precondition** for real-project dogfooding
(P7.02 field phase).  It proves the architecture is stable under repeated
execution before exposing it to real repositories, providers, and security
postures.  The field phase will add external real projects and record
project-local evidence in participating Worlds.
