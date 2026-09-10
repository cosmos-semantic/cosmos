# Cosmos 1.6.x — PV-B1 Verification: gateway live-timestamp repair

**Task:** PV-B1 — Remove fixed timestamps from live model-gateway adapter paths
**Date:** 2026-09-07
**Branch:** `fix/gateway-live-timestamps`
**Class:** B (scope-preserving correction of a verified preview-period defect)

## Defect

The four live gateway adapters (`openrouter`, `direct`, `local`, `litellm`) emitted route-receipt and stream-event timestamps from fixed constants (`2026-09-05T12:00:0dZ`), inherited from deterministic fixture values. Live route receipts therefore carried fabricated times. Found in the owner-provided implementation audit (`docs/research/2026-09-07-productization-conversations/full-conversation-implementation-audit.txt`) and independently verified in the repository on 2026-09-07 before this repair.

## Repair

1. **Adapter literals replaced with real wall-clock captures** — `decided_at`, `accepted_at`, `completed_at`, `cancelled_at`, `observed_at`, `occurred_at`, and `cancellationRequestedAt` in all four `src/adapter.ts` files now derive from `new Date().toISOString()` captured at the event moment. Single capture per semantic moment reused across the event and its receipt (no double-clock skew).
2. **Receipt timing fully plumbed** — `buildOpenRouterRouteReceipt`, `buildDirectRouteReceipt`, and `buildLiteLLMRouteReceipt` gained optional `queuedAt` / `acceptedAt` / `firstTokenAt` params (backwards-compatible; deterministic defaults preserved for fixture use, mirroring the existing `buildLocalRouteReceipt` design). All four adapters capture `queuedAt` at dispatch start, `acceptedAt` at dispatch acceptance, and `firstTokenAt` at the first content delta, and pass them through `recordReceipt` on the completed/failed/cancelled paths.
3. **Test-fixture determinism untouched** — `mapping.ts` default parameter values and `core/src/fake-gateway.ts` remain deterministic by design for fixture and conformance use.

## Evidence

- **Residual-constant grep:** `git grep '2026-09-05T12:00' -- integrations/model-gateways/{openrouter,direct,local,litellm}/src` returns **zero** matches in `adapter.ts` files; remaining matches are exclusively the intentional deterministic defaults in `mapping.ts` (fixture mechanism, not live-path values).
- **Import smoke (Node v24.20.0 native TS type-stripping):** all four edited `adapter.ts` modules import cleanly (`OPENROUTER OK`, `DIRECT OK`, `LOCAL OK`, `LITELLM OK`).
- **Diff review:** 7 files, +133/−42; no unrelated reformatting; `core/fake-gateway.ts` untouched.

## Outstanding gate

The vitest suites for these packages could not be executed in the local environment: `vitest` is not installed anywhere on this machine and the gateway packages declare no devDependency for it (CI provides it). Existing adapter-level tests assert `toBeDefined()`/`toBeNull()` on timing fields, not exact constants, and the new builder params are optional with unchanged defaults, so no behavioral test change is expected — but per post-closeout Agreement 2 the PR merge requires **CI vitest green**, which remains the completion gate for this task.