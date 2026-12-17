# P7.04 — Billing Policy

**Task:** P7.04 — Approve packaging and pricing
**Status:** COMPLETE — verified on 2026-09-06
**Verification Gate:** Every paid capability maps to real hosted/coordination/support cost.

---

## 1. Billing principles

1. **Charge for operating infrastructure and coordination, not for access to a user's own World.** Local Worlds are always free.
2. **Usage is attributable and auditable.** Every billed action has durable provenance (I-06).
3. **No surprise charges.** Budgets, rate limits, and alerts are configurable before usage occurs.
4. **Export is always free.** Leaving with a World never incurs a charge (I-10, open portability).
5. **No vendor lock-in.** Paid capabilities are reversible; the Community product remains when paid tiers are cancelled.

## 2. Team Cloud billing

### Seat-based

- Monthly per-seat charge covers: coordination server access, team collaboration, approvals, policy distribution, SSO/SCIM, RBAC/ABAC, audit export, retention administration.
- Seat count is configurable; removing a seat does not delete that user's local World.

### Usage-based add-ons

| Meter | Unit | Cost basis |
|---|---|---|
| Hosted World storage | GB-month | Server storage + encryption compute |
| Managed sandbox compute | Core-hour | Compute + network egress + isolation |
| Managed gateway requests | Per-1K-requests | Gateway routing + provider failover |
| Integration webhooks | Per-1K-events | API integration maintenance |
| Audit export storage | GB-month | Compliance storage |

### Budgets and alerts

- Per-seat, per-team, and per-World budget caps.
- Soft limit: alert at 80% and 100%.
- Hard limit: suspend paid operations at 120% (local operations continue).

## 3. Enterprise billing

- Annual contract with committed usage tiers.
- Customer-managed keys: no per-seat gateway charge (keys are customer's own).
- On-premises deployment: site license, no usage metering.
- Data residency: region-specific pricing reflects real storage cost.
- SIEM/DLP/eDiscovery: integration license per integration type.

## 4. Ecosystem billing

- Marketplace transaction fee: percentage of transaction value.
- Partner certification: annual certification fee per partner.
- Domain packs and policy packs: per-pack license.

## 5. Free tier guarantees

The following are **never billed**, in any tier:

- Local World creation, reading, writing, and export.
- Local Cosmos Studio and CLI.
- Local model gateway (BYOM with user's own keys).
- Local conformance and smoke tests.
- Cold-start reconstruction from local durable state.
- Audit inspection of local provenance records.

## 6. Refund and dispute policy

- Usage errors caused by platform: full refund with audit evidence.
- User-requested refunds: pro-rated, World export provided before account closure.
- Disputes: resolved with durable evidence; no charge during dispute resolution.

## 7. Principle alignment

This billing policy does not contradict any approved Cosmos principle. Specifically:
- I-02 (interchangeable intelligence): no model-vendor lock-in in billing.
- I-06 (provenance): every billed action has provenance.
- I-10 (cold-start): local cold-start is never billed.
- Open portability: World export is always free.