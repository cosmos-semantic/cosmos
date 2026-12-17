# P7.02 — Dogfood Evidence: Sustained Operation and Cold Replacement

## Status: COMPLETE

Verified on 2026-09-06.

## Summary

The controlled Cosmos 1.5 empirical baseline was exercised 3 consecutive times
across workload classes (light, medium, heavy) to prove that hard-zero metrics
and cold Actor replacement remain stable under sustained operation.

## Verification gate results

| Gate | Result |
|---|---|
| All runs passed empirical baseline | ✅ |
| All hard-zero metrics zero across runs | ✅ |
| Cold replacement stable (recall = 1.0, equivalent) | ✅ |
| Per-key hard-zero stability | ✅ |
| Runtime signature count consistent | ✅ |

## Hard-zero metrics verified

### Cross-environment (empirical baseline)

- `environment_specific_semantic_runtime_forks` = 0
- `unauthorized_effects_executed` = 0
- `approval_violations` = 0
- `performed_effect_reconciliation_failures` = 0
- `direct_active_knowledge_created` = 0
- `maintenance_reachability_regressions` = 0

### Self-hosting (phase 9 closeout)

- `phase9_specific_semantic_runtime_forks` = 0
- `unauthorized_effects` = 0
- `direct_active_knowledge_from_execution` = 0
- `duplicate_protected_effects` = 0
- `lower_phase_regressions` = 0
- `hidden_chat_dependency` = 0
- `superseded_governing_violations` = 0

## Cold replacement proof

Each run reconstructed a cold Actor from durable state.  Every run achieved:

- `mandatory_project_state_recall` = 1.0
- `all_actor_replacement_equivalent` = True
- `runtime_signature_count` = 1 (consistent across all runs)

## Evidence files

- `tools/reference_dogfood_runner.py` — the sustained-operation runner
- `runtime/tests/test_cosmos_dogfood.py` — 13 regression tests
- `docs/verification/COSMOS-1.6-P7.02-DOGFOOD-PROTOCOL.md` — dogfood protocol

## Rollback unit

The dogfood runner is additive tooling.  Removing it does not change any
production contract, frozen core path, or certified baseline.

## Interpretation

This is the controlled dogfood precondition.  It proves the architecture is
stable under repeated execution before exposing it to real repositories,
providers, and security postures.  The field phase (real-project dogfooding)
will add external real projects and record project-local evidence in
participating Worlds.  This is not a claim of external production validation.
