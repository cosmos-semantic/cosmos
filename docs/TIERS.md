# What is free, what is paid, what exists today

Cosmos has three planned tiers. This page says, in plain language, which feature belongs to which tier, and whether it
exists today.

**Sources, and nothing else:** the tier placement comes only from
[the P7.04 Packaging Matrix](verification/COSMOS-1.6-P7.04-PACKAGING-MATRIX.md) (sections 1 to 6) and its
[section 7 amendment](verification/COSMOS-1.6-P7.04-PACKAGING-MATRIX.md#7-amendment-trust-features-owner-decision-2026-10-11)
(trust features, owner decision 2026-10-11). The "today" column comes only from `docs/backlog.json` in this repository.

**The promise that does not change:** the Community tier is free and open source (Apache-2.0), and **trust is never
paywalled**: the merge gate, the vault, the progress watchdog and the scorecard are free, locally, in every tier. Paid
tiers charge for Cosmos *running and coordinating* things for a team, never for having them (P7.04 section 7). Nothing is
taken out of Community to push anyone to upgrade, and cancelling a paid tier keeps all your local data and every Community
feature (P7.04 section 5 and 6).

**Nothing is for sale yet.** There is no Team Cloud or Enterprise product to buy. The matrix fixes where features belong;
it is not a price list or a launch.

## How to read the "today" column

| Word | Meaning |
|------|---------|
| **Shipped** | A backlog item for it is `done` in `docs/backlog.json` (its proof passed on the merged code). |
| **Planned** | A backlog item for it is `open`. It may be partly built, but the project has not marked it done. |
| **Not tracked** | No item in `docs/backlog.json` covers it. We make no claim that it exists or works today. |

The same facts, read from the backlog at the moment you ask, are available at the command line: `cosmos progress` prints what is
done, what is open, what is being worked on and what waits for you, and `cosmos next` names the next backlog item to build.

## Community: free, open source, runs on your machine

| Feature | Today | Backlog |
|---------|-------|---------|
| Install once, honestly (a failed install says so) | Shipped | F-001 |
| A separate world for each project, in Claude Code | Shipped | F-002 |
| Context binding: ask about a task, get the decisions, rules and files that matter, with reasons | Shipped | F-003 |
| Durable project memory: a decision recorded once is returned in every later session | Shipped | F-004 |
| Continuity across tools and sessions | Shipped | F-005 |
| Zero-step attach: install once, any git project works on first use | Shipped | F-006 |
| Merge gate on your machine (deterministic checks, merges only what passes) | Shipped | F-008 |
| Vault: tamper-proof local home for the gate's rules and approvals | Shipped | F-009 |
| Progress watchdog (catches futile agent loops) | Shipped | F-007 |
| Trust-readiness checklist (attacks Cosmos item by item; reports READY only when every attack is refused) | Shipped | F-022 |
| Scorecard (proves each feature improves the product) | Not tracked | none (a milestone-scorecard command exists; no backlog item marks it done) |
| Observatory: see the world (read-only) | Shipped | F-011 |
| Local world creation, reading, writing; local Studio and CLI | Not tracked | none (the current backlog is about the install-once flow) |
| Local model gateway with your own keys (BYOM); DeepSeek reference plugin pack | Not tracked | none |
| Export, conformance tooling, cold-start reconstruction, local provenance inspection, smoke and regression tests | Not tracked | none |

Source for every row in this section: P7.04 section 1 (Community table), section 3 (free-tier guarantees) and section 7
(the four trust features).

## Team Cloud: paid, for teams

Everything here is something Cosmos hosts or coordinates for a team. None of it exists yet, and `docs/backlog.json` has no
item for any of it, so all of it is **Not tracked** (not started as far as the backlog shows).

| Feature | What it adds over Community | Source |
|---------|----------------------------|--------|
| Hosted world synchronization and backup | Your world kept and synced on our servers | P7.04 section 1 |
| Team collaboration, approvals, policy distribution | Several people share rules and approvals | section 1 |
| SSO, SCIM, role- and attribute-based access | Company sign-in and permissions | section 1 |
| Audit export and retention | Records kept and exported for audits | section 1 |
| Managed sandboxes and remote execution | Agents run on our compute | section 1 |
| Managed gateway, budgets, provider failover | One routed model connection for the team | section 1 |
| Usage analytics | Team-wide numbers | section 1 |
| Integrations (GitHub, GitLab, ticketing, CI) | Event-driven hooks into your tools | section 1 |
| Hosted gate for the whole team, shared rulebook | The free local gate, run for the team | section 7 |
| Team approvals; rules distributed to every member (vault) | The free local vault, shared | section 7 |
| Team dashboard across all members' agents (watchdog) | The free local watchdog, team-wide | section 7 |
| Team trends (scorecard) | The free local scorecard, team-wide | section 7 |

**Owner decision recorded (`DEC-2026-1203-01`, backlog item `P-003`):** the core stays **Apache-2.0**, and future Team Cloud service code will be **Proprietary (All Rights Reserved)** in private repositories, subject to mandatory legal counsel review before Team Cloud launches (see [`docs/decisions/DEC-2026-1203-01-team-cloud-licence.md`](decisions/DEC-2026-1203-01-team-cloud-licence.md) and P7.04 section 7).

## Enterprise: paid, annual contract

Not started as far as the backlog shows; every row is **Not tracked**.

| Feature | Source |
|---------|--------|
| VPC, private-cloud, hybrid or on-premises deployment | P7.04 section 1 |
| Customer-managed keys and private model gateways | section 1 |
| Data residency and configurable retention | section 1 |
| SIEM, DLP, eDiscovery, policy-as-code | section 1 |
| Compliance evidence export | section 1 |
| Dedicated support and architecture services | section 1 |
| Contractual SLAs | section 1 |
| Gate rule packs, policy-as-code (on top of the gate) | section 7 |
| Vault backed by customer-managed keys or an HSM | section 7 |
| SIEM export of watchdog events | section 7 |
| Compliance evidence from gate history (scorecard) | section 7 |

## Beyond the three tiers

P7.04 also lists optional ecosystem revenue: marketplace revenue sharing, a certified partner program, managed domain and
policy packs, and paid implementation and training services (section 1). All **Not tracked**.

## Also planned, and not tied to a tier by the matrix

These backlog items are open and the matrix does not place them in a tier, so this page does not either:
end-of-session learning (F-010), memory maintenance (F-012), Cosmos dispatching the next task itself (F-013), Cosmos
repairing its own install (F-014), a gate that is fast (F-015), Cosmos staying fast for users (F-016), agents waking on events instead of timers (F-017), nobody overriding Cosmos (F-018), decision cards (F-019), catching a wrong direction early (F-020), several features proven in one PR (F-021), unattended safety, meaning pause and budget caps (F-031), talking to Cosmos directly (F-032), task packets and contract verification (F-033), and this page itself (F-030).
