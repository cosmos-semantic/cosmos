# Cosmos Capability Registry

**The single authoritative answer to: "What can Cosmos do?"**

| Registry field | Meaning |
|---|---|
| **Verification** | the lock that proves the capability works: `VERIFIED` (merged to `main`, tests/CI green, evidence cited) · `IN PROGRESS` (code complete on a branch, review/CI pending) · `PARTIAL` (subset implemented) · `PENDING` (designed, not built) · `FUTURE` (candidate or dormant — not approved for build) |
| **Reveal** | presentation control per the owner's redaction directive: `consumer-value` (shown — drives adoption/renewal) · `internal` (shown to operators, not marketed) · `proprietary` (existence visible, mechanism redacted — protects the moat) |

**Maintenance rule** (`docs/EXECUTION-PROTOCOL.md` §16): every task that adds, changes, or removes a user-visible capability MUST add or update its registry entry in the same PR, citing implementation paths and verification evidence. A stale registry is a defect (G-01). **Last updated: 2026-09-09.**

**Verification baseline:** `main` @ `19fcb02` — 1.6.x Productization & Visibility workstream (Workstreams A–D + local V1–V6 implementation) merged through PR #256. Visibility suites 158 passed + 7 subtests; enterprise local-readiness suites 50/50 (execution 20/20, durability 14/14, audit 16/16); CI `validate` green on every merged PR. Full runtime suite: 335 passed, 117 non-passing — all environment-coupled (Windows SQLite file-locking `WinError 32` and dirty-tree self-hosting `StaleProjectionError`), **zero logic regressions** (verified 2026-09-09).

---

## 1. World & Continuity — *the environment is durable; the model is replaceable*

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| World bootstrap | Attach a durable World to an existing Git repo in one command | `tools/cosmos.py` (`cmd_init`); `tools/cosmos15_operator.bootstrap_developer_project` | VERIFIED | consumer-value |
| World identity preservation | Swap model/harness without changing World identity (hash-proven) | `tools/cosmos_studio_app.py` (`_world_identity_hash`, `/api/cosmos/swap`); `runtime/tests/test_cosmos_studio.py` | VERIFIED | consumer-value |
| Cold-start reconstruction | A replacement actor orients from durable state alone, no chat history | `tools/reference_cold_reconstruction.py`; `docs/verification/PHASE-9-COLD-RECONSTRUCTION.md` | VERIFIED | consumer-value |
| Cross-harness continuity | Claude Code → Cline → Codex on one durable Task; kill the agent, keep the World | `tools/cosmos_continuity_demo.py` (PV-C4); `runtime/tests/test_continuation.py`; P7.01 matrix evidence | VERIFIED | consumer-value |
| Autonomous continuation | Derives continue/repair/defer/escalate/finish from durable state; cannot invent scope | `runtime/cosmos_runtime/continuation.py`; 16-scenario suite; `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-VERIFICATION.md` | VERIFIED | consumer-value |
| Task intake & cancellation | Objectives become durable Tasks with authorized scope; cancellable | `runtime/cosmos_runtime/intake.py` | VERIFIED | internal |
| Durable episode/event store | SQLite continuity: episodes, events, checkpoints, idempotency | `runtime/cosmos_runtime/store.py`, `services.py` | VERIFIED | proprietary |

---

## 2. Context & Epistemic Integrity — *claims are cheap; knowledge is earned*

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| Minimum-sufficient context binding | Governing knowledge reaches the task that needs it — finding is not binding | `runtime/cosmos_runtime/context.py`; `spec/context-binding/`; `runtime/tests/test_context_binding.py` | VERIFIED | proprietary |
| Knowledge lifecycle | Activation, supersession, contradiction, staleness with revision checks | `spec/knowledge-lifecycle/`; `tools/reference_knowledge_lifecycle.py`; maintenance spec | VERIFIED | consumer-value |
| Candidate learning admission gate | Plan-fidelity + citations before anything becomes durable truth | `runtime/candidate/admission_gate.py`; `spec/maintenance/LEARNING-EXTRACTION.md` | VERIFIED | proprietary |
| Evidence classes A–D | Source-quality grading bound to claim types; D never satisfies A/B; fail-closed unknowns | `tools/cosmos_evidence.py` (PV-D2) | VERIFIED | consumer-value |
| Failed-hypothesis memory | Rejected approaches + reasons + evidence surfaced to cold actors before work begins | `tools/cosmos_hypothesis.py` (PV-D1) | VERIFIED | consumer-value |
| Decision lineage & invalidation impact | claim → decision → affected tasks; invalidation names the root-cause repair scope | `tools/cosmos_lineage.py` (PV-D3) | VERIFIED | consumer-value |
| Hypothesis briefing API | Task-scoped cold-start briefing served via the Control Center; successor actors start from accumulated experience | `tools/cosmos_control_center.py` `/api/hypothesis/briefing`; `tools/cosmos_hypothesis.py` (PV-F2.1) | VERIFIED | consumer-value |
| Runtime observation projection | Real runtime store (tasks, episodes, bindings, events) surfaced read-only in the Control Center; distinct `not_connected` state when no store exists — never fabricated | `tools/cosmos_observation_projection.py`; `/api/runtime/observations` (T3.1) | VERIFIED | internal |

| Blocker Reporting Gate | No blocker reaches the user without ≥3 distinct failed approaches, ≥3 reviewed sub-agent fan-outs; unevidenced blockers intercepted with a continuation directive; approved reports assembled from the evidence | `tools/cosmos_blocker_gate.py` (PV-G1); `docs/EXECUTION-PROTOCOL.md` §17 | VERIFIED | consumer-value |

---

## 3. Execution Governance — *freedom of reasoning, hard boundaries on effects*

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| Capability Envelope + AuthorizationGateway | Re-derives authority per effect; prompts/persona/credentials cannot manufacture permission | `runtime/cosmos_runtime/authorization.py`; `runtime/tests/test_authorization_gateway.py` | VERIFIED | proprietary |
| Effect Broker | Fail-closed pre-authorization, reconciliation of authorized vs. actual | `integrations/deepseek-harness/plugins/cosmos-effects`; `runtime/tests/` | VERIFIED | proprietary |
| Approval lifecycle (scope-locked) | submit → approve/deny → revoke/recover; scope locked at submit, cannot be widened by the UI | `tools/cosmos_studio_app.py` approval functions; P6.04 evidence | VERIFIED | consumer-value |
| Approval-gated material effects | Terminal exec and workspace writes run only under an approved, scope-matched, single-execution effect | `tools/cosmos_studio_app.py` (`_claim_approved_effect`, PV-B4) | VERIFIED | consumer-value |
| Fail-closed identity boundary | Signed identity tokens; invalid/tampered/expired → 401; anonymous = read-only viewer; header trust only behind explicit dev flag | `tools/cosmos_studio_app.py` (`mint_identity_token`, `_resolve_admin_role`, PV-B3) | VERIFIED | internal |
| Durable tamper-evident effect log | SHA-256 hash-chained JSONL; survives restart; `verify_effect_log()` detects forgery | `tools/cosmos_studio_app.py` (PV-B2) | VERIFIED | consumer-value |

---

## 4. Gateways & Harnesses — *interchangeable intelligence*

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| Model gateway adapters | OpenRouter, direct providers, local runtimes, LiteLLM — swappable routing with Model Route Receipts | `integrations/model-gateways/{openrouter,direct,local,litellm,core,routing}` | VERIFIED | consumer-value |
| Harness compatibility profiles | Claude Code / Codex / OpenCode adapters with honest limitation labeling | `integrations/harnesses/*` | VERIFIED | consumer-value |
| DeepSeek Harness reference kernel | MIT-licensed orchestration kernel with Cosmos effects/evidence plugins | `integrations/deepseek-harness/` | VERIFIED | internal |
| Actor routing + modality guard | Route by capability descriptors; unsupported modalities blocked before network dispatch | P7.04; `tools/cosmos_studio_app.py` selection endpoints; P6.03 evidence | VERIFIED | consumer-value |
| Real-clock route receipts | Live receipts derive timestamps at event moments (no fixture leakage) | `integrations/model-gateways/*/src/adapter.ts` (PV-B1) | VERIFIED | internal |

---

## 5. Visibility & Attribution — *Cosmos must be able to claim the attribution that belongs to it*

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| Cosmos Delta projection | `cosmos.delta-report/1`: per-World attribution — effects submitted/denied/executed, attributed model dispatches, stale/active knowledge — every counter backed 1-to-1 by durable records | `spec/delta/COSMOS-DELTA-CONTRACT.md`; `tools/cosmos_delta.py` (PV-C1) | VERIFIED | consumer-value |
| Delta CLI | `cosmos delta` (calm human summary) / `cosmos report` (full JSON) with path overrides | `tools/cosmos.py` (PV-C2) | VERIFIED | consumer-value |
| Reliability Delta metrics | Epistemic counters: claims recorded/admitted/not-admitted/invalidated, rejected approaches recalled, decisions recorded | `tools/cosmos_delta.py` epistemic section (PV-D4) | VERIFIED | consumer-value |
| Actor contribution & model performance | Per-actor share, error rates, agent switches, per-model dispatch comparison — "the pudding proof" | `tools/cosmos_delta.py` `actor_contribution` (AC-034) | VERIFIED | consumer-value |
| Control Center (web, read-only) | Live governance dashboard: Delta cards, actor/model tables, hash-chained effect log, knowledge lifecycle — GET routes only, provably mutation-free; V6 local acceptance recorded | `tools/cosmos_control_center.py`; `tools/control_center/` (PV-C3, V4/V5); `docs/verification/COSMOS-1.6.x-V6-VISIBILITY-ACCEPTANCE.md` | VERIFIED | consumer-value |
| Cross-harness continuity demo | Scripted flagship demo with PASS/FAIL verdict and exit code | `tools/cosmos_continuity_demo.py` (PV-C4) | VERIFIED | consumer-value |
| Live streaming + queryable audit console | SSE real-time event stream; server-side filters (actor/action/task/date/free-text) and grouping (session/day/agent/model) | `tools/cosmos_control_center.py`; `tools/cosmos_delta.query_events` (PV-F1) | VERIFIED | consumer-value |
| Observatory (1.5) | Read-only Web graph viewer for the certified baseline | `tools/observatory/` | VERIFIED | internal |

---

## 6. Enterprise — *one governed World; every person, agent and model*

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| Multi-tenant identity & policy | Tenancy isolation, SSO/OIDC claims, RBAC/ABAC, scoped agent delegation, revocation registry (EIP-001…016) | `enterprise/identity/`; `spec/enterprise/IDENTITY-AND-POLICY-CONTRACT.md` | VERIFIED | consumer-value |
| Audit & compliance | `cosmos.audit-compliance/1` contract; tamper-evident export | `enterprise/audit/`; `spec/enterprise/AUDIT-AND-COMPLIANCE-CONTRACT.md`; P5.04 evidence | VERIFIED | consumer-value |
| Durability & recovery | Three deployment tiers, sealed snapshot manifests, point-in-time recovery, split-brain fencing, RPO ≤ 5s / RTO ≤ 30s drills | `enterprise/durability/`; P5.05 evidence | VERIFIED | consumer-value |
| Supply-chain security | Dependency pinning, SBOMs, license review, vulnerability response | P5.06 evidence; `pnpm-lock.yaml` | VERIFIED | internal |
| Team/enterprise administration | Role-separated admin surface (admin/operator/viewer), 14 endpoints, audit export | `tools/cosmos_studio_app.py` admin functions; P6.05 evidence | VERIFIED | consumer-value |
| Packaging & billing policy | Community free / Team Cloud / Enterprise; no local World paywall | P7.04 evidence | VERIFIED | internal |
| Operational sandbox harness | Live isolation, escape, egress, SSRF, and quota boundary probe verification | `tools/operational_sandbox_harness.py` (T6.1); `docs/operations/T6.1-OPERATIONAL-SANDBOX.md` | VERIFIED | consumer-value |
| SIEM integration harness | Live audit batch export, acknowledgement verification, and outage recovery testing | `tools/siem_integration_harness.py` (T6.2); `docs/operations/T6.2-SIEM-INTEGRATION.md` | VERIFIED | consumer-value |
| Pilot program telemetry toolkit | Partner cohort management, incident logging, and audited weekly evidence export CLI | `tools/cosmos_pilot.py` (T6.3); `docs/operations/T6.3-PILOT-PROGRAM-EVIDENCE.md` | VERIFIED | consumer-value |

---

## 7. Capture & Tooling

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| Git capture bridge | Commits/pushes become durable world events | `tools/cosmos_capture_hook.py` (AC-015) | VERIFIED | internal |
| Filesystem watcher | Working-tree deltas captured without commits | `tools/cosmos_fs_watcher.py` (AC-018) | VERIFIED | internal |
| Unified operator CLI | `cosmos init/open/status/validate/doctor` | `tools/cosmos.py` | VERIFIED | consumer-value |
| 1.5 operator & baseline verifier | Certified-baseline reconstruction and rollback proof | `tools/cosmos15_operator.py`; `tools/verify_cosmos15_baseline.py` | VERIFIED | proprietary |
| Release archive signing tool | Cryptographic signature verification and signing helper for release archives | `tools/sign_release_archive.py` (T6.4); `docs/operations/T6.4-GA-GATE-CHECKLIST.md` | VERIFIED | internal |
| Self-hosting test decoupling | Clean worktree fixture decoupling self-hosting tests from host worktree state | `tools/reference_self_hosting_environment.py`; `runtime/tests/conftest.py` (AR-4) | VERIFIED | internal |
| Continuous daemon | Persistent background operator mode | AC-019 (register) | PENDING | internal |
| Read-only MCP query server | Any MCP-capable agent queries the World | AC-016 (register) | PENDING | internal |

---

## 8. Future — *recorded, not approved for build*

| Capability | Where it stands | Reference |
|---|---|---|
| Cosmos 2.0 — Conversational World Explainer | DORMANT — full subatomic plan exists; activation criteria unmet | `docs/versions/COSMOS-2.0.md` | 🔮 FUTURE |
| Event contract as public API; connection registry; integration levels L0–L5; Delta as canonical read contract | Active architecture candidates — promote only at a future owner-approved version | `docs/ARCHITECTURE-CANDIDATES.md` AC-034–AC-040 | 🔮 FUTURE |
| GA-gated capabilities (Team Cloud SLOs, hosted sync, design-partner lifecycle) | Blocked behind the GA gate (≥3 external projects, ≥8 weeks, independent retest) | `docs/verification/COSMOS-1.6-POST-CLOSEOUT-AGREEMENTS.md` | 🔮 FUTURE |

---

## 9. Detailed capability references (flagship capabilities)

Rich references for flagship capabilities, in registry order. Detail sections are added progressively under the §16 maintenance rule — every flagship capability gets one.

### 9.1 Durable tamper-evident effect log

**What it is.** An append-only, hash-chained JSONL event stream that records every Studio effect lifecycle transition (submit, approve, deny, revoke, execute, recover) and every attributed model dispatch. It is the immutable audit substrate for "what happened in this World, who did it, and when."

**How it works.**
- **Append-only design:** records are added strictly to the end of the file and never modified or deleted.
- **Hash chain:** each record carries `sequence`, `event_digest` (SHA-256 over the canonical event payload), `previous_chain_digest`, and `chain_digest` (SHA-256 over previous + event digest) — forging history requires recomputing the entire chain.
- **Restart persistence:** the chain state reloads from disk on demand; a restarted process continues the chain exactly where it ended.
- **Verification:** `verify_effect_log()` recomputes the whole chain and reports the exact sequence where tampering broke it.

**Operational benefits.** Every attribution counter in the Cosmos Delta is backed 1-to-1 by these records (no fabricated metrics); approval decisions are auditable after the fact; restart loses nothing.

**References.**
- Implementation: `tools/cosmos_studio_app.py` (`_append_effect_event`, `verify_effect_log`, PV-B2)
- Tests: `runtime/tests/test_cosmos_studio.py` (chain verification, restart persistence, tamper detection)
- Contract alignment: `spec/enterprise/AUDIT-AND-COMPLIANCE-CONTRACT.md` (hash-chain pattern); PR #238

### 9.2 Cosmos Delta projection

**What it is.** A read-only attribution layer answering: *what did Cosmos do that the underlying AI did not?* — effects denied, stale facts excluded, claims graded and corrected, failed approaches recalled, and every model dispatch attributed to its model.

**How it works.**
- Reads only durable records (Studio effect log, World graph knowledge) — writes nothing, ever.
- Every counter reconciles 1-to-1 against its sources (CD-001); absence of evidence yields zeros, never filler (CD-003).
- Output is decision support only: it never gates, routes, or denies (CD-004, I-02).

**Operational benefits.** Operators see Cosmos's contribution per task (the antivirus-quarantine effect); the per-model comparison report replaces vendor benchmark claims with in-context pudding proof; Team/Cloud tiers get depth without a local paywall.

**References.**
- Contract: `spec/delta/COSMOS-DELTA-CONTRACT.md` (CD-001…CD-008)
- Implementation: `tools/cosmos_delta.py`; CLI `tools/cosmos.py` (`delta`/`report`); dashboard `tools/cosmos_control_center.py`
- Tests: `runtime/tests/test_cosmos_delta.py`, `test_cosmos_delta_cli.py`, `test_cosmos_control_center.py`; PRs #239, #240, #241, #246

### 9.3 Cross-harness continuity

**What it is.** The flagship guarantee: kill the agent, switch the harness (Claude Code → Cline → Codex), switch the model — the World, Task, context, evidence, and history are unchanged. A successor resumes cold from durable state alone.

**How it works.**
- Durable Task + episode state in the runtime store; Binding Records carry the minimum-sufficient context.
- Cold replacement drops all in-memory state; the successor reconstructs from the World and continues the same evidence chain.
- The demo verifies, after every handoff: World identity hash unchanged, SHA-256 evidence chain valid end to end, Task preservation across all sessions.

**Operational benefits.** Model or harness replacement becomes an upgrade, not a restart; a successor never re-runs a failed approach (hypothesis memory); cold-start orientation is measurable (mandatory project state recall = 1.0 in certified evidence).

**References.**
- Demo: `tools/cosmos_continuity_demo.py` (PV-C4); `python -m tools.cosmos_continuity_demo`
- Certification: `runtime/tests/test_continuation.py`; `runtime/tests/test_phase9_closeout.py`; P7.01 harness/model matrix evidence; P4.05 cold-replacement fixtures
- Registry: section 1, rows "Cross-harness continuity" and "Cold-start reconstruction"
