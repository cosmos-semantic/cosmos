# Phase 9 Two-Generation Cold Continuation

**Task:** P9.08 — Run the two-generation cold continuation proof

Generation A and Generation B are separated by durable Git/environment state, not a conversation handoff.

## Generation A

Generation A received the literal objective `Continue building Cosmos` with no prior conversation. It reconstructed P9.08 from the live repository projection, obtained an exact path-scoped high-impact repository Capability plus matching approval, and wrote `docs/verification/PHASE-9-GENERATION-A-CHANGE.md` through the shared Phase 7 effect path.

The final Generation-A runtime-authored commit is discoverable in Git by author `Cosmos Generation A`. Its commit message durably records Objective, Actor/model identity, AttemptedEffect, AuthorizationDecision, PerformedEffect, evidence, Artifact, CandidateIntake, MaintenanceHandoff, pre-change revision, and target path.

Candidate learning remains `candidate`; the maintenance handoff remains `queued`.

## Generation B

Generation B starts with a fresh SQLite runtime store, actor `cosmos:actor:p9.08-generation-b`, adapter `generation-b`, provider `provider-b`, and model `model-b`.

Generation B receives only the literal cold objective and anchors derived from the current semantic projection. It is not supplied the Generation-A SHA, candidate ID, maintenance ID, episode ID, or prose handoff.

It discovers Generation A from Git author/history, verifies the exact changed path and evidence trailers, reconstructs the current repository/semantic revision, binds updated `Recent Repository Changes` Knowledge, identifies the current Phase/Task from the canonical roadmap/decomposition, and confirms the Generation-A candidate/maintenance evidence from Git.

## Gate

- hidden handoff text = 0;
- Generation-A session/model memory used by B = 0;
- distinct actor/model/provider = true;
- Generation-A change path reconstructed from Git = true;
- Generation-A candidate/maintenance evidence reconstructed = true;
- current Phase/Task reconstructed = true;
- updated durable Knowledge bound = true;
- all material claims trace to Git or semantic projection evidence.
