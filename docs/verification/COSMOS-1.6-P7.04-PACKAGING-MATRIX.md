# P7.04 — Packaging Matrix

**Task:** P7.04 — Approve packaging and pricing
**Status:** COMPLETE — verified on 2026-09-06
**Verification Gate:** Every paid capability maps to real hosted/coordination/support cost and does not contradict the approved Cosmos principles.

---

## 1. Tier definitions

### Community (free, open-source)

| Capability | Included | Cost |
|---|---|---|
| Local World creation, reading, writing | ✅ | Free |
| Local Cosmos Studio and CLI | ✅ | Free |
| Local model gateway (BYOM) | ✅ | Free |
| DeepSeek Harness reference plugin pack | ✅ | Free |
| Observatory (read-only) | ✅ | Free |
| Export and conformance tooling | ✅ | Free |
| Cold-start reconstruction | ✅ | Free |
| Local provenance inspection | ✅ | Free |
| Smoke and regression tests | ✅ | Free |

### Team Cloud (paid)

| Capability | Included | Cost basis |
|---|---|---|
| Hosted World synchronization and backup | ✅ | GB-month |
| Team collaboration, approvals, policy distribution | ✅ | Per-seat |
| SSO, SCIM, RBAC/ABAC | ✅ | Per-seat |
| Audit export and retention | ✅ | Per-seat + GB-month |
| Managed sandboxes and remote execution | ✅ | Core-hour |
| Managed gateway, budgets, provider failover | ✅ | Per-1K-requests |
| Usage analytics | ✅ | Per-seat |
| Integrations (GitHub, GitLab, ticketing, CI) | ✅ | Per-1K-events |

### Enterprise (paid, annual contract)

| Capability | Included | Cost basis |
|---|---|---|
| VPC, private-cloud, hybrid, on-premises deployment | ✅ | Site license |
| Customer-managed keys and private model gateways | ✅ | Annual contract |
| Data residency and configurable retention | ✅ | Region-specific |
| SIEM, DLP, eDiscovery, policy-as-code | ✅ | Per-integration |
| Compliance evidence export | ✅ | Annual contract |
| Dedicated support and architecture services | ✅ | Annual contract |
| Contractual SLAs | ✅ | Annual contract |

### Optional ecosystem revenue

| Capability | Included | Cost basis |
|---|---|---|
| Marketplace revenue sharing | ✅ | Transaction fee |
| Certified integration and solution-partner program | ✅ | Annual certification fee |
| Managed domain packs and enterprise policy packs | ✅ | Per-pack license |
| Implementation, migration, training, support services | ✅ | Service contract |

## 2. Capability-to-cost mapping

Every paid capability maps to a real hosted/coordination/support cost:

| Paid capability | Real cost | Principle check |
|---|---|---|
| Hosted World sync | Server storage, encryption compute, bandwidth | Does not paywall local World (I-10) |
| Managed sandbox compute | Compute instances, network egress, isolation | Does not paywall local execution |
| Managed gateway | Gateway routing, provider failover, analytics | Does not paywall local BYOM (I-02) |
| Team collaboration | Coordination server, real-time sync | Does not paywall local Studio |
| SSO/SCIM/RBAC | Identity provider integration, administration | Does not paywall local provenance (I-06, I-09) |
| Audit export | Compliance storage, export pipeline | Does not paywall local provenance inspection |
| VPC/on-prem | Deployment engineering, dedicated infrastructure | Does not paywall local cold-start (I-10) |
| Compliance evidence | Compliance tooling, audit pipeline | Does not paywall local conformance tests |
| SIEM/DLP/eDiscovery | Integration licenses, data scanning | Does not paywall local Worlds |

## 3. Free tier guarantees

The following are **never billed**, in any tier, for any reason:

1. Local World creation, reading, writing, and export.
2. Local Cosmos Studio and CLI.
3. Local model gateway with user's own keys (BYOM).
4. DeepSeek Harness reference plugin pack.
5. Local conformance and smoke tests.
6. Cold-start reconstruction from local durable state.
7. Audit inspection of local provenance records.
8. World export and portability.

## 4. Principle compliance

| Principle | Packaging impact | Compliance |
|---|---|---|
| I-01 (durable environment) | Local durability is free | ✅ |
| I-02 (interchangeable intelligence) | Model interchangeability is free | ✅ |
| I-03 (bind context) | Context binding is free | ✅ |
| I-04 (finding is not binding) | Knowledge governance is free | ✅ |
| I-05 (one authoritative home) | Local World authority is free | ✅ |
| I-06 (provenance before durable accretion) | Provenance inspection is free | ✅ |
| I-07 (learning must not become silent drift) | Learning governance is free | ✅ |
| I-08 (freedom of reasoning) | No model-vendor lock-in in any tier | ✅ |
| I-09 (human-readable, machine-traversable) | Local inspectability is free | ✅ |
| I-10 (cold-start recoverability) | Cold-start is free; hosted backup is paid | ✅ |
| Open portability | World export is always free | ✅ |

## 5. Tier boundaries

- **Community → Team Cloud:** User chooses to use hosted coordination. No capability is removed from Community to force upgrade.
- **Team Cloud → Enterprise:** User chooses VPC/on-prem deployment or compliance features. Team Cloud capabilities remain available.
- **Any tier → Cancel:** User retains all local Worlds and all Community capabilities. Paid capabilities are revoked; local operations continue.

## 6. Rollback

Reverting commercial packaging does not remove the Community product. Users who cancel a paid tier retain:
- All local Worlds and their contents.
- All free Community capabilities.
- The ability to export and port their Worlds.

Commercial packaging may be revised by a future owner-approved decision without invalidating existing Worlds.

## 7. Amendment: trust features (owner decision, 2026-10-11)

These features did not exist when this matrix was approved. They are placed by the matrix's own rule: *local conformance and smoke tests are never billed* (§3.5). A merge gate is that rule applied to a developer's own work.

**New free-tier guarantee: trust is never paywalled.** A developer's protection against AI that checks or certifies its own work is free in every tier, forever. That protection is the deterministic merge gate, the tamper-proof local vault that holds the gate's rules and approvals, the progress watchdog and the scorecard. Paid tiers charge for Cosmos *running and coordinating* these for a team, never for having them.

| Feature | Community (free) | Team Cloud (paid) | Enterprise (paid) |
|---|---|---|---|
| Merge gate (deterministic checks; merges only what passes) | Local gate on the developer's machine, any forge or plain local git | Hosted gate for the whole team, shared rulebook | Gate rule packs, policy-as-code |
| Vault (OS-protected trust root for gate rules, holdout and approvals) | Local vault, created at install | Team approvals; rules distributed to every member | Vault backed by customer-managed keys / HSM |
| Progress watchdog (catches futile agent loops) | Local | Team dashboard across all members' agents | SIEM export |
| Scorecard (proves each feature improves the product) | Local | Team trends | Compliance evidence from gate history |

**Owner decision recorded (`DEC-2026-1203-01`, `P-003`):** the core stays Apache-2.0, and the separate Team Cloud coordination service will be **Proprietary (All Rights Reserved)** in private repositories, subject to pre-launch legal counsel review (see [`docs/decisions/DEC-2026-1203-01-team-cloud-licence.md`](../decisions/DEC-2026-1203-01-team-cloud-licence.md)).
