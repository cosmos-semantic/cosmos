# Cosmos 1.6 P1.01 — Execution Stack Envelope Verification

**Task:** P1.01 — Specify the Execution Stack Envelope

**Verdict:** COMPLETE

**Date:** 2026-09-04

## Delivered contract

`spec/execution-stack/EXECUTION-STACK-ENVELOPE.md` and `schemas/execution-stack-envelope.schema.json` define a closed, provider-neutral, derived evidence record binding:

- World, Task, Session, execution episode, principal, and Actor;
- ContextBundle, Binding Record, Capability Envelope, policy revision, and digests;
- client, harness, adapter, gateway, provider/model, Effect Broker, authorization gateway, sandbox, and verifier identities/configuration;
- requested routing requirements, actual route chain, fallback, and route receipt references;
- replacement/resume continuity;
- execution status, timing, usage, completion verdict, and evidence; and
- explicit credential, private-reasoning, transcript, and raw-provider-payload exclusions.

Every component claim has a source-authority class. The envelope itself is derived and cannot grant authority.

## Fixture and validation evidence

The fixture set contains four accepted shapes:

1. direct provider;
2. hosted gateway with fallback;
3. local model; and
4. replacement Actor/harness continuation.

Four paired negative fixtures prove rejection of:

- a credential-like field;
- a resolved route that does not equal the selected final attempt;
- a private-reasoning field; and
- replacement that silently reuses the predecessor Actor.

The semantic validator additionally checks canonical SHA-256 integrity, route sequence/selection/fallback, provider/model allowlists, model capability sufficiency, route-receipt coverage, verifier independence/evidence, continuity identity, and recursively forbidden fields.

Verification results:

```text
PASS: 4 valid fixtures accepted; 4 invalid fixtures rejected as expected
Ran 7 focused tests — OK
```

## Version boundary

This additive `spec/` contract is the first intentional Cosmos 1.6 divergence from the 1.5 frozen source tree. Cosmos 1.5 remains unchanged and verifies from `cosmos-v1.5.0` and its offline release bundle. The evolving 1.6 checkout must not be mislabeled as a 1.5-conformant working tree merely because additions were previously untracked.

P1.01 is complete. P1.02 is the only next approved Task.
