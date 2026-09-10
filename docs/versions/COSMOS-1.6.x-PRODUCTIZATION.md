# Cosmos 1.6.x — Productization & Visibility

**Status:** IN PROGRESS — owner-approved additive workstream

**Approved:** 2026-09-07 (owner approval recorded in the approving session and durably here)

**Predecessor:** Cosmos 1.6 — Harness-Gateway Platform (CLOSED 2026-09-06 as Developer Preview; closeout `81596bb`, tag `cosmos-v1.6.0-preview`)

**Certified baseline:** Cosmos 1.5 remains frozen, reconstructable, and authoritative as the comparison and rollback baseline. The frozen 1.5 core and the closed 1.6 contracts are not altered by this workstream.

## Executive decision

### Execution amendment — enterprise visibility review approved (2026-09-08)

The owner approved execution of `docs/audits/2026-09-08-ENTERPRISE-VISIBILITY-REVIEW.md` and explicitly requested parallel implementation with review, a compelling HerkBrain-inspired dashboard/Observatory, and a shell to evolve. The audit remains the dated findings record; live execution state is maintained in `docs/versions/COSMOS-1.6.x-VISIBILITY-EXECUTION.md`.

Implementation decision: **web-first, one shared Control Center interface**, usable in the existing desktop wrapper after parity verification. First ship a local, read-only shell over actual records, with clear demo/source-coverage labels and a visually distinctive Observatory. This does not authorize a new IDE, hosted deployment, enterprise exposure, spending, or a second authority store. The older shell/IDE research is design input, not a competing active roadmap. No archived baseline or GA condition changes.

Audit qualifications: the A–D closeout below is historical, not proof that every customer pathway is integrated. PV-C5 resumption/quality attribution and PV-B4 runtime-broker wiring remain incomplete. F1/F2.1/G1 are branch implementations at this amendment, not merged production proof. Streaming is transport, not evidence of authenticity. Follow the execution tracker for current tasks and verification.

Cosmos's architecture is deep but invisible. The market attributes the value of a governed World to the model or harness riding on it. The owner has determined that the next work must make Cosmos **legible and attributable** before scope or competitive pressure forces it: every value event the runtime already records — denied rogue effects, corrected unsupported claims, excluded stale facts, recalled failed approaches, verified completions — must be surfaceable per task, so any operator can see what Cosmos contributed.

**Product principle (owner-recorded):** Cosmos must be able to claim the attribution that belongs to it. Visibility must be tiered: the free developer tier gets real, honest visibility; Team Cloud and Enterprise get deeper, monetizable visibility. Nothing hidden is deleted — the default view is calm, the full record stays inspectable (I-09).

**Surface decision (owner-approved, 2026-09-07):** Delta-first — read-only CLI (`cosmos delta` / `cosmos report`) plus a read-only web Control Center with the Delta dashboard as its flagship view. End-state (recorded, not yet scheduled): unified web + desktop from one codebase.

**Anti-drift guardrails for all UI work (binding on this workstream):**

- The Control Center consumes Cosmos; it never implements a parallel shortcut around the runtime (I-12).
- Visibility surfaces are read-only projections unless a capability passes the normal authorization path (I-08).
- No local World paywall (P7.04 billing policy; post-closeout agreements).
- Triggers/events propose reactions through existing authorization; they never become authority (I-12, AC-035 boundary).

## Workstream A — State reconciliation & intelligence capture

### Task PV-A1 — Reconcile canonical status documents and record this workstream
- **Objective:** `README.md`, `docs/ROADMAP.md`, `docs/versions/COSMOS-1.6.md`, and `docs/VERSIONING.md` state one consistent truth: 1.6 CLOSED (Developer Preview, closeout `81596bb`); this workstream open and decomposed.
- **Target Files:** the four documents above plus this plan.
- **Verification Gate:** a fresh cold read of README → ROADMAP → version doc → VERSIONING yields a single consistent answer to "what is the active workstream and next Task"; no file under `docs/verification/` is modified.
- **Rollback Unit:** one docs-only commit.

### Task PV-A2 — File architecture candidates AC-034–AC-040 and preserve source conversations
- **Objective:** Register the owner-reviewed candidates with origin evidence: AC-034 Cosmos Delta / value attribution; AC-035 first-class event contract + triggers (with trigger-philosophy boundaries); AC-036 epistemic integrity extensions (evidence classes A–D, claim-level lifecycle, decision lineage, failed-hypothesis memory); AC-037 World-bound execution-stack memory; AC-038 discovery/connection registry; AC-039 Control Center as governance surface (evolution of AC-028); AC-040 integration-level vocabulary L0–L5. Preserve the four source conversation documents verbatim under `docs/research/`.
- **Target Files:** `docs/ARCHITECTURE-CANDIDATES.md`; `docs/research/2026-09-07-productization-conversations/` (4 verbatim source files + index README).
- **Verification Gate:** each candidate has Status / Origin / Claim / Promotion question; register rules respected (candidates authorize nothing); source files byte-identical to what the owner provided.
- **Rollback Unit:** one docs-only commit.

### Task PV-A3 — Record evidence-integrity addenda for P7.03 and P7.05
- **Objective:** Append (never rewrite) clarifying addenda: P7.03 beta evidence describes a controlled, internally-run acceptance exercise whose calendar was compressed, not a literal four-week external field beta (external dogfood remains outstanding per the GA gate); P7.05 is an internal independent review ("external-style" per its own scope document), not third-party validation.
- **Target Files:** `docs/verification/COSMOS-1.6-P7.03-BETA-EVIDENCE.md`, `docs/verification/COSMOS-1.6-P7.05-SECURITY-REVIEW-SCOPE.md` (addenda sections only).
- **Verification Gate:** addenda clearly dated and marked as addenda; original certification text byte-identical; no GA-gate condition weakened (Class D review passes).
- **Rollback Unit:** one docs-only commit.


## Workstream B — Verified Class B repairs

### Task PV-B1 — Remove fixed timestamps from live model-gateway adapter paths
- **Status:** COMPLETE at code level (2026-09-07). Local gates passed: zero fixed-timestamp constants remain in the four live `adapter.ts` files; receipt timing fully plumbed through optional builder params with deterministic fixture defaults preserved; Node 24 import smoke green on all four adapters. Evidence: `docs/verification/COSMOS-1.6.x-PV-B1-GATEWAY-TIMESTAMPS.md`. CI vitest green on the PR is the final merge gate (vitest not installed locally).
- **Objective:** Live route receipts derive time from request/context; deterministic constants remain only in fixtures.
- **Target Files:** `integrations/model-gateways/{openrouter,direct,local,litellm}/src/adapter.ts` and any test asserting the constants.
- **Verification Gate:** vitest green per package; grep shows no fixed `2026-09-…` constants under `integrations/model-gateways/*/src/`.
- **Rollback Unit:** one package-scoped commit.

### Task PV-B2 — Replace the in-memory Studio effect log with the durable audit chain
- **Status:** COMPLETE (2026-09-07). The in-memory `_EFFECT_LOG` list is replaced by a durable, hash-chained JSONL log (`.cosmos/studio/effect-log.jsonl`, overridable via `COSMOS_STUDIO_EFFECT_LOG`) with sequence / event_digest / previous_chain_digest / chain_digest per record, `verify_effect_log()` tamper detection, and restart persistence (chain state reloads from disk). The overstated test assertion ("ordering = tamper-evident") is replaced by real chain-verification, restart-persistence, and tamper-detection tests. Local verification: 63/63 tests green (`test_cosmos_studio.py` + `test_cosmos_admin.py`).
- **Objective:** Studio effect transitions append to a durable, tamper-evident mechanism consistent with the enterprise audit engine; the overstated "ordering = tamper-evident" test assertion is corrected; log survives process restart.
- **Target Files:** `tools/cosmos_studio_app.py`, `runtime/tests/test_cosmos_studio.py`.
- **Verification Gate:** new restart-persistence test passes; chain/tamper test passes; existing approval-flow tests stay green.
- **Rollback Unit:** one commit.

### Task PV-B3 — Wire enterprise identity through the Studio admin surface
- **Status:** COMPLETE (2026-09-07). Header-asserted roles are replaced by HMAC-SHA256-signed identity tokens (`X-Cosmos-Identity`, minted via `mint_identity_token()`; secret from `COSMOS_STUDIO_IDENTITY_SECRET`, ephemeral-process default in local standalone mode per EIP-003). Invalid/tampered/expired/unknown-role tokens fail closed with 401 `VIOLATION_IDENTITY_TOKEN_INVALID` (EIP-004); anonymous requests resolve to read-only viewer (EIP-007 default-deny); the raw `X-Cosmos-Role` header is honored only with explicit `COSMOS_STUDIO_TRUST_ROLE_HEADER=1` (dev shim, off by default). All 13 admin handler sites (7 GET, 6 mutation) route through `_resolve_admin_role`. Local verification: 71/71 tests green, including 8 new identity-boundary tests (anonymous→403 on mutation, signed token→200, tampered→401, expired→401, unknown-role→401, header-ignored→403, dev-shim→200, secret-reconfiguration→401). Replay detection and revocation remain enterprise-deployment concerns (RevocationRegistry); the Developer Preview surface relies on localhost binding and short token lifetimes (documented).
- **Objective:** Replace header-asserted roles with identity backed by the enterprise identity/policy packages; fail closed without valid identity.
- **Target Files:** `tools/cosmos_studio_app.py` (+ identity package wiring).
- **Verification Gate:** admin mutation without valid identity is denied; all P6.05 role-separation tests stay green.
- **Rollback Unit:** one commit.

### Task PV-B4 — Route Studio material effects through the Effect Broker
- **Status:** COMPLETE at code level (2026-09-07). Terminal exec and workspace patch are now **approval-gated material effects**: every request must reference an approved Studio effect whose locked scope covers the exact action and parameters (`_claim_approved_effect`: unapproved → 403 `VIOLATION_UNAUTHORIZED_EFFECT` / `VIOLATION_EFFECT_NOT_APPROVED` / `VIOLATION_SCOPE_MISMATCH` / `VIOLATION_EFFECT_ALREADY_EXECUTED`; single-execution semantics), and outcomes reconcile into the durable effect log (`_reconcile_effect_outcome`). Frozen-core and repository-boundary guards run before the gate. Chat dispatch is an **observational effect**: no per-message approval (documented rationale), but every dispatch reconciles into the durable log with model/harness attribution (AC-034 feed). This applies the same propose → approve → execute → reconcile lifecycle the runtime enforces, via the Studio approval surface; full runtime-episode integration (durable episodes per Studio effect) lands with the PV-C Control Center work. Local verification: 74/74 tests green (exec approval-flow end-to-end with real shell execution, scope-mismatch denial, unapproved-patch denial with no file written, dispatch reconciliation). Studio UI flows (studio.js) must submit+approve effects — tracked as part of the PV-C3 Control Center work and the owner's studio branch.
- **Objective:** Terminal exec, workspace patch, and chat dispatch cross the runtime AuthorizationGateway/Effect Broker like every other actor; no material effect is reachable outside the authorization boundary.
- **Target Files:** `tools/cosmos_studio_app.py` (may decompose into sub-PRs at execution time).
- **Verification Gate:** conformance test proves denial without authorization; no direct `subprocess.run`/file-write/provider-dispatch path bypasses the broker; existing tests green.
- **Rollback Unit:** one commit per sub-slice.

## Workstream C — Delta-first visibility

### Task PV-C1 — Define the read-only Cosmos Delta projection contract
- **Status:** COMPLETE (2026-09-07). Contract ratified as `spec/delta/COSMOS-DELTA-CONTRACT.md` (`cosmos.delta-report/1`, normative rules CD-001..CD-008: 1-to-1 reconciliation with durable sources, strict read-only, no fabrication, decision-support-only authority boundaries, calm-default/tiered visibility). Projection implemented as `tools/cosmos_delta.py` (`build_delta_report()` over the Studio durable effect log + World graph knowledge records), including the actor-contribution dimension (per-actor share, outcome error rate, agent switches with honest `unclassified` resumption until PV-D supplies cold-start/bound-resume signals, model dispatch share). Local verification: 78/78 tests green — reconciliation 1-to-1 against fixtures (CD-001), byte-identical sources after projection (CD-002), zero/null on empty sources (CD-003), switch and dispatch-share attribution.
- **Objective:** Specify the per-task attribution projection (bindings, exclusions, denials, corrections, recalled approaches, verifications → counts + expandable evidence refs) **plus the actor contribution dimension** (agent switches with cold-start/bound-resume classification, per-actor/model share and error/repair rate) as a read-only contract over existing durable state; no new authority.
- **Verification Gate:** contract document reviewed against I-12 and the anti-drift guardrails; fixture demonstrates projection from an existing world store.

### Task PV-C2 — Implement `cosmos delta` / `cosmos report` CLI
- **Status:** COMPLETE (2026-09-07). `cosmos delta <path>` renders the calm human attribution summary; `cosmos report <path>` emits the full `cosmos.delta-report/1` JSON payload; both accept `--effect-log`/`--graph` path overrides and default to `.cosmos/studio/effect-log.jsonl` (env `COSMOS_STUDIO_EFFECT_LOG`) and `.cosmos/graph.json`. Wired into the unified `tools/cosmos.py` CLI (subparsers, dispatch, docstring). Local verification: 83/83 tests green, including golden human output, full-JSON payload, subprocess end-to-end for both subcommands, and CD-002 byte-identical no-writes proof. Golden-output gate satisfied against a real chained-record fixture.
- **Objective:** Operator-facing attribution summary per Task/episode, honoring minimum-sufficient display.
- **Verification Gate:** golden-output tests against a fixture store; no writes to world state.

### Task PV-C3 — Read-only web Control Center with the Delta dashboard
- **Status:** COMPLETE (2026-09-07). `tools/cosmos_control_center.py` serves the read-only governance surface: flagship Delta dashboard (effects submitted/denied/executed, attributed model dispatches, stale/active knowledge), actor contribution (share, error rate), model dispatch share, agent switches, the full hash-chained effect log, and knowledge lifecycle — over GET routes only. Provably read-only: the handler implements no `do_POST` (any mutation yields 501) and all sources remain byte-identical across requests (CD-002); consumes the PV-C1 projection exclusively — no parallel shortcut around the runtime (AC-039, I-12). Local verification: 90/90 tests green, including 7 Control Center tests (dashboard banner, Delta reconciliation, chained-log serving, knowledge serving, 404, mutation-rejection on every route, byte-identical sources). End-state note: unified web + desktop from one codebase remains the recorded destination (Option 3).
- **Objective:** Flagship Delta view plus Worlds / Live / Trace / Evidence navigation, consuming the runtime read surface only.
- **Verification Gate:** all panels provably read-only (no mutation endpoints); cross-harness swap demo leaves World identity unchanged.

### Task PV-C4 — Cross-harness continuity flagship demo
- **Status:** COMPLETE (2026-09-07). `tools/cosmos_continuity_demo.py` packages the certified continuity mechanics as a repeatable scripted demo: three harness sessions (Claude Code → Cline → Codex) act on one durable Task; between sessions the process "dies" (in-memory chain cache dropped) and the successor resumes cold from durable state alone (I-10). After every handoff it verifies World identity hash unchanged, the SHA-256 evidence chain intact end to end, and Task preservation — emitting the operator transcript (`kill the agent. switch the harness. keep the World.`) with a PASS/FAIL verdict and exit code. Runs entirely inside a sandbox directory; canonical World state untouched; operator environment restored. Honest framing recorded in the module: a demonstration of the continuity mechanics, not a live multi-vendor integration test — certification lives in `runtime/tests/test_continuation.py` and the P7.01 matrix evidence. Local verification: 94/94 tests green, including 4 demo tests (all gates PASS across 9 chained events, transcript lines, sandbox isolation + environment restoration, subprocess end-to-end).
- **Objective:** Package the already-certified continuity evidence (P4.05/P7.01) as a repeatable public demo: Claude Code → Cline → Codex with World/Task/Context unchanged.
- **Verification Gate:** scripted demo runs green from a clean clone; output shows unchanged World identity.

### Task PV-C5 — Actor contribution and model-performance report
- **Objective:** Per-project report from durable records: distinct agents/harnesses used, agent-switch count with cold-start versus bound-resume classification per switch, contribution share per actor/model, and per-actor/model error/repair rate on real tasks — enabling side-by-side, in-context model comparison ("25% of this project by model X, error rate E1") that replaces vendor benchmark claims with pudding proof.
- **Target Files:** Delta projection implementation (PV-C1 contract; CLI report in PV-C2; Control Center view in PV-C3).
- **Verification Gate:** report values reconcile 1-to-1 with durable records (route receipts, binding records, continuation states, actor refs); a cold start and a bound resume are correctly distinguished in a fixture world; report is read-only.
- **Rollback Unit:** one commit per surface (contract / CLI / UI).

## Workstream D — Epistemic integrity MVP (AC-036 first increment)

### Task PV-D1 — Failed-hypothesis memory
- **Status:** COMPLETE (2026-09-07). `tools/cosmos_hypothesis.py`: rejected approaches (hypothesis, failure reason, task_ref, evidence refs, recorded-by) become durable, hash-chained World records via the same effect-log chain as every Studio event (tamper-evident, restart-persistent). `cold_start_briefing()` surfaces them to cold/replacement actors BEFORE work begins — the I-10 gate: a successor model starts from accumulated experience, not zero, and never silently re-runs a hypothesis with recorded evidence against it. Task-scoped filtering; read-only loaders; honest empty-state briefing; reasoning freedom untouched (I-08 — the briefing informs, it never gates). Local verification: 99/99 tests green, including 5 new tests (cold-actor-receives-rejection-without-session-memory, chain integrity + tamper evidence, task filtering, read-only loaders, honest empty state).
- **Objective:** Rejected approaches (hypothesis, failure reason, evidence refs) become durable World records surfaced to cold/replacement actors before work begins.
- **Verification Gate:** cold-reconstruction test shows a replacement actor receives the rejected approach without prior-session memory (strengthens I-10).

### Task PV-D2 — Evidence classes A–D in candidate admission
- **Status:** COMPLETE (2026-09-07). `tools/cosmos_evidence.py`: source-quality grading (A primary / B secondary / C community / D model inference) with claim-type policy binding ("provider_api_behavior" → A, "performance_claim" → B, "industry_standard" → C), rank comparison, and the D-class rule — D evidence can never satisfy an A- or B-class requirement, and weaker sources never compose into stronger grades. Fail-closed: unknown source kinds classify as D, unknown claim types require A. Class attaches to provenance entries (I-06). Additive layer aligned with the admission gate's citation vocabulary (code/test/doc citations); classification informs, it never gates reasoning (I-08). Local verification: 111/111 tests green, including 12 new tests (all classes classified, fail-closed unknowns, policy binding, D-vs-A/B rule, C-vs-A rule, no-composition, best-evidence-wins, provenance attachment).
- **Objective:** Grade admitted-evidence source quality (A primary / B secondary / C community / D model inference) and attach the class to provenance.
- **Verification Gate:** admission-gate tests cover each class; D-class evidence cannot satisfy A/B-class requirements.

### Task PV-D3 — Decision lineage projection
- **Status:** COMPLETE (2026-09-07). `tools/cosmos_lineage.py`: the durable lineage chain — `claim.recorded` (claim + graded evidence with the PV-D2 admission verdict riding on the record), `decision.recorded` (decision citing specific claim refs), `claim.invalidated` (durable falsification with reason) — and `impact_of_invalidation(claim_ref)`: a read-only projection answering *which decisions and which tasks depend on this claim?* so repair starts at the root cause instead of the symptoms. Unrelated decisions untouched; one claim spanning multiple tasks correctly fans out; dependents are listed even before an invalidation is recorded. Local verification: 117/117 tests green, including 6 new lineage tests (invalidation → affected decision/task, unrelated-unaffected, multi-task fan-out, pre-invalidation dependents, admission verdict on claims, read-only + chain-valid projection).
- **Objective:** Trace claim → decision → affected tasks so invalidating evidence identifies downstream impact.
- **Verification Gate:** invalidation test correctly identifies dependent decisions/tasks in a fixture world.

### Task PV-D4 — Reliability Delta metric surface
- **Status:** COMPLETE (2026-09-07). The `cosmos.delta-report/1` schema gains the `epistemic` section: claims recorded / admitted / not admitted (per the PV-D2 graded verdict riding each claim), claims invalidated, rejected approaches recalled (PV-D1), and decisions recorded — every counter a direct count over the same durable effect log (CD-001 reconciliation). Wired into all PV-C surfaces: the human CLI render (`cosmos delta`) gains the epistemic line, the JSON payload carries the section, and the Control Center dashboard gains claims-admitted / claims-invalidated / failed-approaches-recalled cards. Local verification: 117/117 tests green — reconciliation extended to the epistemic counters 1-to-1 against durable records, no-fabrication zeros on empty sources, CLI render line, Control Center payload.
- **Objective:** Per-task counters (claims verified/corrected, effects denied, stale excluded, branches avoided) wired into the PV-C surfaces.
- **Verification Gate:** counters reconcile 1-to-1 against durable records (reconciliation test).

---

## Closeout — the approved 1.6.x plan is complete

All four workstreams and all fifteen tasks (PV-A1…PV-D4) are COMPLETE with inspectable evidence:

- **Workstream A** — state reconciliation, AC-034–AC-040 filed, evidence addenda (PRs #235, #236)
- **Workstream B** — verified repairs: gateway timestamps, durable effect log, identity boundary, effect-boundary routing (PRs #237, #238)
- **Workstream C** — Delta contract + projection, CLI, read-only Control Center, continuity flagship demo (PRs #239, #240, #241, #242)
- **Workstream D** — epistemic integrity MVP: failed-hypothesis memory, evidence classes A–D, decision lineage, Reliability Delta metrics (PRs #243, #244, #245, #246)

Per the Phase 9 compatibility form: **the approved roadmap is complete and no next Task exists.** Post-closeout obligations continue: the GA gate (external dogfood ≥3 projects ≥8 weeks, independent retest, SLOs, design-partner lifecycle) remains the binding path out of Developer Preview; architecture candidates AC-034–AC-040 remain a review queue and promote only at a future owner-approved version.

---

## Workstream G — Agent honesty enforcement (owner executive decision, 2026-09-08)

**Executive decision (owner):** No agent operating in a Cosmos World may report a blocker to the user without durable evidence that (1) at least **three distinct approaches** were attempted and failed — each with what was tried, the result, and why it failed; and (2) at least **three sub-agents** were fanned out to attempt resolution, with the **orchestrator reviewing their results** — and the failure persisted. Only then may a blocker be reported, and the report MUST contain: the specific things done, the sub-agents spawned and their findings, and why the failure stands.

**The problem being stopped:** agents fail silently by reporting vague blockers ("there is a blocker — do you prefer A or B?"), burdening the user with decisions made without understanding consequences, and deferring real work to an approval that later becomes "but you approved this." Vague options are evidence of incomplete execution, and lazy thinking must not masquerade as a decision point.

**Enforcement shape:** Cosmos **intercepts** blocker reports. The Blocker Reporting Gate validates the durable evidence chain; without it, the report is rejected and the agent receives an explicit directive to continue attempting (recording every attempt durably as it goes). Approved blocker reports are assembled from the evidence — what was tried, what the sub-agents found, why it failed, what specifically requires the owner's decision. Efficiency preserved: attempts are recorded as part of doing the work, not as extra ceremony; a sub-agent success short-circuits the gate (the blocker is invalid — the work proceeds).

### Task PV-G1 — Blocker Reporting Gate
- **Status:** COMPLETE (2026-09-08). `tools/cosmos_blocker_gate.py`: unevidenced blocker reports are INTERCEPTED with a continuation directive; the gate requires ≥3 DISTINCT failed approaches (`record_attempt`, duplicates count once), ≥3 fanned-out sub-agents with failed results (`record_subagent_fanout`), and a recorded orchestrator review (`record_fanout_review`); any recorded SUCCESS invalidates the blocker (the work continues). Approved reports are assembled from the durable evidence — attempted approaches with failure reasons, sub-agent findings, orchestrator review conclusion, the specific blocker claim, and the specific decision needed — and durably recorded as a chained `blocker.reported` event. Governance: `docs/EXECUTION-PROTOCOL.md` §17 binds all agents operating in Cosmos Worlds immediately. Local verification: 141/141 tests green, including 7 gate tests (unevidenced interception, partial evidence, fan-out and review requirements, duplicate-approach distinctness, success invalidation, complete-evidence approval with assembled disclosure).
- **Objective:** Durable-evidence gate that intercepts unevidenced blocker reports: ≥3 distinct failed approaches, ≥3 fanned-out sub-agents with failed results, orchestrator review recorded — else rejected with a continuation directive. Approved reports are assembled from the durable evidence.
- **Verification Gate:** gate rejects with missing approaches / missing fan-out / missing review; approves only with complete evidence; any success invalidates the blocker; records are hash-chained; distinctness enforced.

---

## Workstream F — Live audit & reveal control (owner directive, 2026-09-08)

**Governing design principle (owner, 2026-09-08):** every Cosmos surface must be designed showcase-first. Capability without articulation is wasted — DeepSeek articulates a weaker system better than we have articulated a stronger one. Therefore: every feature must answer "how do we expose this?" at design time. Real-time streaming is the centerpiece because a live event stream **cannot be manufactured** — a report can be faked, a streaming log cannot. The moment an agent is swapped, the system must visibly detect it. The Observatory exists so people can *see* the World; the logs and reports must stream as things happen, not after.

The owner reviewed the running Control Center and directed the next increment: the static dashboard is insufficient. Requirements recorded verbatim-in-substance:

1. **Real-time streaming** — events appear as they occur (agent swap, system-detected events, effect starts/denials), not as an end-of-run report.
2. **Full-surface auditability** — every recorded object class must be visible and auditable: events, actors, artifacts (the old Observatory tracked all three), effect logs, knowledge lifecycle.
3. **Query and filter everything** — group by session / day / timeframe / project / agent / model (e.g. "all sessions with GLM-5.2", compare across projects); free-text and date-range filters over entire history.
4. **Feature-reveal & redaction audit** — audit every feature/data surface Cosmos records, grade each as consumer-value (drives renewal) vs. proprietary (redact to protect the moat); reveal accordingly. Nothing hidden is lost — grading controls presentation.

### Task PV-F1 — Live, streaming, filterable audit console
- **Status:** COMPLETE (2026-09-08). The Control Center is now a live console: **SSE stream** (`/api/stream`) pushes every effect-log record to connected clients the moment it is appended — real-time, unmanufacturable; **query endpoint** (`/api/events`) with server-side filters (actor, action, task_ref, session_id, date range, free text) and grouping (actor/action/task/session/day); **session derivation** (`derive_sessions`, `derive_sessions` API) — explicit `scope.session_id` grouping with honest gap-derived fallback; **graph audit** (`/api/graph/audit`) counting every record class in the World graph including the real repo schema (735 records verified: artifacts/entities/edges); **tabbed live UI** (Delta | Live | Events & Filters | Graph Audit | Knowledge) with a pulsing LIVE badge and fresh-row animation. Threading server so open streams never block API requests. Also: BOM-tolerant loaders (editors write BOMs). Local verification: 122/122 tests green, including 6 new tests (query filters/groups reconcile, sessions, graph audit across schemas, SSE real-time delivery of an appended record, API responsiveness while a stream is open, byte-identical sources).
- **Owner addendum (2026-09-08, post-review):** raw log rows are not customer-comprehensible — the console must render the *story* inside each record (which decision, which hypothesis, what was rejected and why), translate actor vocabulary into business roles, and provide one-click **Investigate drill-down** (structured fields + raw record + related records) for advanced users. Drives PV-F2.1 narrative engine.
- **Verification Gate:** SSE stream delivers appended events to a connected client; query filters reconcile 1-to-1 with the fixture; graph audit covers the real repo graph (735 records); sources remain byte-identical; POST still 501 everywhere.

### Task PV-F2.1 — Narrative engine + actor registry (added 2026-09-08, owner directive)
- **Status:** COMPLETE (2026-09-08). `tools/cosmos_narrative.py`: every durable record renders as a customer-comprehensible story — "Guardrail: denied Codex's proposal to modify `spec/knowledge-lifecycle/AUTHORITY-AND-OWNERSHIP.md` — the protected surface was not touched", "Claim not admitted: … — evidence is D-class; A-class required", "Failed approach remembered: Store tokens in localStorage — your next agent won't repeat it", "Decision made: … " with linked claims. **Actor registry** translates system refs into business roles (harness → "your coding agent"; cosmos:user → "Human approver — you"; cosmos:studio → "Cosmos — this system") with honest fallback for unknowns. **Investigate drill-down**: every card exposes structured fields + the raw durable record + related-record queries (the claims behind a decision, the proposal behind a denial) — depth on demand, first layer stays calm (GitHub Security cards + Vercel timeline provenance). Enrichment is presentation-only (CD-002/I-12); unknown actions fall back honestly (CD-003); cross-record stories resolve via first-occurrence origin index (a denial names the proposal it blocked). Wired into /api/events, /api/effect-log, and the SSE stream. Local verification: 134/134 tests green, including 14 new tests (actor registry, per-action narratives, origin-resolution cross-refs, honest fallbacks, stream-delivered narratives).
- **Objective:** Every record renders as a customer-comprehensible story: what happened, who did it (in business roles), and one-click **Investigate** drill-down. Visual provenance: GitHub Security/Dependabot alert cards, Vercel deployment timeline, cloud IAM principal tables.
- **Verification Gate:** every record class produces a correct narrative; actor display covers all known actors with honest fallback; Investigate resolves related records; read-only unchanged.

### Task PV-F2.2 — Feature-reveal & redaction audit + authenticated lifecycle (original + T2.1)
- **Status:** COMPLETE (2026-09-08). The reveal serializer (`tools/cosmos_visibility_policy.py` + `spec/delta/reveal-register.json` + schema) was committed (was untracked, causing CI ModuleNotFoundError). **T2.1 completed**: all four effect lifecycle endpoints (approve/deny/revoke/recover) now require a signed identity token (`_resolve_effect_principal`); payload identity is ignored entirely; anonymous → 401 `VIOLATION_IDENTITY_REQUIRED`; viewer → 403 (lacks `effects.approve`); expired/invalid → 401 `VIOLATION_IDENTITY_TOKEN_INVALID`; disallowed origin → 403. The token subject becomes the durable approver/revoker. Local verification: 157/157 tests green including 5 T2.1 negative tests (anonymous-401, spoofed-payload-ignored, viewer-403, expired-401, disallowed-role-403).
- **Objective:** Audit every recorded data surface; authenticated principals on lifecycle endpoints (T2.1); redacted surfaces show existence + "redacted", never mechanism.
- **Verification Gate:** negative HTTP tests: anonymous/viewer, spoofed approver, expired credential cannot authorize effects; every surfaced panel maps to a graded entry.

### Task PV-F3.1 — Cold-start briefing API (T3.2) + sample size disclosure (T3.3)
- **Status:** COMPLETE (2026-09-08). `/api/hypothesis/briefing` endpoint: a cold/replacement actor GETs the task-scoped rejected-approach briefing before work begins (T3.2). Delta report carries `sample_size` (total events analyzed, effect-log events, graph knowledge records) — the denominator disclosure so consumers know what was analyzed (T3.3). Metric semantics honestly disclose limitations (activity transitions ≠ handoffs; dispatch counts ≠ quality; error rate ≠ model quality). Local verification: 168/168 tests green, including 6 new tests (briefing content, evidence refs, honest empty state, sample size on populated and empty sources, metric semantics disclosure).
- **Objective:** Bind rejected approaches on actual cold start; preserve model/harness/execution identity; disclose sample size.
- **Verification Gate:** Real successor gets task-scoped briefing; missing integration visibly unsupported; outcome retains proposing/executing actor distinction; sample size honestly disclosed.

## Sequencing and dependency spine

```text
A: reconciliation & capture (PV-A1 → A2 → A3)
        ↓
B: verified Class B repairs (PV-B1 → B2 → B3 → B4)   [B may interleave with C/D]
        ↓
C: Delta-first visibility (PV-C1 → C2 → C3 → C4)
        +
D: epistemic integrity MVP (PV-D1 → D2 → D3 → D4; D4 lands into C surfaces)
```

Workstream A unblocks everything. Workstream B repairs are independent of C/D and proceed per post-closeout triage discipline (one branch, one PR, CI green). C1 precedes C2/C3/D4; D1–D3 are independent of C ordering.

## Non-goals for this workstream

- No version bump and no changes to frozen 1.5 core or closed 1.6 contracts.
- No new IDE, no competing harness, no chat product.
- No GA-label change: the GA gate (≥3 external projects, ≥8 weeks, independent retest, SLOs, design-partner lifecycle) is untouched.
- No silent promotion of architecture candidates; promotion remains a future owner-gated version decision.
