# Cosmos 1.6 — Autonomous Continuation & Event-Driven Execution — Reconciliation and Implementation Record

**Status:** Approved detour (owner-approved 2026-09-05)
**Spec source:** `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-SPEC.md` (verbatim copy of `C:\Users\Harvey\OneDrive\Desktop\autonomy.txt`, 997 lines, hash-verified)
**Current certified baseline:** Cosmos 1.5 · **Active approved workstream:** Cosmos 1.6
**Detour relation to roadmap:** A short, owner-approved detour before returning to **P5.06 — Secure the software supply chain**.

---

## 1. Provenance

The source specification `autonomy.txt` (997 lines) was copied byte-for-byte into this repository at `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-SPEC.md` so the decision, requirements, and reconciliation live in durable project state (Execution Protocol §8: *nothing critical lives only in chat*). The copy is hash-verified identical to the source.

## 2. Reconciliation with existing Cosmos (§31 of the spec)

The spec mandates inspection before implementation (§34), preservation of working mechanisms (§31 Preservation Rule), and no new infrastructure (§19–§20). The following reconciliation was performed against the repository as it stands on 2026-09-05.

### 2.1 Already satisfied — preserve as-is

| Spec requirement | Existing Cosmos mechanism |
|---|---|
| §5 / §23 cross-agent & model continuity, Cosmos owns continuation | `AGENTS.md` cold-start read order; Execution Protocol §10 *Cold-agent handoff is mandatory*; Phase 9 self-hosting, cold-reconstruction, and continuity proofs; `tools/cosmos15_world_recovery.py`, `reference_generation_{a,b}_continuation.py` |
| §8 / §11 Class A/B: repair+verify+continue; "user is not an error-router" | Execution Protocol §11 change classes (Class A: allow→verify→record→continue; Class B: fix→verify→continue) |
| §10 / §26 blocked work does not block project; blocker isolation | Execution Protocol §14 *Isolate blockers… continue safe independent work*; AGENTS.md `Blocker isolation` |
| §13 informed escalation, Context→Consequence→Alternatives→Recommendation→Decision | Execution Protocol §13; AC-032 / AC-033 in `docs/ARCHITECTURE-CANDIDATES.md`; Trust & Assurance Mandate |
| §14 / §15 don't manufacture work / scope governance | Execution Protocol §9 *Stop at approval boundaries*; ROADMAP rule (tasks must not silently expand phase purpose); Change Class D heightened scrutiny |
| §16 risk-adaptive autonomy | Execution Protocol §12 *Risk-adaptive assurance* continuum (cheapest reliable verification first) |
| §17 non-progress / infinite-loop prevention | `runtime/cosmos_runtime/admission.py` per-case attempt counter: round-3 surface, round-5 hard block, progress-discount (oscillation/regression/no-progress interpretations); `resilience.RetryController` bounded retry |
| §18 / §21 proportional recovery, token/compute efficiency | runtime `CheckpointManager`, `EffectLedger` idempotency, resume/rebind/reauthorization decisions; targeted re-verification pattern |
| §22 minimum sufficient context | Phase 3 context binding (settled minimum-sufficient semantics) + `runtime/context.py` `RuntimeInput` |
| §27 observability without interruption | runtime Event stream + Observatory/Studio projection; "Low interruption. High accountability." |
| §28 completion semantics (agent vs task vs project) | runtime distinguishes `ExecutionEpisode` (agent run) vs `TaskRecord` (task) vs roadmap phase/workstream; completion verifier independent of the actor |
| §29 / §14 honest terminal state | ROADMAP terminal proof: "the approved roadmap is complete and no next Task exists" |
### 2.2 Genuine gaps (not terminology differences)

1. **G1 — No continuation decision loop.** Nothing observes "task X completed/verified/failed/blocked" and derives "what is now actionable" from durable project truth. The human typing "continue" is currently the only continuation trigger. This is the core problem the spec describes.
2. **G2 — Task state model is too coarse.** `TaskState` = `pending/active/blocked/completed/cancelled`. Missing the spec §6 states `verification_required`, `verification_failed`, `repairing`, `deferred`, `human_required`, and `failed`.
3. **G3 — No task dependency edges.** "Completion unlocked dependent work" is not computable; the roadmap is prose/checkbox, not machine-authoritative.
4. **G4 — Human decision resolution does not resume work.** There is no path where "user answers a governed decision -> authoritative state updates -> the affected task becomes actionable again" without a new "continue" instruction (spec Scenario J).
5. **G5 — No non-interruptive surface for multi-task autonomous decisions.** Runtime events exist, but there is no query surface for "what is actionable / why did execution stop / what was repaired / what requires a human."

### 2.3 The one explicit tension — resolved in the spec's favor

`docs/EXECUTION-PROTOCOL.md` §9 says: *"Stop at approval boundaries: do not continue into a new phase or unapproved task simply because the next step appears obvious."*

The autonomy spec (§7, §14, §15) says: *do not require a human to type "continue" when authorized work remains.*

These reconcile cleanly:

> **Authorized subatomic tasks inside an approved decomposition may continue automatically. Entering a new phase or unapproved scope still requires owner approval.**

The continuation engine therefore operates on the *authorized task pool* (tasks explicitly registered in the durable store). It can only schedule tasks that were already authorized; it has no mechanism to create or expand scope (spec §14–§15, §32 Anti-Goals). This preserves Execution Protocol §9's protection while delivering the spec's core invariant.

### 2.4 Architecture decision (§19–§21)

---

## 3. Scope of this approved detour

Implementation executes the following subatomic tasks, each independently reviewable and verifiable (Execution Protocol §3, §5). Nothing in this detour changes the frozen Cosmos 1.5 baseline semantics; the runtime remains Phase 7-conformant.

| # | Sub-task | Artifacts | Verification |
|---|---|---|---|
| ST-1 | Register spec verbatim + reconciliation record | `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-SPEC.md`, `...-RECONCILIATION.md` | hash match; file exists |
| ST-2 | Extend durable task state + dependencies | `runtime/cosmos_runtime/model.py`, `intake.py`, `store.py` | existing runtime tests green; additive schema migration |
| ST-3 | Continuation engine | `runtime/cosmos_runtime/continuation.py` + exports | new unit tests (scenarios A–J in miniature) |
| ST-4 | CLI query surface + services wiring | `runtime/cosmos_runtime/cli.py`, `services.py`, `__init__.py` | `python -m runtime.cosmos_runtime next --db …` works; `health` still green |
| ST-5 | Continuation test suite + full regression | `runtime/tests/test_continuation.py` | new suite green; `python -m pytest tests/ -q` green |
| ST-6 | Verification record + roadmap log | `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-VERIFICATION.md`, `docs/ROADMAP.md` | record exists; roadmap points back to P5.06 |

### 3.1 Guardrails recorded at approval time

- All state changes continue to flow through the existing state machine and SQLite store. The continuation engine is additive and fail-safe: if no continuation is authorized, its verdict is `finish`/`wait` — never a manufactured task.
- Human-required decisions are escalated only when genuinely consequential and irreversible (spec §16, §26); reversible low-risk decisions favor autonomous progress.
- Non-progress protection mirrors the existing admission per-case attempt counter (round-3 surface, round-5 hard block, oscillation/regression/no-progress interpretations) — the engine never retries repairs unboundedly.
- No new persistent table beyond the additive `depends_on` column on `runtime_tasks`; continuation bookkeeping is kept in task metadata JSON and emitted continuation events.

---

## 4. Return path

Upon ST-6 completion, the detour closes and the roadmap resumes at **P5.06 — Secure the software supply chain** (Workstream 5). The continuation capability remains available and documented for future workstreams.
Per the spec, a **deterministic library** (`runtime/cosmos_runtime/continuation.py`) integrated into the existing runtime services, emitting existing `RuntimeEvent`s on state transition — **no** event bus, daemon, scheduler, queue, pub/sub, or polling system is introduced. The existing SQLite store, event stream, and episode model remain the durable authority.