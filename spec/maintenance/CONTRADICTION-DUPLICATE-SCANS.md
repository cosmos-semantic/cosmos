# Cosmos Contradiction, Duplicate, and Overlap Maintenance Scans

**Task:** P5.05  
**Status:** Normative Phase 5 maintenance contract

## Purpose

Maintenance scans generate bounded candidate comparisons and apply the settled Phase 4 contradiction/duplicate policy.

Detection is not resolution.

## Scan outputs

~~~text
SemanticScanResult
- scan_id
- scan_kind
- candidate_pairs_evaluated
- findings[]
- dismissed[]
- unresolved[]
- policy_version
- source_revision
~~~

## Candidate-pair generation

Phase 5 must not compare every Knowledge item with every other item blindly.

Candidate pairs are generated from one or more bounded signals:

- overlapping scope refs;
- same governed subject;
- same Knowledge class/profile;
- shared canonical subject relation;
- same external source key;
- lexical/semantic similarity index hit;
- explicit `core.contradicts` neighbor;
- supersession neighborhood;
- newly introduced candidate against existing active/validated Knowledge;
- implementation observation against governing policy/rule/decision.

An accelerator only proposes pairs. Phase 4 semantic evaluation decides the result.

## Prefilters

Before expensive semantic comparison, use:

### Scope prefilter
Skip or downgrade pairs with disjoint declared scope unless one policy is explicitly global.

### Time prefilter
Historical/non-overlapping effective periods are not current contradictions by default.

### Authority prefilter
Different authority domains may indicate:
- legitimate parallel facts;
- source discrepancy;
- unresolved authority conflict.

Authority difference is not automatic dismissal.

### Lifecycle prefilter
Superseded/stale historical Knowledge is not compared as peer active governance unless the scan concerns history/lineage.

## Scan kinds

### exact_duplicate_scan

Detects likely same semantic assertion + same scope + same current role.

Deterministic exact matches may use canonical normalized fields and source keys.

### probable_duplicate_scan

Uses bounded semantic similarity and scope/authority evidence.

Result remains a finding, not an identity merge.

### overlap_scan

Detects partial semantic/scope overlap that may create duplicate authority or unnecessary fragmentation.

### contradiction_scan

Invokes Phase 4 contradiction evaluation on candidate pairs.

### implementation_policy_scan

Compares observed implementation/operational state with governing policy/rule/decision.

A mismatch becomes:
`implementation_discrepancy`

not automatically "policy contradiction."

## Finding structure

~~~text
MaintenanceFinding
- finding_id
- kind
- refs[]
- scope_refs[]
- evaluation_result
- severity
- evidence_refs[]
- policy_version
- recommended_action
- application_mode
~~~

## Resolution boundary

The scan may recommend:

- dismiss;
- request review;
- mark candidate as possible duplicate;
- attach contradiction relation plan;
- propose stale review;
- propose supersession review;
- propose consolidation review.

It may not automatically:

- choose which current governing assertion is correct;
- merge canonical IDs;
- delete Knowledge;
- rewrite a statement;
- activate a challenger;
- supersede protected Knowledge.

## Safe auto-dismiss

A candidate pair may be auto-dismissed when deterministic policy proves:

- scope disjoint;
- effective time non-overlapping and historical relationship is expected;
- exact same pair/finding already evaluated at same revisions;
- one item is a derivative copy pointing to canonical source and the scan is specifically for duplicate authority.

Dismissal evidence must record the rule.

## Exact duplicate handling

When a new candidate exactly duplicates existing canonical Knowledge:

- create finding;
- recommend `not_promoted_duplicate`;
- new evidence may attach to canonical record through an update plan;
- do not create/activate second authority.

## Review queue

Unresolved findings include:

- conflicting active governors;
- probable duplicates;
- partial overlap;
- authority conflict;
- ambiguous scope;
- potential semantic correction;
- consolidation candidate.

The review queue is derived maintenance state.

It is not authority.

## Pair-generation idempotency

Same pair + same source revisions + same policy version yields the same finding key.

Reference key uses canonical ordered refs plus scan kind/policy version.

## Incremental scanning

ChangedStateSet drives selective scans:

- newly created/updated Knowledge → compare to overlapping current Knowledge;
- lifecycle change → reevaluate local contradiction/duplicate neighborhood;
- scope change → regenerate affected pairs;
- new implementation observation → compare to governing rules for that scope.

## Full scan

A bounded domain full scan may regenerate all candidate pairs using indexes/prefilters.

This remains deterministic under a fixed graph/index/policy revision.

## Evidence

Every finding must preserve:
- pair refs;
- source revisions;
- prefilter result;
- Phase 4 evaluation result;
- reason codes;
- scope/time/authority comparison.

## Verification

**PASS:** candidate pairs are bounded by semantic/index signals rather than blind all-pairs comparison.

**PASS:** scope/time prefilters prevent known false conflicts.

**PASS:** detection never silently resolves contradictions or merges IDs.

**PASS:** exact duplicate findings can prevent duplicate promotion while preserving evidence.

**PASS:** review queues are derivative and non-authoritative.

Next: **P5.06 — Define derivative index, map, and navigation rebuilding**.
