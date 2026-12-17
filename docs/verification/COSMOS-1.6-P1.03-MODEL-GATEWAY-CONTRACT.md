# Cosmos 1.6 P1.03 — Model-Gateway Contract Verification

**Task:** P1.03 — Specify the Model-Gateway Contract

**Verdict:** COMPLETE

**Date:** 2026-09-04

`spec/execution-stack/MODEL-GATEWAY-CONTRACT.md` defines the provider-neutral ownership boundary and normalized operations for discovery, resolution, dispatch, streaming, cancellation, errors, usage, failover, and immutable route evidence.

The executable contract package includes:

- a closed `cosmos.model-route-receipt/1` JSON Schema;
- deterministic receipt generation and canonical SHA-256 digests;
- semantic validation for route-policy matching, gateway identity, privacy/residency/retention/training constraints, fallback lineage and eligibility, terminal-state evidence, timestamps, budget, and currency;
- recursive rejection of credential, prompt, raw payload, header/body, and private-reasoning fields;
- four valid route shapes: direct provider success, hosted-gateway fallback, enterprise-gateway failure, and local-model success with an explicitly unknown revision;
- nine tamper or policy-violation fixtures; and
- the complete MG-N01–MG-N20 negative-case inventory for later shared conformance serialization.

Focused verification:

```text
PASS: 4 valid fixtures accepted; 9 invalid fixtures rejected as expected
Ran 8 focused tests — OK
```

The immutable Cosmos 1.5 archive verifier also passes, proving this additive specification did not alter the preserved rollback baseline.

P1.03 is complete. P1.04 is the only next approved Task.
