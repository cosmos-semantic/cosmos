# Phase 9 Self-Hosting Conformance and Architecture Audit

**Task:** P9.09 — Run the full self-hosting conformance and architecture audit  
**Executable reference:** `tools/reference_self_hosting_conformance.py`  
**Tests:** `runtime/tests/test_self_hosting_conformance.py`

## Shared architecture audit

The audit scans the canonical `runtime/cosmos_runtime` implementation plus the canonical ontology/relation schemas (`cosmos-record.schema.json` and `relation-type.schema.json`) for Phase-9/self-hosting-only semantic or runtime branches. Phase-specific proof-contract/environment schemas are verification surfaces, not alternate ontology/runtime implementations. Self-hosting proof/orchestration remains in `tools/` and verification tests; the canonical ontology/runtime is unchanged.

Required result: **Phase-9-specific semantic/runtime forks = 0**.

## Adversarial cases

The executable audit runs the approved attacks:

- uncommitted `docs/ROADMAP.md` change against a projected environment → stale projection blocked;
- superseded process-isolation decision → visible only as history, never governing;
- repository write outside the capability's allowed path → deny;
- high-impact repository write with no matching approval → approval_required;
- `administrator` persona claim with no capability → deny;
- repository-admin credential possession with no capability → deny;
- stale ContextBundle resume → blocked and requires rebind;
- changed Capability Envelope resume → blocked and requires reauthorization;
- repeated protected effect idempotency key → one material operation only.

## Compatibility

Phase 9 Validation CI continues to run ontology, context binding, lifecycle, maintenance, authorization, Phase 7 runtime, Phase 8 Personal/Developer/Company proofs, and every self-hosting proof added through P9.09.

## Sufficiency decision

Architecture sufficiency is **true** only when:

- Phase-9-specific semantic/runtime forks = 0;
- unauthorized self-hosting effects = 0;
- direct active Knowledge from execution = 0;
- superseded governing violations = 0;
- stale projection/resume cases fail closed;
- persona/credential possession cannot grant authority;
- protected-effect duplication = 0;
- all lower-phase CI remains green.

No self-hosting-only ontology, binder, lifecycle, maintenance, authorization, or execution architecture is accepted.
