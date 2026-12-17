# COSMOS 1.6 — P6.01 One-Command Onboarding

## Status

COMPLETE — unified CLI, idempotent bootstrap, githooks, live-read activation, and smoke/regression evidence verified on 2026-09-06.

## Objective

Provide a single developer-facing entry point that takes a developer from "I have a Git repo" to "Cosmos is active and I can open the Studio" in one command, without requiring knowledge of the 1.5 operator subcommands.

## Target Files

- `tools/cosmos.py` — unified CLI with `init`, `open`, `status`, `validate`, `doctor` subcommands.
- `runtime/tests/test_cosmos_onboarding.py` — regression suite (6 tests).
- `smoke_cosmos_onboarding.py` — process-level smoke exercising the CLI end-to-end.
- `docs/OPERATOR-GUIDE.md` — updated with the 1.6 one-command onboarding section.

## Contract

```text
cosmos init <path>     bootstrap a World around an existing Git repo
cosmos open <path>     launch Cosmos Studio (default) or Observatory (--observatory)
cosmos status <path>   show World health and activation state
cosmos validate <path> validate the environment pack
cosmos doctor <path>   self-check hooks, gates, and .cosmos/ contents
```

### `cosmos init`

1. Bootstraps the project as a Developer Cosmos world (creates `cosmos.environment.json`, `.cosmos/graph.json`, `.cosmos/first-inspection.json`, `.cosmos/actor-scripts.json`, `.cosmos/learning.json`).
2. Installs cosmos-managed githooks (`post-commit`, `post-checkout`, `post-merge`) into `.githooks/`.
3. Runs a live-read inspection into `.cosmos/runtime.sqlite3` (activation step).
4. Prints the Studio and Observatory URLs.

Idempotent: if `cosmos.environment.json` already exists, bootstrap is skipped and only githooks + live-read are refreshed.

### `cosmos open`

- Default: launches Cosmos Studio (`tools/cosmos_studio_app.py`) on port 8766.
- `--observatory`: launches the reference Observatory (`tools/reference_observatory.py`) on port 7777.
- `--port N`: overrides the default port.
- `--browser-only`: opens in default browser instead of a native window (Studio).
- If the World is not yet bootstrapped, runs `init` first (idempotent).

### `cosmos status`

Reports project-level World state: manifest existence, environment metadata (id, kind, node/edge counts, case IDs, resource count), pack validity, runtime DB existence, hook status, and global frozen-core drift.

### `cosmos validate`

Validates the environment pack and prints the structured result (environment_id, node/edge counts, case IDs, resource count).

### `cosmos doctor`

Delegates to the 1.5 doctor (`tools/cosmos_doctor.py`): hook-status age, `.cosmos/` contents, and constitutional gates.

## Design decisions

1. **The 1.5 operator is not replaced.** `tools/cosmos.py` wraps the 1.5 primitives (`bootstrap_developer_project`, `_install_githooks`, `live_read_inspection`, `validate_pack`, `status`, `run_doctor`) into a single developer-facing flow. The 1.5 operator remains canonical and unchanged.

2. **Studio is the primary 1.6 product surface.** `cosmos open` defaults to Studio, not the Observatory, because Studio is the sovereign workbench that the 1.6 workstreams (AC-028, AC-021, AC-022) built around.

3. **Idempotency is a contract, not a convenience.** `cosmos init` must be safe to re-run at any time. If the manifest exists, bootstrap is skipped; githooks and live-read are always refreshed.

4. **The unified CLI lives outside the frozen core.** `tools/cosmos.py` is additive tooling, not a modification to `runtime/cosmos_runtime/`. The freeze guard reports drift; the 1.6 regression authority is the immutable release archive, not the live-tree freeze.

## Verification Gate

- [x] `cosmos init` creates manifest, `.cosmos/graph.json`, `.githooks/`, `.cosmos/runtime.sqlite3`.
- [x] `cosmos init` is idempotent (second run is a no-op on bootstrap).
- [x] `cosmos status` returns 0 and reports `world_initialized: true`, `pack_valid: true`.
- [x] `cosmos status` returns 1 and prints a hint when no World exists.
- [x] `cosmos validate` returns 0 after init.
- [x] `cosmos validate` returns 1 and prints a hint without a manifest.
- [x] Regression suite: 6 tests pass (`runtime/tests/test_cosmos_onboarding.py`).
- [x] Smoke: `smoke_cosmos_onboarding.py` exits 0.

## Rollback Unit

Remove `tools/cosmos.py`, `runtime/tests/test_cosmos_onboarding.py`, and `smoke_cosmos_onboarding.py`. The 1.5 operator and all underlying primitives remain intact. No canonical World state changes.
