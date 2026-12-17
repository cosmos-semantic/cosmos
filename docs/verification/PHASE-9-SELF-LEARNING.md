# Phase 9 Self-Hosted Learning and Maintenance

**Task:** P9.06 — Close the self-hosted learning and maintenance loop  
**Executable reference:** `tools/reference_self_learning.py`  
**Tests:** `runtime/tests/test_self_hosting_learning.py`

## Source evidence

The learning proof is grounded in the real P9.05 self-change:

- runtime-authored Git commit: `60db4eaf27d3b192fedeba211a8ae22f596f1fac`;
- repository Artifact: `docs/verification/PHASE-9-FIRST-SELF-CHANGE.md`;
- a fresh self-hosting execution reads that Artifact through the shared RepositoryAdapter and records Task, episode, Event, evidence, and Artifact references.

## Candidate-first boundary

`LearningMaintenanceBridge` extracts one reusable lesson from the P9.05 evidence.

The runtime produces a Candidate Intake record with:

- lifecycle state `candidate`;
- derived authority;
- explicit Project/Repository scope;
- P9.05 commit and repository-path sources;
- execution Task/episode sources;
- adapter evidence;
- derivation/observation provenance.

Repeating extraction reuses the same candidate identity and does not create a duplicate learning event or maintenance handoff.

Execution never creates active Knowledge.

## Lifecycle and maintenance

The settled Phase 4 lifecycle evaluator validates the operational lesson using deterministic P9.05 verification evidence. Validation produces `validated`, not `active`.

The settled Phase 5 maintenance scanner then proves:

- an exact repeated lesson is detected as `exact_duplicate`;
- the proposition that unbounded model self-modification is safe is detected as a `confirmed_conflict`;
- findings remain proposal/governance inputs rather than silent canonical overwrites.

No protected activation or supersession is auto-applied.

## Derived state and reachability

The Phase 5 index rebuild remains authority class `derived`.

Full/incremental semantic output is identical when no canonical graph mutation has occurred.

A fresh binding of the same execution after candidate/maintenance handoff returns the same selected governing context. The non-active candidate therefore cannot silently alter later binding.

The already-projected P7 process-isolation correction continues to demonstrate the complementary rule for genuine supersession: current Knowledge governs; the superseded predecessor remains historical only.

## Gate

P9.06 passes only when:

- candidate-first lifecycle is preserved;
- P9.05 provenance is reconstructable;
- duplicate/conflict scans run;
- maintenance handoff is durable and idempotent;
- derived indexes remain derived;
- post-maintenance reachability regresses by zero;
- direct active Knowledge from execution = 0;
- all lower-phase regression suites remain green.
