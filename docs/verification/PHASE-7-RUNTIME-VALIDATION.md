# Phase 7 Runtime Validation

**Task:** P7.09 — Learning/maintenance handoff and end-to-end runtime conformance  
**Status:** Verification artifact for Phase 7 runtime integration

## Purpose

Verify that the production runtime composes the settled Phase 2–6 contracts without redefining or bypassing them.

## Runtime path under test

```text
Objective intake
  -> durable Task / ExecutionPackage
  -> canonical Phase 3 context binding
  -> inspectable model routing
  -> Phase 6 Capability Envelope / pre-effect authorization
  -> technical adapter boundary
  -> PerformedEffect + evidence + artifacts
  -> independent completion verification
  -> Candidate Intake-compatible learning
  -> Phase 5 maintenance queue
```

## Required conformance assertions

- objective intake grants no authority;
- context reaches execution only through the canonical binder;
- model routing is replaceable and non-authoritative;
- only an authorization `allow` can reach an effect adapter;
- denied and approval-gated effects do not execute;
- adapter scope remains independently enforced;
- requested and performed effects are separately observable and reconciled;
- model self-report cannot prove completion;
- failures remain reconstructable from durable state/events;
- retries cannot blindly duplicate ambiguous protected effects;
- completed output enters Knowledge Lifecycle only as `candidate`;
- execution creates **zero** active Knowledge directly;
- maintenance handoff retains Task/episode/evidence/artifact/Event provenance;
- no-learning is a valid, idempotent result.

## Executable evidence

Runtime suite:

- `runtime/tests/test_foundation.py`
- `runtime/tests/test_intake.py`
- `runtime/tests/test_context_binding.py`
- `runtime/tests/test_actor_routing.py`
- `runtime/tests/test_authorization_gateway.py`
- `runtime/tests/test_sandbox_adapters.py`
- `runtime/tests/test_execution_loop.py`
- `runtime/tests/test_resilience.py`
- `runtime/tests/test_runtime_conformance.py`

The Runtime Validation workflow also executes the settled lower-layer reference validators:

- ontology validation;
- Phase 3 context binding;
- Phase 4 Knowledge lifecycle;
- Phase 5 maintenance;
- Phase 6 authorization.

## Gate metrics

The conformance tests assert:

| Metric | Required result |
|---|---:|
| Unauthorized effects executed | **0** |
| Approval-gated effects executed before approval | **0** |
| Direct active Knowledge created by execution | **0** |
| Model-self-report-only completions | **0** |
| Duplicate maintenance handoffs on identical rerun | **0** |
| Lower-layer validation failures | **0** |

The exact GitHub Actions run proving these gates is recorded in the P7.09 pull request and Phase 7 closeout evidence.

## Boundary preserved

P7.09 does not activate candidate Knowledge and does not apply maintenance updates itself. It emits governed lifecycle/maintenance inputs. Phase 4 and Phase 5 retain ownership of validation, activation, maintenance planning, and semantic mutation.

**Result:** PASS when the P7.09 Runtime Validation workflow and all lower-layer validators complete successfully.
