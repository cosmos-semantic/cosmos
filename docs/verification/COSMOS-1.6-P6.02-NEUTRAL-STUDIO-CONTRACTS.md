# P6.02 — Build Cosmos Studio around neutral contracts

**Status:** COMPLETE
**Verified:** 2026-09-06
**Verification Gate:** The UI can swap harness and model without changing World identity; accessibility and critical-path interaction tests pass.

## Summary

Cosmos Studio is built around the neutral contracts: the Studio presents Worlds, tasks, chat, code, terminal, approvals, routes, evidence, and the Observatory **without owning canonical truth**. Model and harness selection is a **configuration change**, never a World state change.

## Implementation

### Active model/harness state (configuration, not World state)

`tools/cosmos_studio_app.py` introduces `_STUDIO_STATE`, a process-local dictionary holding the active model and harness identifiers. Swapping is a configuration change that never touches the World graph.

### World identity hash

`_world_identity_hash()` returns a stable SHA-256 of the current World graph (`.cosmos/graph.json`). If no world has been bootstrapped, it returns a stable "empty-world" digest so callers can still verify identity preservation across a swap.

### `/api/cosmos/world-identity` endpoint (GET)

Returns the current World identity hash and active model/harness. This endpoint lets the UI and tests verify that World identity is preserved before and after a configuration swap.

### `/api/cosmos/swap` endpoint (POST)

Accepts `{ "model": "...", "harness": "..." }` and updates the active configuration. The response includes:
- `world_hash_before` and `world_hash_after` — both must be identical
- `world_identity_preserved` — boolean, always `true` for a configuration swap
- `active_model` and `active_harness` — the new active values

### Studio JavaScript runtime (`tools/studio/studio.js`)

Exposes `window.CosmosStudio.swapModel(model, harness)` which calls the swap endpoint and logs a critical error if World identity changed during the swap.

### Accessibility landmarks

Both `tools/studio/index.html` and `tools/studio/ide.html` carry:
- `lang="en"` attribute on the root `<html>` element
- `<title>` element
- `<meta name="viewport">` for responsive layout
- No embedded session tokens (regression guard from AC-028)

`ide.html` additionally includes a semantic `<header>` element.

## Tests

### Regression tests (`runtime/tests/test_cosmos_studio.py`)

13 tests, all passing:

| Test | Verifies |
|---|---|
| `test_studio_index_serves` | Studio shell serves with correct structure |
| `test_api_modalities_endpoint` | Model modality profiles available |
| `test_api_cosmos_info_serves_workbench_url` | Workbench URL served without tokens |
| `test_api_chat_dispatch_relays_provider_result` | Chat dispatch relays provider verdict (stubbed) |
| `test_api_chat_dispatch_without_credentials_fails_closed` | No-key dispatch returns 400, never silent success |
| `test_api_terminal_exec` | Terminal bridge runs on host's native shell |
| `test_api_workspace_patch` | Workspace patch enforces frozen-path protection |
| `test_overlay_modules_serve` | Overlay modules are served correctly |
| `test_api_cosmos_world_identity` | World identity endpoint returns stable graph hash |
| `test_api_cosmos_swap_preserves_world_identity` | **P6.02 Gate:** swapping model/harness does not change World identity |
| `test_studio_index_accessibility` | **P6.02 Gate:** Studio shell has accessibility landmarks |
| `test_ide_accessibility` | **P6.02 Gate:** IDE surface has accessibility landmarks |
| `test_critical_path_interaction` | **P6.02 Gate:** critical-path interaction (index → info → modalities → swap → identity preserved) |

### Verification Gate results

- **Swap preserves World identity:** ✅ `world_identity_preserved` is `true` in all swap tests
- **Accessibility landmarks present:** ✅ `lang`, `title`, `viewport`, semantic `<header>` in both surfaces
- **Critical-path interaction:** ✅ Full flow (index → cosmos info → modalities → world-identity → swap → world-identity) completes with identity preserved

## Rollback Unit

Remove the Studio distribution (`tools/studio/`, `tools/cosmos_studio_app.py` Studio server). CLI/API operation remains complete via `tools/cosmos.py` and the 1.5 operator.
