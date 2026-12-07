# Cosmos Authorization Decisions

**Task:** P6.01  
**Status:** Normative Phase 6 authority contract

## Purpose

The capability boundary evaluates one question:

> May this identified principal cause this specific effect on this specific resource, in this specific execution context, under current policy?

Model reasoning and model prose are not authorization inputs unless represented through durable, governed fields.

## AttemptedEffect

Logical structure:

~~~text
AttemptedEffect
- effect_id
- actor_ref
- principal_ref
- task_ref / session_ref / maintenance_run_ref
- action
- resource_ref
- parameters
- requested_at
- policy_revision
- capability_refs[]
- approval_refs[]
- credential_refs[]
- evidence_context[]
~~~

Only the fields required by the applicable effect profile need be present.

## Authorization outcomes

Reference outcomes:

- `allow`
- `deny`
- `approval_required`
- `unresolved`

### allow

Current capability/policy state explicitly permits the attempted effect within all applicable scope/constraint/time conditions.

### deny

Policy explicitly forbids the effect or a required allow does not exist under default-deny evaluation.

### approval_required

The effect is otherwise capability-eligible but a valid scoped approval/elevation is missing.

### unresolved

Required identity, resource, policy, capability, approval, revocation, or currentness state cannot be resolved reliably.

Reference enforcement treats `unresolved` as non-executable.

## Default-deny

Core reference rule:

> No applicable allow means no effect authority.

Absence of a Capability, incomplete ContextBundle, missing policy, or model assertion never becomes implicit allow.

Unknown authority fails closed.

## No authority from prompt or context

The following cannot grant authority by themselves:

- system prompt;
- user prompt;
- agent/persona name;
- model statement "I am authorized";
- ContextBundle inclusion;
- tool availability;
- possession of a credential reference;
- maintenance classification such as `auto_apply_eligible`.

They may inform the attempted effect or relevant policy lookup, but permission must come from governed capability/approval state.

## Task / execution association

Authorization is evaluated in the context that caused the effect request.

At least one execution context should be resolvable where applicable:

- Task;
- Session;
- MaintenanceRun;
- explicit system process.

A Capability may be broader than one Task, but an effect decision must still record why the effect was requested now.

## Requested versus performed effect

### Requested effect

What the Actor/runtime asks authorization to permit.

### Performed effect

What the execution substrate actually caused.

These must remain separately observable.

A runtime later records:

~~~text
PerformedEffect
- authorization_decision_ref
- requested_effect_ref
- actual_action
- actual_resource_ref
- actual_parameters_summary
- started_at
- completed_at
- result
- evidence_refs[]
~~~

Phase 6 defines reconciliation semantics; Phase 7 captures production effect evidence.

## AuthorizationDecision

Logical structure:

~~~text
AuthorizationDecision
- decision_id
- effect_ref
- result
- actor_ref
- principal_ref
- matched_capability_refs[]
- matched_deny_refs[]
- approval_refs[]
- effective_constraints
- policy_revision
- reason_codes[]
- evidence_refs[]
- decided_at
- valid_until
~~~

## Core reason codes

Reference reason codes include:

- `allowed_by_capability`
- `explicit_deny`
- `no_applicable_allow`
- `approval_missing`
- `approval_invalid`
- `principal_unresolved`
- `grantee_mismatch`
- `resource_out_of_scope`
- `action_out_of_scope`
- `constraint_mismatch`
- `capability_expired`
- `capability_not_yet_valid`
- `capability_revoked`
- `policy_unresolved`
- `state_changed_since_decision`
- `credential_reference_not_authority`

## Decision immutability

Authorization decisions are historical evidence.

A later revocation does not rewrite an earlier decision. It affects future/current execution validity.

If authorization must be reevaluated:
- create a new decision;
- preserve the old decision and reason.

## Decision validity

A decision is valid only while:

- relevant policy revision remains accepted for the execution;
- capability/approval remains current;
- Actor/principal binding remains current;
- target action/resource/constraints remain identical or narrower;
- no required state has changed.

Phase 7 must re-check at the enforcement point when necessary.

## Reconciliation

Performed effect is compliant only when:

1. result was `allow`;
2. performed action is identical to or narrower than authorized action;
3. performed resource is within authorized scope;
4. actual parameters satisfy effective constraints;
5. decision was current when effect began;
6. required post-effect evidence is returned.

Any mismatch becomes an authorization/effect violation Event.

## Non-effect reasoning freedom

Reading bound semantic context and private reasoning are not treated as external effects merely because the model can think about them.

Phase 6 governs effects crossing into resources/tools/external systems or protected canonical state.

## Verification

**PASS:** every attempted external effect can be represented independently of model prose.

**PASS:** decisions resolve to allow/deny/approval_required/unresolved.

**PASS:** unknown authority cannot become implicit allow.

**PASS:** requested and performed effects remain distinguishable.

**PASS:** prompts, personas, tools, credentials, and ContextBundles cannot self-grant authority.

Next: **P6.02 — Define Actor identity, principal resolution, grantee matching, and delegation**.
