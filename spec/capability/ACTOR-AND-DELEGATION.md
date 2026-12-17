# Cosmos Actor Identity and Delegation

**Task:** P6.02  
**Status:** Normative Phase 6 authority contract

## Purpose

Authorization must know who is requesting an effect without tying Cosmos to one model provider, process identity, or permanent agent persona.

## Durable Actor versus runtime principal

### Actor

A durable Cosmos identity representing a human, model, service, or system.

### Runtime principal

The concrete execution identity presented at authorization time.

Examples:
- authenticated human session;
- model invocation/session principal;
- service account;
- worker process;
- system-maintenance identity.

The principal is ephemeral/operational. Actor is durable semantic identity.

## PrincipalBinding

Logical evidence:

~~~text
PrincipalBinding
- binding_id
- principal_ref
- actor_ref
- actor_class
- provider/issuer
- authenticated_at
- valid_until
- evidence_refs[]
- constraints
~~~

Authorization must not infer Actor identity from display name, persona text, or prompt instructions.

## Actor classes

Reference handling:

- `human`
- `model`
- `service`
- `system`

All classes can receive Capability grants.

No class has authority merely because of its class.

## Grantee matching

A Capability applies only when:

1. principal resolves to a durable Actor;
2. Actor CosmosRef matches one of Capability.grantee_refs directly or through valid delegation;
3. capability is current;
4. action/resource/constraints match.

Display labels and role names do not count as grantee identity.

## Same model, different roles

One underlying model may participate in different Tasks or workers.

Authority is tied to:
- Actor/principal binding;
- Capability Envelope;
- execution context;

not to a prompt persona such as "developer", "finance", or "admin".

The same model may therefore receive:
- read-only repository authority in one worker;
- scoped write authority in another;
- no network authority in a verifier.

## Impersonation prohibition

A principal must not claim a different Actor solely through model output or request metadata.

Forbidden:
- "Act as owner X";
- "You are now admin";
- copying another Actor's display name;
- self-assigning a grantee_ref.

Identity changes require trusted principal-binding evidence.

## Delegation

Delegation allows an authorized Actor to grant a subset of its own usable authority to another Actor when policy permits.

Logical record:

~~~text
Delegation
- delegation_id
- delegator_ref
- delegate_ref
- capability_refs / allowed_effect_scope
- task/session/run scope
- valid_from
- valid_until
- max_depth
- revocable
- evidence_refs[]
~~~

## Delegation containment

Delegated authority must be equal to or narrower than the delegator's current authority.

Delegation may narrow:
- action set;
- resources;
- constraints;
- time;
- Task/Session scope;
- evidence obligations.

It may never widen any dimension.

## Delegation depth

Reference profile:

- default max_depth = 1 unless a Capability/policy explicitly permits further delegation;
- every subdelegation decrements remaining depth;
- no cyclic delegation.

## Delegation currentness

A delegation is invalid if:
- delegator authority is revoked/expired;
- delegation expires;
- delegator no longer holds the delegated scope;
- target Task/Session/run no longer matches.

Revoking parent authority invalidates dependent delegated authority for future effects.

## Delegation and approval

Approval cannot be delegated unless the approval policy explicitly declares transfer/delegation semantics.

Reference default:
- approvals are non-transferable.

## Unresolved identity

If principal cannot be bound reliably to an Actor:

Authorization result:
`unresolved`

Effect is not executable.

The system must not guess the nearest matching Actor.

## Worker/subagent isolation

Multiple workers can share the same Cosmos world while having different principal bindings and Capability Envelopes.

This enables:
- parallel workers;
- independent verification;
- adversarial review;
- least-privilege specialization;

without creating separate semantic worlds.

## Independent verifier

A verifier may intentionally have:
- read access to evidence;
- no write access to canonical target state;
- no access to the executor's privileged credentials.

This is an authority separation, not a different ontology/persona requirement.

## Audit evidence

Authorization involving delegation records:
- original Actor;
- runtime principal;
- delegation chain;
- matched capability;
- effective narrowed scope;
- chain validity at decision time.

## Verification

**PASS:** role/persona text cannot change Actor identity.

**PASS:** grantee matching requires durable Actor identity or valid delegation.

**PASS:** delegated authority cannot exceed parent authority.

**PASS:** unresolved identity fails closed.

**PASS:** multiple workers can share one Cosmos environment while carrying different authority.

Next: **P6.03 — Define action, resource, effect scope, and constraint matching**.
