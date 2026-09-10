# Cosmos 1.6 P3.04 — Local Model Runtime Routes Certificate

**Task:** P3.04 — Implement local-model runtime routes

**Verdict:** COMPLETE (Local Model Runtime Adapter Certificate)

**Assurance Level:** Experimental (Local Model Runtime Adapter; not `Supported` or `Certified`)

**Date:** 2026-09-05

The `@cosmos-ai/model-gateway-local@0.1.0` package implements the `ModelGatewayAdapter` interface for local model runtimes — Ollama, LM Studio, llama.cpp, LocalAI, and vLLM — under the `local` endpoint class. The adapter supports live catalog discovery with offline fallback, explicit model pinning, zero data retention, secret isolation, `endpoint_class: "local"` with null gateway metadata (MG-N09), explicit null model revision (MG-N20), SSE stream normalization, robust error classification, pre-dispatch capability refusal (Verification Gate), and cryptographically sealed `RouteReceipt` emission.

## Architectural Scope & Conformance

The Local runtime gateway adapter operates under strict Cosmos architectural constraints:

1. **Attributable External Observation Only:**
   The adapter acts strictly as an external observation layer. It possesses zero Cosmos task authority, cannot modify task or session state, and cannot mutate context bundles or capability envelopes.

2. **Local Endpoint Class (MG-N09):**
   - `endpoint_class: "local"` on every descriptor and `actual_route`.
   - `gateway_id`, `gateway_version`, and `gateway_configuration_digest` are all `null` — local runtimes do not route through a remote gateway.
   - `region` and `observed_region` are `null` — local execution is region-agnostic.

3. **Model Revision Is Explicitly Null (MG-N20):**
   - Local models do not carry a pinned, semver-style revision; the runtime's `model_id` is treated as the full identifier.
   - `model_revision` is set to `null` on both the `ModelCapabilityDescriptor` and the `actual_route.model_revision` field of every receipt. The adapter never guesses, fabricates, or echoes a model revision for local models.

4. **Model Discovery & Explicit Route Pinning:**
   - Discovers models dynamically from the runtime's `/v1/models` (Ollama, LM Studio, vLLM) or `/api/tags` (Ollama native) endpoint and normalizes them into immutable `ModelCapabilityDescriptor` records.
   - Provides deterministic fallback catalog (`catalogFallback: MOCK_LOCAL_MODELS`) for fully offline operation and hermetic testing.
   - Supports capability overrides per model (`modelCapabilities: { [modelId]: { ... } }`) and a `defaultCapabilities` profile applied to all models from the runtime.

5. **Zero Data Retention / Zero Training Use:**
   - Local inference keeps all data on-host. There is no remote provider retention or training pipeline.
   - Emits receipts declaring `observed_retention_class: "none"`, `observed_training_use: false`, and `data_policy_profile_ref: "data-policy:local-only"`.

6. **Pre-Dispatch Verification Gate:**
   - Refuses a dispatch **before** any network activity when the routing request asks for capabilities the local model does not have:
     - Missing modality (e.g. requested `audio` on a text-only model) → `error_category: capability_mismatch`, `safe_provider_code: MODALITY_UNSUPPORTED`.
     - Required context tokens exceed the local model's context window → `error_category: capability_mismatch`, `safe_provider_code: CONTEXT_WINDOW_EXCEEDED`.
     - Required tool protocol not supported by the local model → `error_category: capability_mismatch`, `safe_provider_code: TOOL_PROTOCOL_UNSUPPORTED`.
   - Each refusal emits a canonical `RouteReceipt` with `dispatch_acceptance: "not_accepted"` and `response_digest: null` (no dispatch occurred).

7. **SSE Stream Normalization:**
   - Parses server-sent event streams into strictly ordered, monotonically sequenced `NormalizedStreamEvent` records (`dispatch.accepted`, `response.text_delta`, `response.tool_call_started`, `response.tool_call_delta`, `response.tool_call_completed`, `response.usage`, `response.completed`, `response.error`).
   - Accumulates tool-call fragments across chunks and emits `response.tool_call_completed` with a canonical `tool_call_digest` after stream completion.
   - Normalizes usage metrics (`input_tokens`, `output_tokens`) and tool-protocol detection (`json_schema` when tool-call deltas are observed).

8. **Robust Error Classification:**
   - HTTP 404 / "model not found" → `routing_failure` (non-retryable).
   - HTTP 400 with modality / context / tool mention → `capability_mismatch` (non-retryable).
   - HTTP 401 / 403 → `authentication_failed` (non-retryable).
   - HTTP 429 → `rate_limited` (retryable).
   - HTTP 502 / 503 / connection refused → `provider_unavailable` (retryable, fallback-eligible).
   - HTTP 408 / 504 / timeout → `timeout_before_acceptance` (retryable).

9. **Hard Invariant MG-N08 (Absolute Secret Isolation):**
   - Local runtimes are credential-free by design (no API keys, no Bearer tokens, no auth headers). The adapter enforces this at the type level: `credential_profile_ref` is `null` on every receipt.
   - Recursive sensitive-key inspection ensures zero leakage even if a developer accidentally injects a credential through config.

## Source Artifacts & Cryptographic Digests

The package source tree is sealed under `integrations/model-gateways/local/`:

- `package.json`: `sha256:96db6e634c7045b40bef4147d085dd740d235406328e544e676717d71606eeba`
- `tsconfig.json`: `sha256:e951ca8164dc3fa7b8429ef7cae9d4919af60a1971f8f33dfcae248591929a69`
- `src/index.ts`: `sha256:935a4152b34b1c52e93fd149c5069e0c278d13dfde3d6146143c342854118d1b`
- `src/types.ts`: `sha256:faa837da51ec659fbd07c9e0f4e42cc1582400b7e41ab2ac517a00641f65dda5`
- `src/client.ts`: `sha256:04850713e7551c464538511f931016b3776fbe886ea072d05ef1644667910d2c`
- `src/mapping.ts`: `sha256:2862593536c1a72ab73313319c8edd3e7b56d2daf2b2f17b2b80d5d779309e8b`
- `src/adapter.ts`: `sha256:2be08c95edb34f1df09474ba9270401d5bf67989a56080bb21f5769452ba7c5d`
- `src/env.d.ts`: `sha256:c9b95a10a72828ea181dc65b9a9d7ea73fbf6b54bdfeb7bf1e0f64e1730ff5e8`
- `tests/fixtures.ts`: `sha256:b56467b2b693b12be760700a1168e1a366be07986dd8c9af74c63f5d4c0caa74`
- `tests/adapter.spec.ts`: `sha256:f9f11d69d4b507fdc60ee6351d56620403442fe8d4791190936cf0d69a9c1fef`
- `tests/mapping.spec.ts`: `sha256:7c3007690510bca50861f3a61729dbe8a5c7418d5799b979e6ecf9751d7d9544`
- `tests/invariants.spec.ts`: `sha256:fc794dbcab89bd2edaf334e4ac81c4179e9dfcafec2efcfee5ca8e061bbc19f9`
- `tests/live.spec.ts`: `sha256:eccb88b8b0444a84df9ce43b162d9f7d1176047433fd8a7c029cd6827ec571c7`
- `scripts/generate_interop_receipts.mjs`: `sha256:900bfb6038538855638325c42d7921c1a5c63040ec102ea401c3621daed22c47`
- `tests/cosmos16/test_local_gateway.py`: `sha256:f8b91b45afdf917c26749552e612eb0fe66dedc87740bee54f63c48c97e18249`

## Verification Evidence Summary

- **TypeScript Vitest Suite:** 20 / 19 tests passed (1 live test cleanly skipped without a local runtime) — audited per `docs/verification/COSMOS-1.6-P3-AUDIT-REPORT.md`:
  - `tests/mapping.spec.ts`: 8 tests passed
  - `tests/adapter.spec.ts`: 7 tests passed
  - `tests/invariants.spec.ts`: 4 tests passed
  - `tests/live.spec.ts`: 1 test skipped (activated conditionally when a local runtime is reachable)
- **TypeScript Compiler (`tsc`):** Clean typecheck with 0 errors via `tsconfig.json`.
- **Python Cross-Language Tests:** 14 / 14 tests passed in `tests/cosmos16/test_local_gateway.py`.
- **Full Python Test Suite:** 141 / 141 tests passed across `tests/cosmos16` in 65.84s — no regressions introduced.
- **Model Route Receipt Conformance:** `tools/validate_model_route_receipts.py` passed all 4 generated fixtures (text success, tool-call success, pre-dispatch refusal, provider-unavailable) with 0 validation errors and digest match across all four.
- **Pre-Dispatch Verification Gate (MG-N09/MG-N11):** Scenario 3 of the interop script invokes the Verification Gate with a text-only model + dispatch options requiring audio. The gate refuses before any network activity, emits a `response.error` event with `error_category: capability_mismatch`, and the resulting `RouteReceipt` carries `dispatch_acceptance: "not_accepted"`, `response_digest: null`, and a valid canonical `receipt_digest`.
- **Pristine Upstream Checkout:** `C:\Temp\cosmos-dsh-clean-d347e703` verified clean (`git status` empty).

## Cross-Language Interoperability Coverage

The `scripts/generate_interop_receipts.mjs` script produces 4 canonical `RouteReceipt` fixtures for cross-language validation under `tools/validate_model_route_receipts.py`:

| # | Scenario | route_attempt_id | outcome | error_category | fallback_eligible |
|---|----------|------------------|---------|----------------|-------------------|
| 1 | Successful text dispatch | `attempt:local-text-success` | `completed` | — | `false` |
| 2 | Successful tool-call dispatch | `attempt:local-tool-success` | `completed` (`finish_reason: tool_calls`) | — | `false` |
| 3 | Pre-dispatch refusal (Verification Gate) | `attempt:local-pre-dispatch-refusal` | `failed` | `capability_mismatch` | `false` |
| 4 | Provider unavailable (simulated 503) | `attempt:local-provider-unavailable` | `failed` | `routing_failure` | `true` |

All four receipts carry:
- `endpoint_class: "local"` on `actual_route.endpoint_class`.
- `gateway_id`, `gateway_version`, `gateway_configuration_digest` all `null` (MG-N09).
- `model_revision: null` on both `actual_route.model_revision` and the embedded `ModelCapabilityDescriptor.model_revision` (MG-N20).
- `data_handling.observed_retention_class: "none"`, `data_handling.observed_training_use: false`, `data_policy_profile_ref: "data-policy:local-only"`.
- A valid canonical `receipt_digest` matching the document's `canonical_digest()` output.

## Certification Verdict & Next Step

Task P3.04 (Implement local-model runtime routes) is COMPLETE.
The Local model runtime adapter is certified under Experimental assurance.
Task P3.05 (Implement capability discovery and routing policy extraction) is the next approved Task in Workstream 3.
