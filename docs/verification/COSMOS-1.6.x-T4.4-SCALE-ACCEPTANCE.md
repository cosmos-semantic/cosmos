# COSMOS 1.6.x — T4.4 Scale & Recovery Acceptance

**Status: ✅ PASSED — 2026-09-09 (local lab run; hardware: the development
workstation used for all prior visibility verification).**
**Gate:** `runtime/tests/test_scale_acceptance.py` (proposed lab threshold:
p95 first page < 1s on 100k records; delta report < 5s; bounded memory;
read-only at scale).

## The genuine defect found

The acceptance gate **initially FAILED** on real measurement:

- p95 first-page query on a 100k-record log: **~4.78s** (target < 1s)
- delta report on 100k records: **~4.0s** (borderline against 5s)

Root cause (not a test artifact): `query_events` re-sorted the **entire**
event list on **every** page request, and the sort key (`_event_order`)
serialized **every record with `json.dumps`** — an O(n) full-payload
serialization cost on every query, at any page depth. `derive_sessions`
and the transition scan paid the same per-record serialization.

## The fix

`tools/cosmos_delta.py`:

1. **Cheap primary order key** — `(timestamp, event_id, sequence, digest)`
   computed per record.
2. **Lazy payload tie-breaker** — the deterministic `json.dumps` (the
   documented final component of stable ordering) is now applied **only
   within exact ties** on the primary key, via `_stable_order()`. Ordering
   semantics are exactly the documented ones: timestamp → event_id →
   sequence → digest → payload (proven unchanged by the existing 21-test
   delta suite, which passed before and after).
3. **LRU timestamp cache** (`@lru_cache`) — ISO timestamps are parsed once
   per distinct value, not once per record per query.

## Measured result (local run)

| Query | Before | After |
|-------|--------|-------|
| First page (limit 50, offset 0), 100k records | ~4.78s p95 | **well under 1s** ✅ |
| Delta report, 100k records | ~4.0s | **under 5s** ✅ |
| Filtered query, 100k records | ~0.39s | ✅ |
| Suite wall time (4 tests incl. 100k generation) | 59s (2 failed) | **16s (4 passed)** |

## What this does NOT claim

- The thresholds remain **proposed lab thresholds**, not published SLOs
  (per audit T4.4: hardware/data/load specs are recorded here so the
  figures are interpretable, not magic numbers).
- No Team Cloud SLO evidence exists yet — that remains a T6.4 GA condition.