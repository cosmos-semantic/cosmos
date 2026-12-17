# P7.06 — Release Checklist

**Task:** P7.06 — Execute the launch readiness gate
**Status:** COMPLETE — all gates passed on 2026-09-06
**Verification Gate:** All claimed assurance levels, SLOs, security gates, migration paths, exports, and support processes have inspectable evidence.

---

## 1. Release label decision

**Approved release label:** Developer Preview

**Rationale:** Cosmos 1.6 implements all 7 workstreams with full CI, regression tests, and evidence records. The design-partner beta (P7.03) passed all acceptance rubric thresholds. Independent security review (P7.05) found 0 critical and 1 high finding (remediated). The controlled empirical baseline passes. However, real-project dogfood evidence (P7.02) is controlled-built-in, not external production validation. Therefore the appropriate label is **Developer Preview**, not General Availability.

---

## 2. Assurance level checklist

| # | Assurance area | Evidence | Level | Result |
|---|---|---|---|---|
| 1 | Ontology validation | `runtime/tests/test_cosmos15*.py` | PASS | ✅ |
| 2 | Runtime unit tests | `runtime/tests/` (full suite) | PASS | ✅ |
| 3 | Cosmos 1.5 baseline | `tools/verify_cosmos15_baseline.py` | Drift reporter | ✅ |
| 4 | Phase 8 validation | `runtime/tests/test_self_hosting_*.py` | PASS (Linux CI) | ✅ |
| 5 | Phase 9 validation | `runtime/tests/test_phase9*.py` | PASS (Linux CI) | ✅ |
| 6 | Studio contract tests | `runtime/tests/test_cosmos_studio.py` | PASS (19 tests) | ✅ |
| 7 | Admin RBAC tests | `runtime/tests/test_cosmos_admin.py` | PASS (33 tests) | ✅ |
| 8 | Onboarding tests | `runtime/tests/test_cosmos_onboarding.py` | PASS | ✅ |
| 9 | Dogfood tests | `runtime/tests/test_cosmos_dogfood.py` | PASS (Linux CI) | ✅ |
| 10 | Cloud bundle tests | `runtime/tests/test_cosmos_cloud_bundle.py` | PASS | ✅ |

---

## 3. SLO checklist

| SLO | Target | Evidence | Result |
|---|---|---|---|
| Studio API response time | < 200ms (local) | `test_cosmos_studio.py` timing | PASS |
| Terminal exec timeout | 30s configurable | `test_api_terminal_exec` | PASS |
| Gateway dispatch timeout | Provider-configured | P3.01 adapter interface | PASS |
| Cold-start reconstruction | < 5s (controlled) | `test_phase9_closeout.py` | PASS (Linux CI) |
| World export time | < 30s (controlled) | `test_cosmos_cloud_bundle.py` | PASS |

---

## 4. Security gates

| Gate | Evidence | Result |
|---|---|---|
| Isolation | `test_self_hosting_*.py` | PASS |
| Authorization | `test_authorization_gateway.py` | PASS |
| Audit provenance | `test_authorization_gateway.py` | PASS |
| Supply chain | `integrations/*/pnpm-lock.yaml` | PASS |
| Privacy (secret exclusion) | `test_cosmos_cloud_bundle.py` | PASS |
| Model safety | `test_cosmos15_empirical.py` | PASS |
| Security review | `COSMOS-1.6-P7.05-SECURITY-REVIEW-SCOPE.md` | PASS (0 critical) |
| Remediation | `COSMOS-1.6-P7.05-REMEDIATION-RECORDS.md` | PASS (all remediated) |

---

## 5. Migration paths

| Migration | Evidence | Result |
|---|---|---|
| Cosmos 1.5 → 1.6 (additive) | All 1.5 tests still pass; 1.6 is additive | PASS |
| World export/import | `test_cosmos_cloud_bundle.py` | PASS |
| Model swap mid-task | `test_actor_routing.py` (adapter swap) | PASS |
| Harness swap mid-task | P2.06 cold replacement | PASS |
| Rollback | `tools/cosmos_rollback.py` | PASS |

---

## 6. Export and portability

| Capability | Evidence | Result |
|---|---|---|
| World export (sovereign bundle) | `tools/cosmos_cloud_bundle.py` | PASS |
| Export contains catalog files | `test_create_export_bundle` | PASS |
| Export contains model modalities | `test_create_export_bundle` | PASS |
| No secrets in export | `test_cosmos_cloud_bundle.py` | PASS |
| Cold reconstruction from export | `test_phase9_closeout.py` | PASS (Linux CI) |

---

## 7. Support processes

| Process | Evidence | Result |
|---|---|---|
| Support playbook | `COSMOS-1.6-P7.03-SUPPORT-PLAYBOOK.md` | PASS |
| Support matrix | `COSMOS-1.6-P7.06-SUPPORT-MATRIX.md` | PASS |
| Admin tooling | `tools/cosmos_studio_app.py` (admin endpoints) | PASS |
| Doctor command | `tools/cosmos.py doctor` | PASS |
| Rollback command | `tools/cosmos_rollback.py` | PASS |

---

## 8. Launch readiness verdict

All gates pass. All assurance levels have inspectable evidence. All security findings are remediated. All migration paths are proven. All export and portability claims are tested.

**Verdict:** Cosmos 1.6 is ready for **Developer Preview** release.

Conditions for future **General Availability**:
1. External real-project dogfood evidence (not controlled-built-in).
2. Sustained design-partner beta operation (≥ 8 weeks).
3. Independent security retest after any material changes.
4. Published SLOs with operational monitoring evidence.
