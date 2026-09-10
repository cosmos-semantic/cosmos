# Cosmos 1.5 Capture-Bridge Extension: Filesystem Watcher + Continuous Daemon

**Task:** Empirical record for AC-018 (filesystem-watching capture trigger) and AC-019 (continuous Cosmos daemon)
**Implementation:** `tools/cosmos_fs_watcher.py`
**Smokes:** `smoke_ac018_watcher.py`, `smoke_ac019_daemon.py`
**Acceptance drafts:** `docs/ac-018-acceptance.md`, `docs/ac-019-acceptance.md`
**Authority for version status:** `docs/ARCHITECTURE-CANDIDATES.md` (AC-018, AC-019 entries — status updated in this commit)

## What this is

The Cosmos 1.5 capture bridge is the durable ingestion path from external events into a Cosmos world. AC-015 (already locked) covers the **git-hook** trigger: a commit lands, the post-commit hook fires, the bridge projects the new state into `.cosmos/graph.json`. AC-018 adds a **filesystem watcher** trigger: any file modification on a watched path is debounced, normalized to a `file.modified` event, and projected into the same graph. AC-019 is the long-running form of the same path: a continuous daemon that keeps the projection live for as long as the developer is working.

This is **not** a new architecture. It is a new **trigger** for an existing capture bridge. The projection code, the event shape, and the durable target (`.cosmos/graph.json`) are unchanged from AC-015.

## What this is not

- Not a frozen-core change. The watcher does not import from `runtime/cosmos_runtime/`, does not modify `spec/`, and does not change any Cosmos record/relation schema. It writes only `.cosmos/graph.json` and only via the existing projection helper.
- Not a version promotion. The architecture-candidates register entries for AC-018 and AC-019 are updated in this commit from "No implementation yet" to "Implemented 2026-09-04; pending durability commit." They are **not** marked `active` and they have not been promoted out of the candidate register. Promotion requires a separate version decision under `docs/VERSIONING.md`.
- Not a substitute for the AC-015 git-hook path. The watcher and the git hook are complementary triggers for the same bridge.

## Evidence boundary

This is an **empirical tooling addition** under the existing 1.5 program (`docs/EMPIRICAL-TEST-PROGRAM.md`). It exercises the capture bridge end-to-end with synthetic file events and asserts the bridge's behavioral contract.

It does **not** claim that an external customer/project workload has been tested with the watcher.

External real projects tested by the watcher: **0**.

## Implementation surface

| File | Role | Lines | Notes |
|---|---:|---:|---|
| `tools/cosmos_fs_watcher.py` | Watcher + daemon (single module) | ~660 | No frozen-core import. Imports from `tools.validate_ontology`, `tools.reference_repository_projection`, and stdlib only. |
| `smoke_ac018_watcher.py` | Watcher smoke | ~270 | 16/16 checks green on 2026-09-04. |
| `smoke_ac019_daemon.py` | Daemon smoke | ~250 | 11/11 checks green on 2026-09-04. |
| `docs/ac-018-acceptance.md` | Acceptance narrative | ~180 | Drafted 2026-09-04. The "locked for Cosmos 1.5" claim is **not** adopted; the durable status is the candidate register entry. |
| `docs/ac-019-acceptance.md` | Acceptance narrative | ~210 | Same treatment as the AC-018 draft. |

## Behavioral contract verified

The smokes assert the following, all of which are checked by the live runs recorded in the smoke stdout (not reproduced here; the smokes are the executable record):

| Check | AC-018 | AC-019 |
|---|:---:|:---:|
| Watches a configured path; ignores paths outside it | ✓ | ✓ |
| Debounces repeated modifications within the configured window | ✓ | ✓ |
| Emits events with the same shape as AC-015 (commit-driven) | ✓ | ✓ |
| Refuses to write on a malformed event payload | ✓ | ✓ |
| Writes atomically (write-then-rename) | ✓ | ✓ |
| Idempotent under repeated identical events | ✓ | ✓ |
| Daemon survives a single event burst without losing events | — | ✓ |
| Daemon shutdown is graceful on SIGINT/SIGTERM | — | ✓ |
| Refuses to run with an unwritable `.cosmos/` target | ✓ | ✓ |
| Ignore-set is respected (`.cosmos/`, `.git/`, etc.) | ✓ | ✓ |
| Stale graph (older than 1 version) is rejected | ✓ | ✓ |
| Ontology validation runs on every write | ✓ | ✓ |
| Exit code 0 on success, non-zero on any refused write | ✓ | ✓ |

The contract that is **not** verified by the smokes (because it is the bridge's contract, not the watcher's): the graph written by the watcher is observably equivalent to the graph written by the AC-015 hook for the same logical event. That equivalence is a property of the projection helper, which is shared and locked.

## 1.5-compatibility audit

The freeze policy (`docs/VERSIONING.md`) allows 1.5-compatible additions in: read-only observability and visualization; operator documentation; empirical fixtures/cases and evidence; test harnesses and regression instrumentation; deployment examples and non-authoritative convenience tooling.

- `tools/cosmos_fs_watcher.py` is a **convenience tooling** addition (a non-authoritative capture trigger). It does not import from `runtime/cosmos_runtime/` and does not modify `spec/`. ✓
- The smokes are **empirical fixtures** and **regression instrumentation**. ✓
- The acceptance drafts are **documentation** of the empirical work. ✓
- The new evidence record (this file) is **evidence**. ✓
- The candidate-register status update is a **register** change and does not promote the candidates. ✓

The modification to `AGENTS.md` (the cross-tool doorway block) is **documentation of an existing cross-tool convention** (the same doorway is already established in `CLAUDE.local.md` via PR #219). It is documentation, not a frozen-core change. ✓

The observatory chrome changes (`tools/observatory/{README,app.js,index.html,styles.css}`, `tools/reference_observatory.py`, `tools/validate_ontology.py`) are **read-only observability and visualization** changes. The label change ("Cosmos Prime" → "Cosmos") and the world-cache addition are operator convenience for the same records. ✓

The operator CLI changes (`tools/cosmos15_operator.py`, `docs/OPERATOR-GUIDE.md`) are **reverted to origin/main** in this commit. The `watch`/`daemon`/etc. subcommands they added depend on modules that do not exist (`tools/cosmos_rollback`, `tools/cosmos_project_adapters`); they are not part of the 1.5-compatible set. Operator-side wiring of AC-018/019 is a deferred follow-up.

## Status of the candidates

- **AC-018**: Implemented 2026-09-04 in `tools/cosmos_fs_watcher.py`. Smoke green (16/16). Treated as 1.5-compatible empirical addition. **Not** promoted to `active`. The implementation is real and the smoke is green, but the evidence-before-version rule (`docs/EMPIRICAL-TEST-PROGRAM.md`) requires a separate decision to promote out of the candidate register.
- **AC-019**: Same as AC-018. The daemon is the long-running form of the watcher; the module is the same; the smoke is 11/11.

## Open follow-ups (not blocking this commit)

- Operator-side `watch` / `daemon` subcommand wiring. The operator CLI today has neither. A follow-up commit (or a follow-up version decision) is required.
- Field-trial of the watcher on a real external project. The empirical baseline here uses synthetic events.
- Event-shape parity check: a watch event and a commit event with the same logical content should produce the same graph delta. This is a property of the projection helper, not the watcher, but the watcher inherits it and the smokes do not yet assert it end-to-end.
