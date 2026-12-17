# Cosmos 1.6 — Post-Closeout Agreements

**Date:** 2026-09-06
**Closeout commit:** `81596bb` (PR #232 merged)
**Release label:** Developer Preview
**Status:** Binding on all future work until Cosmos 1.6 reaches GA or is superseded by explicit owner decision.

---

## Purpose

This document records the agreements made at Cosmos 1.6 closeout. It exists so future agents, contributors, and operators do not silently change decisions that were deliberately settled. If any agreement needs to change, it must be done through an explicit owner-approved revision to this file, not by ignoring it.

These agreements supplement — they do not override — `docs/VERSIONING.md`, `docs/PRINCIPLES.md`, and the task-level evidence in `docs/verification/`.

---

## Agreement 1 — The GA gate is non-negotiable

The closeout document (`COSMOS-1.6-P7.06-VERSION-CLOSEOUT.md`, Section 6) lists five conditions for upgrading from Developer Preview to General Availability:

1. External real-project dogfood evidence (≥ 3 projects, ≥ 8 weeks sustained operation).
2. Independent security retest after any material post-preview changes.
3. Published SLOs with operational monitoring evidence from a running Team Cloud deployment.
4. At least one design-partner team completing a full project lifecycle (init → open → work → export → cold-reconstruct).
5. All P7.06 release checklist items re-verified with production evidence.

**Agreement:** Schedule pressure, feature demand, or partner requests do not erode this gate. If the conditions are not met, the label stays Developer Preview. No exceptions without explicit owner approval recorded in this file.

---

## Agreement 2 — Triage discipline continues through the preview period

Every bug fix or improvement discovered during real-world usage follows the same workflow used throughout 1.6:

- One branch per change (`durability/` or `fix/` prefix)
- CI must pass before merge
- One PR per change, merged to `main`
- Evidence recorded where applicable

**Agreement:** No direct commits to `main`. No batching unrelated fixes into one PR. The audit trail established by P7.05 (security review) and P7.06 (closeout) depends on every change being traceable. Future agents must not shortcut this.

---

## Agreement 3 — SEC-L05 is the one known wart

The security review (`COSMOS-1.6-P7.05-REMEDIATION-RECORDS.md`, SEC-L05) accepted with justification a Windows-specific `PermissionError` during tearDown when SQLite file handles are still open. CI runs on Linux so it does not block certification.

**Agreement:** This is the first thing to fix if Windows developer reports surface "tests fail on my machine" friction. It is a test-infrastructure issue, not a product defect. Do not dismiss Windows bug reports as "just SEC-L05" without first confirming the root cause is the same tearDown file-locking artifact.

---

## Agreement 4 — Stale remote branches are clutter, not technical debt

The remote has ~90 old feature branches (P1.01 through P9.10, phase decomposition branches, v1.5.* branches) that were merged via PRs but never deleted. They do not represent unmerged work — they are historical artifacts.

**Agreement:** These branches should be cleaned up before GA so the branch list does not confuse new contributors. This is hygiene, not a blocker for the Developer Preview. Do not treat the presence of old branches as evidence of incomplete work. If in doubt, check `git log main` — the merged content is on `main`.

---

## Agreement 5 — The frozen-core drift reporter is the architectural keystone

During 1.6, the freeze verifier (`tools/verify_cosmos15_baseline.py`) was converted from a hard assertion to a drift reporter (SEC-M01 and SEC-M03). This was a deliberate decision: 1.6 intentionally changes frozen paths (admission gate relocated, spec contracts updated), and the 1.5 regression authority shifted to the immutable `cosmos-v1.5.0` release archive.

**Agreement:** This discipline must continue in 1.7 and beyond. When the next version intentionally changes frozen paths:
- Freeze the prior version's archive as the regression authority.
- Let the live tree drift.
- Report drift (enumerate changed paths), do not block on it.
- Never achieve a "passing" freeze check by ignoring committed later-version changes.

A future agent must not revert the drift reporter to a hard assertion without explicit owner approval and a recorded justification in this file.

---

## Agreement 6 — 1.6 is tagged as preview, not certified baseline

As of closeout, only `cosmos-v1.5.0` exists as a git tag. 1.6 has not been tagged.

**Agreement:**
- An immutable tag `cosmos-v1.6.0-preview` should be created at commit `81596bb` to preserve the exact closeout state as a rollback reference point.
- 1.6 does **not** replace 1.5 as the certified public baseline until the GA conditions (Agreement 1) are met.
- Bug fixes during the preview period accumulate on `main` as new commits. They do not amend the preview tag.
- When GA is reached, tag the GA commit as `cosmos-v1.6.0` (certified), create `tools/verify_cosmos16_release_archive.py`, update `docs/VERSIONING.md` to declare 1.6 the certified public baseline, and define the 1.6 frozen-core boundary.

Until then, `docs/VERSIONING.md` continues to state that 1.5 is the certified public baseline.

---

## Agreement 7 — What remains is empirical, not architectural

Cosmos 1.6 is architecturally complete. All 7 workstreams (40+ tasks) are done. All evidence docs exist. All CI workflows pass. The security review cleared all critical/high findings.

**Agreement:** The next phase is bug fixes and improvements discovered through real-world usage of the Developer Preview. These are empirical corrections — they do not reopen architectural decisions unless they meet the evidence-before-version rule in `docs/VERSIONING.md` (repeated evidence from real operation, a clearly described limitation, proof that the proposed change addresses it, regression analysis against the baseline, and explicit owner approval).

Do not pre-emptively change the architecture because a limitation can be imagined. If real workloads do not justify a change, leave the architecture alone.

---

## Ratification

These agreements were recorded on 2026-09-06 at Cosmos 1.6 closeout. They reflect decisions made during Workstream 7 (P7.04–P7.06) and the post-closeout review.

Any change to these agreements requires:
1. An explicit owner decision.
2. A recorded justification in this file (not just a silent edit).
3. A version-dated amendment section below.

**No amendments recorded.**
