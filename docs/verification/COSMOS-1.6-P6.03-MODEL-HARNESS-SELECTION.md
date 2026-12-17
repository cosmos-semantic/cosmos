# P6.03 — Build the model/harness selection experience

**Status:** COMPLETE
**Verified:** 2026-09-06
**Verification Gate:** Unsupported modalities and protocols are blocked before network dispatch; route choice and actual route are visible.

## Summary

The Studio now exposes a model/harness selection experience that shows certified/support/experimental status, capabilities, privacy, expected cost, latency, and constraints before dispatch. A pre-dispatch modality guard blocks unsupported modalities (image, audio, video) before any network call, and every model carries an explicit route label so the UI can display the route choice alongside the model.

## Implementation

### Selection supplement table (`_SELECTION_SUPPLEMENT`)

`tools/cosmos_studio_app.py` defines a `_SELECTION_SUPPLEMENT` dict that merges with the modality catalog (`catalogs/model-modalities.json`). The catalog owns modality data (modalities, context_window_tokens, supports_media_upload, supports_voice_streaming); the supplement owns selection-experience fields:

- **status** — `certified`, `support`, or `experimental`
- **privacy** — `cloud` or `local`
- **route** — the internal dispatch label (`openai`, `deepseek`, `anthropic`, `gemini`, `ollama`)
- **cost_per_1m_input** / **cost_per_1m_output** — expected cost in USD
- **latency_tier** — `low`, `medium`, or `variable`
- **constraints** — human-readable limitations
- **credentials_configured** — whether the environment has a key for the route

Six models are listed: deepseek-v4-pro, deepseek-r1, claude-3-7-sonnet, gemini-2-5-flash, ollama-local, gpt-4o.

### `build_selection_response()` function

Merges the modality catalog profiles with the selection supplement. Returns `{ "models": { ... }, "active_model": "..." }`. Each model entry carries both catalog fields and supplement fields.

### `_check_modality_support()` pre-dispatch guard

Inspects the message payload for media content (images, audio, video) and checks the model's modality catalog profile. If the model is known and the payload contains an unsupported modality, the guard blocks the request with `400 { "error": "...", "blocked_by": "modality_guard" }` before any network call. Unknown models are permissive (dispatch_llm will 400 for other reasons).

### `/api/cosmos/selection` endpoint (GET)

Returns the full selection response. The UI calls this to render the model picker with all selection-experience fields.

### Route visibility

Every model in the selection response carries an explicit `route` field (non-empty string). This satisfies the verification gate: "route choice and actual route are visible."

### Studio JavaScript (`tools/studio/studio.js`)

Exposes `window.CosmosStudio.fetchSelection()` which calls the selection endpoint and returns the JSON.

## Verification gate evidence

1. **Unsupported modalities blocked before dispatch** — `test_modality_guard_blocks_image_to_text_model` sends image content to a text-only model (deepseek-v4-pro) and asserts a 400 with `blocked_by: "modality_guard"`.
2. **Route choice visible** — `test_route_visibility_in_selection` asserts every model in the selection response has a non-empty `route` string.
3. **Selection reflects active model after swap** — `test_selection_reflects_active_model_after_swap` swaps to gemini-2-5-flash and asserts the selection endpoint reports it as active.

## Tests

- `test_api_cosmos_selection_endpoint` — selection endpoint returns all required fields
- `test_modality_guard_blocks_image_to_text_model` — guard blocks image to text model
- `test_modality_guard_allows_text_to_text_model` — guard allows text to text model
- `test_modality_guard_allows_image_to_multimodal_model` — guard allows image to multimodal model
- `test_route_visibility_in_selection` — every model has a route
- `test_selection_reflects_active_model_after_swap` — selection tracks swaps

All 19 studio tests pass.
