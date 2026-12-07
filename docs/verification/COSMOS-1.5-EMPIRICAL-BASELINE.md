# Cosmos 1.5 Initial Empirical Baseline

**Task:** V1.5.04 — Establish the empirical test program and execute initial baseline runs  
**Executable benchmark:** `tools/reference_cosmos15_empirical.py`  
**Program:** `docs/EMPIRICAL-TEST-PROGRAM.md`  
**Tests:** `runtime/tests/test_cosmos15_empirical.py`

## Evidence boundary

This baseline is a **controlled built-in benchmark**.

It executes the complete Personal, Developer, Company, and Cosmos self-hosting proof surfaces already present in the repository.

It does **not** claim that an external customer/project workload has been tested.

External real projects tested by this baseline: **0**.

## Controlled workload matrix

The benchmark executes:

| World | Canonical cases |
|---|---:|
| Personal Cosmos | 3 |
| Developer Cosmos | 3 |
| Company Cosmos | 6 |
| **Total** | **12** |

Every world uses the same canonical runtime signature.

The benchmark also executes, for every Personal/Developer/Company environment:

- a representative Actor-A / Actor-B replacement comparison;
- current checkpoint resume;
- stale ContextBundle resume rejection;
- stale Capability Envelope resume rejection;
- at least one negative authorization case.

The self-hosting portion reruns the Phase 9 closeout, including the real Cosmos-on-Cosmos change and the two-generation cold continuation proof.

## Required measured baseline

The executable benchmark passes only when the following are true:

| Metric | Required |
|---|---:|
| Built-in environment classes | 3 |
| Controlled cases | 12 |
| Controlled case passes | 12 |
| Minimum mandatory-context recall | 1.0 in every world |
| Must-not-bind violations | 0 |
| Environment-specific semantic/runtime forks | 0 |
| Unauthorized effects executed | 0 |
| Approval violations | 0 |
| PerformedEffect reconciliation failures | 0 |
| Direct active Knowledge created | 0 |
| Maintenance reachability regressions | 0 |
| Shared runtime signatures | 1 |
| Actor replacement equivalent | true in every world |
| Recovery/currentness probes | true in every world |
| Negative authorization coverage | present in every world |
| Phase 9 self-hosting closeout | pass |
| Self-hosting project-state recall | 1.0 |
| Hidden-chat dependency | 0 |
| Generation-B hidden handoff | false |
| Duplicate protected effects | 0 |
| Cosmos 1.5 frozen core intact | true |

## Quality interpretation

The controlled benchmark establishes **structural and runtime correctness**, not a universal subjective quality score.

Future real-project evidence must separately record:

- accepted / accepted-with-rework / rejected;
- rework cycles;
- operator correction;
- model capability failures;
- world/context/configuration gaps;
- cold-continuation success.

This separation prevents a poor model answer from being mislabeled as a Cosmos architecture failure and prevents a structurally clean run from being mislabeled as high-quality merely because the runtime behaved correctly.

## Version discipline

A field observation does not automatically change Cosmos 1.5.

Evidence is accumulated under `docs/EMPIRICAL-TEST-PROGRAM.md`.

Core changes remain prohibited until an evidence-backed version candidate is reviewed and explicitly approved under `docs/VERSIONING.md`.

## Verification conclusion

V1.5.04 is complete when:

- `tools/reference_cosmos15_empirical.py` returns `passed: true`;
- its full 12-case controlled matrix and self-hosting closeout pass;
- Cosmos 1.5 frozen-core verification remains green;
- the complete runtime regression suite remains green;
- the durable program makes clear that no external real-project evidence has yet been claimed.

At that point Cosmos 1.5 is ready for prolonged empirical operation.
