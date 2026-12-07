# Cosmos Capability Envelope

**Task:** P6.08  
**Status:** Normative Phase 6 authority projection contract

## Purpose

A Capability Envelope is the execution-specific, derived projection of current authority for one Actor in one bounded execution context.

It is not a new source of authority.

## Envelope identity

Logical structure:

~~~text
CapabilityEnvelope
- envelope_id
- actor_ref
- principal_ref
- task_ref / session_ref / maintenance_run_ref
- source_capability_refs[]
- source_approval_refs[]
- source_delegation_refs[]
- policy_revision
- generated_at
- valid_until
- allowed_effects[]
- denied_effects[]
- approval_gated_effects[]
- evidence_obligations[]
- revalidation_requirements[]
- envelope_digest
~~~

## Effect entry

~~~text
EnvelopeEffect
- action
- resource_scope
- constraints
- validity
- evidence_requirements[]
- high_impact_class
- source_refs[]
~~~

## Derived authority

The envelope is derived from:

- current principal-to-Actor binding;
- current Capability records;
- delegation;
- approvals;
- revocations;
- policy;
- execution context.

If source authority changes, the envelope may become stale.

The envelope cannot outlive or override its sources.

## Execution-context binding

An envelope is bound to its declared:

- Actor/principal;
- Task;
- Session;
- MaintenanceRun;
- policy revision;
- validity window.

Reusing it in another context is not allowed unless policy explicitly defines compatible reuse.

## Allowed effects

Allowed entries describe effect classes the runtime may submit to the enforcement point.

Runtime still validates the specific AttemptedEffect against:

- action;
- resource;
- parameters;
- currentness;
- high-impact requirements.

Envelope presence alone is not a performed-effect authorization receipt.

## Denied effects

Explicit deny projections may be included to make runtime constraints inspectable.

A denied entry cannot be removed by an Actor/model request.

## Approval-gated effects

An approval-gated entry describes an effect for which base capability exists but valid scoped approval is still required.

Runtime cannot treat this as allow.

## Evidence obligations

The envelope carries evidence requirements that execution must return.

Examples:

- resulting resource revision;
- tool receipt;
- deployment ID;
- external operation ID;
- verification artifact;
- performed-effect record.

## Envelope narrowing

Runtime may narrow an envelope for safety.

Examples:
- smaller path scope;
- fewer actions;
- shorter validity;
- stricter rate/size limits.

Runtime must never widen it.

## Envelope regeneration

Generate a fresh envelope when:

- principal changes;
- Task/Session/run changes;
- Capability changes;
- delegation changes;
- approval state changes;
- revocation occurs;
- policy revision changes materially;
- existing envelope expires.

## Envelope digest

A deterministic digest over semantic authority content may be used to bind:

- execution package;
- authorization evidence;
- performed-effect reconciliation.

The digest proves envelope identity, not source authority currentness.

## Secret separation

Envelope may reference credential handles.

It must not contain raw secret material as ordinary semantic content.

## Model visibility

The model may receive a human/machine-readable description of the envelope so it can choose actions intelligently.

Seeing the envelope does not let the model edit or enlarge it.

## Verification

**PASS:** envelope is derived authority, not canonical authority.

**PASS:** envelope is bound to Actor and execution context.

**PASS:** runtime may narrow but not widen authority.

**PASS:** approval-gated entries remain non-executable until approved.

**PASS:** credential handles remain separate from secret material.
