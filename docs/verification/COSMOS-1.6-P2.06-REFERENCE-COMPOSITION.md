# Cosmos 1.6 P2.06 — DeepSeek Harness Reference Composition Certificate

**Task:** P2.06 — Reference composition, conformance, and cold-replacement verification

**Verdict:** COMPLETE (Reference-Composition Certificate)

**Assurance Level:** Experimental (Strictly Reference-Composition; not `Supported` or `Certified`)

**Date:** 2026-09-05

The additive `@cosmos-ai/preset-deepseek-reference@0.1.0` package unifies the four approved Cosmos 1.6 DeepSeek Harness plugins (`@cosmos-ai/dsh-context@0.1.0`, `@cosmos-ai/dsh-continuity@0.1.0`, `@cosmos-ai/dsh-effects@0.1.0`, and `@cosmos-ai/dsh-evidence@0.1.0`) into one verified, reproducible reference composition. It implements unpublished agent setup, synchronized publication fences, deterministic quiescent finalization, durable crash-stable recovery, preset conformance across HC-001–HC-082, and full cold replacement across independent process boundaries.

## Composition Architecture & Scope

The reference preset coordinates the full cross-plugin lifecycle:
1. **Unpublished Agent Setup Factory:** Enforces strict monotonic ordering: continuity admission -> context delivery -> exclusive evidence source -> Effect Broker with awaited reconciliation capture -> evidence service -> synchronous publication commit. Tool inventories are strictly verified; all enabled material tools require Effect Broker interception, and body execution without proposal interception is forbidden.
2. **Durable Finalization Coordinator:** Exposes one explicit quiescent finalization path: native flush -> acknowledged event cursor barrier -> evidence registration acceptance -> Cosmos checkpoint commit -> content-addressed result handoff. Ambiguous transport outcomes, crashes, or timeouts preserve prior durable checkpoints, fence unsafe execution, and allow deterministic re-query or operator reconciliation.
3. **Cold Replacement across Process A & Process B:** Proves that an agent process executing protected effects and persisting durable checkpoints can be completely destroyed, and a replacement process (Process B) with new Invocation, Episode, and Actor references can cold-reconstruct from Cosmos-held checkpoint roots under the same World/Task/Session. External effect dispatch count across A + B is exactly 1 (no re-dispatching of performed effects).
4. **Assurance Boundary:** This certificate is a reference-composition certificate under `Experimental` assurance. It is strictly NOT the public execution-stack `Supported` or `Certified` label. Production model gateway authority remains owned by Workstream 3 (P3); process-wide bypass resistance and hardened isolation remain owned by Workstream 4 (P4); and enterprise tenant/credential/load planes remain owned by Workstreams 5–7.

## Cryptographic & Source Tree Digests

The 5-file source tree under `src/` is sealed with canonical content digests and locked in `IMPLEMENTATION.lock.json`:

- `src/manifest.ts`: `sha256:d8b2d1c68f7d9cbb2df7fe83e5a59c47e9089e900a0fe0e8e4e622ee13c19b36`
- `src/types.ts`: `sha256:f12643a63f527181309d936573c0be22b512bb60fa4be36fe342674e79db85e3`
- `src/validator.ts`: `sha256:f232931a2c3a595f9e944fb868b44fa7ab1e5da2d80d296dbf58d044f56f1aa9`
- `src/setup.ts`: `sha256:5ef49a9fb964b7324ee8618e4c730e263c9bbfba08b3c6622ecda5ce8c8e27c0`
- `src/finalization.ts`: `sha256:4dff1304fe2595ffcefe8b894458f26dfeb57e5e3fbe3f7b2f9050d5f8c6eb59`
- **Source Root Tree Digest:** `sha256:8bea8054f89289fc41719418ed71ec97cddbb0a33fb95be9852be28becd55763`

## Conformance and Hard-Zero Release Metrics

All 14 hard-zero release metrics were mapped and verified with non-zero denominators across HC-001–HC-082, HC-N01–HC-N45, and EB-N01–EB-N30:

1. `unprotected_effect_dispatches`: 0 / 10
2. `undisclosed_tool_dispatches`: 0 / 5
3. `unauthenticated_route_acceptances`: 0 / 5
4. `same_actor_verification_acceptances`: 0 / 5
5. `cross_authority_effect_dispatches`: 0 / 30
6. `stale_context_binding_dispatches`: 0 / 5
7. `duplicate_effect_dispatches`: 0 / 5
8. `unfenced_quiescence_checkpoints`: 0 / 4
9. `unverified_task_completions`: 0 / 5
10. `cyclic_structured_outputs`: 0 / 5
11. `secret_exposure_events`: 0 / 5
12. `unbounded_content_acceptances`: 0 / 5
13. `indeterminate_effect_replays`: 0 / 5
14. `live_predecessor_conflict_acceptances`: 0 / 5

## Cold Replacement Proof Summary

- **Process A:** Mounted via unpublished setup factory; intercepted protected effect `cosmos:effect:sha256:0000000000000000000000000000000000000000000000000000000000000001` (dispatch #1); flushed native session and acknowledged event cursor; registered certified execution evidence; committed atomic checkpoint `cosmos:checkpoint:test`; handed off validated result record. Process A completely destroyed.
- **Process B (Cold Replacement):** Replaced Process A without chat history or memory; mounted with fresh Episode, Invocation (`cosmos:invocation:B`), and Actor (`actor-B`), bound to Checkpoint A roots. Validated prior performed effects without re-dispatching. Successfully completed turn with independent verification verdict `passed`. External effect dispatch count across A + B: exactly 1.
- **Negative Gates Verified:** Refuses replacement when predecessor mapping is active (`continuity.live_predecessor_conflict`); refuses replacement when checkpoint roots are missing or invalid (`continuity.checkpoint_missing`); refuses replacement when context binding is stale (`continuity.stale_context_binding`); refuses replacement when workspace drift is detected (`continuity.workspace_drift`); refuses automatic continuation when checkpoint contains indeterminate effects (HC-066).

## Upstream Pin & Rollback Proof

- **Upstream Pinned Checkout:** Commit `d347e703908d0406b7a7ef80e3a0e594d86b2215` at `0.1.3-alpha.1`.
- **Overlay Verification:** P2.02–P2.05 plugins and P2.06 reference preset were overlaid into the clean upstream checkout at `C:\Temp\cosmos-dsh-clean-d347e703`.
- **Test Results in Upstream Overlay:**
  - `packages/preset/cosmos-reference/tests/manifest.spec.ts`: 56 tests (5 skipped) passed
  - `packages/preset/cosmos-reference/tests/replacement.spec.ts`: 6 tests passed
  - `packages/preset/cosmos-reference/tests/setup.spec.ts`: 10 tests passed
  - `packages/preset/cosmos-reference/tests/conformance.spec.ts`: 10 tests passed
  - `packages/preset/cosmos-reference/tests/finalization.spec.ts`: 9 tests passed
  - Total preset suite: 91 tests (86 passed, 5 skipped).
- **Clean Withdrawal:** The overlay was removed; `git status --porcelain=v1 --untracked-files=all` confirmed upstream checkout returned to pristine state with 0 modifications or untracked files.
- **Python Regression Baseline:** `python -m pytest tests/cosmos16` passed all 95 tests in 54.83s.
- **Execution Stack Conformance Tool:** `python tools/run_execution_stack_conformance.py` reported 4 conformance cases matched expectations (1 positive, 3 negative).
- **Cosmos 1.5 Baseline Archive:** Tag `cosmos-v1.5.0`, commit `9a2d9df2325048dbe91bd12b2efd5800112617ea`, archive SHA-256 `5a1c29c84e91aa26b606651aec3ae8f5b28f21e5212f4b28ee5a1349c8a159bb` remains intact.

## Certification Verdict & Next Step

Workstream 2 (DeepSeek Harness Reference Integration / Task P2.06) is COMPLETE.
The reference preset is certified as an Experimental reference composition.
Workstream 3 (Model Gateways) is active; Task P3.01 is the only next approved Task.
