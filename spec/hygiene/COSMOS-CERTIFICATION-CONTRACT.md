# Cosmos Certification Contract (`cosmos.certification/1`)

**Status:** RATIFIED  
**Contract URI:** `cosmos.certification/1`  
**Applicability:** Cosmos World model, runtime components, and continuous hygiene verification.  
**Governing Invariants:** Principle I-06 (provenance), Principle I-07 (no silent drift), Principle I-12 (derived views are not authority).

---

## 1. Purpose & Core Philosophy

A **Certification** is a durable, tamper-evident attestation that a specific component, subsystem, or capability in a Cosmos World currently satisfies its governing requirements, passes its verification battery, and is free of known regressions.

### Invariant Rules

1. **Evidence Precedes Certification:** A certificate must never be minted merely because an implementation agent claimed completion (`agent.finished == true`). Concrete verification evidence (test run output, audit receipt, SHA-256 digest) is strictly mandatory.
2. **Deterministic Invalidation:** Certifications do not represent eternal truth. When any source file, upstream AST dependency, or governing requirement document changes, the affected certificate becomes **`STALE`** automatically.
3. **Derived View Guardrail (I-12):** A certificate is a verification receipt, not an authority license. Possession of a valid certificate does not permit bypassing the `AuthorizationGateway` or the runtime effect boundary.
4. **Honest Uncertainty:** If verification cannot be confirmed or dependencies cannot be evaluated, the system reports `UNCERTAIN` or `STALE`, never a manufactured clean pass.

---

## 2. Certification Lifecycle State Machine

```
              ┌────────────────────────┐
              │                        │
              │  [ Verification Pass ] │
              │                        ▼
       ┌──────────────┐         ┌──────────────┐
       │              │         │              │
       │    STALE     │───────> │    VALID     │
       │              │         │              │
       └──────────────┘         └──────────────┘
              ▲                        │
              │                        │ [ Code / Dependency /
              │                        │   Plan Mutation ]
              │                        ▼
              │                 ┌──────────────┐
              └─────────────────│    STALE     │
                                └──────────────┘
                                       │
                                       │ [ Security / Policy Violation ]
                                       ▼
                                ┌──────────────┐
                                │   REVOKED    │
                                └──────────────┘
```

### State Definitions

- **`VALID`**: The component has passed all required verification checks against the exact current commit and tree digest, and all tracked dependencies remain unmodified.
- **`STALE`**: One or more tracked files, upstream AST dependencies, or governing requirement documents have changed since the certificate was issued. Re-verification is required.
- **`REVOKED`**: The certificate was invalidated due to a confirmed security vulnerability, policy violation, or breaking regression. Cannot transition to `VALID` without addressing the root cause.

---

## 3. Normative Schema (`cosmos.certification/1`)

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "CosmosCertification",
  "type": "object",
  "required": [
    "schema",
    "certificate_id",
    "component_ref",
    "state",
    "certified_at",
    "certified_commit",
    "certified_tree_digest",
    "dependencies",
    "evidence_refs",
    "verifier",
    "certificate_digest"
  ],
  "properties": {
    "schema": { "type": "string", "enum": ["cosmos.certification/1"] },
    "certificate_id": { "type": "string", "pattern": "^cert:[a-zA-Z0-9._:-]+$" },
    "component_ref": { "type": "string" },
    "state": { "type": "string", "enum": ["VALID", "STALE", "REVOKED"] },
    "certified_at": { "type": "string", "format": "date-time" },
    "certified_commit": { "type": "string" },
    "certified_tree_digest": { "type": "string", "pattern": "^sha256:[a-f0-9]{64}$" },
    "dependencies": {
      "type": "array",
      "items": { "type": "string" }
    },
    "evidence_refs": {
      "type": "array",
      "items": { "type": "string" }
    },
    "verifier": { "type": "string" },
    "stale_reason": { "type": ["string", "null"] },
    "certificate_digest": { "type": "string", "pattern": "^sha256:[a-f0-9]{64}$" }
  }
}
```

---

## 4. Ledger and Persistence

1. Certifications are stored in `.cosmos/certifications/ledger.jsonl`.
2. Every certification entry is append-only and cryptographically hash-chained (linking to the previous entry digest), mirroring the tamper-evident effect log architecture.
3. The World graph reflects the current state of each component's active certificate as a `cosmos:certification:*` entity.
