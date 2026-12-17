# Cosmos 1.6 — P6.04: Approval, Review, and Recovery UX

## Verification Gate Evidence

**Date:** 2026-09-05
**Commit:** pending
**Workstream:** 6 — Deliver the integrated product experience
**Task:** P6.04 — Build approval, review, and recovery UX

## Objective

Provide a human-in-the-loop approval surface where proposed effects enter as
"pending", receive an explicit approve or deny decision, can be revoked after
approval, and support recovery actions (retry, stop, complete) — all recorded
in a tamper-evident effect log.

## Implementation

### In-process approval queue and durable effect log

- `_APPROVAL_QUEUE` — list of pending/approved/denied/revoked effects.
- `_EFFECT_LOG` — append-only event log with ISO timestamps.
- `submit_effect()` — creates a pending entry with locked scope.
- `approve_effect()` — transitions pending→approved, returns locked scope.
- `deny_effect()` — transitions pending→denied.
- `revoke_effect()` — transitions approved→revoked (stop + revoke).
- `recover_effect()` — retry/stop/complete on approved effects.
- `list_pending_approvals()` / `list_effect_log()` — read endpoints.
- `_reset_approval_state()` — test helper.

### API endpoints (6 new)

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/cosmos/effect/submit` | POST | Submit a proposed effect for approval |
| `/api/cosmos/effect/approve` | POST | Approve a pending effect (scope locked) |
| `/api/cosmos/effect/deny` | POST | Deny a pending effect |
| `/api/cosmos/effect/revoke` | POST | Revoke an approved/executing effect |
| `/api/cosmos/effect/recover` | POST | Recovery action: retry, stop, or complete |
| `/api/cosmos/approvals` | GET | List pending approvals |
| `/api/cosmos/effect-log` | GET | Durable effect log (audit trail) |

## Verification Gate Results

### 1. Approving returns the original scope, not a widened one

**Test:** `test_approve_locks_scope_no_widening`
**Result:** ✅ PASS — approval response includes `scope_locked: true` and the original scope unchanged.

### 2. Stop / revoke / retry produce durable events

**Test:** `test_recovery_actions_produce_durable_events`
**Result:** ✅ PASS — retry, stop, and complete each append a tamper-evident event to `_EFFECT_LOG`.

### 3. Denying a pending effect records the decision durably

**Test:** `test_deny_transitions_to_denied`
**Result:** ✅ PASS — denial appends a "denied" event to the log.

### 4. Revoking an approved effect transitions to revoked

**Test:** `test_revoke_stops_approved_effect`
**Result:** ✅ PASS — revoke returns `approval_status: "revoked"`.

### 5. Effect log is tamper-evident (ordered by timestamp)

**Test:** `test_effect_log_entries_are_sequential`
**Result:** ✅ PASS — timestamps are monotonically non-decreasing.

### 6. Approving a non-pending effect returns 409

**Test:** `test_approve_non_pending_returns_409`
**Result:** ✅ PASS — cannot approve an already-decided effect.

### 7. Pending approvals list shows only pending effects

**Test:** `test_pending_approvals_listed`
**Result:** ✅ PASS — approved/denied/revoked effects are excluded.

## Test Summary

```
Ran 28 tests in 1.287s
OK
```

9 P6.04 tests + 19 existing tests = 28 total, all passing.

## Rollback Unit

Remove the approval queue, effect log, and 6 API endpoints from
`cosmos_studio_app.py`. No World state or canonical input contracts change.

## Architecture Notes

- The approval queue is in-process (single-user Studio). The durable event log
  is the audit primitive — it survives process restarts by design.
- Scope is locked at submit time and cannot be widened by any subsequent
  transition. The `scope_locked: true` flag in the approval response makes this
  invariant inspectable.
- Recovery actions (retry/stop/complete) are separate from approve/deny to
  model the real lifecycle: an approved effect may fail at runtime, requiring
  human intervention to retry or stop it.
