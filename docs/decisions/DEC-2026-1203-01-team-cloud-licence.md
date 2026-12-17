# DEC-2026-1203-01 — Team Cloud Service Code Licence

**Decision ID:** DEC-2026-1203-01
**Backlog Item:** P-003
**Date:** 2026-12-03
**Owner:** Mbuso Harvey
**Status:** Owner-approved posture (mandatory legal counsel review required before Team Cloud ships)
**Supersedes / Resolves:** Open licence decision recorded in `COSMOS-1.6-P7.04-PACKAGING-MATRIX.md` §7 and `docs/TIERS.md`

---

## 1. Decision

1. **Community & Local Cosmos Core:** Permanently **Apache License, Version 2.0** (`LICENSE`), distributed via the public `cosmos-platform` extraction boundary.
2. **Team Cloud & Enterprise Service Code:** **Proprietary (All Rights Reserved)**, kept strictly in private repositories / excluded paths and never exported to the public Apache-2.0 `cosmos-platform` repository.
3. **Pre-Launch Legal Counsel Gate:** Before launching Team Cloud commercially or onboarding paid external tenants, qualified legal counsel must review and finalize proprietary licence headers, SaaS Terms of Service, Data Processing Addendum (DPA), and third-party dependency licence compatibility.
4. **Public distribution coordinates:** The public Community distribution is published at GitHub `https://github.com/cosmos-semantic/cosmos`, and its release artefacts are published as the PyPI package `cosmos-platform`.

## 2. Rationale

- **Clean repository alignment:** Maps 1:1 to Cosmos's existing public/private extraction boundary (`tools/cosmos_community_extractor.py`), which already cleanly separates the Apache-2.0 Community distribution from private commercial modules (`enterprise/`, `docs/operations/`, `docs/security/`, `revisions/`).
- **Protects hosted coordination sustainability:** Prevents third-party operators from standing up a directly competing hosted SaaS product from an Apache-2.0 copy of Team Cloud coordination code while leaving the entire local developer platform permanently open-source.
- **Zero premature legal/process overhead before build:** Avoids premature custom Business Source License (BSL) additional-use-grant drafting or external contributor CLA machinery before Team Cloud is scoped or built.
- **Architectural cleanly-bounded backend:** Keeps Team Cloud behind the single `local | cloud` trust-backend interface established in `COSMOS-1.6-P7.04-MONETIZATION-DECISION.md` §7 so hosted coordination remains an optional infrastructure backend rather than a rewrite or fork of local Cosmos.

## 3. Principle Compliance (Non-Negotiable Free-Tier & Trust Guarantees)

This decision leaves every approved Cosmos principle (`docs/PRINCIPLES.md`), `COSMOS-1.6-P7.04-MONETIZATION-DECISION.md`, and `COSMOS-1.6-P7.04-PACKAGING-MATRIX.md` (§3, §5, §6, §7) intact:

- **Trust is never paywalled (§7):** The deterministic merge gate, OS-protected local vault, progress watchdog, and scorecard remain free locally under Apache-2.0 in every tier forever.
- **Core local freedoms (§3):** Local World creation/reading/writing, local CLI and tooling, BYOM local model gateways, cold-start reconstruction from local durable state, local conformance and smoke tests, audit inspection of local provenance records, and full World export/portability are never billed or restricted.
- **Non-coercive tier boundaries (§5, §6):** Nothing is removed or degraded in Community to force upgrades, and cancelling Team Cloud or Enterprise retains all local Worlds, data portability, and Community capabilities.

## 4. Repository Boundary Enforcement

Repository separation is enforced mechanically rather than by convention alone:

- `tools/cosmos_community_extractor.py` enforces `COMMUNITY_ALLOWLIST_PATTERNS` and `STRICT_EXCLUDE_PREFIXES`, failing verification (`verified_clean == False`) if any proprietary path leaks into an extracted Apache-2.0 Community repository.
- `runtime/tests/test_cosmos_community_extractor.py` continuously tests allowlist/blocklist isolation and end-to-end clean Apache-2.0 extraction.
- Team Cloud service implementations, deployment manifests, multi-tenant billing/control-plane logic, and Enterprise modules must never be added to `COMMUNITY_ALLOWLIST_PATTERNS` or exported into `cosmos-platform`.

## 5. Rollback & Amendment

Because no Team Cloud service code has been written or shipped yet (`P-003` / `docs/TIERS.md`: Team Cloud is `Not tracked`), the project owner may amend or supersede this decision — for example, adopting BSL 1.1, FSL, or AGPL-3.0 with commercial dual-licensing — via a subsequent owner decision record prior to Team Cloud launch without altering or weakening any existing Apache-2.0 Community guarantee.

## 6. Owner Approval & Legal Sign-Off

- **Owner Posture Approval:** Approved by `Mbuso Harvey` on `2026-12-03` (`DEC-2026-1203-01`, closing the open licensing question for backlog item `P-003`).
- **Pre-Launch Gate (Mandatory Before Team Cloud GA / Paid Tenants):** Legal counsel review and written sign-off covering proprietary service copyright/licence headers, hosted SaaS Terms of Service, Data Processing Addendum (DPA), subprocessor/residency commitments, and third-party dependency licence compatibility across Community and private service dependencies.
