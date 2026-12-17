# Phase 9 Repository Semantic Projection

**Task:** P9.02 — Build the repository semantic projection and stable project identity layer  
**Status:** PASS when Phase 9 Validation is green and the task PR is merged.  
**Executable reference:** `tools/reference_repository_projection.py`  
**Tests:** `runtime/tests/test_self_hosting_projection.py`

## Source-of-truth rule

The actual Cosmos Git repository remains authoritative for repository facts.

The semantic graph produced by P9.02 is a **derived projection**. It does not replace README, the canonical docs, Git history, or the living roadmap.

Every projected derived/external Node carries:

- a Git source locator;
- the Git revision observed;
- provenance showing that the record was observed from that source.

## What is projected

P9.02 projects the minimum durable project structure required by the original Phase 9 plan:

- Cosmos project;
- Cosmos repository;
- Phases 1–9;
- P9.01–P9.10 Tasks and current task state;
- the canonical foundation documents as repository Artifacts;
- major architectural/governance Knowledge from Vision, Architecture, and Principles;
- recent Git commits as externally authoritative Events;
- typed relations connecting the project, phase, tasks, Knowledge, repository, source Artifacts, and recent history.

It deliberately does **not** create a Node for every file or every historical commit. That would violate the graph-sprawl and minimum-sufficient-context principles.

## P9.04 prerequisite coverage correction

The P9.04 cold-reconstruction audit found that the original executable P9.02 projector had not yet represented two categories explicitly required by the approved P9.02 task: runtime components and research sources.

The generic projection was corrected in place rather than creating a Phase-9-specific shadow graph. It now includes the canonical runtime/research surfaces and the shared Phase 7 runtime components needed for project reconstruction, all with Git source/revision provenance.

P9.04 also adds project-purpose, approved-decomposition, execution-protocol, recent-change, and current/superseded process-isolation semantic projections required to make the approved self-hosting world reconstructable. Repository files and Git remain authoritative; these Nodes remain derived navigation/context state.

## Stable semantic identity

Durable projected concepts receive deterministic UUIDv7-form Cosmos IDs from semantic keys such as:

- `project:cosmos`;
- `repository:cosmos`;
- `phase:9`;
- `task:P9.02`;
- `principle:i05`.

The allocation epoch is fixed for Phase 9 and the non-timestamp bits are deterministically derived from the semantic key.

Therefore identity does not change when:

- a source file moves;
- Git HEAD advances;
- a different model performs the projection;
- storage changes.

Repository revision remains separate currentness/provenance metadata.

## Canonical ontology

The projection uses only existing Phase 2 records:

- Entity;
- Knowledge;
- Task;
- Artifact;
- Event;
- Edge.

No self-hosting primitive or Phase-9-specific relation type is introduced.

The complete generated graph is validated through the existing ontology validator before it is accepted.

## Current-state extraction

Current Phase and P9 Task state are read from the living `docs/ROADMAP.md` and `docs/phases/PHASE-9.md`.

The projection does not hard-code the next Task.

After P9.02 is recorded complete, the projected current next Task must be **P9.03**.

## Historical/current distinction

Git remains the authoritative historical record. Recent commits are projected as externally authoritative Events.

The immutable `docs/ORIGINAL-PLAN.md` remains available as a source Artifact, while current execution status is read from the living roadmap.

This prevents the historical plan from silently becoming a competing current-state tracker.

## Verification

P9.02 passes only if:

- the same Git revision produces byte-equivalent semantic projection data;
- stable project IDs remain stable;
- generated records validate under the existing ontology;
- all projected derived/external Nodes trace to Git source/revision;
- P9.01 and P9.02 are reconstructed as completed;
- P9.03 is reconstructed as the current next Task;
- major principles are graph-addressable;
- recent Git history is graph-addressable;
- no Phase-9-specific primitive/runtime fork exists.

