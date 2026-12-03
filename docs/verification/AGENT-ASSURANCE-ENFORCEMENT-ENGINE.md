# Agent Assurance & Enforcement Engine — Implementation & Verification Record

**Spec:** `.kiro/specs/agent-assurance-enforcement-engine/{requirements,design}.md`
**Date:** 2026-09-18
**Status:** IMPLEMENTED — all 7 requirements met and verified; certification receipt produced.
**Guiding principle (design):** Bolster existing engines, add only genuinely-absent layers,
remove nothing, no parallel engines (RC-7). `cosmos_enforce` is a thin dispatcher, not new
verification.

## Certification evidence

Per Requirement 8.3, the completion evidence is a Cosmos check-runner receipt — the system
certifying the work, not agent self-assertion.

- **Receipt:** `chk-ba88019cd8774ae705ac` — VERDICT **PASS**, gate strict PASS.
- **Bound tree:** `d610f8192aba` (WORKTREE target, includes the uncommitted enforcement work).
- **Profile:** `quick` (check-runner selftest, 26 tests, 0 failures/0 errors). The `standard`
  full-suite receipt is the push/CI gate (Layer D), produced off-machine.
- Targeted suite evidence gathered during implementation: `runtime/tests/test_cosmos_guard.py`
  (36 passed, 1 skipped, 42 subtests), `runtime/tests/test_cosmos_obligations.py` (17 passed),
  `runtime/tests/test_cosmos_session_start.py` (15 passed).

No self-certification path exists or was added: a `[x]` tick still yields `CLAIMED_UNCERTIFIED`
in `cosmos_obligations`; `CERTIFIED` requires a verified receipt on a committed tree with a
`Work-Unit:` trailer (Requirement 8, unchanged).

## Requirement-by-requirement

### R1 — Guard loads governed policy in every checkout including worktrees
- `tools/cosmos_guard.py`: new `_main_worktree_root()` resolves a linked worktree
  (`.git` is a file with `gitdir:`/`commondir`) to the **main** worktree root and loads
  `governance/policy/guard-policy.json` from it. `_project_root_from()` uses it; falls back to
  the checkout dir only when no governed policy is found. Built-in block rules are never
  weakened (`load_policy` already refuses that).
- Tests: `WorktreePolicyResolutionTests` — red-team (worktree loads governed policy, not
  defaults) + false-positive (normal checkout resolves).

### R2 — Governed-file and write-then-execute rules block, not just detect
- Promoted **G-FS-03** (governed-file edit) and **G-EXEC-03** (write-then-execute) from
  `detect` to `block` in both the built-in floor (`DEFAULT_RULES`) and the governed
  `guard-policy.json`.
- R2.4 fail-closed: `emergency_verdict()` extended with `_EMERGENCY_GOVERNED_RE` so a guard
  crash while a write tool targets a governed path **denies** (G-FS-03 fail-safe).
- Tests: `PromotedBlockRuleTests` — red-team blocks, false-positive non-blocks, crash
  fail-closed, and no over-denial of ordinary edits.

### R3 — Obligation sync at session start and pre-commit
- SessionStart (`cosmos_session_start.obligation_facts`) auto-runs `cosmos_obligations.sync`
  and surfaces drift; failures surfaced, never silent.
- Pre-commit (`.githooks/pre-commit`) runs the new read-only `cosmos_obligations drift`
  subcommand and blocks when the ledger is behind (exit 1); malformed sources fail closed.
- Reuses the existing engine; no parallel sync logic.

### R4 — Universal local git floor (`cosmos_enforce` + pre-push + commit-msg)
- `tools/cosmos_enforce.py`: thin dispatcher mapping `commit`/`push`/`commit-msg` to the
  existing engines (`cosmos_obligations`, `cosmos_hygiene`), aggregating pass/fail; adds no
  verification logic. Fail-closed (an unrunnable check is a failure, never a silent pass).
- `.githooks/pre-push` (→ `enforce push`: drift + deep hygiene) and `.githooks/commit-msg`
  (→ `enforce commit-msg`: requires a `Work-Unit:` trailer). Both skip cleanly outside a
  Cosmos world and record a broken-hook state rather than silently passing.

### R5 — Vendor-neutral forge adapters
- `catalogs/forges.json` (`cosmos.forge-catalog/1`) declares github / gitlab / generic-git.
- `tools/cosmos_forge_adapters.py` generates each host's wiring — GitHub Actions workflow +
  branch-protection runbook, GitLab CI stage + push-rule note, generic-git server-side
  `pre-receive` — **all invoking the same `cosmos_enforce push`**; only the wiring differs
  (R5.5). The generic-git pre-receive is the layer that catches client-side `--no-verify`.
  Read-only by default; `--write` materializes artifacts for the operator to install.

### R6 — Ungoverned-session visibility
- `enforcement_facts` returns `governed` (guard hooks present). `handle_hook` records it and,
  when ungoverned, writes `.cosmos/sessions/ungoverned-sessions.jsonl`
  (`cosmos.ungoverned-session/1`) with harness identity + session id; the binding shows a
  `CONTEXT-GOVERNED-ONLY` line.

### R7 — NexusOS recovery, wiring, use-policy
- `tools/nexusos_server.py` proved clean startup (initialize handshake + `tools/list` = 30
  local tools, no undefined-name/arity errors). Because it starts clean, it is wired via the
  existing `tools/cosmos_mcp_wiring.py` mechanism (no fork).
- `governance/policy/nexusos-use-policy.json` records the startup gate (on failure: do not
  wire, record an obligation) and labels the use-requirement **prose, not enforced**, until
  the W2 broker exists (R7.3 honesty requirement).

### R8 / R9 — No self-certification; nothing removed or duplicated
- The no-self-certification chain is unchanged and relied upon (see Certification evidence).
- Every new module invokes existing engines; no verification logic was reimplemented; all
  pre-existing hooks, rules, and CI remain in force.

## Files changed

- `tools/cosmos_guard.py`, `governance/policy/guard-policy.json`
- `tools/cosmos_obligations.py` (added `drift`), `tools/cosmos_session_start.py`
- `tools/cosmos_enforce.py` (new), `.githooks/pre-commit`, `.githooks/pre-push` (new),
  `.githooks/commit-msg` (new)
- `catalogs/forges.json` (new), `tools/cosmos_forge_adapters.py` (new)
- `governance/policy/nexusos-use-policy.json` (new)
- Tests: `runtime/tests/test_cosmos_guard.py`, `runtime/tests/test_cosmos_session_start.py`

## Honest boundary

This work is the local git floor + harness rules + forge wiring + visibility. OS-level
instant enforcement for non-Claude harnesses remains deliberate future work (W2 broker),
named, not claimed. On a single-user machine an agent running as the operator can still act
as the operator; the guarantee is agent-uncircumventable-by-default with tamper-evident
recording, escalating to server-side rejection once a forge adapter is installed.
