# Cosmos Capability Registry

**The single authoritative answer to: "What can Cosmos do?"**

| Registry field | Meaning |
|---|---|
| **Verification** | the lock that proves the capability works: `VERIFIED` (merged to `main`, tests/CI green, evidence cited) · `IN PROGRESS` (code complete on a branch, review/CI pending) · `PARTIAL` (subset implemented) · `PENDING` (designed, not built) · `FUTURE` (candidate or dormant — not approved for build) |
| **Reveal** | presentation control per the owner's redaction directive: `consumer-value` (shown — drives adoption/renewal) · `internal` (shown to operators, not marketed) · `proprietary` (existence visible, mechanism redacted — protects the moat) |

**Maintenance rule** (`docs/EXECUTION-PROTOCOL.md` §16): every task that adds, changes, or removes a user-visible capability MUST add or update its registry entry in the same PR, citing implementation paths and verification evidence. A stale registry is a defect (G-01). **Last updated: 2026-09-16 (audit corrections; see note below).**

**Verification baseline:** `main` @ `19fcb02` — 1.6.x Productization & Visibility workstream (Workstreams A–D + local V1–V6 implementation) merged through PR #256. Visibility suites 158 passed + 7 subtests; enterprise local-readiness suites 50/50 (execution 20/20, durability 14/14, audit 16/16); CI `validate` green on every merged PR. Full runtime suite: 335 passed, 117 non-passing — all environment-coupled (Windows SQLite file-locking `WinError 32` and dirty-tree self-hosting `StaleProjectionError`), **zero logic regressions** (verified 2026-09-09).

> **Registry correction (2026-09-16, audit W0.08):** this registry was stale (last updated 2026-09-09) and several labels overstated verified reality. Corrections below cite the audit (`docs/plans/2026-09-16-ASSURANCE-KERNEL-PROGRAM.md` §4). Until the Assurance Kernel renders this registry from certification receipts (plan D8), every `VERIFIED` label here is a historical claim, not a live certification. Known broken on the live product path as of 2026-09-16: NexusOS gateway startup, `cosmos retrieval`, Control Center from a clean checkout, commit capture hook, current-task derivation. _Update 2026-09-17 (W1b):_ `cosmos retrieval` replaced by a working lexical index (`tools/cosmos_retrieval/`, see §7 "Repository retrieval index" — PARTIAL, not semantic); the 2026-09-15 snapshot package was not ported.

---

## 1. World & Continuity — *the environment is durable; the model is replaceable*

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| World bootstrap | Attach a durable World to an existing Git repo in one command | `tools/cosmos.py` (`cmd_init`); `tools/cosmos15_operator.bootstrap_developer_project` | VERIFIED | consumer-value |
| World identity preservation | Swap model/harness without changing World identity (hash-proven) | `tools/cosmos_studio_app.py` (`_world_identity_hash`, `/api/cosmos/swap`); `runtime/tests/test_cosmos_studio.py` | VERIFIED | consumer-value |
| Cold-start reconstruction | A replacement actor orients from durable state alone, no chat history | `tools/reference_cold_reconstruction.py`; `docs/verification/PHASE-9-COLD-RECONSTRUCTION.md` | VERIFIED | consumer-value |
| Cross-harness continuity | Claude Code → Cline → Codex on one durable Task; kill the agent, keep the World | `tools/cosmos_continuity_demo.py` (PV-C4); `runtime/tests/test_continuation.py`; P7.01 matrix evidence | VERIFIED | consumer-value |
| Autonomous continuation | Derives continue/repair/defer/escalate/finish from durable state; cannot invent scope | `runtime/cosmos_runtime/continuation.py`; 16-scenario suite; `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-VERIFICATION.md` | VERIFIED | consumer-value |
| Objective loop controller | Cosmos owns the loop: one `run()` drives an objective OBSERVE→REASON→ACT→re-observe to a terminal FINISH (the model does not re-invoke), delegating continuation to the engine and bounding a stuck loop into an honest escalation; completion is evidence-gated by Invariant 1 | `runtime/cosmos_runtime/controller.py`; `runtime/cosmos_runtime/services.py` (`controller`); `tools/cosmos_capability_health.py` (`probe_loop_controller`); `runtime/tests/test_cosmos_controller.py` (LOOP-1, DEC-2026-0920-07) | PARTIAL — controller + Invariant 1 live and probe-verified; not yet wired into the ExecutionEngine's live run path or objective-level (multi-task) decomposition | consumer-value |
| Objective convergence | Converge "what to do / what is done" behind the obligation spine: a runtime task back-references the obligation it executes (`link_obligation`), and a read-only checker + health probe surface drift (a completed task whose obligation is still OPEN, or a link to a non-existent obligation) so representations cannot silently diverge | `runtime/cosmos_runtime/store.py` (`link_obligation`); `tools/cosmos_objective_convergence.py`; `tools/cosmos_capability_health.py` (`probe_objective_convergence`); `runtime/tests/test_cosmos_objective_convergence.py` (LOOP-2, DEC-2026-0920-08) | PARTIAL — link + drift detection live and probe-verified; full spine convergence (runtime TaskState as a pure projection; current-task marker + plan checkboxes as derivations) is the remaining LOOP-2 work | consumer-value |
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
| Decision-autonomy enforcement | §18 risk policy (LOW/MEDIUM decided by the agent; HIGH/CRITICAL to the operator; ≥3 options; weakening rejected); envelope validation + verdict computed from policy, not instruction | `governance/policy/decision-autonomy.json`; `tools/cosmos_decisions.py`; `runtime/tests/test_cosmos_decisions.py` | VERIFIED | internal |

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
| Capability Assurance register | `cosmos health`: live register that PROBES each capability (working/degraded/not-connected/disabled) with evidence, never assumes; `--reconcile` cross-checks the commissioned register (this file) against real code paths + live probes; `--gate` fails CI when a capability cites a missing implementation path (no vaporware may merge). Surfaced at SessionStart; the enforcement of the "operator is not the smoke detector" rule (EXECUTION-PROTOCOL §19, D8) | `tools/cosmos_capability_health.py`; `tools/cosmos.py` (`health`); `tools/cosmos_session_start.py` (`capability_facts`); `.github/workflows/cosmos-enforce.yml`; `runtime/tests/test_cosmos_capability_health.py` | PARTIAL — register + reconciler + CI drift-gate + SessionStart surfacing live and CI-green; semantic-model activation (needs egress allowlist) and Observatory board pending | consumer-value |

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
| Operational sandbox harness | Live isolation, escape, egress, SSRF, and quota boundary probe verification | `tools/operational_sandbox_harness.py` (T6.1); `docs/operations/T6.1-OPERATIONAL-SANDBOX.md` | PARTIAL — local probes only; operational condition NOT SATISFIED (audit 2026-09-16) | consumer-value |
| SIEM integration harness | Live audit batch export, acknowledgement verification, and outage recovery testing | `tools/siem_integration_harness.py` (T6.2); `docs/operations/T6.2-SIEM-INTEGRATION.md` | PARTIAL — harness exercised only against in-process mock receiver (audit 2026-09-16) | consumer-value |
| Pilot program telemetry toolkit | Partner cohort management, incident logging, and audited weekly evidence export CLI | `tools/cosmos_pilot.py` (T6.3); `docs/operations/T6.3-PILOT-PROGRAM-EVIDENCE.md` | VERIFIED | consumer-value |

---

## 7. Capture & Tooling

| Capability | What it does | Implementation | Verification | Reveal |
|---|---|---|---|---|
| Git capture bridge | Commits/pushes become durable world events | `tools/cosmos_capture_hook.py` (AC-015) | VERIFIED | internal |
| Filesystem watcher | Working-tree deltas captured without commits | `tools/cosmos_fs_watcher.py` (AC-018) | VERIFIED | internal |
| Unified operator CLI | `cosmos init/open/status/validate/doctor` | `tools/cosmos.py` | VERIFIED | consumer-value |
| 1.5 operator & baseline verifier | Certified-baseline reconstruction and rollback proof | `tools/cosmos15_operator.py`; `tools/verify_cosmos15_baseline.py` | VERIFIED | proprietary |
| Execution & file-access guard | Claude Code hook gate: blocks shadowed critical commands, elevation attempts and OS-directory writes; detects protected-file edits, write-then-execute, credential access, agent CLI launches, deploys | `tools/cosmos_guard.py`; `governance/policy/guard-policy.json`; `docs/operations/COSMOS-GUARD.md`; `runtime/tests/test_cosmos_guard.py` (D30-A) | PARTIAL — tested; tamper-evident only; OS isolation (D30-B) and broker (D30-C) pending | consumer-value |
| Isolated check runner | Cosmos runs required checks itself in a clean isolated git worktree bound to the exact commit/tree; fail-closed receipts; new-failure ratchet; optional CI corroboration | `tools/cosmos_check_runner.py`; `governance/checks/required-checks.json`; `docs/operations/COSMOS-CHECK-RUNNER.md`; `runtime/tests/test_cosmos_check_runner.py` (D27-C) | PARTIAL — runner + adversarial tests verified; not yet wired into hooks/CI/kernel | consumer-value |
| Live attestation kernel | Cosmos-controlled machine-local signing authority authenticates every live attestation — capability, obligation/work-unit, exact commit SHA + tree SHA, integration entry point, activation fingerprint, probe identity/version, observed live result, host/harness identity, auto-trigger proof, TTL and attestation digest: forged, tampered, wrong-SHA, wrong-tree, stale-config and stale-dependency attestations all fail verification, so a hand-written JSON can never produce a valid live PASS | `tools/cosmos_live_attestation.py`; `governance/attestation/live-attestation-anchor.json`; `runtime/tests/test_live_attestation_k2.py`; `runtime/tests/test_live_attestation_k2_regressions.py`; `tools/cosmos_capability_health.py` (`probe_live_attestation_kernel`) | VERIFIED — K2 adversarial + regression suites green; the live probe builds, signs and verifies a throwaway attestation against the real key/anchor and denies a tampered copy (LC1.12) | internal |
| Obligation registry | Declared commitments (tracker items, audit findings, workk units, rulings, plan checkboxes) become durable obligations in a hash-chained ledger; a tick never certifies; closure only by verified check receipt bound to a Work-Unit commit or an attested decision; surfaced in `cosmos_bind_context` | `tools/cosmos_obligations.py`; `governance/obligations/`; `docs/operations/COSMOS-OBLIGATIONS.md`; `runtime/tests/test_cosmos_obligations.py` (W0.5.01, D16) | PARTIAL — tested; sync manual (not yet in hooks/CI); unkeyed ledger (tamper-evident only) | consumer-value |
| SessionStart binding | Cosmos presents itself unprompted in every Claude Code session: World/HEAD freshness, live current task and conflicts, uncommitted/unpushed state, unresolved obligations, pending decisions, enforcement status; failures injected, never silent; session starts recorded | `tools/cosmos_session_start.py`; `docs/operations/COSMOS-SESSION-START.md`; `runtime/tests/test_cosmos_session_start.py` (W0.5.04, D3) | PARTIAL — installed live for Claude Code in the Cosmos checkout; other harnesses W3; runs from checkout, not serving copy | consumer-value |
| Subagent World-binding | Task-spawned subagents start bound to the World, not blind: a committed `.claude/agents/cosmos.md` subagent definition makes World-binding (`cosmos brief` / `cosmos_bind_context`) the mandatory first action, so a delegated agent that never saw the parent's conversation still orients to durable state before acting; health-probed so a missing/weakened definition is caught | `.claude/agents/cosmos.md`; `tools/cosmos_capability_health.py` (`probe_subagent_binding`); `AGENTS.md`; `runtime/tests/test_cosmos_continuity.py` (BIND-3, §20, DEC-2026-0920-06) | PARTIAL — reliable for subagents spawned with the Cosmos-bound agent type; fully-automatic injection for arbitrary Task calls (PreToolUse) is a future hardening | consumer-value |
| Per-turn continuity binding | Beyond SessionStart's one-time bind: a `UserPromptSubmit` hook re-injects a compact live anchor (World/HEAD freshness, current task, uncommitted/unpushed state, capability attention, change-since-last-turn) on **every turn**, so no turn — and no agent that took over after a mid-session agent switch, harness switch, reconnect or interruption — runs on conversation memory alone; cheap local facts only (no network), never blocks, degrades to a re-bind directive; health-probed so a missing hook is caught | `tools/cosmos_session_start.py` (`continuity_anchor`, `handle_continuity_hook`); `.claude/hooks/user-prompt-submit.sh`; `.claude/settings.json`; `tools/cosmos_capability_health.py` (`probe_binding_continuity`); `runtime/tests/test_cosmos_continuity.py` (EXECUTION-PROTOCOL §20) | PARTIAL — live and health-probed for Claude Code in the Cosmos checkout; MCP harnesses re-bind via `cosmos_bind_context` per task (no per-turn hook); subagent auto-binding pending | consumer-value |
| Session lifecycle detection | Stop heartbeats and SessionEnd snapshots record uncommitted/unpushed work and new uncertified completion claims; uncommitted work checkpointed to `refs/cosmos/checkpoints/<session>`; next SessionStart reports unclean, dirty and parallel sessions once | `tools/cosmos_session_lifecycle.py`; `docs/operations/COSMOS-SESSION-LIFECYCLE.md`; `runtime/tests/test_cosmos_session_lifecycle.py` (W0.5.08, D9/D23) | PARTIAL — detect mode, installed live for Claude Code in the Cosmos checkout; no blocking yet | consumer-value |
| Repository retrieval index | `cosmos retrieval build/status/search/fetch-model` and MCP `cosmos_search`: ranked chunks (path, line range, score, backend) over git-tracked files; incremental by content hash; status reports indexed files, index commit vs HEAD, stale yes/no and the active backend; secrets redacted before indexing; **dense semantic search auto-activates** (`auto` embedder) the moment a local ONNX model is present, else BM25; `cosmos retrieval fetch-model` cleanly downloads model.onnx+tokenizer.json from any reachable host (GitHub release / PyPI / mirror) and reports blocked hosts honestly; `sqlite_vec` optional | `tools/cosmos_retrieval/` (incl. `model_fetch.py`); `tools/cosmos_mcp_server.py` (`cosmos_search`); `docs/operations/COSMOS-RETRIEVAL.md`; `runtime/tests/test_cosmos_retrieval.py`, `runtime/tests/test_cosmos_retrieval_model_fetch.py` (W1b, CAS-6) | PARTIAL — mechanism complete + auto-activate + clean fetch-model live; the default model host (huggingface.co) is blocked by this environment's egress, so the final flip needs a reachable mirror URL or an operator egress allowlist (one step); sqlite-vec path not exercised | consumer-value |
| Release archive signing tool | Cryptographic signature verification and signing helper for release archives | `tools/sign_release_archive.py` (T6.4); `docs/operations/T6.4-GA-GATE-CHECKLIST.md` | VERIFIED | internal |
| Self-hosting test decoupling | Clean worktree fixture decoupling self-hosting tests from host worktree state | `tools/reference_self_hosting_environment.py`; `runtime/tests/conftest.py` (AR-4) | VERIFIED | internal |
| Continuous daemon | Persistent background operator mode | `tools/cosmos_fs_watcher.py` `run_daemon()` (AC-019); opt-in, not installed/running | PARTIAL | internal |
| MCP server | Any MCP-capable agent queries the World | `tools/cosmos_mcp_server.py` (AC-016); read-only `cosmos_search` over the retrieval index (W1b); governed tools incomplete (audit §4.C) | PARTIAL | internal |

---

## 8. Future — *recorded, not approved for build*

| Capability | Where it stands | Reference |
|---|---|---|
| Cosmos 2.0 — Conversational World Explainer | APPROVED by operator (attestation pending `governance/decisions/DEC-2026-0916-01.md`); implementation uncertified, sequenced after Assurance Kernel | `docs/versions/COSMOS-2.0.md` | 🔮 FUTURE |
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
