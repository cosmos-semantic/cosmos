# Cosmos 1.6.x — V6 Integrated Acceptance (local milestone)

**Task:** V6 — integrated acceptance (local part of T5.4) per `docs/versions/COSMOS-1.6.x-VISIBILITY-EXECUTION.md` and audit tasks T4.1–T4.3, T5.1–T5.3.
**Date:** 2026-09-08 · **Branch:** `feat/visibility-acceptance` (from merged V1–V5) · **Acceptance scope:** local read-only milestone only.

## Gate

> Real graph and labelled demo inspected; regressions and limitations recorded.

## 1. Real-World inspection (Cosmos repository itself)

The Control Center was launched against the actual Cosmos repository World (`.cosmos/graph.json`, no Studio effect log present) on port 8792. Recorded evidence:

**`/api/status` — source-aware states are distinct and honest (V4 gate):**

| Source | Status | Detail recorded |
|---|---|---|
| `effect_log` | `missing` | "Source file is not present." |
| `graph` | `ready` | 735 records; last-modified 2026-09-06; "Readable local snapshot; this is not an integrity attestation." |
| `runtime` | `not_connected` | "This surface does not yet project all runtime and host model calls." |

Plus: `coverage.complete: false` ("Missing telemetry is not zero activity"), `integrity.status: not_verified` ("Streaming shows arrival, not authenticity"), disclosure `cosmos.local-visibility/1` / `local-single-owner-preview`, `read_only: true`.

**`/api/graph/audit` — schema-agnostic coverage of the real 735-record graph:** `cosmos.artifact/1: 348`, `cosmos.edge/1: 365`, `cosmos.node/1: 22`. Paged listing works (first 100 artifacts; all 22 entities; `total: 735`, `next_offset` pagination verified).

**`/api/delta` — no-fabrication on real data (CD-003):** all attribution counters are zero — the Cosmos repo World has no Studio activity yet, and the report says so instead of inventing numbers.

**`/api/events` on the missing source:** `count: 0`, `source.status: "missing"` — an empty result is distinguishable from an error and from a ready source (V4 gate).

**Browser evidence:** the served shell (14,103 bytes) carries the rail navigation (Overview / Activity / Observatory / Knowledge / Evidence), skip-link, world card, time-scope control, stream status, detail dialog, and loads `/assets/control-center/app.js` (CSP `script-src 'self'`; zero inline scripts). All panel content renders client-side from the recorded API payloads above.

## 2. Labelled demo inspection

The labelled demo (`.cosmos-demo/` — 13 seeded chained events + 6 sample knowledge records, clearly marked as demo artifacts) exercises every populated panel: quarantine narrative ("Guardrail: denied Codex's proposal to modify `spec/knowledge-lifecycle/AUTHORITY-AND-OWNERSHIP.md`"), claim admission/rejection with evidence grades, failed-approach memory, decision lineage, model dispatch share (claude-opus-4.5 / gpt-6-astra / glm-5.2), agent switches, and knowledge lifecycle (active/stale/contradicted/superseded).

## 3. Regressions found and fixed during this increment

1. **Blank-page JS regression** — Python escape-collapse emitted `onclick="investigate(''`, a syntax error that killed the entire dashboard script. Fixed with data-attribute event delegation; served JS verified with `node --check`; regression test added.
2. **Missing module on CI** — `tools/cosmos_visibility_policy.py` and `spec/delta/reveal-register.json` (+ schema) existed only as untracked working-tree files; CI failed with `ModuleNotFoundError` on every workflow. Fixed by committing them.
3. **Stray PostCSS config poisoning the fork build** — a `postcss.config.js` in the user home directory was loaded by Vite's upward search, breaking the workbench build with an unrelated `@tailwindcss/postcss` reference. Fixed with an inline empty PostCSS config in the fork (recorded in `FORK.md`).

## 4. Limitations (recorded, honest)

1. `runtime` source is `not_connected` — runtime/harness telemetry is not projected yet (audit T3.1–T3.3 outstanding).
2. `integrity` is `not_verified` on this surface — chain verification lives in its own tooling (`verify_effect_log()`), not the presentation layer.
3. Knowledge counters are zero on the real repo World until the learning pipeline accumulates records there.
4. Graph record listing is paged (100/page default) — full traversal requires paging.
5. Single-owner local profile only — `cosmos.local-visibility/1`; remote/shared exposure is prohibited until deployment-specific gates (audit T6.x) pass.
6. Effect-log narrative depends on records written through the Studio appender; external writers must follow the same schema.

## 5. Capability registry

`docs/CAPABILITIES.md` updated: Control Center and Live streaming rows → `VERIFIED` (V6 accepted, local milestone). Registry maintenance per Execution Protocol §16.

## 6. Verdict

**V6 gate: PASS (local milestone).** The First milestone — local read-only product shell — is accepted. Remaining approved work (T2.1/T2.2 authenticated Studio lifecycle and runtime broker, T2.3/T2.4 full disclosure, T3.1–T3.3 runtime/harness observation, T4.4 scale/recovery, T5.4 multi-harness/novice evidence, T6.1–T6.4 operational sandbox/SIEM/pilots) remains in scope per the tracker.