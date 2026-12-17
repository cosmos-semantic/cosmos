# Cosmos Maintenance Evidence

**Task:** P5.08  
**Status:** Normative Phase 5 audit contract

## MaintenanceRunEvidence

Every run records enough durable evidence to answer:

> What did maintenance inspect, find, propose, apply, rebuild, verify, and leave unresolved?

Logical structure:

~~~text
MaintenanceRunEvidence
- run_id
- mode
- policy_versions
- baseline_revision
- final_revision
- started_at
- completed_at
- run_state
- health
- job_results[]
- findings[]
- update_plans[]
- applied_plan_ids[]
- proposal_only_plan_ids[]
- changed_state
- derivative_builds[]
- reachability_results[]
- checkpoints[]
- diagnostics[]
~~~

## Job evidence

Each job records:
- input selector/revision;
- source revisions;
- policy version;
- result;
- findings/plans;
- changed refs;
- duration/time metadata;
- errors/unresolved reasons.

## Apply evidence

For each applied canonical plan:
- plan ID;
- expected state/revision;
- authority/policy decision;
- actual resulting revision;
- affected refs;
- transition/provenance evidence.

## Proposal-only evidence

Protected/unresolved plans remain visible with:
- why they were not applied;
- what approval/evidence is missing;
- whether maintenance health is affected.

## Derivative evidence

Record:
- surface ID/type;
- builder version;
- source canonical revision;
- digest/entry count;
- full/incremental;
- parity/rebuild result.

## Reachability evidence

Record:
- selected test cases;
- before/after revisions;
- regressions;
- expected changes;
- severity;
- causing changed refs/update plans.

## Completion evidence

A run may claim `complete` only when:
- all required jobs have terminal results;
- final canonical revision is known;
- derivative/reachability requirements for the profile ran or were validly skipped;
- final health was computed.

## Historical preservation

Later runs do not overwrite old run evidence.

Run evidence is append-only audit history even when derivative summaries/indexes are rebuilt.

## Authority

Maintenance evidence is derived/audit state.

It does not become canonical Knowledge authority.

## Privacy / model neutrality

Evidence contains policy decisions and observable reasons, not private chain-of-thought.

## Verification

**PASS:** every run can be reconstructed from baseline to final revision.

**PASS:** applied and unapplied plans are distinguishable.

**PASS:** derivative/reachability evidence is tied to the canonical revision it verified.

**PASS:** false completion is structurally detectable.
