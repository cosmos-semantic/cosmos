# Cosmos Currency Maintenance

**Task:** P5.04  
**Status:** Normative Phase 5 maintenance contract

## Purpose

Currency maintenance repeatedly evaluates whether active/stale Knowledge remains current under Phase 4 policy.

Phase 5 schedules and invokes checks. Phase 4 defines what stale/reverified means.

## Job types

- `currency_scan`
- `source_revision_check`
- `dependency_currency_check`
- `expiry_check`
- `owner_review_check`
- `reverification`

## Selection for evaluation

A Knowledge record enters a currency job when at least one applies:

- its CurrencyPolicy has a due review time;
- verification age threshold is reached;
- authoritative source signals revision change;
- dependency/version changed;
- domain expiry is reached;
- owner/steward requested review;
- contradiction evidence requests currentness review;
- prior state is stale and reverification evidence becomes available.

## Schedule descriptor

Phase 5 defines semantic schedule intent:

~~~text
CurrencyCheckSchedule
- policy_id
- selector
- trigger_kind
- due_at / interval / source_event
- priority
- last_checked_at
~~~

This does not choose cron, queues, cloud schedulers, or workers.

## Verification-age job

Input:
- current time;
- temporal.verified_at;
- policy max age.

Output:
- current;
- stale;
- unresolved;
- not_applicable.

The result must match P4.06 CurrencyPolicy semantics.

## Source-revision job

For external authority:

1. resolve authoritative source locator;
2. obtain source revision/current observation where available;
3. compare with verified revision;
4. preserve external authority;
5. emit CurrencyResult.

If source is unavailable:
- result = unresolved;
- never assume unchanged/current.

## Dependency/version job

Evaluate explicit dependency/version conditions only.

A changed dependency does not automatically stale every connected Knowledge item.

Selection requires:
- declared dependency relation/profile;
- compatibility/currentness rule.

## Domain-expiry job

Evaluate explicit expiry/effective-until/review deadlines.

No implicit universal TTL.

## Owner-review job

An authorized review flag may enqueue currentness evaluation.

It does not itself prove the Knowledge false.

## Stale plan

When P4.06 deterministically returns stale:

Create a SemanticUpdatePlan:

~~~text
operation = request_lifecycle_transition
from = active
to = stale
currency_policy = ...
evidence_refs = ...
~~~

Application mode:
- `auto_apply_eligible` only where Phase 4 authority policy permits deterministic active → stale;
- otherwise proposal_only.

## Unresolved currentness

If currentness cannot be established:

- emit finding `currency_unresolved`;
- for high-impact governing Knowledge, policy may propose stale;
- never silently refresh verified_at;
- never assume current.

## Reverification job

For stale Knowledge:

Inputs:
- Phase 4 reverification policy;
- fresh evidence/source revision;
- authority/validator;
- scope;
- contradiction state.

Outputs:
- pass;
- fail;
- unresolved.

If pass:
- create stale → active transition plan only if Phase 4 conditions permit.

If meaning changed:
- create CandidateProposal for new Knowledge;
- do not rewrite stale statement.

## Incremental versus batch

### Incremental

Triggered by:
- source revision event;
- dependency event;
- owner flag;
- new contradiction evidence.

Evaluates only affected records/scopes.

### Batch

Evaluates a selector set:
- due review items;
- all external snapshots of a profile;
- all active Knowledge in a bounded domain.

Batch jobs still emit per-record policy evidence.

## Changed-state handoff

Applied stale/reverify transitions add affected refs/scopes to ChangedStateSet.

That triggers:
- derivative invalidation;
- selective context-reachability regression.

## Idempotency

Repeated evaluation of unchanged source/currentness state:

- produces same CurrencyResult;
- does not repeatedly mutate lifecycle state;
- may record no_change evidence according to policy.

## Scheduling boundary

Phase 5 defines:
- what needs checking;
- when semantically due/triggered;
- what input/output means.

Phase 7 later provides production job execution infrastructure.

## Verification

**PASS:** every result references Phase 4 CurrencyPolicy.

**PASS:** unavailable freshness never becomes assumed currentness.

**PASS:** deterministic stale/reverify transitions use explicit update plans.

**PASS:** changed meaning becomes new candidate rather than historical rewrite.

**PASS:** batch/incremental checks preserve the same lifecycle semantics.

Next: **P5.05 — Define contradiction, duplicate, and overlap maintenance scans**.
