# Cosmos 1.6 P1.05 — Conformance Fixture Format Verification

**Task:** P1.05 — Build the conformance fixture format

**Verdict:** COMPLETE

**Date:** 2026-09-04

`schemas/execution-stack-conformance.schema.json` defines a closed, provider-neutral portable case format covering all six required dimensions: harness, gateway, routing, effect, continuity, and verification.

The conformance runner:

- validates each case against the format schema;
- resolves repository-relative references without permitting path escape;
- validates referenced Execution Stack Envelopes and Model Route Receipts through their own semantic validators;
- deterministically evaluates harness ordering/quiescence, visible continuity, Phase 6 authorization, currentness, idempotency, single-use permits, exact-effect reconciliation, evidence, and verifier independence; and
- compares the observed decision, terminal state, error codes, adapter dispatch count, verified-completion state, and preserved invariants with the fixture's declared expectation.

The initial suite contains one positive exact-effect case and three adversarial cases proving that prompt-claimed authority, permit replay, and partial tool-call input produce zero adapter dispatches.

Verification:

```text
PASS: 4 conformance cases matched expectations (1 positive, 3 negative)
Ran 8 conformance-format tests — OK
Ran 34 Cosmos 1.6 contract tests — OK
```

The immutable Cosmos 1.5 archive verifier remains passing. Workstream 1 is complete. P2.01 is the only next approved Task.
