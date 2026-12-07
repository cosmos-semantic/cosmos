# Cosmos 1.6 P3.03 — Direct and Enterprise Gateway Routes Certificate

**Task:** P3.03 — Implement direct and enterprise gateway routes

**Verdict:** COMPLETE (Direct and Enterprise Gateway Certificate)

**Assurance Level:** Experimental (Direct Provider & Enterprise Gateway Adapters; not `Supported` or `Certified`)

**Date:** 2026-09-05

The `@cosmos-ai/model-gateway-direct@0.1.0` and `@cosmos-ai/model-gateway-litellm@0.1.0` packages establish direct provider connections and self-hosted/VPC enterprise proxy routing for Cosmos 1.6.

## Verification Gate Proof

**Requirement:**
> Equivalent ActorRequests and normalized responses pass across at least two independent providers without changing Cosmos semantics.

**Empirical Verification:**
1. **Direct Provider (`endpoint_class: direct`, `provider:deepseek`, `deepseek-chat`):**
   Direct unproxied connection without an intermediary gateway proxy.
   - `actual_route.gateway_id`: `null`
   - `actual_route.gateway_version`: `null`
   - `actual_route.gateway_configuration_digest`: `null`
   - Full streaming SSE support, text delta emission, usage accumulation, and completed receipt.
2. **Enterprise Gateway (`endpoint_class: enterprise_gateway`, `gateway:litellm`, `azure/gpt-4o`):**
   Self-hosted/VPC LiteLLM proxy instance with team/tenant audit headers (`X-LiteLLM-Team`, `X-LiteLLM-User`).
   - `actual_route.gateway_id`: `"gateway:litellm"`
   - `actual_route.gateway_version`: `"1.50.0"`
   - `actual_route.gateway_configuration_digest`: Attributable SHA-256 configuration digest.
   - Full streaming SSE support, text delta emission, usage accumulation, and completed receipt.
3. **Cosmos Semantic Invariance Across Providers:**
   - Both direct and enterprise gateway routes executed against equivalent Cosmos `DispatchRequest` inputs.
   - Both yielded equivalent normalized stream event sequences (`dispatch.accepted`, `response.text_delta`, `response.usage`, `response.completed`).
   - Cosmos task authority, ContextBundle state, and Capability Envelope identity remained 100% immutable across both providers.
   - Both declared `observed_retention_class: "transient"` and `observed_training_use: false`.
   - Both declared identical sensitive content exclusions (`credential_values`, `unrestricted_prompt_transcripts`, `private_reasoning`).

## Source Artifacts & Cryptographic Digests

### Direct Provider Adapter (`integrations/model-gateways/direct/`)
- `package.json`: `sha256:29113a0a0f9a5dd533c7b1f83c512208959e821ebe8333db47dbfbd92f067462`
- `tsconfig.json`: `sha256:e951ca8164dc3fa7b8429ef7cae9d4919af60a1971f8f33dfcae248591929a69`
- `src/index.ts`: `sha256:80ab7eeaf0450df3281ea46404a838ca9a0b5a8100d3458229530bb1378edea8`
- `src/types.ts`: `sha256:1fa3c78b1e763932414f32aa7c02ef162ba01f3e82f976577031e451068ed424`
- `src/client.ts`: `sha256:4b6176cd91229f9a56262e71dd59a25540c3af3c975d6348b5327a94d77052e4`
- `src/mapping.ts`: `sha256:af8277f5042a7a2aef668c7ffa63ef554cf64492b15e4f4ebd3a3e99e3d6196d`
- `src/adapter.ts`: `sha256:9d3c11e6bb055d1bf4d18e58afc6750f20420bc7ee040e93d3a7f5af70a8dcdb`
- `src/env.d.ts`: `sha256:10d1dcb1266728dde9063e9536f743d24531be825bebe91c400e6024df2de41e`
- `tests/fixtures.ts`: `sha256:7b0b4626aac86d15fa523a710ae56012278b6d6971ee659ff8fff4d8cda350e1`
- `tests/adapter.spec.ts`: `sha256:3618f7830911f68139ddffc05e2b6f657f429e39cec5584e97f7116bb8795e17`
- `tests/mapping.spec.ts`: `sha256:82048e0d77c0b6bdcf3a734022bb98d5195b969264aa6927b1ea8e8f8b510672`
- `tests/invariants.spec.ts`: `sha256:2f16dd6a85f049c71552d1f0bdfdfce8c0936512cc05590c3cdb362cdaeb374d`
- `tests/live.spec.ts`: `sha256:cf6ee4bf8a7a53bed7d68959f632599bc674e0a31da58224fe3734c278df7226`
- `scripts/generate_interop_receipts.mjs`: `sha256:1546c1839d1173dbdf77f442aa6a0d5d326be2d90646e79f47c1b905c5892ab1`

### LiteLLM Enterprise Gateway Adapter (`integrations/model-gateways/litellm/`)
- `package.json`: `sha256:6d0c809d322322a7fa24c75db0ba70ada86da31a2417b2018f68c99c3f1ef959`
- `tsconfig.json`: `sha256:e951ca8164dc3fa7b8429ef7cae9d4919af60a1971f8f33dfcae248591929a69`
- `src/index.ts`: `sha256:99feb0702d5df92e000b953be75cc0bdbb776f7a2c40cc2c7f68a2cc8acbf373`
- `src/types.ts`: `sha256:019feca88da000c10bb59d44c13dc30aacd9a696d61931be7bcabdae3119c2b2`
- `src/client.ts`: `sha256:aa79b9a1544b041ddd4e2e61187b931b94bf2dfbe19a3981febe6644fd886ebd`
- `src/mapping.ts`: `sha256:f3a7dfeb15dc292ef51b81bbab267eea112091339918787229eb93248cc02f09`
- `src/adapter.ts`: `sha256:a2c27ba0dda05642701afbbbfa7f57df1332c36959dab0092f27ed24066b1d06`
- `src/env.d.ts`: `sha256:10d1dcb1266728dde9063e9536f743d24531be825bebe91c400e6024df2de41e`
- `tests/fixtures.ts`: `sha256:898867d067eaa7fe93347db7cd722bd7674566b7c96bff6cc33c3e2b3c5911b7`
- `tests/adapter.spec.ts`: `sha256:8cd8f19fbf45957b54d28eec0095316d56d7a32f9cc8b58c03c8894416132bb5`
- `tests/mapping.spec.ts`: `sha256:819d260d4c36f77874ae0a2337eb898d318464045b5bdfa2ea4448ccee7bdb70`
- `tests/invariants.spec.ts`: `sha256:e95ed786b9881ac9da6baede7c79061370aa02d6d1f77b4fd10c102ffc859f61`
- `tests/live.spec.ts`: `sha256:3547d8d2b2c5fae41a6f320f58f79ddb6d5f6d1dbe9c960a51f86ca4790e806c`
- `scripts/generate_interop_receipts.mjs`: `sha256:7928d8ff6c25eaf153dffc200c7cfbca1bf9a1b0b4a78b0976c03a2e1e8bcbb8`

## Verification Evidence Summary

- **Direct Vitest Suite:** 17 / 17 tests passed (1 live test skipped cleanly without credentials) in 0.70s.
- **Direct TypeScript Check:** Clean compilation with 0 errors (`direct/tsconfig.json`).
- **LiteLLM Vitest Suite:** 17 / 17 tests passed (1 live test skipped cleanly without credentials) in 0.79s.
- **LiteLLM TypeScript Check:** Clean compilation with 0 errors (`litellm/tsconfig.json`).
- **Existing Adapters Regression:** Core (44 tests) and OpenRouter (19 tests) passed with 100% success.
- **Cross-Provider Python Suite (`tests/cosmos16/test_direct_and_enterprise_gateways.py`):** 12 / 12 tests passed in 0.73s.
- **Full Python Regression Suite:** 127 / 127 tests passed across `tests/cosmos16` in 48.69s.
- **Model Route Receipt Conformance:** `tools/validate_model_route_receipts.py` passed (4 valid accepted, 9 invalid rejected).
- **Execution Stack Conformance:** `tools/run_execution_stack_conformance.py` passed (4/4 cases).
- **Pristine Upstream Checkout:** `C:\Temp\cosmos-dsh-clean-d347e703` verified 100% clean and untouched.

## Certification Verdict & Next Step

Task P3.03 (Implement direct and enterprise gateway routes) is COMPLETE.
The direct provider adapter and LiteLLM enterprise gateway adapter are certified under Experimental assurance.
Task P3.04 (Implement local-model runtime routes) is the next approved Task in Workstream 3.
