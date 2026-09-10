# Cosmos Runtime Enforcement Contract

**Task:** P6.08  
**Status:** Normative Phase 6 → Phase 7 enforcement interface

## Purpose

This contract tells the Phase 7 runtime exactly what it must enforce without requiring it to interpret model prose.

## Enforcement invariant

> Every external or protected canonical effect must pass through an authorization enforcement point before the effect occurs.

No direct tool/resource path may bypass that point.

## Pre-effect flow

~~~text
Actor proposes action
      ↓
normalize AttemptedEffect
      ↓
resolve current Capability Envelope / source authority
      ↓
authorize exact effect
      ↓
allow | deny | approval_required | unresolved
      ↓
only allow proceeds to adapter/substrate
~~~

## Enforcement-point inputs

- AttemptedEffect;
- principal/Actor binding;
- Capability Envelope;
- current source Capability/approval/revocation state as required;
- target resource currentness;
- effect-profile semantics;
- policy revision.

## Enforcement-point output

AuthorizationDecision with:

- result;
- effective constraints;
- reason codes;
- source refs;
- evidence requirements;
- validity/revalidation requirements.

Only `allow` is executable.

## Fail closed

Runtime must not perform the effect when:

- decision = deny;
- decision = approval_required;
- decision = unresolved;
- envelope is expired;
- source authority cannot be revalidated when required;
- principal identity changed;
- actual resource/action parameters cannot be normalized.

## Bypass prohibition

Forbidden runtime paths include:

- direct tool invocation outside enforcement;
- raw credential use without effect authorization;
- sandbox escape to an uncontrolled adapter;
- treating model-generated code as preauthorized;
- trusting a tool/plugin's own "authorized" claim;
- maintenance applying a canonical mutation outside capability enforcement.

## TOCTOU / revalidation

Between authorization and effect execution, relevant state may change.

Runtime must revalidate when the applicable profile says a change can invalidate authority.

Examples:

- branch head changed;
- target resource changed;
- approval revoked;
- envelope expired;
- deployment artifact changed;
- resource locator redirects elsewhere.

## Exact-effect enforcement

The adapter may perform only an effect equal to or narrower than the authorized AttemptedEffect.

If adapter discovers it needs a broader/different effect:
- stop;
- create a new AttemptedEffect;
- obtain a new decision.

## Credential mediation

Runtime may resolve credential handles only after:

- target effect is allowed;
- credential.use is allowed;
- credential scope matches.

Credential material is injected only into the bounded adapter/runtime path that needs it.

## Sandbox / OS enforcement handoff

Phase 7 may enforce through:

- filesystem mounts;
- process/container restrictions;
- network policies;
- tool allowlists;
- API proxying;
- credential brokers;
- repository adapters;
- transaction controls.

Phase 6 does not choose technology.

Whatever mechanism is chosen must implement the semantic contract.

## Performed-effect reconciliation

After execution:

1. capture PerformedEffect;
2. compare action/resource/parameters with AuthorizationDecision;
3. confirm evidence obligations;
4. record violation if actual effect exceeded authorization;
5. provide effect evidence to Task/Event/Artifact recording.

## Enforcement failure

If the runtime cannot determine whether an effect was contained:

- effect outcome is not trusted as compliant;
- record enforcement failure;
- do not claim verified completion.

## Parallel workers

Each worker has its own principal/context/envelope.

Sharing one model or one Cosmos environment does not imply shared authority.

## Runtime-generated subactions

If an authorized tool invocation internally causes additional material external effects, those effects must either:

- be explicitly covered by the tool effect profile and envelope; or
- pass through nested authorization.

A tool cannot become an authorization tunnel.

## Maintenance enforcement

Phase 5 `auto_apply_eligible` means semantic maintenance policy permits the proposed update.

Phase 7 still requires a Phase 6 authorization allow for the concrete write/effect.

## Verification

**PASS:** every protected/external effect has a pre-effect enforcement point.

**PASS:** only allow decisions are executable.

**PASS:** stale/unverifiable authority fails closed.

**PASS:** runtime cannot widen an envelope.

**PASS:** tool/credential/sandbox paths cannot bypass effect authorization.

**PASS:** Phase 7 can implement this contract without reading model prose for permission.

Next: **P6.09 — Build a reference authorization evaluator and cross-domain capability fixtures**.
