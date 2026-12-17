# Cosmos 1.6 P3.01 — Gateway Adapter Interface Certificate

**Task:** P3.01 — Implement the gateway adapter interface

**Verdict:** COMPLETE (Gateway Adapter Interface Certificate)

**Assurance Level:** Experimental (Internal Gateway Core Interface; not `Supported` or `Certified`)

**Date:** 2026-09-05

The `@cosmos-ai/model-gateway-core@0.1.0` package establishes the unified, provider-neutral gateway adapter interface for Cosmos 1.6. It defines canonical types, deterministic validation, stream normalization, secret exclusion, policy invariants, and immutable route receipting without allowing any gateway or external provider to acquire Cosmos task, context, or capability authority.

## Architectural Scope & Operations

A conforming gateway adapter implements the normative `ModelGatewayAdapter` interface (`integrations/model-gateways/core/src/types.ts`):

1. **`discover(signal?)`**: Discovers normalized `ModelCapabilityDescriptor` records declaring provider/model identities, endpoint classes (`direct`, `hosted_gateway`, `enterprise_gateway`, `local`), modalities, context windows, cost schedules, and attributable source authorities.
2. **`resolve(request, catalog)`**: Evaluates routing candidates against explicit route directives and policy constraints (context window, modalities, structured output, regions) to produce a deterministic `RoutingDecision` containing candidate rejection reasons and fallback chains.
3. **`dispatch(request, signal?)`**: Dispatches exactly one resolved route attempt and yields an ordered, monotonic stream of `NormalizedStreamEvent` records (`dispatch.accepted`, `response.text_delta`, `response.tool_call_*`, `response.usage`, `response.completed`, `response.error`).
4. **`cancel(attemptRef, signal?)`**: Cancels an in-flight dispatch and reports confirmed, rejected, or indeterminate cancellation status.
5. **`receipt(attemptRef)`**: Emits an immutable `cosmos.model-route-receipt/1` record binding attempt lineage, actual route observations, privacy and retention data handling, milestone timestamps, usage/cost, and cryptographic digests.
6. **`health(signal?)`**: Provides attributable gateway health observations without granting route eligibility.

## Source Artifacts & Cryptographic Digests

The core package source tree is sealed under `integrations/model-gateways/core/`:

- `src/index.ts`: `sha256:dec807be36dc9bb4581997e1d0fbb4b06bb798f73e45f016cbcc7cdca414c949`
- `src/types.ts`: `sha256:ec8bdce877aa37c9de2f74c57ae521dcdbcd29dde6ef9c62c29778ba051185a8`
- `src/canonical.ts`: `sha256:4304c82f7303fb1b59113b3c79883556fbc7ccfd6f4add49d6743341903f2039`
- `src/validator.ts`: `sha256:99a7fd5d16f59f545f0f1fef7f32286a24dbc43cebb92164b54a0aa923192632`
- `src/fake-gateway.ts`: `sha256:6c0ab7369ed396216ab478876160d6b95f2ead9eebd50ef2203d394d27e75406`
- `tests/fixtures.ts`: `sha256:1bb973fd3e33a6e9d336e855cafd45802837bb5ec4651f5ce3448ab386b26a31`
- `tests/adapter.spec.ts`: `sha256:a91673528f132a5ca896e7630e0b7a5b2f8dc730175cc7de4c931dab27274d13`
- `tests/invariants.spec.ts`: `sha256:d3c0ff98b2c90143a70aeaba3aac8d88922c8787c7eba902386f1a6f05630931`

## Policy Invariants & Hard-Zero Negative Gates Verified

The implementation strictly enforces and verifies all contract invariants:

1. **MG-N01 (Route Substitution Protection):** Silent substitution of explicit provider or model is rejected closed (`policy.explicit_route_substituted`).
2. **MG-N02 (Region Boundary Enforcement):** Dispatches outside allowed regions or mismatched between route and observed data handling fail closed (`policy.region_not_allowed`, `contract.region_mismatch`).
3. **MG-N03 (Retention Policy Downgrade Prevention):** Observed retention exceeding requested maximum retention is rejected closed (`policy.retention_class_exceeded`).
4. **MG-N04 (Provider & Tool Protocol Authorization):** Unlisted providers or endpoints lacking required tool protocols fail closed (`policy.provider_not_allowed`).
5. **MG-N05 (Training Policy Downgrade Prevention):** Training use when disallowed or unconfirmed fails closed (`policy.unpermitted_training_use`).
6. **MG-N06 (Lineage Integrity):** Initial attempts (ordinal 0) with parent linkage and fallback attempts (ordinal > 0) without prior lineage fail closed (`contract.initial_attempt_has_lineage`, `contract.fallback_lineage_missing`, `policy.fallback_not_allowed`).
7. **MG-N07 (Budget & Currency Invariants):** Dispatches exceeding maximum cost or mismatching currency fail closed (`policy.budget_exceeded`, `policy.currency_mismatch`).
8. **MG-N08 (Secret & Sensitive Field Exclusions):** Recursive inspection strips and rejects credentials, tokens, prompts, raw payloads, and private reasoning (`security.secret_exposure`). Mandatory excluded content declarations are strictly required.
9. **MG-N09 (Endpoint Class Authorization):** Direct/local endpoints with gateway metadata and hosted/enterprise gateways without valid metadata fail closed (`contract.endpoint_mismatch`, `policy.gateway_not_allowed`).
10. **MG-N10 (Non-Retryable Failover Guard):** Non-retryable error categories (`capability_mismatch`, `policy_denied`, `authentication_failed`, `provider_refusal`, `malformed_response`, `budget_exhausted`, `cancelled`) are strictly forbidden from setting `fallback_eligible: true` (`policy.non_retryable_fallback`).

## Gateway Hot-Swapping Invariance Proof

Using `FakeModelGateway`, four diverse endpoint classes were instantiated and exercised against an identical Cosmos Task routing request:

1. Direct provider (`endpoint_class: direct`)
2. Hosted gateway (`endpoint_class: hosted_gateway`, `gateway_id: gateway:openrouter`)
3. Enterprise gateway (`endpoint_class: enterprise_gateway`, `gateway_id: gateway:azure-apim`)
4. Local runtime (`endpoint_class: local`)

**Empirical Invariants Verified Across Swaps:**
- `receipt.identity.task_ref`: Identical across all 4 dispatches (`cosmos:task:research-subatomic-123`).
- `receipt.identity.world_ref`, `session_ref`, `episode_ref`: Identical across all 4 dispatches.
- `receipt.identity.execution_stack_envelope_ref` and `execution_stack_envelope_digest`: 100% immutable.
- `receipt.evidence.request_payload_digest`: Identical across all 4 dispatches.
- `receipt.data_handling.excluded_content`: Identical across all 4 dispatches.
- Cosmos task authority and ContextBundle state remained completely unaffected by adapter substitutions.

## Verification Evidence Summary

- **TypeScript Vitest Suite:** 44 / 44 tests passed (`adapter.spec.ts`: 6 passed; `invariants.spec.ts`: 38 passed) in 0.54s.
- **TypeScript Compiler (`tsc`):** Clean typecheck with 0 errors via `tsconfig.json`.
- **Python Test Suite (`pytest`):** 105 / 105 tests passed in 53.84s, including 10/10 focused tests in `tests/cosmos16/test_model_gateway_adapter.py`.
- **Cross-Language Validation:** Real-time receipts generated from Node 24 runtime validated against `tools/validate_model_route_receipts.py` with 0 errors and 100% canonical digest match.
- **Execution Stack Conformance:** `tools/run_execution_stack_conformance.py` reported 4/4 passing cases.
- **Pristine Upstream Checkout:** `C:\Temp\cosmos-dsh-clean-d347e703` verified clean (`git status` empty).

## Certification Verdict & Next Step

Task P3.01 (Implement the gateway adapter interface) is COMPLETE.
The gateway adapter interface is certified under Experimental assurance.
Task P3.02 (Implement OpenRouter integration) is the only next approved Task in Workstream 3.
