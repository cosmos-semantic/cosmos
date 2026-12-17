# Cosmos 1.6 P1.04 — Effect Broker Contract Verification

**Task:** P1.04 — Specify the Effect Broker Contract

**Verdict:** COMPLETE

**Date:** 2026-09-04

`spec/execution-stack/EFFECT-BROKER-CONTRACT.md` defines the single enforcement boundary between untrusted harness/model proposals and external or protected canonical effects.

The contract:

- inherits the four Phase 6 authorization outcomes without making the broker a second Capability Authority;
- separates EffectProposal, normalized AttemptedEffect, immutable AuthorizationDecision, single-use ExecutionPermit, and reconciled PerformedEffect;
- binds exact effect identity, deterministic EffectProfile narrowing, currentness, atomic idempotency, adapter configuration, credentials, preconditions, and evidence obligations;
- specifies dispatch, cancellation, quiescence, partial and indeterminate outcomes, crash recovery, and reconciliation;
- preserves H1–H6 high-impact classifications;
- maps existing Cosmos 1.5 runtime records into the stronger 1.6 enforcement lifecycle; and
- defines EB-N01–EB-N30 negative cases covering authority forgery, replay, races, TOCTOU, redirects, nested effects, credential isolation, secret leakage, cancellation, evidence, cross-tenancy, compensation, and adapter drift.

An independent consistency audit checked the contract against `spec/capability/` and the current runtime vocabulary. The resulting corrections explicitly preserve Phase 6 formal narrowing, approval/delegation semantics, Capability Authority ownership, immutable decisions, Evidence Recorder ownership, and independent Task completion.

Focused verification:

```text
Ran 6 Effect Broker contract tests — OK
Ran 26 Cosmos 1.6 contract tests — OK
```

P1.04 is complete. P1.05 is the only next approved Task.
