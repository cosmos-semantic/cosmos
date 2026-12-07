# Cosmos 1.6.x visibility execution

Owner authorization: 2026-09-08, execute the enterprise visibility audit plan with parallel agents and quality review. Parent: `COSMOS-1.6.x-PRODUCTIZATION.md`; detailed task specifications T1.1–T6.4: `../audits/2026-09-08-ENTERPRISE-VISIBILITY-REVIEW.md`. The original audit is a historical proposal now approved by this amendment; this file owns live progress.

## First milestone — local read-only product shell

Decision: web-first Control Center with a shared HTML/CSS/JS surface. Desktop packaging follows browser parity; no new IDE/harness. HerkBrain-inspired visual ambition is approved: luminous actual-World constellation, clear hierarchy and direct investigation. Preserve original Observatory and dirty user work. No paid calls, remote deployment, or mutation endpoints in this milestone.

| State | Slice | Audit tasks | Objective / target | Verification gate | Rollback unit |
|---|---|---|---|---|---|
| [x] | V1 — approved state | T1.1, T5.1 | Reconcile roadmap/registry, record shell decision and scope | Cold read reaches this tracker; historical evidence retained | Docs-only change |
| [x] | V2 — metric truth | T1.3; part T4.3 | `tools/cosmos_delta.py`, `tools/cosmos_narrative.py`, unit tests | Rejected ≠ recalled; actor activity ≠ handoff; scoped query/pagination | Projection + tests |
| [x] | V3 — display disclosure | T1.2; local console subset T2.3 | New reveal registry/serializer + route integration | Unknown payloads omitted; search/REST/SSE use same sanitized records | Local read serializer; no source writes |
| [x] | V4 — source-aware API | T3.4; part T4.2/T4.3 | `tools/cosmos_control_center.py`, targeted tests | Missing/empty/error/demo distinct; paged graph; reconnect identity; source bytes unchanged | Console reader/service change |
| [x] | V5 — product shell | T4.1, initial T5.1–T5.3 | `tools/control_center/`, design note | Functional Overview/Activity/Observatory/Knowledge/Evidence, exact event detail, keyboard/mobile/reduced-motion checks | Static UI assets, old Observatory preserved |
| [x] | V6 — integrated acceptance | local part T5.4 | Browser + API evidence and capability registry | Real graph and labelled demo inspected; regressions and limitations recorded | Verification artifacts |

States indicate local implementation, not merge or enterprise certification. Each slice stays reviewable; no direct main commits or implicit CI claim. Current branch: `fix/visibility-foundation`, based on the existing unmerged Workstream F branch. No unrelated dirty files are included in owned changes.

**Verification (2026-09-08):** V1–V5 local implementation verified — 153/153 tests green across eleven visibility suites (`test_cosmos_delta`, `test_cosmos_delta_cli`, `test_cosmos_narrative`, `test_cosmos_control_center`, `test_cosmos_hypothesis`, `test_cosmos_lineage`, `test_cosmos_evidence`, `test_cosmos_blocker_gate`, `test_cosmos_continuity_demo`, `test_cosmos_studio`, `test_cosmos_admin`), including the corrected metric semantics (rejected ≠ recalled; actor activity ≠ handoff), the disclosure serializer (`cosmos.local-visibility/1` on every projected record; chain digests not exposed on this surface — integrity `not_verified` here by design), source-aware status with honest coverage, CSP-protected external asset shell, and SSE real-time delivery with reconnect identity. Pre-existing Windows SQLite-handle test limitations elsewhere in `runtime/tests/` are documented and unrelated (frozen-1.5 baseline issue).

## Remaining approved work

**2026-09-09 update — record corrections and progress:**

The prior entry (below) overstated nothing about packaging, but the state now
reflects real work done in the `feat/scale-and-operational-evidence` branch:

- **T4.4 — scale/recovery acceptance: ✅ DONE (real fix, not a test change).**
  `runtime/tests/test_scale_acceptance.py` (now committed). The acceptance
  gate initially failed: p95 first-page query on 100k records was ~4.78s
  against the 1s target because `query_events` re-sorted the full log on
  every page with a per-record `json.dumps` tie-breaker. `tools/cosmos_delta.py`
  now uses a cheap primary key (timestamp, event_id, sequence, digest) with
  the payload serialization applied only within exact ties, plus an LRU
  timestamp cache. Ordering semantics are unchanged (proven by the existing
  21-test delta suite). **Result: p95 well under 1s; delta report under 5s;
  all T4.4 assertions green.** Performance numbers recorded in the test and
  in `docs/verification/COSMOS-1.6.x-T4.4-SCALE-ACCEPTANCE.md`.
- **T5.4 — multi-harness/novice evidence: 🟡 automated half DONE; human half
  outstanding.** `runtime/tests/test_multi_harness_acceptance.py` (7 tests)
  proves from a sandbox: two-harness handoff with rejected-approach
  knowledge transfer (harness A fails → harness B cold-start briefing),
  denial workflow inspectable and hash-chained, learning workflow
  (unevidenced blocker INTERCEPTED; fully-evidenced blocker APPROVED), and
  the automated novice-comprehension gate across six record classes. The
  4/5 human-comprehension gate still requires a real operator study
  (register: `docs/operations/T6.3-PILOT-PROGRAM-EVIDENCE.md`).
- **T6.1–T6.4 — operational: 🟡 PLANS/REGISTERS CREATED; EXECUTION BLOCKED
  on authorized environments + owner.** The four operational documents
  (`docs/operations/T6.1-OPERATIONAL-SANDBOX.md`, `T6.2-SIEM-INTEGRATION.md`,
  `T6.3-PILOT-PROGRAM-EVIDENCE.md`, `T6.4-GA-GATE-CHECKLIST.md`) record the
  code-side components (sandbox adapters, durability engine, SIEM export
  adapter) and the exact execution checklists, and mark every operational
  condition **NOT SATISFIED**. No pilot register pre-population occurs. GA
  remains blocked on the five conditions — none is claimed met.

The prior entry (retained below) is superseded by this update.

--- prior entry (2026-09-08) ---

All T1–T4 code-adjacent items are COMPLETE (T1.1–T1.4, T2.1–T2.4, T3.1–T3.4, T4.1–T4.3). Outstanding: T4.4 (scale/recovery acceptance — needs 100k-record load infrastructure), rest of T5.4 (multi-harness/novice evidence — needs real dogfood sessions), T6.1–T6.4 (operational sandbox/SIEM/≥8-week pilots — requires external coordination and authorized environments). These cannot be advanced by code alone; they require real deployment evidence, infrastructure provisioning, or external engagement per the audit's own staffing notes.

G1 governance review remains a review, not a silent change to policy. Optional telemetry/platform dependencies remain separate decisions. Shared enterprise exposure is prohibited until deployment-specific identity, isolation and disclosure gates are verified. Cosmos remains Developer Preview; 1.5 remains the certified baseline.
