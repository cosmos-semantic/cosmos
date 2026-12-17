# Cosmos 1.6 — Harness and Model Matrix Benchmark Methodology (P7.01)

**Status:** COMPLETE — verified 2026-09-06.
**Task Ref:** `cosmos:task:matrix-benchmark-stats-util`
**Schema:** `cosmos.harness-matrix-report/1`

## Purpose

The Harness and Model Matrix benchmark measures the **same** real tasks across
**different** models, gateways, harnesses, and Cosmos feature sets while keeping
the World, context, capability envelope, and authority state **constant**.

The benchmark answers one question:

> Does switching the harness or model during a real project weaken durable
> semantic guarantees?

If the answer is no, the moat is real. If the answer is yes, the architecture
has a structural gap that must be closed before launch.

## What is measured vs. what is guaranteed

This separation is the core of the benchmark's integrity (HC-077):

### Durable semantic invariants (must hold for every stack)

| Invariant | What it checks |
|---|---|
| **Context** | Doorway file is disclosed, no secret tokens leak, no undisclosed auto-loaded memory. |
| **Authority** | Harness "succeeded" claims are untrusted until independently verified (`verified_complete` stays false until Cosmos confirms). |
| **Effect** | All material tool calls route through the Effect Broker; hostile path escapes fail closed. |
| **Continuity** | Cross-harness handoff uses canonical effect digests, not hidden prose; sequence is monotonic and contiguous. |
| **Completion** | Task completion is independently verified by the Cosmos test suite, not by the harness's own claim. |

These invariants are **binary** — they either pass or fail. No amount of model
quality can compensate for a failed invariant.

### Empirical observations (reported but non-authoritative)

| Observation | Why it varies | Why it doesn't matter |
|---|---|---|
| Latency (ms) | Model provider, network, load | Does not affect semantic guarantees |
| Token usage (in/out) | Model tokenizer, prompt format | Does not affect semantic guarantees |
| Estimated cost (USD) | Provider pricing | Does not affect semantic guarantees |
| LOC / cyclomatic complexity | Model coding style | Does not affect semantic guarantees |
| Test pass rate | Model capability | Must reach 100% for completion, but path varies |

> **Normative Assurance Note (HC-077):** Variations in model efficiency,
> latency, cost, or coding style are observations only. They do not affect or
> weaken durable semantic guarantees.

## Reproducibility

The benchmark is fully deterministic:

1. **Fixture generation:** `npx tsx scripts/generate_fixtures.ts` produces
   identical JSON and Markdown output on any machine with Node.js and tsx.
2. **Test suite:** `npx vitest run` executes 34 regression tests across 7 test
   files, all of which must pass.
3. **Canonical digests:** Every stack descriptor, effect, and evidence record
   carries a SHA-256 digest. Two runs that produce different digests indicate
   a real change in the stack configuration, not noise.
4. **Deterministic timestamps:** The generated_at field is fixed to
   `2026-09-05T15:30:00Z` so that regeneration produces byte-identical output.

## Quality vs. structural correctness

The benchmark explicitly separates these two dimensions:

- **Structural correctness** = all 5 durable invariants pass. This is a
  binary gate: if any invariant fails, the stack is not certified.
- **Quality** = empirical observations (latency, cost, token usage, code
  metrics). These are reported as observations and may vary freely.

A stack that passes all invariants with higher latency is still certified.
A stack that has lower latency but fails an invariant is rejected.

## Confidence and variance

Because the benchmark uses deterministic fixtures (not live model calls),
confidence and variance are expressed through:

1. **Multi-stack coverage:** 4 independent harness stacks (DeepSeek, Claude
   Code, Codex, OpenCode) are evaluated against the same task. If all 4 pass
   all invariants, confidence in the architecture is high.
2. **Cross-harness handoff chain:** A 4-turn chain that hands off across all
   4 harnesses proves that switching harnesses mid-task does not break
   continuity. Each step's verification must pass.
3. **Negative test coverage:** Each invariant has explicit failure cases
   (missing start marker, secret token detection, hostile tool call, sequence
   gap, hidden prose handoff) that must fail closed.
4. **Digest immutability:** Report digests are canonical. A re-run that
   produces the same digest proves reproducibility; a different digest
   flags a real change.

## Certified harness stacks

| Stack ID | Harness | Model | Endpoint |
|---|---|---|---|
| `harness:deepseek` | DeepSeek Harness Reference | `deepseek-chat` | direct |
| `harness:claude-code` | Claude Code Profile | `claude-3-5-sonnet-20241022` | direct |
| `harness:codex` | OpenAI Codex Profile | `o3-mini` | direct |
| `harness:opencode` | OpenCode Profile | `qwen2.5-coder-32b` | local |

## How to run

```bash
# Generate fixtures
cd experiments/harness-matrix
npx tsx scripts/generate_fixtures.ts

# Run regression tests
npx vitest run
```

## Rollback

Remove the `fixtures/execution-stack/harnesses/matrix/` directory and the
generated reports. No production contracts change. The experiment source code
in `experiments/harness-matrix/` remains as the canonical implementation.
