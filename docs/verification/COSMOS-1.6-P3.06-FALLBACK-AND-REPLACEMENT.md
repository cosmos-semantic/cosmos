# Cosmos 1.6 P3.06 — Fallback and Replacement Integrity Certificate

**Task:** P3.06 — Prove fallback and replacement integrity  
**Workstream:** Workstream 3 — Model Gateways (Terminal Task)  
**Verdict:** COMPLETE (Fallback and Replacement Integrity Certificate)  
**Assurance Level:** Experimental (Model Gateway Routing; not `Supported` or `Certified`)  
**Date:** 2026-09-05  

---

## Executive Summary

Task P3.06 proves that failover, retry, and mid-Task model replacement never duplicate protected effects, never break receipt lineage, and never silently compromise verifier independence across heterogeneous model providers and endpoint classes.

The implementation introduces the `FallbackCoordinator` into `@cosmos-ai/model-gateway-routing@0.1.0` and proves compliance across:
1. **Injected 429 Rate Limits:** Automatic failover to eligible candidates with unbroken cryptographic lineage linking (`attempt_ordinal`, `parent_attempt_ref`, `previous_receipt_digest`, `fallback_reason_code`).
2. **Injected Handshake Timeouts:** Failover on unaccepted dispatches (`timeout_before_acceptance`, `dispatch_acceptance=not_accepted`) without unrecorded state.
3. **Injected Crashes & Exact-Once Effect Preservation:** Failover Rules 6 & 7 fence duplicate effect execution; completed tool call effects are recognized and never replayed on retry.
4. **Mid-Task Model Replacement:** Swapping models mid-execution across turns preserves identical `task_ref`, `session_ref`, and `execution_stack_envelope_ref` without hidden prose handoffs.
5. **Verifier Independence (MG-N16):** Fallback candidates sharing executor provider/model identity are rejected to prevent evaluator-executor collusion, failing closed.
6. **Cross-Endpoint-Class Failover:** Heterogeneous chain progression (`local` -> `direct` -> `hosted_gateway`) strictly enforces endpoint-class contracts (e.g. null gateway metadata and null model revisions for local/direct; verified gateway identity for hosted gateways).

With the completion and certification of Task P3.06, **Workstream 3 (Model Gateways) is COMPLETE**.

---

## Verification Gate Proof (per docs/versions/COSMOS-1.6.md:444)

> **Verification Gate:** Injected timeouts, 429s, malformed streams, gateway crashes, and mid-Task model replacement preserve exact-once effect and continuity guarantees.

| Failure Mode / Injection | Observable Behavior | Invariant Preserved | Test Reference |
|---|---|---|---|
| **HTTP 429 Rate Limit** | Primary attempt records `error_category: rate_limited`; coordinator advances to ordinal 1; child receipt cryptographically links predecessor. | Failover Rule 4, MG-N10 (Deterministic lineage) | `tests/cosmos16/test_fallback_and_replacement_integrity.py::test_injected_429_rate_limit_fallback_chain` |
| **Timeout Before Acceptance** | Primary attempt records `timeout_before_acceptance` and `dispatch_acceptance: not_accepted`; fallback candidate executes successfully. | Failover Rule 4 (Unbroken chain, zero side effects) | `tests/cosmos16/test_fallback_and_replacement_integrity.py::test_injected_timeout_before_acceptance` |
| **Transport Crash After Effect** | Tool call completes with registered digest; stream subsequently crashes; coordinator detects completed protected effect and refuses fallback replay. | Failover Rules 6 & 7, EB-N01..EB-N30 (Exact-once effect preservation) | `tests/cosmos16/test_fallback_and_replacement_integrity.py::test_exact_once_effect_preservation_fence` |
| **Mid-Task Model Replacement** | Turn 1 executes on Model A; Turn 2 executes on Model B; same `task_ref`, `session_ref`, and envelope digest; monotonic ordinal progression. | Continuity Invariant, No Hidden Handoff | `tests/cosmos16/test_fallback_and_replacement_integrity.py::test_mid_task_model_replacement_continuity` |
| **Verifier Evaluator Collusion** | Verifier attempt fails; candidate pool fallback colludes with executor provider/model; coordinator fences candidate and fails closed. | Failover Rules 2 & 10, MG-N16 (Verifier independence) | `tests/cosmos16/test_fallback_and_replacement_integrity.py::test_verifier_independence_preservation_fence` |
| **Cross-Endpoint Failover** | Multi-hop failover from `local` to `direct` to `hosted_gateway`; each attempt strictly respects its endpoint-class schema rules. | MG-N09, MG-N20 (Endpoint class identity) | `tests/cosmos16/test_fallback_and_replacement_integrity.py::test_cross_endpoint_class_chain` |
| **Non-Retryable Errors** | Non-retryable errors (`capability_mismatch`, `policy_denied`, `provider_refusal`, etc.) are marked non-retryable and fail closed. | Failover Rule 5, MG-N18 (Fail-closed non-retryable) | `tests/cosmos16/test_fallback_and_replacement_integrity.py::test_non_retryable_errors_fail_closed_without_fallback` |

---

## Architectural Guarantees & Invariants

### 1. Failover Rules 6 & 7: Exact-Once Effect Preservation
Under no circumstances may a failed, timed-out, or disconnected model dispatch trigger an automatic retry that duplicates or re-proposes an already executed or protected effect. When `FallbackCoordinator` detects that a protected tool call completed in attempt $N$, it fences automatic fallback and returns a terminal failure:
$$\text{completedToolCalls} > 0 \implies \text{fallbackRefused}(\text{Failover Rules 6 \& 7})$$
This prevents duplicate writes, double-spend operations, or contradictory file mutations.

### 2. Failover Rule 4: Cryptographic Lineage Continuity
Every attempt in a failover or replacement chain emits an immutable `cosmos.model-route-receipt/1` document:
- **Attempt 0:** `attempt_ordinal = 0`, `parent_attempt_ref = null`, `fallback_reason_code = null`, `previous_receipt_digest = null`.
- **Attempt $K > 0$:**
  $$\text{parent\_attempt\_ref} = \text{Attempt}_{K-1}.\text{route\_attempt\_id}$$
  $$\text{previous\_receipt\_digest} = \text{Attempt}_{K-1}.\text{receipt\_digest}$$
  $$\text{fallback\_reason\_code} = \text{Attempt}_{K-1}.\text{error\_category}$$
Lineage tampering, missing parent refs, or mismatched digests cause immediate validation rejection (`E_FALLBACK_LINEAGE`).

### 3. Failover Rules 2 & 10: Verifier Independence (MG-N16)
When an evaluation or verification Task specifies a `VerifierSeparationPolicy`:
$$\text{candidate}.\text{provider\_id} = \text{executor}.\text{provider\_id} \lor \text{candidate}.\text{model\_id} = \text{executor}.\text{model\_id} \implies \text{REJECT}$$
The coordinator refuses the candidate, failing closed rather than silently collapsing verification independence.

### 4. MG-N08: Absolute Secret Isolation
Zero API keys, virtual tokens, bearer tokens, or sensitive credentials appear in route receipts, descriptors, error messages, or logs. Secret scanning across all generated receipts confirms zero leaks.

---

## Source Artifacts & Cryptographic Digests

### Core Routing Package (`integrations/model-gateways/routing/`)
- `package.json`: `sha256:aabee3dbe8af53e44ac6083ba9e73ffdf7418517fffef8112028c9ade26bb740`
- `tsconfig.json`: `sha256:e951ca8164dc3fa7b8429ef7cae9d4919af60a1971f8f33dfcae248591929a69`
- `src/index.ts`: `sha256:17dd922526121f07210a19a84b78d12d782b224e4f596ccf5dffb74b10b172a7`
- `src/types.ts`: `sha256:61584107e669758bb9a4369e9bc1e3e4ad71289a42bdc2532ba3ec310f128e21`
- `src/fallback-coordinator.ts`: `sha256:a1f31fada2c6942091bac6525f3d5177d6702b48fbd32ebe6eeb81c0b3e434e2`
- `src/route-eligibility.ts`: `sha256:e8de603fd36791c284ef038e472409ae74ff256306f258bfb5a47175f9e2686d`
- `src/env.d.ts`: `sha256:1251c9a21420d071d294718004ceeecb2748015a901a136e025e8a13b1e1de65`
- `tests/fallback-coordinator.spec.ts`: `sha256:9fdb09d4c8da540f00e2e2f39e887a783cf2fb31774c8e08f7911653dd7de83e`
- `scripts/generate_interop_receipts.mjs`: `sha256:c38581ef9a3bc7c307cc3e2daa37f445c51e5f6cb95d1383bc90b17c18ac03b0`

### Conformance Fixtures (`fixtures/execution-stack/fallback-and-replacement/`)
- `injected-429-fallback-chain.json`: `sha256:33b593a2cc2dc8d1ee00f6b0949896737532affdf4d43110291e556bb3d6a296`
- `injected-timeout-before-acceptance.json`: `sha256:1e0100f5d726cadcdf676007ac7c3f29c51be859c0f82793337da9123bb878bf`
- `exact-once-effect-fence.json`: `sha256:79ea4bce74d03994c4c8b8705c2ae9e53341dbf5fb84396cc976d1ba4a2e1f99`
- `mid-task-model-replacement.json`: `sha256:dd698cd95fa858edc9fef4d4dc864260285cbdf63a18e84da9c1684c45c3a72e`
- `verifier-independence-fence.json`: `sha256:5e3b98e22eac0b4dbe58d21330c5e75cf22bbc8953717470f4e9583ae05ee9d7`
- `cross-endpoint-class-chain.json`: `sha256:1b76e9880a001b722bebabb7b5e495a9e33ae1fad918f69260fc0ca71f9a390a`

### Verification Suite & Evidence
- `tests/cosmos16/test_fallback_and_replacement_integrity.py`: `sha256:78645bcd6f3838acb6aa3674628cfafeb46265fd873a11ca4a14fe4ff371a814`
- `docs/verification/evidence/model-gateway-p3.06-fallback-and-replacement.json`

---

## Verification Evidence Summary

1. **TypeScript Vitest Suites:**
   - Total tests: 139 (135 passed, 4 opt-in live tests skipped, 0 failed across 22 test files).
   - Package `routing`: 18 / 18 tests passed in 824ms.
2. **TypeScript Compilation:**
   - Standalone `tsc --noEmit` on `integrations/model-gateways/routing/tsconfig.json`: PASSED (0 errors).
   - Standalone `tsc --noEmit` on `integrations/model-gateways/direct/tsconfig.json`: PASSED (0 errors).
3. **Python Regression & Conformance Suites:**
   - `python -m pytest tests/cosmos16`: **151 / 151 passed in 60.76s** with zero regressions.
   - Dedicated fallback suite `test_fallback_and_replacement_integrity.py`: **10 / 10 passed, 18 subtests passed in 0.64s**.
   - `python tools/validate_model_route_receipts.py`: 4 valid accepted, 9 invalid rejected.
   - `python tools/run_execution_stack_conformance.py`: 4 / 4 cases matched expectations.
4. **Conformance Fixtures Coverage:**
   - 6 structured scenario fixtures in `fixtures/execution-stack/fallback-and-replacement/`.
   - 11 individual route receipts evaluated with `tools.validate_model_route_receipts.validate_document`: **11 / 11 valid (0 errors)**.
   - 11 canonical digests cryptographically match `receipt_digest`.
5. **Clean Checkout Pin Integrity:**
   - `C:\Temp\cosmos-dsh-clean-d347e703` verified clean and untouched (`HEAD detached at d347e70, nothing to commit, working tree clean`).

---

## Workstream 3 Closeout & Progression

With the completion of Task P3.06:
- **P3.01** — Contract and receipt schema: COMPLETE
- **P3.02** — OpenRouter integration: COMPLETE
- **P3.03** — Direct and enterprise gateway routes: COMPLETE
- **P3.04** — Local model runtime routes: COMPLETE
- **P3.05** — Capability discovery and routing policy: COMPLETE
- **P3.06** — Fallback and replacement integrity: COMPLETE

**Workstream 3 is COMPLETE.**  
The next approved Task is **P4.01 — Build the Claude Code / Free Claude Code profile** under **Workstream 4 (External-Harness Compatibility)**.
