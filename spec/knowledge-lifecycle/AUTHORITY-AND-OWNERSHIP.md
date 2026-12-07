# Cosmos Knowledge Authority and Ownership

**Task:** P4.04  
**Status:** Normative Phase 4 lifecycle contract

## Purpose

This contract answers:

> Who is semantically allowed to evaluate, approve, steward, or change the lifecycle of durable Knowledge?

Phase 4 defines semantic authority.

Phase 6 later enforces authority technically.

## Distinct roles

### Evidence producer

Actor/system that creates or supplies evidence.

Evidence production does not grant lifecycle authority.

### Validator

Actor/system authorized by the applicable ValidationPolicy to evaluate evidence and issue a validation decision.

### Approver

Actor/system whose explicit approval is required for a protected transition.

Approver may or may not be the validator.

### Knowledge owner

Actor/Entity responsible for stewardship of the Knowledge within its declared scope.

Represented through:
- `authority.owner_ref`; and/or
- governed ownership Edges where domain modeling requires.

### Transition executor

Actor/system that performs the state mutation after a transition decision is allowed.

Executor does not become authority merely because it wrote the record.

## Separation of duties

Core rule:

~~~text
evidence producer ≠ automatically validator
validator ≠ automatically approver
approver ≠ automatically owner
executor ≠ automatically any of the above
~~~

A policy may allow one Actor to hold several roles, but the roles remain semantically distinct.

## TransitionAuthorityPolicy

Logical structure:

~~~text
TransitionAuthorityPolicy
- policy_id
- knowledge_classes[]
- scope_conditions
- transition
- required_roles[]
- allowed_actor_refs / role selectors
- owner_approval_required
- autonomous_allowed
- external_authority_rule
- version
~~~

## Specially governed Knowledge

The reference Phase 4 policy treats the following as approval-sensitive when Cosmos intends them to govern work:

- `policy`
- `rule`
- `decision`

Domain policies may also mark:
- conventions;
- high-impact claims;
- compliance/security/financial controls;
- organizational standards;
- other scoped Knowledge

as approval-sensitive.

The core ontology is unchanged; governance is policy by class/scope.

## Reference transition authority

### candidate → validated

Requires:
- validator satisfying the applicable ValidationPolicy.

For decision/policy/rule profiles, ValidationPolicy may itself require authorized attestation.

### validated → active

For reference profile:

- `policy`, `rule`, `decision`: explicit approver or owner-authorized approval required.
- `claim`, `reference`: may be autonomous if validated by an accepted authoritative-source deterministic profile and scope is explicit.
- `lesson`, `convention`: policy-specific; reference default requires validator authorization but not separate owner approval unless marked specially governed.

### active → stale

May be policy-driven/autonomous when:
- a declared staleness rule deterministically fires; and
- transition evidence is preserved.

Owner approval is not required merely to stop stale Knowledge from governing.

### stale → active

Requires successful reverification.

If the Knowledge class required approval for original activation and the scope/meaning has not changed, reference policy may accept reverification without a new approval unless policy says approval expired.

If scope/meaning changed, treat as new/changed Knowledge or require reapproval.

### active/stale → superseded

For policy/rule/decision:
- successor must satisfy its own activation requirements;
- owner/approver authority must permit supersession.

For ordinary externally authoritative observations:
- a newer authoritative source revision may permit semantic supersession under a deterministic policy.

## Autonomous transition eligibility

"Autonomous" means the semantic policy allows a system decision without human approval.

It does **not** mean Phase 4 provides technical permission.

Reference autonomous-eligible transitions:

- candidate → validated for deterministic evidence policies;
- validated → active for ordinary authoritative-source claims/references where policy explicitly allows;
- active → stale when deterministic staleness rule fires;
- stale → active when deterministic reverification succeeds;
- external observation supersession when a newer authoritative revision is verified and policy allows.

Not autonomous by default:
- activation/supersession of Cosmos-owned policy/rule/decision.

## External authority

When `authority.class = external`:

- Cosmos lifecycle authority governs its local semantic observation/reference status;
- Cosmos does not gain authority to alter the external source truth;
- validation/activation says "this external observation/reference is accepted for use," not "Cosmos owns the fact."

## Owner unavailable

If required owner/approver authority cannot be resolved:

- transition result = `unresolved`;
- current state remains unchanged;
- reason = `required_authority_unavailable`.

The system must not select a substitute owner from convenience or model inference.

Emergency/domain overrides require a separately declared policy and auditable authority.

## Conflicting authority

If two Actor/Entity sources claim lifecycle authority over the same protected scope and policy does not establish precedence:

- transition is `unresolved`;
- conflict is recorded;
- no protected activation/supersession proceeds.

## Authority evidence

A transition decision requiring authority records:

- Actor/Entity ref;
- role;
- policy granting semantic authority;
- scope;
- approval/validation event/evidence;
- decision time.

A free-text statement "approved" without resolvable Actor/policy evidence is insufficient for protected transitions.

## Technical enforcement boundary

Phase 4 describes what should be allowed semantically.

Phase 6/7 must later prevent:
- unauthorized mutation;
- forged approval;
- use of credentials outside scope;
- bypass of approval-required transitions.

A Phase 4 reference evaluator can return `denied`; it is not a security boundary.

## Failure-mode protection

Protects:
- FM-08 silent semantic drift;
- FM-09 unauthorized effects at the semantic-policy layer;
- FM-13 self-maintenance corruption;
- FM-14 external-authority capture.

## Verification

**PASS:** producer, validator, approver, owner, and executor are distinct roles.

**PASS:** protected activation/supersession requires declared semantic authority.

**PASS:** external source authority remains external.

**PASS:** missing authority fails unresolved rather than guessing.

**PASS:** technical enforcement remains Phase 6/7.

Next: **P4.05 — Define activation, scope, confidence, and governing eligibility**.
