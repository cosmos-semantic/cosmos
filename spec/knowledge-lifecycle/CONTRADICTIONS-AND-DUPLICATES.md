# Cosmos Contradictions, Duplicates, and Semantic Overlap

**Task:** P4.07  
**Status:** Normative Phase 4 lifecycle contract

## Purpose

This contract answers two distinct questions:

1. Do two Knowledge assertions conflict?
2. Do two Knowledge assertions duplicate or overlap one another?

These must not be conflated.

## Contradiction categories

### C1 — direct semantic contradiction

Two assertions cannot both be true/governing within the same effective scope and time.

Example:

- "Authentication requires MFA."
- "Authentication must not use MFA."

### C2 — scope conflict

Statements appear contradictory only if their scopes overlap.

If one rule applies to Project A and another to Project B, they may both be valid.

### C3 — temporal conflict

Statements differ because they apply at different times.

A historical rule and its later replacement are not necessarily an unresolved contradiction.

### C4 — authority/source conflict

Different authoritative sources assert incompatible current state for the same scope.

This is unresolved until authority policy/source state establishes precedence or a governed decision resolves it.

### C5 — implementation-versus-policy discrepancy

Observed implementation state conflicts with an active policy/rule/decision.

This is usually not "two competing policies."

It is a discrepancy between:
- what should govern;
- what currently exists.

Both should remain visible.

## Contradiction evaluation

Logical result:

~~~text
ContradictionEvaluation
- left_ref
- right_ref
- result:
    no_conflict
    confirmed_conflict
    compatible_by_scope
    compatible_by_time
    implementation_discrepancy
    unresolved
- overlapping_scope_refs[]
- time_overlap
- authority_comparison
- evidence_refs[]
- reason_codes[]
- policy_version
~~~

## Confirmed contradiction

A confirmed semantic contradiction requires:

1. comparable subject/semantic claim;
2. overlapping scope;
3. overlapping effective time or currentness;
4. incompatible assertions;
5. sufficient evidence to establish the incompatibility.

When confirmed, represent the graph relationship with:

~~~text
Knowledge A --core.contradicts--> Knowledge B
~~~

using the Phase 2 symmetric canonical-order rule.

The Edge records the contradiction; it does not decide which assertion wins.

## Unresolved contradiction

If conflict is plausible but:
- scope is unclear;
- authority is unresolved;
- evidence is insufficient;
- currentness is unclear;

result = `unresolved`.

For activation of governing Knowledge:
- unresolved contradiction within the proposed governing scope blocks activation under the reference policy.

The binder may surface unresolved context, but Phase 4 does not arbitrarily choose a winner.

## Activation behavior

### Existing active Knowledge + candidate/validated challenger

If the challenger would govern overlapping scope and conflict is confirmed/unresolved:

- challenger cannot become active until contradiction policy is resolved;
- existing active Knowledge remains in its current state unless staleness/supersession policy separately changes it.

### Two active conflicting records discovered later

Do not silently demote one.

Instead:
- record contradiction;
- evaluate authority/currentness;
- potentially mark one/both stale if currency policy supports that;
- require governed resolution/supersession.

## Duplicate categories

### D1 — exact semantic duplicate

Same durable assertion, same scope, same effective semantics, no independent reason for multiple canonical identities.

### D2 — probable duplicate

High semantic similarity and overlapping scope/evidence, but identity equivalence not proven.

### D3 — partial overlap

One assertion covers only part of another assertion's meaning/scope.

### D4 — derived/copy duplicate

A generated summary/cache/context copy repeats canonical Knowledge.

This should remain derived and never become a second canonical authority.

### D5 — legitimate parallel record

Similar wording but distinct semantic identity due to:
- different scope;
- different time;
- different source authority;
- different decision identity;
- different evidentiary purpose.

## Duplicate evaluation

~~~text
DuplicateEvaluation
- refs[]
- result:
    exact_duplicate
    probable_duplicate
    partial_overlap
    derived_copy
    distinct
    unresolved
- canonical_candidate_ref
- scope_comparison
- time_comparison
- authority_comparison
- evidence_refs[]
- reason_codes[]
~~~

## No silent merging

Detection never performs identity merge automatically.

Prohibited:
- deleting one record because text is similar;
- changing IDs;
- overwriting provenance;
- combining two policies without approval;
- making a derived summary canonical.

## Candidate intake duplicate behavior

If a new candidate is an exact duplicate of existing active/validated Knowledge:

Reference policy:
- do not activate a second canonical copy;
- record `not_promoted_duplicate`;
- attach genuinely new evidence/provenance to the existing Knowledge when policy permits;
- preserve the intake decision.

For probable duplicate/partial overlap:
- candidate remains candidate;
- require explicit semantic evaluation.

## Consolidation decision

When humans/policy decide two existing records should be consolidated:

- choose one canonical continuing identity only if semantic identity continuity is justified;
- preserve all provenance/evidence links;
- other identity remains historical/addressable and may be superseded/redirected through governed relations;
- never erase the fact that two identities previously existed.

P4.08 owns supersession mechanics.

## Derived-copy rule

ContextBundles, summaries, indexes, caches, generated maps, and search projections:

- may contain equivalent text;
- are not canonical duplicate Knowledge;
- must point back to authority;
- should not enter duplicate-authority resolution as peer canonical truth.

## Scope/time false-positive protection

Before classifying contradiction or duplicate, compare:

- scope refs;
- authority scope;
- effective_from/effective_until;
- source revision;
- lifecycle state.

This prevents:
- old vs new from being misclassified as unresolved current contradiction;
- Project A policy from conflicting with Project B policy merely due to wording.

## Confidence boundary

Similarity/conflict confidence may be used diagnostically under a named profile.

It cannot:
- auto-merge;
- auto-delete;
- resolve a governing contradiction;
- override authority.

## Automation boundary

Phase 4 defines the semantic evaluation.

Phase 5 later automates:
- scanning;
- candidate pair generation;
- similarity detection;
- contradiction/duplicate checks;
- review queues.

## Failure-mode protection

Protects:
- FM-05 contradictory knowledge;
- FM-06 duplicate authority;
- FM-08 silent drift;
- FM-11 graph sprawl;
- FM-13 maintenance corruption;
- FM-15 derived-view authority inversion.

## Verification

**PASS:** contradiction types distinguish scope/time differences from true conflicts.

**PASS:** unresolved governing conflicts block activation rather than being ranked away.

**PASS:** duplicate detection never silently merges canonical identities.

**PASS:** derived copies remain non-authoritative.

**PASS:** scanning/automation remains Phase 5.

Next: **P4.08 — Define supersession, rejection, and lifecycle transition evidence**.
