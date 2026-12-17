# Cosmos Staleness, Reverification, and Currency

**Task:** P4.06  
**Status:** Normative Phase 4 lifecycle contract

## Purpose

Staleness answers:

> Is this active Knowledge still current enough to behave as current Knowledge?

Stale does not mean false.

It means currentness is no longer sufficiently assured under the declared currency policy.

## CurrencyPolicy

Logical structure:

~~~text
CurrencyPolicy
- policy_id
- applies_to_classes[]
- scope_conditions
- triggers[]
- verification_max_age
- source_revision_rule
- dependency_rules[]
- expiry_rule
- reverification_policy
- version
~~~

## Staleness triggers

### S1 — verification age

If:

~~~text
evaluation_time - verified_at > verification_max_age
~~~

and the profile requires periodic verification, currentness is no longer assured.

### S2 — authoritative source revision changed

If Knowledge depends on a mutable external source and the authoritative source revision differs from the verified revision, mark currency unresolved or stale according to policy.

### S3 — dependency/version change

If the Knowledge explicitly depends on a system/version/dependency and that dependency changes outside the validated compatibility range, stale is eligible.

### S4 — explicit owner review flag

An authorized owner/steward may mark currentness for review.

The reason/evidence must be recorded.

### S5 — contradictory evidence

New credible evidence conflicts with an active Knowledge assertion.

Contradiction does not automatically pick a winner, but may make currentness uncertain enough to mark stale under policy.

### S6 — domain expiry

A domain policy may define effective expiration or review deadlines.

Example:
- temporary operational rule;
- quarterly assumption;
- source snapshot.

## No universal TTL

Cosmos does not impose one stale-after duration globally.

Examples:

### Historical immutable decision record

May have no age-based stale rule.

### External operational snapshot

May require strict freshness.

### Architectural convention

May require review on dependency/system change rather than clock age.

### Personal preference

May use long review periods or event-triggered reverification.

## Currency evaluation results

~~~text
CurrencyResult
- current
- stale
- unresolved
- not_applicable
~~~

### current

All required currentness checks pass.

### stale

At least one declared stale trigger satisfies the policy.

### unresolved

Required source/currentness data cannot be obtained or interpreted.

For current governing use, unresolved freshness must not be silently treated as current.

### not_applicable

The currency policy does not apply to this Knowledge class/scope.

## active → stale

Allowed when:

- current state = active;
- a declared staleness policy applies;
- policy returns stale;
- transition evidence identifies trigger and source evidence.

No owner approval is required under the reference profile for a deterministic staleness trigger because preserving stale Knowledge as active would create a larger safety risk.

A domain policy may require notification/review, but it cannot require the system to pretend stale state is current.

## Unknown freshness

If a Knowledge item requires freshness but:
- `verified_at` is missing;
- source revision cannot be checked;
- required dependency state is unavailable;

reference behavior:

- currency result = unresolved;
- if the Knowledge is currently active and governs high-impact work, transition recommendation = stale;
- no assumption of currentness.

## Reverification

Reverification re-runs the declared validation/currentness evidence needed to establish present currency.

Logical result:

~~~text
ReverificationDecision
- knowledge_ref
- result: pass | fail | unresolved
- policy_id/version
- evidence_refs[]
- source_revision
- validator_ref
- scope_check
- contradiction_check
- decided_at
~~~

## stale → active

Allowed only when:

1. current lifecycle state = stale;
2. reverification result = pass;
3. original statement still means the same thing;
4. scope remains valid;
5. required authority requirements are satisfied;
6. no blocking contradiction remains;
7. activation/currentness policy permits restoration.

Then:
- lifecycle_state → active;
- temporal.verified_at is updated;
- restoration Event/evidence is recorded;
- prior stale transition remains in history.

## Reverification fail

If reverification says the statement is no longer supportable:

- remain `stale`;
- record failure;
- consider candidate successor/correction/supersession under P4.08.

Do not delete or rewrite the old Knowledge to make it "correct."

## Reverification unresolved

Remain stale.

No state restoration occurs.

## Changed meaning during reverification

If evidence supports a materially different statement:

- do not mutate the stale Knowledge statement in place;
- create a new candidate Knowledge assertion;
- evaluate it normally;
- later supersede the stale predecessor if appropriate.

## Context-binding behavior

Phase 3 already defines:

- stale Knowledge is not current governing context;
- it may bind as history/warning/conflict context.

Phase 4 makes that behavior reliable by governing the stale transition.

## External-source observations

For externally authoritative mutable state:

- source revision/freshness should be part of CurrencyPolicy;
- a newer source observation may produce a new candidate/current record;
- stale copies must not override the external source.

## Temporal preservation

Staleness/reverification must preserve:

- original created_at;
- prior verified_at values in transition history;
- original evidence/provenance;
- stale trigger time;
- restoration time;
- source revisions.

Current `temporal.verified_at` may update to latest successful verification, but prior verification Events remain auditable.

## Scheduling boundary

Phase 4 defines **when a stale condition exists**.

Phase 5 later decides:
- when to run currency scans;
- how often to schedule checks;
- how to batch them;
- how to notify owners.

## Failure-mode protection

Protects:
- FM-04 stale knowledge;
- FM-08 silent drift;
- FM-13 maintenance corruption;
- FM-14 external-authority capture.

## Verification

**PASS:** staleness is driven by named policy triggers rather than arbitrary model judgment.

**PASS:** unknown freshness cannot silently become currentness.

**PASS:** stale-to-active requires reverification and preserves the stale history.

**PASS:** changed meaning creates new Knowledge instead of rewriting historical Knowledge.

**PASS:** scheduling/automation remains Phase 5.

Next: **P4.07 — Define contradiction and duplicate/overlap evaluation**.
