# Cosmos Approvals, Elevation, Validity, and Revocation

**Task:** P6.05  
**Status:** Normative Phase 6 authority contract

## Purpose

Approval is scoped authorization evidence for an effect that policy says must not proceed automatically.

Approval is not a general-purpose permission token.

## ApprovalRecord

Logical structure:

~~~text
ApprovalRecord
- approval_id
- approver_actor_ref
- beneficiary_actor_ref
- action
- resource_scope
- task_ref / session_ref / maintenance_run_ref
- constraints
- issued_at
- valid_from
- valid_until
- usage_mode
- max_uses
- use_count
- policy_revision
- capability_refs[]
- evidence_refs[]
- state
~~~

## Approval states

- `active`
- `consumed`
- `expired`
- `revoked`
- `cancelled`

Only `active` approval may satisfy an approval gate.

## Approval binding

A valid approval must match:

- beneficiary Actor;
- attempted action;
- resource scope;
- Task/Session/MaintenanceRun context where declared;
- constraints;
- time;
- governing policy/capability revision.

Any materially changed effect requires reevaluation.

## Usage modes

### one_time

Usable once for the approved effect.

After successful authorization/effect start according to policy:
- state becomes consumed.

### bounded_reuse

Usable up to max_uses and within time/context scope.

### contextual

Reusable within one declared Task/Session/MaintenanceRun until expiry/revocation.

Reference default for high-impact effects:
- one_time unless policy explicitly says otherwise.

## Elevation

Elevation temporarily adds approval-satisfied authority inside an already-declared capability boundary.

It may:
- activate an approval-gated effect;
- narrow constraints;
- bind a specific resource/time/context.

It may not:
- create a new action not represented in governing capability/policy;
- widen resource scope;
- bypass explicit deny;
- grant authority to another Actor unless policy explicitly supports delegation.

## Approval replay protection

Approval replay is denied when:

- one-time approval is already consumed;
- context differs;
- action differs;
- resource differs/outside scope;
- constraints differ materially;
- approval expired/revoked/cancelled;
- governing policy/capability revision requires fresh approval.

## State change and reauthorization

If relevant state changes between approval and effect:

Examples:
- target resource revision changed;
- deployment artifact changed;
- branch head changed;
- amount/recipient changed;
- protected Knowledge successor changed.

Then the authorization decision must be reevaluated.

Policy may require fresh approval when change is material.

## Expiry

At or after valid_until:
- approval is unusable.

Expiry never silently renews.

## Revocation

An authorized revocation record/state invalidates future use immediately once effective.

Cached Capability Envelopes must honor revocation/currentness checks.

Revocation does not erase historical approval/effect evidence.

## Cancellation

Approver or authorized process may cancel unused approval according to policy.

Cancelled approval is not reusable.

## Approval versus capability

Approval cannot substitute for a missing base authority definition.

Reference rule:

~~~text
approval + no capability/policy eligibility != allow
~~~

Approval satisfies a gate; it does not invent arbitrary action/resource authority.

## Approval versus explicit deny

Explicit deny wins.

A normal approval cannot override deny.

A future exception/override system would require separately explicit policy and is not part of the core reference profile.

## Owner/approver unavailable

If required approver cannot be resolved or approval state cannot be verified:

`unresolved`

Effect remains non-executable.

The system must not infer approval from silence.

## Approval authority

An ApprovalRecord is valid only when the approver itself has authority to approve the effect/scope under governing policy.

Self-approval is allowed only when policy explicitly permits it.

## Approval evidence

Authorization evidence records:
- approval ID;
- approver;
- beneficiary;
- scope;
- usage state;
- policy revision;
- time;
- use/consumption result.

## Revocation evidence

Record:
- revoked capability/approval/delegation;
- revoker Actor/process;
- reason;
- effective time;
- governing authority/policy.

## Verification

**PASS:** approval is bound to Actor, effect, resource, context, and time.

**PASS:** replay outside approved scope/time/context is denied.

**PASS:** approval cannot override explicit deny or invent missing base authority.

**PASS:** revoked/expired/cancelled approval cannot produce allow.

**PASS:** materially changed effects require reauthorization.

Next: **P6.06 — Define filesystem, repository, network, credential, and tool capability profiles**.
