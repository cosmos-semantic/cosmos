# Cosmos 1.6 P3.02 — OpenRouter Integration Certificate

**Task:** P3.02 — Implement OpenRouter integration

**Verdict:** COMPLETE (OpenRouter Gateway Adapter Certificate)

**Assurance Level:** Experimental (Hosted Model Gateway Adapter; not `Supported` or `Certified`)

**Date:** 2026-09-05

The `@cosmos-ai/model-gateway-openrouter@0.1.0` package implements the `ModelGatewayAdapter` interface for OpenRouter (`hosted_gateway`, `gateway:openrouter`). It supports live catalog discovery with offline fallback, explicit model pinning, Zero Data Retention (`data_collection: "deny"`), provider routing preferences, SSE stream normalization, robust error classification, secret isolation, and cryptographically sealed `RouteReceipt` emission.

## Architectural Scope & Conformance

The OpenRouter gateway adapter operates under strict Cosmos architectural constraints:

1. **Attributable External Observation Only:**
   The adapter acts strictly as an external observation layer. It possesses zero Cosmos task authority, cannot modify task or session state, and cannot mutate context bundles or capability envelopes.
2. **Model Discovery & Explicit Route Pinning:**
   - Discovers models dynamically from `/api/v1/models` and normalizes them into immutable `ModelCapabilityDescriptor` records.
   - Provides deterministic fallback catalog (`catalogFallback`) for fully offline operation and hermetic testing.
   - Preserves explicit provider routing when requested (e.g. `deepseek/deepseek-chat` routed to `provider:deepseek`).
3. **Zero Data Retention (ZDR) Enforcement:**
   - Injects OpenRouter privacy header `X-Title: Cosmos Engine` and enforces `provider: { data_collection: "deny" }` in completion payloads.
   - Emits receipts declaring `observed_retention_class: "transient"` and `observed_training_use: false`.
4. **SSE Stream Normalization:**
   - Parses server-sent event streams into strictly ordered, monotonically sequenced `NormalizedStreamEvent` records (`dispatch.accepted`, `response.text_delta`, `response.usage`, `response.completed`, `response.error`).
   - Normalizes usage metrics (`input_tokens`, `output_tokens`, `cost`) and maps provider identifiers.
5. **Robust Error Classification:**
   - Classifies HTTP 429 to `rate_limited` (`retryable: true`, `dispatch_acceptance: "not_accepted"`).
   - Classifies HTTP 502/503 to `provider_unavailable` (`retryable: true`).
   - Classifies HTTP 408/504 to `timeout_before_acceptance` (`retryable: true`).
   - Classifies HTTP 401/403 to `authentication_failed` (`retryable: false`).
   - Classifies HTTP 400 moderation/policy to `policy_denied` (`retryable: false`).
6. **Hard Invariant MG-N08 (Absolute Secret Isolation):**
   - API keys (`OPENROUTER_API_KEY`), Bearer tokens, and sensitive headers are strictly isolated in memory and stripped from all capability descriptors, routing decisions, receipts, error messages, and stream events.
   - Recursive sensitive key inspection ensures zero leakage.

## Source Artifacts & Cryptographic Digests

The package source tree is sealed under `integrations/model-gateways/openrouter/`:

- `package.json`: `sha256:7ea43983ab551c0add308267036bd1fd984593ca0117817b95d3248fd1497623`
- `tsconfig.json`: `sha256:e951ca8164dc3fa7b8429ef7cae9d4919af60a1971f8f33dfcae248591929a69`
- `src/index.ts`: `sha256:f6e35c909a763c3efda87dcf7fcfc1cf87f452bae475b0e4a36dbdb58a06ea6c`
- `src/types.ts`: `sha256:4fa5aafe03310d2dc3c0d8ac3f00cd6f789cb360d8eb610284b748085c1dd163`
- `src/client.ts`: `sha256:ad161d4efa7fb3518d42d2f817641773d5974e8010cbeead5526bb98f2d3a03c`
- `src/mapping.ts`: `sha256:431840d093ed84571b09f8a3569ac324d1e1731ed94dde75814cc5699061c86c`
- `src/adapter.ts`: `sha256:0d9a3b70d4eb79a1e4c2ae55679240261e7f2764f38b3ce6dbcf938a93c86d9b`
- `src/env.d.ts`: `sha256:10d1dcb1266728dde9063e9536f743d24531be825bebe91c400e6024df2de41e`
- `tests/fixtures.ts`: `sha256:2624a0ce55bd3b6ccc8a8361bda85ec5091e92996bae5658dc5ca330c10e9534`
- `tests/adapter.spec.ts`: `sha256:82a2b87b1f8e108adfef40aa5d2b4572a908195a49c2ef174e4365965c58d54d`
- `tests/mapping.spec.ts`: `sha256:673f1dd307766fba3bdf857ef0e6bada15ad7c1d48d0f8d0f2cdc7008182bc43`
- `tests/invariants.spec.ts`: `sha256:6c0467c97c5873cbf820cb3b07c21188c770a4b43d35c0595b46f58e2a303fff`
- `tests/live.spec.ts`: `sha256:de5b7a86aa7a091361c68c1fa1dd095c7fd7a491af171b44cebf50eecbe03df8`
- `scripts/generate_interop_receipts.mjs`: `sha256:5fe3f71b1eb44346ddfc701ad2f20801f634b03d50e0b3bd48be7323780a2542`

## Verification Evidence Summary

- **TypeScript Vitest Suite:** 19 / 19 tests passed (1 live test cleanly skipped without credentials) in 0.94s:
  - `tests/mapping.spec.ts`: 8 tests passed
  - `tests/adapter.spec.ts`: 7 tests passed
  - `tests/invariants.spec.ts`: 4 tests passed
  - `tests/live.spec.ts`: 1 test skipped (activated conditionally when `COSMOS_LIVE_OPENROUTER_TESTS=1` and `OPENROUTER_API_KEY` are provided)
- **TypeScript Compiler (`tsc`):** Clean typecheck with 0 errors via `tsconfig.json`.
- **Python Cross-Language Tests:** 10 / 10 tests passed in `tests/cosmos16/test_openrouter_gateway.py`.
- **Full Python Test Suite:** 115 / 115 tests passed across `tests/cosmos16` in 57.30s.
- **Model Route Receipt Conformance:** `tools/validate_model_route_receipts.py` passed (4 valid fixtures accepted, 9 invalid rejected).
- **Execution Stack Conformance:** `tools/run_execution_stack_conformance.py` passed (4/4 conformance cases).
- **Pristine Upstream Checkout:** `C:\Temp\cosmos-dsh-clean-d347e703` verified clean (`git status` empty).

## Certification Verdict & Next Step

Task P3.02 (Implement OpenRouter integration) is COMPLETE.
The OpenRouter gateway adapter is certified under Experimental assurance.
Task P3.03 (Implement enterprise gateway adapter) is the next approved Task in Workstream 3.
