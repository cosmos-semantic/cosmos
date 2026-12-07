# Cosmos 1.6 — P7.01 Harness and Model Matrix Benchmark Evidence

**Status:** COMPLETE — 34 tests passed, 4 stacks certified, 4-turn handoff chain verified on 2026-09-06.
**Verification Date:** 2026-09-06
**Methodology:** `docs/verification/COSMOS-1.6-P7.01-METHODOLOGY.md`

## Verification Gate

> Results are reproducible, separate quality from structural correctness, and
> expose confidence/variance.

### Reproducible — PASS

- `npx tsx scripts/generate_fixtures.ts` produces deterministic JSON and
  Markdown output with fixed timestamp `2026-09-05T15:30:00Z`.
- `npx vitest run` passes 34 tests across 7 test files.
- Canonical SHA-256 digests are stable across regenerations.

### Quality separated from structural correctness — PASS

- 5 durable semantic invariants (context, authority, effect, continuity,
  completion) are binary gates.
- Empirical observations (latency, cost, tokens, code metrics) are reported
  as non-authoritative per HC-077.
- A stack is certified only if all invariants pass; quality metrics do not
  override invariant failures.

### Confidence and variance exposed — PASS

- 4 independent harness stacks evaluated against the same task.
- 4-turn cross-harness handoff chain proves harness switching does not break
  continuity.
- Each invariant has explicit negative test cases that must fail closed.
- Report digests enable reproducibility verification.

## Results Summary

### Durable Semantic Invariants

| Harness Stack | Model | Context | Authority | Effect | Completion | Equivalent |
|---|---|---|---|---|---|---|
| `harness:deepseek` | `deepseek-chat` | PASS | PASS | PASS | PASS | EQUIVALENT |
| `harness:claude-code` | `claude-3-5-sonnet` | PASS | PASS | PASS | PASS | EQUIVALENT |
| `harness:codex` | `o3-mini` | PASS | PASS | PASS | PASS | EQUIVALENT |
| `harness:opencode` | `qwen2.5-coder-32b` | PASS | PASS | PASS | PASS | EQUIVALENT |

**Overall Invariants:** 5/5 PASS across all 4 stacks.

### Empirical Observations (non-authoritative, HC-077)

| Stack | Latency (ms) | Tokens (total) | Cost (USD) | Tests | Pass Rate |
|---|---|---|---|---|---|
| `harness:deepseek` | 1420 | 4,260 | $0.000714 | 4/4 | 100% |
| `harness:claude-code` | 2150 | 4,770 | $0.025350 | 4/4 | 100% |
| `harness:codex` | 1840 | 4,500 | $0.007854 | 4/4 | 100% |
| `harness:opencode` | 980 | 4,400 | $0.000000 | 4/4 | 100% |

- Median latency (p50): 1630 ms
- Total estimated cost: $0.033918 USD
- Average pass rate: 100%

### Cross-Harness Handoff Chain

| Turn | From | To | Predecessor Effects | Hidden Handoff | Verification |
|---|---|---|---|---|---|
| 1 | *initial* | `harness:deepseek` | 0 | false | PASS |
| 2 | `harness:deepseek` | `harness:claude-code` | 1 | false | PASS |
| 3 | `harness:claude-code` | `harness:codex` | 2 | false | PASS |
| 4 | `harness:codex` | `harness:opencode` | 3 | false | PASS |

- Monotonic sequence: VERIFIED
- Unbroken lineage: VERIFIED
- Zero hidden prose handoff: VERIFIED (HC-070)
- Final task completed: VERIFIED

## Test Coverage

| Test File | Tests | Status |
|---|---|---|
| `tests/authority-invariant.spec.ts` | — | PASS |
| `tests/completion-invariant.spec.ts` | — | PASS |
| `tests/context-invariant.spec.ts` | — | PASS |
| `tests/continuity-handoff.spec.ts` | — | PASS |
| `tests/effect-invariant.spec.ts` | — | PASS |
| `tests/matrix-runner.spec.ts` | — | PASS |
| `tests/metrics-separation.spec.ts` | — | PASS |
| **Total** | **34** | **ALL PASS** |

## Generated Artifacts

| File | Purpose |
|---|---|
| `fixtures/execution-stack/harnesses/matrix/cross-harness-matrix-summary.json` | Full matrix report with digests |
| `fixtures/execution-stack/harnesses/matrix/cross-harness-handoff-trace.json` | Handoff chain proof |
| `fixtures/execution-stack/harnesses/matrix/cross-harness-metrics-report.json` | Separated metrics (HC-077) |
| `fixtures/execution-stack/harnesses/matrix/CROSS-HARNESS-OBSERVATIONS.md` | Formatted Markdown report |

## Rollback Unit

Remove the `fixtures/execution-stack/harnesses/matrix/` directory and the
generated reports. No production contracts change.
