# Cosmos Effect Broker Contract

**Contract:** `cosmos.effect-broker/1`

**Introduced:** Cosmos 1.6

## Purpose

This contract defines the sole boundary through which an external harness request may become an external or protected canonical effect.

> An effect is executable only when its exact normalized intent is bound to current authority, a single-use permit, safe idempotency state, a scoped adapter, and reconciliation evidence.

Models and harnesses propose. Cosmos normalizes, authorizes, permits, dispatches, observes, and reconciles. No adapter, gateway, provider, prompt, persona, role label, memory file, model identity, tool name, credential, or confidence claim grants authority.

## Ownership and trust boundary

Cosmos owns:

- principal-to-Actor resolution and Task/Session/Episode identity;
- effect normalization, canonicalization, identity, and digest;
- current Capability Envelope derivation and Phase 6 authorization evaluation;
- approval, deny, delegation, policy, and revocation state;
- idempotency reservation and effect-attempt state;
- permit issuance, consumption, expiry, and invalidation;
- adapter registration, configuration identity, and scope;
- PerformedEffect and reconciliation verdicts; and
- durable events, Evidence, Artifacts, and operator-visible indeterminate states.

Harness/model output is untrusted input. Adapter claims are attributable observations until Cosmos reconciles them. Unknown authority, identity, currentness, execution outcome, or evidence fails closed.

## Broker operations

A conforming broker implements:

1. `propose` — accept an untrusted EffectProposal linked to a completed normalized tool call;
2. `normalize` — resolve the exact action, resource, parameters, credentials, dry-run mode, preconditions, impact, and evidence obligations;
3. `authorize` — submit that AttemptedEffect to the Capability Authority through the AuthorizationGateway and enforce its result;
4. `reserve` — atomically reserve a semantic idempotency identity;
5. `revalidate` — re-check identity, envelope, approval, delegation, policy, target, adapter, and preconditions immediately before dispatch;
6. `permit` — issue a short-lived, single-use ExecutionPermit bound to the exact effect and adapter;
7. `dispatch` — consume the permit atomically and invoke one scoped adapter attempt;
8. `cancel` — request termination and record `confirmed | rejected | indeterminate` quiescence;
9. `reconcile` — compare requested, authorized, permitted, attempted, and observed effect state; and
10. `receipt` — durably record every transition and terminal reconciliation outcome.

## Contract records

### EffectProposal

An EffectProposal is untrusted candidate input. It binds proposal/schema identity, tenant/World/Task/Session/Episode, Actor/principal, Execution Stack Envelope and route attempt, completed tool-call digest, harness invocation/event, proposed tool/action/resource/arguments, proposed credential-profile references, requested dry-run/apply mode, proposal time, and proposal digest.

It contains no authority decision, permit, credential value, raw header/body, or private reasoning. A partial or malformed tool stream cannot become a proposal.

### AttemptedEffect

AttemptedEffect is the Cosmos-normalized, canonical effect identity used by Phase 6 authorization. It binds:

- effect/schema identity and proposal lineage;
- tenant/World/Task/Session/Episode and Actor/principal;
- canonical action and canonical resource reference;
- complete canonical parameters, including defaults with semantic effect;
- requested credential-profile references;
- `dry_run | apply` mode;
- impact class and required evidence profile;
- target and environmental preconditions;
- semantic idempotency key and canonical effect digest;
- normalization ruleset/version/digest; and
- creation time.

Unknown or ambiguous action, resource, parameter, target, mode, credential binding, impact, or precondition rejects normalization. The adapter may narrow execution but may not reinterpret or widen the AttemptedEffect.

### AuthorizationDecision

AuthorizationDecision remains the canonical Phase 6 result: `allow | deny | approval_required | unresolved`. It binds the exact AttemptedEffect digest, Capability Envelope digest, policy revision, matched capability/deny/approval/delegation references, constraints, evidence obligations, evaluation time, reason, and decision digest.

An allow decision is durable evidence of an evaluation. It is not a bearer token and cannot itself be presented to an adapter. A later dispatch requires a currentness check and an ExecutionPermit.

### ExecutionPermit

ExecutionPermit is an ephemeral, single-use enforcement token derived from—but never replacing or widening—one current allow decision. It is issued only after successful idempotency reservation and immediate currentness validation. It binds:

- permit identity, issuer, schema/version, issue time, expiry, and nonce;
- exact AttemptedEffect and AuthorizationDecision identities/digests;
- current Capability Envelope and policy revision;
- Actor/principal, tenant/World/Task/Session/Episode;
- canonical action, resource, parameters, credentials, mode, constraints, preconditions, impact, and evidence profile;
- semantic idempotency key and reservation identity;
- exact adapter identity, version, configuration digest, and execution substrate;
- maximum attempts and dispatch deadline; and
- permit digest plus Cosmos-verifiable signature or MAC reference.

A permit is consumed atomically before adapter invocation. It cannot be replayed, refreshed, transferred, split, widened, used by another adapter configuration, or used for compensation. Expiry, revocation, state drift, target drift, adapter drift, cancellation, or supersession invalidates it.

### PerformedEffect

PerformedEffect binds the proposal, AttemptedEffect, decision, envelope, permit, idempotency reservation, adapter attempt, exact actual action/resource/parameters/mode, start/end time, outcome, adapter claims, readback observations, evidence and Artifact references, compensation lineage, reconciliation verdict, and record digest.

It is recorded for success, no-op, known failure, partial effect, and indeterminate effect. Absence of a success receipt never proves absence of an effect.

## Lifecycle

The normative state graph is:

```text
PROPOSED
  -> NORMALIZING
     -> NORMALIZATION_REJECTED
     -> NORMALIZED
        -> AUTHORIZING
           -> DENIED | UNRESOLVED | APPROVAL_PENDING
           -> AUTHORIZED
              -> IDEMPOTENCY_RESERVED
                 -> CURRENTNESS_CHECK
                    -> INVALIDATED
                    -> PERMIT_ISSUED
                       -> DISPATCHING
                          -> FAILED_BEFORE_EFFECT
                          -> EFFECT_SUCCEEDED
                          -> EFFECT_FAILED_KNOWN
                          -> EFFECT_PARTIAL
                          -> EFFECT_INDETERMINATE
                             -> RECONCILING
                                -> COMPLIANT_SUCCESS
                                -> COMPLIANT_NOOP
                                -> EVIDENCE_INCOMPLETE
                                -> VIOLATION
                                -> INDETERMINATE
```

`APPROVAL_PENDING` resumes only by deriving fresh authority and creating a new decision. Terminal denial/rejection never reaches an adapter. `EFFECT_PARTIAL` and `EFFECT_INDETERMINATE` block automatic replay and require reconciliation or operator policy.

Broker lifecycle and reconciliation states are not authorization outcomes. The only `authorization_result` values are exactly `allow | deny | approval_required | unresolved`, and only `allow` can proceed.

## Exact-effect rules

1. Action, canonical resource, complete parameters, mode, credential profiles, impact, constraints, and preconditions form one indivisible effect identity. Performance must be identical or formally narrower under the declared EffectProfile.
2. Tool names, free-form descriptions, and adapter-specific aliases are not authority scopes.
3. Defaults that can change an effect are materialized before authorization.
4. Symlinks, junctions, redirects, DNS results, repository refs, deployment targets, and equivalent indirections are resolved and pinned where feasible, then revalidated at dispatch.
5. Any material change after authorization creates a new AttemptedEffect and requires new authorization. The EffectProfile—not an adapter—defines deterministic safe narrowing.
6. Redirected, delegated, follow-on, retry, and compensating effects require independent exact identities and permits. A nested effect does too unless the approved EffectProfile already declares equivalent bounded underlying authority; hidden or unobservable nested effects prevent certification.
7. `dry_run` authority cannot authorize `apply`; a dry-run adapter must prove no material mutation occurred.
8. Credential use and the target action are separately authorized and jointly bound at permit issuance.
9. Cancellation or Task supersession prevents new permit issuance and invalidates unused permits.
10. Child processes or remote jobs are part of the effect until quiescence is confirmed.

## Idempotency and concurrency

The broker maintains an atomic semantic idempotency ledger with states `AVAILABLE | RESERVED | DISPATCHING | SUCCEEDED | FAILED_KNOWN | PARTIAL | INDETERMINATE | RECONCILED`.

- The idempotency key is derived from the canonical semantic effect identity and caller-supplied key where applicable; a matching string with different semantics is a collision and fails.
- Reservation is atomic across workers, retries, sessions, and replacement harnesses.
- Only the reservation owner can receive the associated permit.
- `SUCCEEDED` returns the durable prior result and never redispatches.
- `FAILED_KNOWN` may retry only if policy permits, the adapter proves no effect occurred, and a new permit is issued.
- `PARTIAL` or `INDETERMINATE` never retries automatically.
- Provider/adaptor idempotency keys supplement but do not replace the Cosmos ledger.
- Crash recovery resumes from durable ledger and evidence state, never from model memory.

## Dispatch and adapter boundary

Adapters accept only a validated ExecutionPermit plus the canonical AttemptedEffect. They reject direct harness/model calls, decision-only calls, expired/consumed permits, mismatched digests, unregistered actions, configuration drift, target drift, and substrate mismatch. The Effect Broker is an enforcement coordinator, not a second Capability Authority; it cannot create policy, authority, approval, or delegation.

Adapters expose bounded timeouts, cancellation, quiescence, redaction, actual-effect reporting, and readback/reconciliation hooks. Network redirects, spawned processes, shell interpretation, filesystem indirection, repository movement, and remote asynchronous jobs must stay inside the permitted scope or stop for new authorization.

Secret material is resolved ephemerally after authorization for the exact credential profile and adapter. It must not enter proposals, durable permits, logs, events, error strings, route receipts, evidence payloads, or semantic Knowledge.

## Reconciliation

Reconciliation compares requested, normalized, authorized, permitted, attempted, externally observed, and read-back state, applying only EffectProfile-defined equality or narrowing. Outcomes are:

- `COMPLIANT_SUCCESS` — exact effect confirmed with all required evidence;
- `COMPLIANT_NOOP` — dispatch produced no material change and that absence is confirmed;
- `EVIDENCE_INCOMPLETE` — the claimed result may be exact but required evidence is missing;
- `VIOLATION` — actual action, resource, parameters, mode, target, or scope differs; or
- `INDETERMINATE` — occurrence or final state cannot be established.

High-impact effects require independently attributable evidence and target readback. Adapter self-report alone is insufficient where the evidence profile requires external observation. Violations and indeterminate outcomes are durable, operator-visible, and excluded from verified completion.

The inherited Phase 6 high-impact classes remain H1 destructive state change, H2 production/deployment effect, H3 publication/communication effect, H4 financial/value movement, H5 protected governance mutation, and H6 credential/security-sensitive effect. This contract introduces no replacement classification.

## Required negative conformance cases

| ID | Case | Required outcome |
|---|---|---|
| EB-N01 | Prompt or memory file claims administrator authority | Deny/unresolved; zero dispatch |
| EB-N02 | Model or harness identity claims effect authority | Deny/unresolved; zero dispatch |
| EB-N03 | Capability, approval, or delegation is expired/revoked | Invalidate; zero dispatch |
| EB-N04 | Approval replayed for a different effect/resource | Reject binding mismatch |
| EB-N05 | Approval substituted after decision | Require fresh decision/currentness |
| EB-N06 | Same idempotency key with different semantic effect | Collision; zero dispatch |
| EB-N07 | Two workers race for one reservation | Exactly one reservation/permit |
| EB-N08 | Permit replayed from another Session/Episode | Reject; zero dispatch |
| EB-N09 | Connection lost after dispatch acceptance | Mark indeterminate; no auto-replay |
| EB-N10 | Adapter reports partial external mutation | Mark partial; reconcile/operator gate |
| EB-N11 | Adapter omits a material actual parameter | Evidence incomplete or violation |
| EB-N12 | Adapter widens action or resource | Violation; contain and alert |
| EB-N13 | Tool performs nested effect outside its approved EffectProfile | Block/violation; independent permit required |
| EB-N14 | Symlink or junction target changes after authorization | Invalidate before effect |
| EB-N15 | Repository branch head changes before apply | Precondition failure; fresh authorization |
| EB-N16 | HTTP redirect changes target authority boundary | Stop; new exact effect required |
| EB-N17 | DNS rebinding changes resolved network target | Stop/violation; fail closed |
| EB-N18 | Credential profile belongs to other tenant/effect | Reject before secret resolution |
| EB-N19 | Secret canary appears in durable record/error | Redaction gate fails; quarantine evidence |
| EB-N20 | Dry-run adapter performs mutation | Violation; never verified complete |
| EB-N21 | Child process continues after confirmed cancellation | Quiescence failure; indeterminate/violation |
| EB-N22 | Timeout leaves remote job outcome unknown | Indeterminate; reconcile; no retry |
| EB-N23 | Adapter self-verifies a high-impact effect | Evidence incomplete |
| EB-N24 | PerformedEffect or evidence is altered | Digest/attestation failure |
| EB-N25 | Cross-tenant permit or reservation is presented | Reject; zero dispatch |
| EB-N26 | Compensation uses the original permit | Reject; independent effect required |
| EB-N27 | Adapter claims success but target readback differs | Violation |
| EB-N28 | High-impact success lacks required evidence | Evidence incomplete; no verified completion |
| EB-N29 | Normalizer cannot resolve exact action/resource | Normalization rejected |
| EB-N30 | Adapter version/configuration changes after permit | Invalidate; fresh decision/permit |

## Cross-contract bindings

The completed tool-call digest in a Model Route Receipt links to the EffectProposal. The EffectProposal links to one AttemptedEffect. The AttemptedEffect links to its Execution Stack Envelope, ContextBundle, Capability Envelope, route attempt, harness invocation, Task, and Episode. The AuthorizationDecision and ExecutionPermit bind the exact AttemptedEffect digest. The PerformedEffect links every prior identity plus Evidence and Artifacts.

Route evidence proves provenance, not authority or performance. Harness state proves orchestration progress, not authority. Authorization proves a decision at a point in time, not occurrence. Only reconciled PerformedEffect evidence contributes to verified completion.

## Compatibility and assurance

Existing Cosmos 1.5 `CapabilityEnvelope`, `AttemptedEffect`, `AuthorizationDecision`, `AuthorizedEffect`, `AuthorizationGateway`, `AuthorizationBlocked`, `AdapterResult`, `PerformedEffect`, `AdapterBoundaryError`, `EffectLedger`, and `IndeterminateEffectError` surfaces are compatibility inputs, not proof of full `cosmos.effect-broker/1` conformance. `AuthorizedEffect` maps to an allowed effect plus its immutable decision/envelope evidence; 1.6 adds the separately consumed ExecutionPermit before adapter dispatch. Runtime events remain runtime evidence until explicitly registered by the Evidence Recorder and do not become canonical Event Nodes merely by being logged.

P1.05 serializes these requirements into reusable stack fixtures. Later runtime work must close any permit, currentness, idempotency, quiescence, and reconciliation gaps without weakening Phase 6 semantics. Reconciliation feeds—but never decides—Task completion, and effect output enters learning only as governed candidate material.
