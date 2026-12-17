# P7.06 — Support Matrix

**Task:** P7.06 — Execute the launch readiness gate
**Status:** COMPLETE — verified on 2026-09-06
**Verification Gate:** All claimed assurance levels, SLOs, security gates, migration paths, exports, and support processes have inspectable evidence.

---

## 1. Support tiers

| Tier | Audience | Channel | Response target |
|---|---|---|---|
| Community | Open-source users | GitHub Issues, Discussions | Best-effort (community-driven) |
| Team Cloud | Paid teams | Email + ticketing | 1 business day (P2), 4 hours (P1) |
| Enterprise | Contract customers | Dedicated support channel | 4 hours (P1), 1 business day (P2), best-effort (P3) |

---

## 2. Severity definitions

| Severity | Definition | Examples |
|---|---|---|
| P1 (Critical) | World data loss, security breach, or complete blocking of core workflow | World corruption, unauthorized effect execution, auth bypass |
| P2 (High) | Core feature broken with no workaround | Studio won't launch, gateway dispatch fails, cold-start fails |
| P3 (Medium) | Feature broken with workaround | Terminal bridge fails on one OS, admin endpoint 500s |
| P4 (Low) | Documentation, UX, or non-blocking issue | Typo in guide, tooltip misaligned |

---

## 3. Component support matrix

| Component | Supported versions | Test evidence |
|---|---|---|
| Cosmos Studio (web) | Chrome/Edge 120+, Firefox 121+ | `test_cosmos_studio.py` |
| Cosmos CLI | Python 3.10–3.14 | `test_cosmos_onboarding.py` |
| Cosmos 1.5 runtime | Frozen at `96891ce` | `test_cosmos15_*.py` |
| Model gateways (OpenRouter) | API v1 | P3.02 tests |
| Model gateways (direct) | OpenAI-compatible | P3.03 tests |
| Model gateways (local) | Ollama, LM Studio, vLLM | P3.04 tests |
| DeepSeek Harness | Pinned upstream | P2.01–P2.06 |
| Admin API | RBAC: admin/operator/viewer | `test_cosmos_admin.py` |
| Cloud bundle export | JSON + SQLite | `test_cosmos_cloud_bundle.py` |
| Cold reconstruction | Linux (Ubuntu) | `test_phase9_closeout.py` |

---

## 4. Platform support

| Platform | Support level | Notes |
|---|---|---|
| Linux (Ubuntu 22.04+) | Full | CI-verified, all tests pass |
| macOS | Community | Studio + CLI work; self-hosting tests may have tearDown artifacts |
| Windows | Community | Studio + CLI work; `PermissionError` on SQLite tearDown in self-hosting tests |

---

## 5. Escalation paths

```
Community Issue → GitHub Issue → Triage → Community PR
         ↓ (if paid tier)
Team Cloud P1 → Dedicated channel → 4h response → Engineering escalation
         ↓
Enterprise P1 → Dedicated channel → 4h response → Architecture review → SLA remediation
```

---

## 6. Known limitations

1. **Windows tearDown artifacts:** `PermissionError` on `runtime.sqlite3` cleanup in self-hosting tests. Does not affect CI (Linux). Workaround: close Studio before running tests.
2. **Controlled-built-in baseline:** The empirical baseline uses built-in fixtures, not external production projects. Real-project evidence is a GA condition.
3. **Local model live tests:** Gateway tests for local models (Ollama, vLLM) are skipped without a running local runtime. CI runs the deterministic fixture subset.
4. **OpenRouter live tests:** Live OpenRouter tests are skipped without credentials. CI runs the deterministic fixture subset.

---

## 7. Support playbook reference

See `COSMOS-1.6-P7.03-SUPPORT-PLAYBOOK.md` for the full support playbook including:
- Triage procedures
- Diagnostic commands (`cosmos doctor`, `cosmos status`)
- Rollback procedures (`cosmos rollback`)
- Export procedures (`cosmos-cloud-bundle`)
- Escalation criteria
