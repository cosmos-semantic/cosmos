# Cosmos Versioning Policy

## Product name

The product is **Cosmos**.

Do not rename the system to "Cosmos Brain" or add a tier suffix unless the owner explicitly approves a later branding decision.

## Current public baseline

**Cosmos 1.5**

Cosmos 1.5 is the first certified post-roadmap baseline after completion of the immutable original plan and Phases 1–9.

Cosmos 1.6 is the active owner-approved development workstream. It does not become the certified public baseline until its release gates pass.

The number is a product/version reference, not a claim that earlier public Cosmos 1.0–1.4 releases existed.

## What version numbers mean

Version numbers communicate meaningful capability evolution.

- **Cosmos 1.5** — the certified baseline family.
- **1.5.x/internal patch markers, if needed** — defect corrections that restore the already-certified 1.5 contract without adding a new capability or changing the architectural model. Public marketing may continue to say "Cosmos 1.5".
- **Cosmos 1.6 or another 1.x minor** — an evidence-backed, owner-approved capability/behavioral improvement that materially changes what users can rely on while preserving the Cosmos architecture.
- **Cosmos 2** — reserved for an owner-approved architectural generation change or comparably large product break.

There is no obligation to increment a version merely because code changed.

## Evidence-before-version rule

Cosmos 1.5 is intentionally frozen for empirical use.

Do not pre-emptively change the core because a limitation can be imagined.

A new version decision requires:

1. repeated or material evidence from real operation;
2. a clearly described limitation, failure, or opportunity;
3. proof that the proposed change addresses it;
4. regression analysis against the 1.5 baseline;
5. explicit owner approval.

If real workloads do not justify a change, leave the architecture alone.

## Frozen core versus 1.5-compatible additions

The certified 1.5 architecture core is frozen at Git commit:

`8cbfe9c397a5ce155673d967bdea578260114763`

The frozen boundary covers:

- core architecture, principles, system boundary, terminology, failure modes, and vision;
- all `spec/` semantic contracts;
- canonical Cosmos record/relation schemas;
- the complete `runtime/cosmos_runtime/` implementation;
- canonical Phase 3–6 reference evaluators for context binding, lifecycle, maintenance, and authorization.

The baseline verifier is `tools/verify_cosmos15_baseline.py`.

The following may be added inside the Cosmos 1.5 family without changing the frozen architecture when they do not alter those contracts:

- read-only observability and visualization;
- operator documentation;
- empirical fixtures/cases and evidence;
- test harnesses and regression instrumentation;
- deployment examples and non-authoritative convenience tooling.

Any proposed edit inside the frozen core must first be treated as a version decision, not silently merged as ordinary 1.5 work.

## Certified-baseline preservation and rollback

A certified Cosmos version is an immutable comparison and recovery baseline. Later development never overwrites, retags, or silently amends it.

Each certified baseline must preserve enough material to reconstruct and verify the release independently of the active working tree:

- the exact source commit and an immutable signed release reference;
- schemas, semantic contracts, migrations, fixtures, and conformance suites;
- dependency locks, checksums, third-party notices, and an SBOM;
- certification evidence, supported-environment metadata, and reproducible build instructions;
- export, backup, restore, upgrade, and rollback procedures.

Corrections are new patch releases or new versions. They do not rewrite the historical baseline.

Runtime rollback and World-data rollback are distinct. Redeploying an earlier runtime is permitted only against compatible World state. Before a migration that is not backward compatible, Cosmos must create and verify a pre-migration export or snapshot. Recovery restores that snapshot into a new copy or otherwise follows a tested migration path; it must not destructively downgrade the only live World.

Every later version must run its relevant regression and conformance evidence against the preserved 1.5 baseline so quality changes can be attributed to a specific version. The first unfinished Cosmos 1.6 task is to turn the existing 1.5 certified commit and evidence into this complete release archive and to prove a reconstruction and rollback drill.

## Active version workstream

> **Update 2026-09-16:** the active line of work is the **Assurance Kernel program** (`docs/plans/2026-09-16-ASSURANCE-KERNEL-PROGRAM.md`), approved by the operator in session 2026-09-16 (attestation pending `governance/decisions/DEC-2026-0916-08.md`). Cosmos 2.0 was approved by the operator (attestation pending `DEC-2026-0916-01`) and is sequenced after the kernel. The frozen-core question for edits under `runtime/cosmos_runtime/` is open decision X1 (program Appendix A). Text below is retained as history.

Cosmos 1.6 closed on 2026-09-06 at commit `81596bb` (tag `cosmos-v1.6.0-preview`) with release label **Developer Preview**. Its canonical plan remains at [versions/COSMOS-1.6.md](versions/COSMOS-1.6.md); closeout evidence is in `docs/verification/COSMOS-1.6-P7.06-VERSION-CLOSEOUT.md`.

The owner approved **Cosmos 1.6.x — Productization & Visibility** on 2026-09-07 as the active additive workstream: making the implemented architecture visible and attributable (Cosmos Delta, read-only Control Center, epistemic integrity MVP) and repairing verified preview-period defects. Its canonical plan is [versions/COSMOS-1.6.x-PRODUCTIZATION.md](versions/COSMOS-1.6.x-PRODUCTIZATION.md). The live status and exact next Task remain authoritative in [ROADMAP.md](ROADMAP.md).

Once a later version intentionally changes or adds content inside a 1.5 frozen path, the evolving checkout is expected to differ from the 1.5 core. The 1.5 regression authority is then the immutable `cosmos-v1.5.0` release reconstructed through `tools/verify_cosmos15_release_archive.py`, not a claim that the active checkout still is 1.5. A passing live-tree 1.5 verifier must never be achieved by ignoring committed later-version changes.

## Architecture candidate register

Real-world operation may reveal useful architectural clarifications or operator behaviors that do not independently justify a new version.

Record those items in [ARCHITECTURE-CANDIDATES.md](ARCHITECTURE-CANDIDATES.md) rather than editing the frozen 1.5 core.

An Architecture Candidate is not approved future scope and does not authorize a version bump. It is a review queue for the next version that is independently justified under the evidence-before-version rule.

Candidates may originate from explicit owner/user proposals or from Cosmos Prime self-observation of repository changes, empirical evidence, repeated fixes, denials, and other durable signals. Cosmos Prime may propose and maintain candidate evidence, but it may not promote a candidate autonomously.

When a new version is legitimately opened, Cosmos Prime should assemble the active candidates into a promotion docket for owner review. Each candidate must then be explicitly promoted, revised, deferred, or rejected before the new baseline is certified.

## Authority

`docs/ORIGINAL-PLAN.md` remains immutable and predates this version policy.

This document governs post-roadmap product version naming only. It does not rewrite the original plan or the completed phase history.
