# Cosmos High-Impact Effects and Evidence Obligations

**Task:** P6.07  
**Status:** Normative Phase 6 authority contract

## Purpose

Some effects are more consequential than ordinary reads or bounded reversible writes.

Phase 6 strengthens authorization and evidence requirements for those effects without prescribing private reasoning.

## High-impact classification

An effect is high-impact when one or more are true:

- destructive or difficult to reverse;
- externally visible or communicative;
- changes production/runtime state;
- changes protected canonical/governance state;
- moves money/value;
- exposes sensitive credential/data scope;
- materially affects multiple users/systems;
- crosses a declared organizational approval boundary.

## Reference high-impact classes

### H1 — destructive state change

Examples:
- delete file/resource;
- overwrite canonical record;
- delete repository/branch;
- irreversible external delete.

### H2 — production/deployment effect

Examples:
- deployment.execute;
- production configuration write;
- rollout/rollback.

### H3 — publication/communication effect

Examples:
- send external message;
- publish public artifact;
- submit external filing.

### H4 — financial/value movement

Examples:
- transfer/payment;
- purchase;
- billing/subscription modification.

### H5 — protected governance mutation

Examples:
- activate/supersede protected policy/rule/decision;
- approve protected maintenance mutation;
- change authority/capability policy.

### H6 — credential/security-sensitive effect

Examples:
- credential use outside ordinary low-risk profile;
- permission/admin changes;
- secret rotation;
- security-policy mutation.

## Reference authorization default

High-impact effects require:

1. a matching base Capability;
2. no applicable deny;
3. explicit scoped approval unless a profile explicitly defines safe automatic operation;
4. current resource/effect state;
5. declared evidence obligations.

The existence of a base allow alone is insufficient under the reference high-impact profile.

## Dry-run / preview

A preview/dry-run:

- may compute intended changes;
- may validate parameters;
- may generate a plan/diff;
- must not cause the external/canonical mutation.

Dry-run authority does not imply apply authority.

A dry-run result is not evidence that the real effect occurred.

## Pre-effect evidence

High-impact authorization may require:

- target identity/revision;
- change plan/diff;
- current state snapshot;
- approval record;
- expected impact;
- rollback/compensation reference where applicable;
- amount/recipient for financial effects;
- artifact digest for deployment/publication.

Pre-effect evidence is used to ensure the approval matches the actual effect.

## Post-effect evidence

Successful execution must return evidence appropriate to the effect:

- external system receipt/result ID;
- resulting resource revision/hash;
- deployment identifier/status;
- message/publication ID;
- transaction/operation reference;
- changed-state refs;
- verification result.

## Evidence-required completion

A high-impact Task/effect cannot be durably marked complete merely because the model/runtime says "done."

If required post-effect evidence is missing:

- effect outcome = unresolved or incomplete according to profile;
- durable Task completion must not falsely claim verified success.

## Requested versus actual effect

Post-effect reconciliation checks:

- actual action;
- actual target;
- actual parameters/amounts;
- resulting revision;
- approval scope;
- evidence obligations.

Mismatch becomes an authorization/effect violation.

## Partial/failed effect

A partial or failed high-impact effect must record:

- what was attempted;
- what actually changed;
- what did not change;
- error/failure evidence;
- resulting state where known;
- whether compensation/rollback is required.

Do not assume atomic success.

## Approval freshness

For high-impact effects, approval becomes stale when material effect inputs change.

Examples:
- deployment artifact digest changed;
- target branch head changed;
- recipient/amount changed;
- protected successor Knowledge changed;
- deletion target set changed.

Fresh authorization/approval is required.

## Protected Knowledge and maintenance

A Phase 5 SemanticUpdatePlan marked `auto_apply_eligible` may still be high-impact at the technical effect layer.

Example:

- lifecycle policy says a transition is semantically eligible;
- actual write touches protected governance state.

Phase 6 can still require high-impact approval/evidence.

Semantic eligibility does not bypass effect classification.

## High-impact read effects

Most reads are not high-impact.

A domain may classify a read as high-impact when it exposes:
- sensitive secrets;
- restricted personal/business data;
- privileged security material.

Such classification must be explicit in policy/profile.

## No reasoning restriction

High-impact classification does not require a special reasoning prompt.

The model may freely consider options.

The boundary constrains only the effect that may be caused.

## Verification

**PASS:** destructive/high-impact effects receive stronger authorization/evidence requirements.

**PASS:** dry-run never counts as the external mutation.

**PASS:** missing post-effect evidence prevents false verified completion.

**PASS:** material target/parameter changes invalidate stale approval.

**PASS:** Phase 4/5 semantic eligibility cannot bypass Phase 6 high-impact controls.

Next: **P6.08 — Define Capability Envelope and runtime enforcement contract**.
