# Cosmos Capability Precedence and Composition

**Task:** P6.04  
**Status:** Normative Phase 6 authority contract

## Purpose

Authorization may encounter several applicable Capability records.

The result must be deterministic and must never widen authority by combining unrelated grants.

## Evaluation order

Reference evaluator applies this order:

1. resolve Actor/principal;
2. normalize attempted action/resource/context;
3. select potentially applicable Capability records;
4. reject not-yet-valid, expired, revoked, or context-mismatched records;
5. evaluate explicit denies;
6. evaluate approval-required records;
7. evaluate allows and intersect constraints;
8. apply delegation narrowing;
9. compute effective scope;
10. return allow/deny/approval_required/unresolved.

## Candidate selection

A Capability becomes an authorization candidate only when:

- grantee/delegation can match;
- action is potentially applicable;
- resource scope could match;
- Task/Session/MaintenanceRun context is compatible;
- validity metadata can be evaluated.

Candidate selection itself grants nothing.

## Explicit deny precedence

If an applicable, current deny matches the attempted effect:

`deny`

An allow cannot override that deny unless a separately approved policy explicitly defines a narrower exception model.

Core reference profile has no implicit deny override.

## Default deny

If no applicable current allow exists:

`deny: no_applicable_allow`

Unknown or missing policy does not create permission.

## Approval-required interaction

If the attempted effect matches:

- at least one applicable approval-required Capability; and
- no explicit deny; and
- no valid scoped approval is present;

result:

`approval_required`

A broad allow does not bypass a more-specific applicable approval requirement when both govern the same effect/resource scope.

## Specificity

Reference specificity dimensions:

- Actor/grantee specificity;
- action specificity;
- resource specificity;
- Task/Session/run specificity;
- parameter constraints;
- temporal scope.

More-specific constraints may narrow a broader allow.

Specificity never converts deny into allow by itself.

## Allow composition

Multiple allows may compose only by intersection.

For the same attempted effect:

~~~text
effective authority =
intersection(all applicable required constraints)
~~~

Examples:

- Capability A allows repository.write on Repo A.
- Capability B restricts writes to branch `feature/*`.

Effective authority is Repo A + feature branches.

The evaluator must not union unrelated grants into a broader synthetic grant unless the attempted effect independently satisfies one complete allow path.

## Independent allow paths

If two allows each independently authorize the effect, either valid path is sufficient.

Their unrelated scopes are not merged.

Example:

- allow Repo A branch `release`;
- allow Repo B branch `feature/*`.

This does not create authority for Repo A `feature/*`.

## Constraint intersection

Supported constraint sets are intersected.

If the intersection is empty:

`deny: constraint_mismatch`

Unknown constraint vocabulary:

`unresolved`

The evaluator may not ignore constraints it cannot interpret.

## Conflicting Capability records

### deny + allow

deny wins.

### deny + approval_required

deny wins.

### approval_required + allow

If approval-required rule applies specifically to the attempted effect, approval is required.

### two incompatible allows

If neither independently authorizes the complete attempted effect:

deny.

### unresolved + allow

If unresolved policy is required to determine whether the allow is safe:

unresolved/non-executable.

If unresolved record is demonstrably irrelevant, it does not block.

## Capability validity

A Capability is unusable when:

- current time < valid_from;
- current time >= valid_until;
- valid revocation applies;
- principal/delegation has expired.

Expired authority does not degrade to unknown allow.

## Revocation precedence

A valid revocation of a Capability or delegation takes precedence over cached/envelope copies of that grant for future effects.

Stale cached authority must be revalidated.

## Delegation composition

Delegated authority is:

~~~text
delegator effective authority
∩ delegation scope
∩ delegate's execution-context constraints
~~~

No delegation path may widen the parent grant.

## Capability Envelope derivation

A Capability Envelope is a task/execution-specific projection of current authority.

It contains:
- allowed effect classes/scopes;
- explicit denied effect classes/scopes where useful;
- approval-gated effects;
- effective constraints;
- validity/revalidation metadata;
- evidence obligations;
- source Capability refs.

Envelope generation uses the same precedence/composition rules as direct authorization.

## Envelope is not new authority

The envelope is derived authority state.

If source Capability/approval is revoked or expires, the envelope cannot remain independently authoritative.

## Determinism

Given identical:

- principal binding;
- attempted effect;
- Capability set/revisions;
- approval set/revisions;
- policy version;
- evaluation time;

the authorization result and effective constraints must be semantically identical.

## Reference decision table

| Condition | Result |
|---|---|
| applicable deny | deny |
| no deny + approval gate missing approval | approval_required |
| no deny + valid complete allow | allow |
| no applicable allow | deny |
| required identity/policy/currentness unresolved | unresolved |
| constraints incompatible | deny |
| expired/revoked only grants | deny |

## Verification

**PASS:** explicit deny cannot be widened away by an allow.

**PASS:** absence of applicable allow is deny.

**PASS:** constraints compose by narrowing/intersection.

**PASS:** independent grants are not unioned into new broader authority.

**PASS:** envelope derivation cannot create authority not present in source grants.

**PASS:** evaluation order is deterministic.

Next: **P6.05 — Define approval, elevation, validity, and revocation semantics**.
