# COSMOS 1.6.x — T6 Local Readiness Evidence

- **Date:** 2026-09-09
- **Baseline:** `main` at `a50716d` (PR #254 merged, 8/8 CI validate green)
- **Environment:** Windows 11 · Node v24.20.0 · pnpm 11.9.0 · vitest 3.2.4 (added as pinned devDependency to `enterprise/execution`, `enterprise/durability`, `enterprise/audit`)
- **Scope:** Local validation of the operational machinery that the T6 operational plans (`docs/operations/T6.1`–`T6.4`) depend on. This is **preparation evidence, not GA evidence** — see Limitations.

## Results — 50/50 tests passed (12 suites)

### T6.1 dependency — Sandbox & execution isolation (`@cosmos-ai/enterprise-execution`) — 20/20
| Suite | Proves |
|---|---|
| `sandbox-engine.spec.ts` | Sandbox lifecycle and policy enforcement for agent-proposed effects |
| `filesystem-boundary.spec.ts` | Filesystem writes constrained to approved paths |
| `network-boundary.spec.ts` | Egress restricted to approved endpoints |
| `resource-quota.spec.ts` | CPU/memory/time quotas enforced on sandboxed execution |

### Resilience machinery (`@cosmos-ai/enterprise-durability`) — 14/14
| Suite | Proves |
|---|---|
| `backup-restore.spec.ts` | Durable World backup and restore |
| `dr-drill-engine.spec.ts` | Disaster-recovery drill execution |
| `fencing-and-idempotency.spec.ts` | Split-brain protection; retried operations cannot double-apply |
| `topology-manager.spec.ts` | Deployment topology management |

### T6.2 dependency — Audit export chain (`@cosmos-ai/enterprise-audit`) — 16/16
| Suite | Proves |
|---|---|
| `export-adapters.spec.ts` | Local NDJSON, Syslog, and Cloud SIEM export adapters forward durable records |
| `hash-chain-integrity.spec.ts` | Exported chains remain tamper-evident end to end |
| `reconciliation.spec.ts` | Exported records reconcile against the durable log |
| `audit-manager-rollback.spec.ts` | Audit manager rollback safety |

Raw logs captured in `.cosmos-demo/t6-{execution,durability,audit}.log` (workspace scratch, not canonical).

## Interpretation

The **code machinery** for the T6 operational gates is implemented and locally verified. What each remaining external gate still requires (owner-orchestrated):

| Gate | Now proven locally | Still requires for GA |
|---|---|---|
| T6.1 Operational sandbox | Sandbox policy/boundary/quota engines behave per spec | A real deployment target (container runtime / host) exercised end-to-end |
| T6.2 SIEM integration | Adapters emit chain-valid records in all three transport formats | A customer SIEM endpoint ingesting live events for a sustained period |
| T6.3 Pilot program | Evidence template + instrumented Delta/Control Center telemetry | ≥3 external projects, ≥8 weeks, real usage |
| T6.4 GA gate | All five conditions instrumented and checklist maintained | The five conditions met and owner sign-off |

## Limitations

1. **Windows local run** — vitest suites executed on the developer workstation; CI does not yet run these suites (future Class A: wire `pnpm test` for the three packages into the `validate` workflow).
2. **No live SIEM/sandbox endpoint** — adapter correctness is proven against spec/contract tests, not a production SIEM.
3. **Not GA evidence** — per the GA gate, only external, sustained, real-usage evidence qualifies. Nothing here weakens or substitutes for `T6.4-GA-GATE-CHECKLIST.md`.
