# Execution Stack Envelope

**Contract:** `cosmos.execution-stack-envelope/1`

**Introduced:** Cosmos 1.6

## Purpose

The Execution Stack Envelope is the provider-neutral identity and provenance record for one Cosmos execution episode. It makes the actual client, harness, gateway, model, effect boundary, sandbox, verifier, bound context, and bound authority inspectable without allowing any of those selections to create authority.

The envelope answers: **which exact stack acted for which principal, World, Task, binding, capability state, and execution episode?** Route receipts and effect records carry attempt- and effect-level detail and link back to the envelope.

## Authority

The envelope is durable evidence with `derived` authority. It identifies authority-bearing records; it does not grant, expand, refresh, or replace them.

- `ContextBundle` and `Binding Record` remain the context authority evidence.
- `Capability Envelope`, approvals, denials, delegations, and revocations remain the authorization inputs.
- The Effect Broker performs currentness and exact-effect authorization.
- Harness, gateway, provider, model, role, persona, prompt, and route selection confer no authority.

## Lifecycle

An envelope is immutable after recording. Material stack changes create a successor envelope with `replaces_envelope_ref` and a new digest.

Examples requiring a successor:

- Actor/model replacement;
- harness or adapter replacement;
- gateway/provider rerouting outside a recorded attempt chain;
- ContextBundle or Capability Envelope revision;
- verifier or sandbox profile replacement;
- principal or Task/Episode change.

A gateway fallback inside one routing policy remains visible through a new route receipt. It does not silently rewrite the envelope.

## Required identity bindings

Every envelope binds:

- tenant when applicable, World, Task, Session, execution episode, and principal;
- World revision;
- ContextBundle, Binding Record, and their content digest;
- Capability Envelope, policy revision, and its content digest;
- client/shell identity and version;
- harness identity/version and Cosmos adapter identity/version;
- gateway identity/version, endpoint class, and configuration digest;
- requested model requirements and routing-policy digests;
- resolved provider, model, and model revision when known;
- Effect Broker, authorization gateway, and sandbox profile;
- verifier identity, principal, and independence relationship;
- route-receipt and evidence references;
- execution timing, status, usage, latency, and completion verdict when known;
- predecessor/successor continuity evidence for replacement.

Unknown externally supplied values remain explicit `null`; they are never guessed.

## Component source authority

Every component declares the authority class of its identity/configuration claim:

- `cosmos` — Cosmos-owned configuration or observation;
- `adapter` — derived by a Cosmos adapter;
- `gateway` — claimed by a gateway;
- `provider` — claimed by a model provider;
- `operator` — supplied by an authenticated operator;
- `external` — another attributable external source.

Provider/gateway claims remain external observations under Invariant I-11.

## Verifier independence

`verifier.independence` is one of:

- `independent_principal`;
- `independent_process`;
- `independent_provider`;
- `same_process_declared`;
- `none`.

`verified` completion requires an independence value other than `none`, a verifier principal distinct from the execution principal, and at least one verifier evidence reference. Higher-impact profiles may prohibit `same_process_declared` under policy.

## Replacement semantics

An envelope with `continuity.mode = replacement` must:

- identify the predecessor envelope;
- state the replacement reason;
- preserve the same World and Task;
- use a new envelope and episode identity; and
- link durable continuation evidence.

The predecessor and replacement may use different harness, gateway, provider, model, or verifier components. Private prose handoff is not sufficient continuity evidence.

## Sensitive-data exclusions

The envelope must never contain:

- credential values, API keys, tokens, passwords, cookies, or private keys;
- private chain-of-thought or hidden reasoning;
- unrestricted prompt or response transcripts;
- raw environment-variable values;
- unredacted provider payloads.

It may contain opaque credential-profile references, content digests, classifications, bounded metrics, redacted error references, and durable Artifact/Event references.

The required `excluded_content` array is an explicit attestation and must contain exactly:

1. `credential_values`;
2. `private_reasoning`;
3. `unrestricted_prompt_transcripts`;
4. `unredacted_provider_payloads`.

## Canonical digest

`envelope_digest` is the SHA-256 digest of the canonical JSON object with the `envelope_digest` member omitted. Canonical JSON uses UTF-8, sorted object keys, no insignificant whitespace, JSON literals, and array order as recorded.

## Failure behavior

Missing or malformed identity/digest data makes the envelope invalid. Cross-field inconsistencies—verified completion without independent evidence, replacement without a predecessor, direct routing with a non-direct gateway, or forbidden sensitive field names—also invalidate it.

An invalid envelope blocks Supported/Certified dispatch. It may be retained as rejected evidence but never repaired in place.

## Conformance fixtures

The P1.01 fixture set covers:

1. direct provider execution;
2. hosted-gateway fallback execution;
3. local model execution; and
4. replacement Actor/model continuation.

Semantic negative tests cover invalid direct routing, unverifiable completion, incomplete replacement evidence, digest mismatch, and recursively forbidden sensitive fields.
