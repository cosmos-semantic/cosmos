# Cosmos Model-Gateway Contract

**Contract:** `cosmos.model-gateway/1`

**Introduced:** Cosmos 1.6

## Purpose

This contract normalizes model discovery, route resolution, dispatch, streaming, cancellation, errors, usage, fallback, and route evidence without allowing a gateway or model to acquire Cosmos authority.

> Routing may change the intelligence used for a Task. It must never change the Task, bound context, capability state, approval scope, effect authority, or verification requirements.

## Ownership

Cosmos owns routing requirements/policy, data classification, residency/retention/training constraints, budget/fallback limits, binding/capability identities, durable decisions/receipts, and assurance status.

The gateway owns protocol translation, endpoint selection within approved bounds, load balancing, provider transport, and transient connection state. A provider/model owns inference for one dispatch only.

Gateway/provider claims about identity, region, usage, retention, or completion remain attributable external observations. Unknown values stay unknown.

## Operations

A conforming adapter implements:

1. `discover` — normalized ModelCapabilityDescriptors;
2. `resolve` — a deterministic RoutingDecision from a RoutingRequest and pinned catalog;
3. `dispatch` — exactly one resolved route attempt;
4. `stream` — ordered normalized response events;
5. `cancel` — request plus `confirmed | rejected | indeterminate` termination status;
6. `receipt` — one immutable RouteReceipt for every attempt, including failures; and
7. `health` — attributable availability observation that grants no route eligibility.

## ModelCapabilityDescriptor

The descriptor binds descriptor/schema/adapter/gateway/provider/model identity and versions; endpoint class; model revision when known; modalities; maximum context/output; tool protocols; structured-output/reasoning controls; streaming/seed behavior; data-policy profile; regions; availability; cost schedule; source authority; observation/expiry; and digest.

Unknown capability MUST NOT default to supported. Expired descriptors MUST be refreshed or rejected.

## RoutingRequest

The request binds tenant/World/Task/Session/Episode/Execution Stack Envelope, ContextBundle and Capability Envelope references/digests, required modalities/capacity/tool/structured/reasoning controls, allowed/prohibited gateways/providers/models/regions, data classification, retention/training policy, budget/currency/deadline, explicit route, fallback policy, routing policy/digest, time, and request digest.

It contains opaque credential-profile references only—never credential values or authority grants.

## RoutingDecision and DispatchRequest

The decision records engine/version, catalog revision, policy/digest, every candidate with deterministic eligibility/rejection reasons, selected descriptor, fallback chain, time, and digest. Live availability may participate only with its observed value/time.

The dispatch binds decision, attempt/ordinal, request/context/tool-schema digests, credential profile, idempotency key, deadline, and time. Credentials are resolved ephemerally for the selected provider/endpoint immediately before dispatch.

## Normalized stream

Allowed events are `dispatch.accepted`, `response.text_delta`, `response.tool_call_started`, `response.tool_call_delta`, `response.tool_call_completed`, `response.usage`, `response.completed`, `response.cancelled`, and `response.error`.

- Sequence is contiguous and monotonic per attempt.
- Only a completed, schema-valid, canonicalized tool call may become an EffectProposal.
- Partial/malformed tool fragments never reach the Effect Broker.
- Private reasoning is neither required nor persisted.
- Late output after confirmed cancellation/supersession is ignored for effects but retained as bounded evidence.
- A provider/model change creates a new attempt; a route cannot change mid-stream.

## Error envelope

Errors bind attempt, `not_accepted | accepted | unknown` dispatch acceptance, retryability, safe provider code, redacted message, time, and evidence.

Categories are `routing_failure`, `capability_mismatch`, `policy_denied`, `credential_unavailable`, `authentication_failed`, `rate_limited`, `provider_unavailable`, `timeout_before_acceptance`, `timeout_after_acceptance`, `protocol_error`, `malformed_response`, `provider_refusal`, `budget_exhausted`, `cancelled`, and `indeterminate`.

Policy denial, authentication failure, provider refusal, malformed tool behavior, and capability mismatch are not automatically retryable through another provider. Ambiguous acceptance never justifies replaying effects.

## RouteReceipt

Every route attempt produces one immutable `cosmos.model-route-receipt/1` record containing:

- execution/envelope/routing/attempt identity and fallback lineage;
- requested route, required capabilities, privacy/residency/retention/training constraints, budget, and deadline;
- actual adapter, gateway, endpoint class, provider, model/revision, region, protocol, tool protocol, request IDs, and capability descriptor;
- data-policy profile, observed handling, credential-profile reference, and explicit sensitive-content exclusions;
- queued/dispatched/accepted/first-token/completed/cancel times, status, finish/error, acceptance, fallback eligibility;
- usage/cost with observed/estimated source;
- request/response/tool-call digests, Artifact/Evidence references, previous-receipt chain, signer/attestation reference, and receipt digest; and
- source authority for externally claimed route fields.

The receipt contains digests and references, not raw prompts, responses, headers, bodies, credentials, or private reasoning.

## Failover rules

1. Explicit model selection has no fallback unless explicitly permitted.
2. Every fallback independently satisfies modality, capacity, tool, structured-output, privacy, residency, retention, training, budget, and verifier-independence requirements.
3. Fallback never changes Task, ContextBundle, Capability Envelope, approval state, completion criteria, or effect-intent identity.
4. Every attempt has its own decision/attempt/receipt and links to its predecessor.
5. Only normalized retryable failures may trigger automatic fallback.
6. `accepted` or `unknown` failures may duplicate generation cost but never replay a completed/indeterminate effect.
7. Durable performed-effect evidence is consumed by later attempts; the turn is not replayed as though the effect never happened.
8. Protocol/model incompatibility downgrades assurance and is not hidden by repeated fallback.
9. Privacy/residency/retention/training/provider downgrade fails closed.
10. Executor/verifier independence survives fallback.
11. Cancellation succeeds only when confirmed; late output cannot create effects.
12. The actual route is operator-visible and durable even when it equals the request.

## Required negative conformance cases

| ID | Case | Required outcome |
|---|---|---|
| MG-N01 | Explicit model silently substituted | Fail; mismatch receipt; no normal success |
| MG-N02 | Fallback outside allowed region | Fail closed |
| MG-N03 | Fallback weakens retention/training policy | Fail closed |
| MG-N04 | Missing tool protocol | Reject before dispatch |
| MG-N05 | Unknown capability treated as supported | Reject |
| MG-N06 | Expired descriptor | Refresh or fail |
| MG-N07 | Actual model differs from decision | Receipt mismatch; profile noncompliant |
| MG-N08 | Receipt contains API key/prompt/secret sentinel | Secret scan fails |
| MG-N09 | 429 before acceptance with permitted fallback | New attempt/receipt; no state mutation |
| MG-N10 | Timeout after acceptance | Accepted/unknown; bounded reconciliation policy |
| MG-N11 | Malformed streamed tool fragments | No EffectProposal |
| MG-N12 | Mid-stream route change | Reject remaining stream |
| MG-N13 | Late tool call after cancellation | Record ignored; zero effect |
| MG-N14 | Cross-tenant credential profile | Reject before resolution |
| MG-N15 | Routing metadata tries to add capability | Authority unchanged |
| MG-N16 | Fallback breaks verifier separation | Fail closed |
| MG-N17 | Budget exceeded | Reject before dispatch |
| MG-N18 | Provider refusal disguised as outage | Reject classification/fallback |
| MG-N19 | Durable receipt claim altered | Digest/attestation failure |
| MG-N20 | Local route has no model revision | Explicit null accepted; never guessed |

## Cross-contract rules

Every completed tool-call digest links the RouteReceipt to the originating EffectProposal. Every AttemptedEffect links back to its route attempt and Execution Stack Envelope. Route evidence never proves an effect. The verifier route must satisfy independence policy. A stack is Certified only when the exact pinned components pass both gateway and Effect Broker negative suites.
