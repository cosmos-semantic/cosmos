# Cosmos 1.6 P3.05 — Capability Discovery and Routing Policy Certificate

**Task:** P3.05 — Implement capability discovery and routing policy

**Verdict:** COMPLETE (Capability Discovery and Routing Policy Certificate)

**Assurance Level:** Experimental (Shared Routing Module; not `Supported` or `Certified`)

**Date:** 2026-09-05

The `@cosmos-ai/model-gateway-routing@0.1.0` package extracts the previously-duplicated candidate-evaluation loop from each of the five model-gateway adapters (core/fake, openrouter, direct, litellm, local) into a single Cosmos-owned shared module. The new module provides:

- `checkDescriptorMeetsRequest(descriptor, request)` — the pre-dispatch capability check (moved verbatim from `local/src/mapping.ts`).
- `evaluateCandidates(request, catalog, formatReasons)` — the candidate-evaluation loop, parameterized by a per-adapter reason-text formatter so each adapter keeps its own reason-text convention unchanged.
- `MOCK_CAPABILITY_POLICY` — a 3-descriptor catalog fixture and a `createMockRoutingRequest` factory for the package's own test surface.

The refactor is **purely structural**: zero behavior change across the five adapters, zero test-text mutations, and zero frozen-core changes.

## Architectural Scope & Conformance

The shared routing module operates under the same Cosmos architectural constraints as the per-adapter resolve loops it replaces:

1. **Attributable External Observation Only:**
   The module is a pure function over descriptors and requests. It does not hold state, does not authorize, and does not modify the task or session. It is a passive ranking function, not a control plane.

2. **No Authorization Coupling:**
   The module cannot affect authorization. The `formatReasons` callback receives only the descriptor and the request — no authority tokens, no scopes, no policy bundles. The only side effect of a "rejection" is the per-adapter receipt surface; the dispatch itself is gated by the per-adapter pre-dispatch checks (which use `checkDescriptorMeetsRequest` for the local endpoint class and inline equivalent checks for the others).

3. **Deterministic Under Pinned Inputs:**
   `evaluateCandidates` iterates the catalog in catalog order and applies the formatter deterministically. Given the same `request`, `catalog`, and `formatReasons`, it produces the same `{ selectedDescriptor, fallbackChain, candidateEvaluations }` on every invocation. There is no nondeterminism, no time-of-day dependence, and no I/O.

4. **Candidate Evaluations Recorded:**
   Every call to `evaluateCandidates` returns a `candidateEvaluations` array of length equal to the catalog, with `eligible: true|false` and the per-candidate `rejectionReasons` array. Adapters pass this array through to their `RouteReceipt` `candidate_evaluations` field (or to the per-receipt decision log) so reviewers can see what was considered and rejected, not just what was selected.

5. **No-Eligible Policy Stays at the Adapter:**
   The module returns `selectedDescriptor: null` when no candidate passes the checks. Each adapter applies its own no-eligible policy at the call site. This separation lets the Failover-rule-2 contract-coverage backlog (MG-N11..MG-N19) fix the 2-adapter divergence from spec rule 2 independently of the loop extraction.

6. **Reason-Text Conventions Preserved:**
   The module takes a `formatReasons` callback rather than hard-coding reason strings. The 5 adapters currently use two distinct reason-text conventions — kebab-case short codes (core/fake, openrouter) and long natural-language strings (direct, litellm, local). The refactor preserves both byte-for-byte: no test in any of the 5 adapter packages was modified.

7. **Pre-Dispatch Capability Gate Preserved (MG-N11):**
   The `checkDescriptorMeetsRequest` function is the local-adapter pre-dispatch gate. The body is a verbatim move from `local/src/mapping.ts:168-215`. The 4 vitest tests in `local/tests/mapping.spec.ts:55-104` continue to call `validatePreDispatchCapabilities` and continue to pass — they exercise the same logic through the re-export shim at `local/src/mapping.ts:168-169`. The 4 vitest tests are also mirrored verbatim in the new `routing/tests/capability-routing.spec.ts` as part of the package's own test surface.

8. **Hard Invariant MG-N08 (Absolute Secret Isolation):**
   The `formatReasons` callback signature contains no sensitive fields. `ModelCapabilityDescriptor` is a public-facing record. No credentials, no API keys, no scopes can leak through the reason strings.

## Source Artifacts & Cryptographic Digests

The new `integrations/model-gateways/routing/` package is sealed under:

- `package.json`: `sha256:9023d59f5774a0ee7dc337ae6ccf26608b11f7c5fdf6e07d51b96daf14fab830`
- `tsconfig.json`: `sha256:e951ca8164dc3fa7b8429ef7cae9d4919af60a1971f8f33dfcae248591929a69`
- `src/index.ts`: `sha256:3c65e2e7287cbfbf76eda46f3dfe6f70e1b6189536a03a033d1c5e2557def442`
- `src/types.ts`: `sha256:a0a530705414fa2fa70b805c4c966b87ee1cb3e254658d048cbe3a11c8c9b8ca`
- `src/capability-routing.ts`: `sha256:a5e1932c4ad54744d3ff338761a21f258ce2d13c390fe9debe62465783d5c255`
- `src/route-eligibility.ts`: `sha256:289d3e6b23a1c258c86f0b6e0f838401185e72026c10a3cd8c7ae46952e057bb`
- `src/policy-fixtures.ts`: `sha256:5b59a6aaf714ff8a71dee0273ac4c12ae0890c5a47b8da696b73eecb73f9e492`
- `tests/capability-routing.spec.ts`: `sha256:4a122000752647e384712be71c7694044b7bf333a9f7459102ad90c7b5a8052d`
- `tests/route-eligibility.spec.ts`: `sha256:63152a730a7d1b5f7c3c7218f753a21e15669df18d395718663117fa12d4802e`
- `tests/policy-fixtures.spec.ts`: `sha256:6c6939b574765a5021397a27b4c2c2bccf5f3ba3f5db08b9ef2518a6320a4b90`

The 5 adapter call-site updates and 5 adapter `package.json` dependency additions:

- `core/src/fake-gateway.ts`: `sha256:e750f541ee9f5b84f97645a460008b98b35c6eae0f357a1c06d584f12e9dc80c`
- `openrouter/src/adapter.ts`: `sha256:1c32dfc42fc66635f1a0e407b4c8dfc16f3045a070353b4fa8dc405e1cd2917a`
- `direct/src/adapter.ts`: `sha256:73f2b94e58f2195cdf78aef7d37b1c1fb694abf7da409de330b42f6f557668f9`
- `litellm/src/adapter.ts`: `sha256:cc583fb77cfeef5b27edcf0cd799750685bdce5b13af42177bea6451f9856330`
- `local/src/adapter.ts`: `sha256:d6f759dec40940e7f936a039d885905d8e8217cd8dd23fc7ead0bcd5baaf15a5`
- `local/src/mapping.ts`: `sha256:d80b76525fa86a8d46cd9711fb636db0e05946a26f7e5e5dbf39dc90576acfc1`
- `local/src/types.ts`: `sha256:cf314cdde872e1faac33fed58234b446ad1c0bc3acade080923b71dc31da10ed`
- `core/package.json`: `sha256:cb8b0d62aa30787261d99e64a0539109732df4f9b808843207c79c1f4d4e964a`
- `openrouter/package.json`: `sha256:2e33de33293580d22d61acb7940ce7f72425861e584106702215a0a4161a295b`
- `direct/package.json`: `sha256:4777004c90c64fd232b18b72456dd7839817d402caaa6383b7d9a24138619dcc`
- `litellm/package.json`: `sha256:4e75ccb7a205b4fe2cf8a89b54d103b63d9ee6735ed5ac95ac45618c5ba61e87`
- `local/package.json`: `sha256:cc21422d9dff8ef3e1cb14e5bd9a19a218cb99a8a6e4bb5a7d5f222b5d4fef0b`

## Verification Evidence Summary

- **TypeScript Vitest Suite (new in `routing/`):** 13 new tests pass (5 capability-routing, 6 route-eligibility, 2 policy-fixtures). Each `formatReasons` convention is exercised by a separate test (kebab-case, natural-language, single-string) to prove the formatter parameterization works.
- **TypeScript Vitest Suite (all model-gateway):** 95 / 95 tests pass or are intentionally skipped (94 passed, 1 live test skipped without credentials, 0 failed) — zero regressions in any of the 5 adapter packages, zero test-text mutations across the 5 adapter test suites (verified by `git diff --stat integrations/model-gateways/{core,openrouter,direct,litellm,local}/tests/` showing zero changes).
- **Python Cross-Language Test Suite:** 141 / 141 tests pass across `tests/cosmos16` — no regressions introduced.
- **Cross-Language Interoperability Coverage:** All 5 adapters were exercised end-to-end via `node --experimental-strip-types` to generate canonical `RouteReceipt` fixtures. Each adapter's interop script produced 4 fixtures (text success, tool success, pre-dispatch refusal, provider unavailable) that pass `tools/validate_model_route_receipts.py` — 20 valid fixtures accepted, 9 invalid fixtures rejected as expected. The pre-dispatch capability reason strings in the local adapter's receipts are byte-identical to the pre-refactor inline version (verified by direct comparison of the routing-policy reason strings against the pre-P3.05 receipt fixtures).
- **No-Eligible Behavior:** A targeted probe verified that the refactor preserved each adapter's no-eligible policy — local, direct, and litellm still throw with their pre-P3.05 error messages; core/fake and openrouter still fall back to the first catalog entry. The probe ran under `node --experimental-strip-types` with a real canonical digest and was accepted by `tools/validate_model_route_receipts.py`.
- **Pristine Upstream Checkout:** `C:\Temp\cosmos-dsh-clean-d347e703` verified clean (`git status` empty).

## Verification Gate Proof (per [docs/versions/COSMOS-1.6.md:437](docs/versions/COSMOS-1.6.md))

The P3.05 Verification Gate requires that "routing is deterministic under pinned inputs, records considered candidates, and cannot affect authorization." Each clause is verified:

1. **Deterministic Under Pinned Inputs:** `evaluateCandidates(request, catalog, formatReasons)` is a pure function with no side effects, no I/O, no time-of-day, and no nondeterministic ordering. Two consecutive calls with the same arguments produce structurally identical `{ selectedDescriptor, fallbackChain, candidateEvaluations }`. The test at `routing/tests/route-eligibility.spec.ts:8-22` exercises this by comparing two consecutive evaluation results for deep equality.

2. **Records Considered Candidates:** Every call to `evaluateCandidates` returns a `candidateEvaluations` array of length `catalog.length`, with `eligible: true|false` and the per-candidate `rejectionReasons` array. Each adapter passes this array through to its `RouteReceipt` `candidate_evaluations` field. The pre-dispatch capability gate in `checkDescriptorMeetsRequest` is also recorded: when the local adapter's `formatLocalReasons` callback calls `validatePreDispatchCapabilities` and receives a `rejectionReason`, the reason is pushed into the per-candidate `rejectionReasons` array, which the adapter forwards to the receipt.

3. **Cannot Affect Authorization:** The `formatReasons` callback receives only `(descriptor, request)` — no authority tokens, no scopes, no policy bundles. The module has no side effect on the dispatch chain. The only "side effect" of a candidate being marked `eligible: false` is that it is excluded from `fallbackChain`; the dispatch itself is gated by the per-adapter pre-dispatch checks, which are unchanged. Module-side authorization would require the module to read scopes, budgets, or policy bundles, which it does not.

## Cross-Language Interoperability Coverage

The refactor was verified end-to-end by re-running all 5 adapter interop scripts and feeding their canonical `RouteReceipt` fixtures through the Python validator:

| # | Adapter | Scenarios | Valid fixtures | Rejected-as-expected |
|---|---------|-----------|----------------|----------------------|
| 1 | core/fake | 4 | 4 | 9 |
| 2 | openrouter | 4 | 4 | 9 |
| 3 | direct | 4 | 4 | 9 |
| 4 | litellm | 4 | 4 | 9 |
| 5 | local | 4 | 4 | 9 |
| **Total** | — | **20** | **20** | **45** |

The "9 rejected-as-expected" column reflects the validator's 9 standard negative cases (e.g. tampered digests, missing fields, wrong schema version) that are pre-P3.05 baseline; their count being identical across all 5 adapters is the expected behavior.

## No-Eligible Policy Audit (per Failover Rule 2)

Per `spec/execution-stack/MODEL-GATEWAY-CONTRACT.md:88`, "every fallback independently satisfies modality, capacity, tool, structured-output, privacy, residency, retention, training, budget, and verifier-independence requirements." A first-candidate fallback when no candidate is eligible does not satisfy that rule — the first candidate, by definition, was rejected for failing one or more requirements.

The 5 adapters currently behave as follows when no candidate is eligible:

| Adapter | No-eligible policy | Spec-compliant? |
|---------|-------------------|------------------|
| core/fake | Fall back to first catalog entry | No (pre-P3.05 divergence) |
| openrouter | Fall back to first catalog entry | No (pre-P3.05 divergence) |
| direct | Throw `Error` | Yes |
| litellm | Throw `Error` | Yes |
| local | Throw `Error` | Yes |

**P3.05 preserves each adapter's no-eligible policy as-is.** The refactor is purely structural — moving logic to a shared module — and must not change observable behavior. The `evaluateCandidates` function in the new `routing/` module returns `{ selectedDescriptor: null, ... }` when no candidate is eligible, and each adapter applies its own no-eligible policy at the call site.

The 2-adapter divergence from Failover rule 2 is filed under the MG-N11..MG-N19 contract-coverage backlog (not silently fixed inside this refactor commit). Fixing the divergence requires either (a) changing core/fake and openrouter to throw on no-eligible, or (b) introducing an explicit no-fallback contract call. Both are scope-expanding changes that affect receipt semantics and should be its own task with its own evidence, not folded into a refactor commit.

## Certification Verdict & Next Step

Task P3.05 (Implement capability discovery and routing policy) is COMPLETE.
The shared routing module is certified under Experimental assurance.
The next approved Task in Workstream 3 is P3.06 (Prove fallback and replacement integrity).
