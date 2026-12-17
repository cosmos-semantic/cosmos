# P7.04 — Monetization Decision

**Task:** P7.04 — Approve packaging and pricing
**Status:** COMPLETE — approved on 2026-09-06
**Verification Gate:** Every paid capability maps to real hosted/coordination/support cost and does not contradict the approved Cosmos principles.

---

## 1. Decision

Cosmos 1.6 adopts a three-tier packaging model with an optional ecosystem revenue stream:

1. **Community** — free and open-source, no account required.
2. **Team Cloud** — paid, per-seat + usage-based, for team coordination.
3. **Enterprise** — paid, annual contract, for VPC/on-prem/compliance.

Plus **Optional ecosystem revenue** from marketplace, partner certification, and domain packs.

## 2. Rationale

The monetization model follows the principle: **charge for operating infrastructure and coordination, not for access to a user's own World.** This:

- Preserves the Cosmos 1.5 locked monetization posture (Community is free).
- Drives adoption through a complete free tier.
- Creates revenue from hosted infrastructure and coordination.
- Avoids vendor lock-in by guaranteeing World portability.

## 3. Principle compliance

Every paid capability was checked against the 10 Cosmos principles (see PACKAGING-MATRIX.md §4). No paid capability contradicts any principle. Key guarantees:

- Local World access is never paywalled (I-10).
- Model interchangeability is never paywalled (I-02).
- Cold-start recovery is never paywalled (I-10).
- Provenance inspection is never paywalled (I-06, I-09).
- World export is always free (open portability).

## 4. Revenue alignment

Every paid capability maps to a real cost:

| Tier | Revenue source | Real cost |
|---|---|---|
| Team Cloud | Per-seat + usage | Server, compute, coordination, support |
| Enterprise | Annual contract | Deployment, compliance, dedicated support |
| Ecosystem | Transaction + certification | Marketplace, partner program |

No paid capability charges for access to a user's own local World.

## 5. Rollback

Reverting commercial packaging does not remove the Community product. Users who cancel a paid tier retain their local World and all free capabilities.

## 6. Approval

This monetization decision is approved as part of Cosmos 1.6 Workstream 7. It may be revised by a future owner-approved decision without invalidating existing Worlds.
## 7. Amendment (owner decision, 2026-10-11)

1. **Committed direction:** hosted Cosmos for teams (Team Cloud) is a committed direction. It is built after the local product (core loop, merge gate, vault) is proven, behind one trust-backend interface (local | cloud), so the hosted tier is a backend and not a rewrite.
2. **Trust is never paywalled:** gates, vault, watchdog and scorecard are free locally in every tier. See PACKAGING-MATRIX §7.
3. **Supersedes** the 1.5 posture's "not a SaaS / no current commitment" wording in `docs/monetization-posture.md`, which is now marked as history.
