# Cosmos Binding Semantics

**Task:** P3.01  
**Status:** Normative Phase 3 context-binding contract

## Central rule

> **Finding is not binding.**

Cosmos succeeds only when semantic state that actually governs or materially informs a Task is delivered in the ContextBundle used for that Task.

## Vocabulary

### Discoverable

A record is **discoverable** when a permitted navigation/index mechanism can locate it from the environment.

Discoverability alone says nothing about Task relevance.

### Candidate

A **candidate** is a discoverable record admitted into the Task's binding pipeline for evaluation.

Candidate status means "worth evaluating," not "should bind."

### Applicable

A candidate is **applicable** when its scope, semantic relationship, authority, lifecycle representation, temporal validity, and Task circumstances do not exclude it from governing or informing the Task.

Applicability is ternary:
- `applicable`
- `not_applicable`
- `unresolved`

### Governing / mandatory

A record is **governing** when the semantic environment says the Task or one of its anchors is governed, constrained, or authoritatively bounded by it.

A **mandatory** item is context that must bind if the Task proceeds.

Mandatory context may include:
- applicable governing Knowledge;
- explicit Task constraints;
- required authority/source information;
- Capability semantics necessary to describe the Task's effect boundary;
- unresolved conflicts that must be surfaced to the Actor.

Mandatory context cannot be dropped by optional-context ranking or budget pressure.

### Relevant

An applicable non-mandatory record is **relevant** when it has enough semantic value to improve Task execution relative to its context cost.

Relevance is a selection concern, not authority.

### Selected

A record is **selected** when the binding algorithm has chosen it for the final semantic ContextBundle.

Every mandatory applicable item must be selected unless binding fails closed.

### Bound

A record is **bound** when it appears in, or is resolvably referenced by, the ContextBundle handed to the execution boundary.

Selected-but-not-delivered is not bound.

### Omitted

A record is **omitted** when it was a candidate or expected mandatory item but is absent from the final bound ContextBundle.

Omission can be:
- correct optional omission;
- intentional exclusion because not applicable;
- unresolved exclusion;
- erroneous omission.

### Unreachable

A record is **unreachable** for a Task when the permitted discovery/anchoring path cannot locate it even though test expectations say it should be reachable.

Unreachable is a discovery/routing failure, not a model failure.

### Sufficient

A ContextBundle is **sufficient** when:
1. every applicable mandatory item is bound;
2. unresolved mandatory conflicts are surfaced;
3. selected optional context meets the declared sufficiency rule;
4. no known required source/authority information is missing;
5. the bundle remains within the semantic budget rules or fails explicitly if mandatory context itself exceeds budget.

### Minimum sufficient

A bundle is **minimum sufficient** when it is sufficient and no included optional item can be removed without violating the declared sufficiency rule.

"Minimum" does not mean smallest byte count at all costs. Mandatory context is never removable merely to reduce size.

### Reachable

A record is **reachable** when the binding pipeline can prove a path from Task anchoring through discovery/applicability to the record.

### Reachability success

A required item passes a reachability test only if it is:
- discoverable from the Task anchors;
- admitted as candidate;
- classified applicable;
- classified mandatory when expected;
- selected;
- bound.

Stopping earlier is not success.

## Binding pipeline states

~~~text
environment record
      ↓
discoverable
      ↓
candidate
      ↓
applicable / not_applicable / unresolved
      ↓
mandatory or optional
      ↓
selected / omitted
      ↓
bound
~~~

A record may fail at any transition. The Binding Record must later preserve enough evidence to identify the failing transition.

## Success criteria

A binding run succeeds when all of the following are true:

1. Task anchors are resolved or an explicit anchor failure is returned.
2. Candidate discovery is bounded and explainable.
3. Applicability is recorded for every candidate that can affect selection.
4. Every applicable mandatory item is selected.
5. Every selected item is actually bound.
6. Derived context preserves source authority/provenance.
7. Unresolved governing conflicts are surfaced.
8. Optional selection obeys the declared sufficiency and budget rules.
9. The binding result is reproducible from durable Task/graph state and declared binding policy.
10. No success criterion depends on inspecting private chain-of-thought.

## Failure classes

### BF-01 — Under-binding

Applicable context that materially informs the Task is omitted such that declared sufficiency fails.

### BF-02 — Mandatory omission

Applicable mandatory/governing context is not bound.

Severity: **critical**.

### BF-03 — Over-binding

Non-applicable or low-value optional context is bound beyond declared sufficiency/budget needs.

### BF-04 — Wrong-authority binding

A derived/cached/copied record is treated as if it were the authoritative source, or external authority is misclassified.

### BF-05 — Invalid lifecycle inclusion

Knowledge structurally marked `stale` or `superseded` is treated as current governing context without explicit historical/conflict purpose.

Phase 3 observes the lifecycle representation; Phase 4 owns transitions.

### BF-06 — Conflict suppression

Contradictory or unresolved mandatory context exists but only one side is silently presented as settled.

### BF-07 — Unreachable governor

Knowledge expected to govern the Task cannot be reached through the permitted anchoring/discovery structure.

### BF-08 — Selected-not-bound

The algorithm selects an item but the actual ContextBundle omits it.

### BF-09 — Budget-induced mandatory loss

Budget handling removes mandatory context instead of returning an explicit overflow/failure.

### BF-10 — Non-reproducible binding

The same declared inputs/policy cannot explain why the bundle differs, absent an explicitly versioned external-state change.

## Evaluation boundary

Binding quality is evaluated against semantic expectations and bundle contents.

It is **not** evaluated by asking whether the Actor "thought correctly."

A model can reason badly with a correct bundle; that is not a binding failure.

A model can produce a good answer despite a missing mandatory rule; that is still a binding failure.

## Binding result classes

A binding operation returns one of:

- `success`
- `success_with_unresolved_context` — required unresolved conflicts/uncertainty are bound and surfaced
- `failed_anchor`
- `failed_mandatory_unreachable`
- `failed_mandatory_over_budget`
- `failed_integrity`

Later tasks may add diagnostic detail without changing these semantics.

## Verification

### Gate 1 — Vocabulary is unambiguous

**PASS.** Discoverable, candidate, applicable, mandatory, relevant, selected, bound, omitted, unreachable, sufficient, and minimum sufficient are distinct.

### Gate 2 — Finding and binding differ

**PASS.** Reachability success requires the entire pipeline through final bundle delivery.

### Gate 3 — Private reasoning is irrelevant to verification

**PASS.** Success/failure depends on Task state, graph state, classification evidence, selection, and bundle contents.

## Conclusion

Binding semantics are fixed for Phase 3.

Next: **P3.02 — Define Task anchoring and semantic seed resolution**.
