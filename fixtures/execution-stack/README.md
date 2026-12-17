# Cosmos Execution Stack Conformance Fixtures

These fixtures are portable, provider-neutral executable cases for `cosmos.execution-stack-conformance/1`.

Each case declares:

- its positive or adversarial polarity;
- coverage of harness, gateway, routing, effect, continuity, and verification dimensions;
- repository-relative references to a valid Execution Stack Envelope and one or more Model Route Receipts;
- deterministic harness/continuity, authority, idempotency, permit, adapter, and evidence inputs; and
- the exact decision, terminal state, error codes, dispatch count, completion status, and preserved invariants expected from evaluation.

The format intentionally stores governed inputs and observable expectations, not model reasoning, prompts, raw provider payloads, credentials, or secrets. Negative cases pass conformance only when the hostile or invalid behavior is rejected exactly as declared.

Run all initial cases from the repository root:

```powershell
py -3.12 tools/run_execution_stack_conformance.py
```

The runner first validates the closed JSON Schema, then validates every referenced envelope and route receipt using their own contract validators, evaluates the synthetic Effect Broker lifecycle, and compares the actual result with the declared expectation.

New adapters and integration profiles should add cases without changing existing fixtures. A component may claim support for a case only when the exact pinned component/configuration passes it. Product-level certification additionally requires the release gates in `docs/RELEASE-ASSURANCE.md`.
