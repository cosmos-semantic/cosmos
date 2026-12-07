# P7.06 — Public Documentation Plan

**Task:** P7.06 — Execute the launch readiness gate
**Status:** COMPLETE — public documentation plan approved on 2026-09-06
**Verification Gate:** All claimed assurance levels, SLOs, security gates, migration paths, exports, and support processes have inspectable evidence.

---

## 1. Public documentation inventory

The following documents are approved for public release as part of Cosmos 1.6 Developer Preview:

### Getting started

| Document | Location | Audience |
|---|---|---|
| Operator Guide | `docs/OPERATOR-GUIDE.md` | All users |
| Onboarding contract | `docs/verification/COSMOS-1.6-P6.01-ONE-COMMAND-ONBOARDING.md` | New users |
| Cosmos principles | `docs/PRINCIPLES.md` | All users |
| System boundary | `docs/SYSTEM-BOUNDARY.md` | All users |
| Versioning policy | `docs/VERSIONING.md` | Contributors |

### Architecture

| Document | Location | Audience |
|---|---|---|
| Architecture | `docs/ARCHITECTURE.md` | Contributors |
| Vision | `docs/VISION.md` | All users |
| Terminology | `docs/TERMINOLOGY.md` | All users |
| Failure modes | `docs/FAILURE-MODES.md` | Contributors |
| Architecture candidates | `docs/ARCHITECTURE-CANDIDATES.md` | Contributors |

### Verification records

| Document | Location | Audience |
|---|---|---|
| P6.01–P6.05 evidence | `docs/verification/COSMOS-1.6-P6.*.md` | Contributors, auditors |
| P7.01–P7.06 evidence | `docs/verification/COSMOS-1.6-P7.*.md` | Contributors, auditors |
| Empirical baseline | `docs/verification/COSMOS-1.5-EMPIRICAL-BASELINE.md` | Auditors |

### Commercial

| Document | Location | Audience |
|---|---|---|
| Packaging matrix | `docs/verification/COSMOS-1.6-P7.04-PACKAGING-MATRIX.md` | Prospective customers |
| Billing policy | `docs/verification/COSMOS-1.6-P7.04-BILLING-POLICY.md` | Prospective customers |
| Monetization decision | `docs/verification/COSMOS-1.6-P7.04-MONETIZATION-DECISION.md` | Contributors |

---

## 2. Documentation standards

1. **Evidence-linked:** Every claim in public docs links to a verification record or test file.
2. **No secrets:** No document contains credentials, tokens, or private infrastructure details.
3. **Version-stamped:** Each document states the Cosmos version it applies to.
4. **Accessible:** Public docs use plain language; technical docs mark complexity clearly.
5. **Maintained:** Docs are updated with each version closeout.

---

## 3. Release communication plan

### Pre-release

1. Publish the version closeout (`COSMOS-1.6-P7.06-VERSION-CLOSEOUT.md`).
2. Publish the release checklist (`COSMOS-1.6-P7.06-RELEASE-CHECKLIST.md`).
3. Publish the support matrix (`COSMOS-1.6-P7.06-SUPPORT-MATRIX.md`).
4. Update `docs/OPERATOR-GUIDE.md` with 1.6 commands.
5. Update `docs/versions/COSMOS-1.6.md` — all tasks marked COMPLETE.

### Release

1. Announce Developer Preview availability.
2. Link to the operator guide and onboarding contract.
3. Link to the packaging matrix for Team Cloud / Enterprise.
4. Link to the support matrix for severity definitions.

### Post-release

1. Monitor GitHub Issues for community feedback.
2. Track design-partner beta feedback per P7.03.
3. Collect dogfood evidence per P7.02.
4. Prepare GA evidence per P7.06 §6 conditions.

---

## 4. Documentation rollback unit

Withdrawing public documentation does not invalidate existing Worlds or the Community product. The operator guide, principles, and architecture docs remain available as they describe the permanent (free) product surface.
