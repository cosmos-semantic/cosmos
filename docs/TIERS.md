# What is free, what is paid, what exists today

Cosmos has three planned tiers. This page says, in plain language, which feature belongs to which tier, and whether it
exists today.

**Sources, and nothing else:** the tier placement comes only from
[the P7.04 Packaging Matrix](verification/COSMOS-1.6-P7.04-PACKAGING-MATRIX.md) (sections 1 to 6) and its
[section 7 amendment](verification/COSMOS-1.6-P7.04-PACKAGING-MATRIX.md#7-amendment-trust-features-owner-decision-2026-10-11)
(trust features, owner decision 2026-10-11). The "today" column describes what this Community distribution actually ships, not a promise about future work.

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
| **Shipped** | Available in the current Community distribution. |
| **Planned** | Designed and scheduled, but not available yet. |
| **Not tracked** | No committed work item covers it. We make no claim that it exists or works today. |

**Shipped** means the feature is present in this Community distribution. A feature marked **Planned** or **Not tracked** is not a commitment to a date or a price.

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
| Scorecard (proves each feature improves the product) | Not tracked | none (a milestone-scorecard command exists; no committed item marks it done) |
| Read-only view of what Cosmos knows about the project, what it remembered, and what it gave the agent for the last task (`cosmos status`, the MCP bind record and the landing board) | Shipped | F-011 |
| Receipt reports: `cosmos report` / `cosmos receipts` show scrubbed activity, blocked actions by rule, contract verifications, and harness/model attribution; four read-only MCP tools expose the same ledger to agents | Shipped | X-159, X-160 |
| `cosmos --version` / `cosmos -V`, and credential-file detection for any `*.env` while templates such as `.env.example` stay readable | Shipped | X-167 |
| Local project creation, reading, writing, and CLI | Not tracked | none (current work is about the install-once flow) |
| Local model gateway with your own keys (BYOM); DeepSeek reference plugin pack | Not tracked | none |
| Export, conformance tooling, cold-start reconstruction, local provenance inspection, smoke and regression tests | Not tracked | none |

Source for every row in this section: P7.04 section 1 (Community table), section 3 (free-tier guarantees) and section 7
(the four trust features).

## Team Cloud: paid, for teams

Everything here is something Cosmos hosts or coordinates for a team. None of it exists yet, and no committed work item covers any of it, so all of it is **Not tracked** (not started as far as the project's durable state shows).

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

Not started as far as the project's durable state shows; every row is **Not tracked**.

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

These planned items are not placed in a tier by the matrix, so this page does not either:
end-of-session learning (F-010), memory maintenance (F-012), Cosmos dispatching the next task itself (F-013), Cosmos
repairing its own install (F-014), a gate that is fast (F-015), Cosmos staying fast for users (F-016), agents waking on events instead of timers (F-017), nobody overriding Cosmos (F-018), decision cards (F-019), catching a wrong direction early (F-020), several features proven in one PR (F-021), unattended safety, meaning pause and budget caps (F-031), talking to Cosmos directly (F-032), task packets and contract verification (F-033), Nexus MCP registration across harnesses (F-034), Nexus MCP self-repair (F-035), Nexus Zero-DOM and rival-MCP guard enforcement (F-036), and this page itself (F-030).

## Documentation work outside the tier matrix

The plain-English public launch documentation rewrite and the removal of the experimental workbench commands from public onboarding are tracked as X-156.

## Local telemetry, free in every tier

The unified receipt ledger and the `cosmos report` / `cosmos receipts` commands are tracked as X-159. They record what Cosmos actually did — guard blocks, contract transitions, context binds and harness/model switches — locally, and are free in every tier like the gate, vault, watchdog and scorecard.

Readable, scrubbed report output and the four read-only MCP telemetry tools (`cosmos_report`, `cosmos_receipts`, `cosmos_guard_events`, `cosmos_model_stats`) are tracked as X-160. They are free in every tier for the same reason: a developer must be able to see what Cosmos did without leaking a credential or a home directory.

## Merge policy, local and free in every tier

The per-repository merge policy (`manual`, `pr_only`, `gate`) is tracked as X-162. It is read and enforced locally by the Guard, shown by `cosmos policy` and `cosmos status`, and carried in every binding, so an agent never has to guess how work reaches a protected branch. It is free in every tier like the gate, vault, watchdog and scorecard.

## Private workbenches (retired), not part of this distribution

The browser workbenches below are kept as history. They are retired from the shipped product: Cosmos is a CLI + MCP product, and no Studio, Observatory or Control Center surface is built, distributed or supported (owner decision, X-170, 2026-12-09).

The Cosmos Studio rebuild was tracked privately as X-157 (real project data, automatic ports for several repositories, contract and diff endpoints). It is not part of the public Community distribution or a promise of a tier placement.

The Studio Receipts & Audit Console was tracked as X-163 and shipped as part of that browser workbench. It was retired with the rest of the Studio UI (X-170); the shipped replacement is the CLI + MCP receipt report above.

The Vibe Canvas Companion Workbench was tracked privately as X-158 (the tactile-slate shell, the three-layer pipeline, the floating BYOM prompt capsule, and the real multi-file diff). It is not part of the public Community distribution or a promise of a tier placement.

The Receipts & Timeline Viewer was tracked privately as X-161. It replaced the X-158 chat shell and the retired Studio overlays with a calm, read-only view of the scrubbed receipt ledger: a clickable timeline with filters and a detail inspector, active contracts and scope, blocked-by-rule counts, a harness/model scorecard, and three bounded read-only endpoints (`/api/cosmos/report`, `/api/cosmos/receipts`, `/api/cosmos/model-stats`). It is not part of the public Community distribution or a promise of a tier placement.
