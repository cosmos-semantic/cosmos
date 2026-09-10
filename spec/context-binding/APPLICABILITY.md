# Cosmos Applicability and Scope Evaluation

**Task:** P3.04  
**Status:** Normative Phase 3 context-binding contract

## Purpose

Applicability determines whether a discovered candidate is semantically eligible to govern or inform the current Task.

Applicability is not relevance ranking.

A candidate is classified as:

- `applicable`
- `not_applicable`
- `unresolved`

## Inputs

For each candidate:

- Task and Task anchors;
- candidate Node/Edge;
- discovery path(s);
- scope references;
- authority class/source;
- lifecycle representation;
- temporal metadata;
- relation semantics;
- BindingPolicy version.

## Applicability result

~~~text
ApplicabilityResult
- candidate_ref
- status: applicable | not_applicable | unresolved
- reasons[]
- matched_scope_refs[]
- mismatched_scope_refs[]
- temporal_result
- authority_result
- lifecycle_result
- governing_path
- policy_version
~~~

## Evaluation order

The reference policy evaluates in this order:

1. integrity eligibility;
2. explicit governing relationship;
3. semantic scope;
4. temporal validity;
5. lifecycle representation;
6. authority/source suitability;
7. relation-path semantics;
8. unresolved ambiguity.

A later negative hard exclusion can override a prior positive signal unless the candidate is required to surface a conflict/history condition.

## 1. Integrity eligibility

A candidate with unresolved/broken internal references or invalid ontology state is not silently used.

Result:
- `unresolved` if the defect may be repaired/clarified;
- binding-level integrity failure if it affects mandatory context.

## 2. Explicit governing relationship

An applicable direct path such as:

~~~text
Task/Anchor --core.governed_by--> Knowledge
~~~

is a strong applicability assertion.

It does not override:
- explicit stale/superseded state;
- temporal expiration;
- broken authority/integrity.

Instead such conflicts become `unresolved` or historical/conflict context.

## 3. Semantic scope

### Direct scope match

For Knowledge, any `scope_refs` member that equals:
- the Task;
- a Task anchor;
- a Node on an explicit Task target/change path

is a direct scope match.

### Graph scope match

A scope ref may match an anchor through a declared scope-bearing semantic path, such as:
- container/project relationship;
- system/subsystem relationship;
- implementation relationship.

The exact accepted scope path must be defined by the BindingPolicy and recorded.

### Empty scope

An empty Knowledge `scope_refs` array means no Node-specific scope assertion exists in that field.

It is **not** equivalent to "global."

Applicability must then rely on authority.scope, governing Edge, relation path, or other explicit evidence.

### Scope mismatch

If a Knowledge item declares scope refs and none intersects the Task/anchor scope under the policy, classify `not_applicable` unless the item is being bound for history/conflict/evidence rather than active governance.

## 4. Temporal validity

Given a binding evaluation time `T`:

A record with:
- `effective_from > T` is not currently applicable;
- `effective_until <= T` is not currently applicable;
- no effective bounds is temporally undecided by those fields.

External observations may have `observed_at`; freshness requirements are domain/policy inputs, not universal Phase 3 constants.

If freshness is required and the observation age exceeds the declared threshold, applicability becomes `unresolved` or `not_applicable` according to policy.

## 5. Lifecycle representation

Phase 3 observes, but does not transition, Knowledge lifecycle state.

Reference treatment:

| lifecycle_state | Active Task applicability |
|---|---|
| `active` | eligible |
| `validated` | eligible only if policy explicitly permits validated-but-not-active informational use; not mandatory governance by default |
| `candidate` | not applicable as governing truth; may be evidence/research candidate for a Task explicitly evaluating it |
| `stale` | not current governing context; may bind as unresolved/history warning |
| `superseded` | not current governing context; may bind as history/conflict evidence |

Phase 4 owns transitions and validation rules.

## 6. Authority suitability

Authority does not mean relevance, but it affects how a candidate may be used.

### Cosmos authority

Eligible as canonical Cosmos semantic state within scope.

### External authority

Eligible as an observation/reference to externally authoritative state.

The ContextBundle must preserve that external authority.

### Derived authority

Eligible as a navigation/summary/projection aid only if:
- canonical sources remain traceable;
- the derived record is not substituted for required authoritative source context where authority matters.

If a canonical source is required but unavailable, result is `unresolved`, not "derived becomes canonical."

## 7. Relation-path semantics

A candidate discovered through a relation path must have a path whose semantics support the proposed use.

Examples:

- `governed_by` → strong governance applicability
- `requires` → strong constraint/dependency applicability
- `implemented_in` → implementation Artifact applicability
- `supports` → evidence/support applicability
- `supersedes` → likely current/historical applicability requiring direction/lifecycle interpretation
- `references` → weak informational applicability, not governance by itself
- `contains` → structural proximity only; does not automatically make every contained Node relevant

## Applicable use role

Applicability is evaluated for a **use role**:

- `governing`
- `constraint`
- `supporting`
- `artifact`
- `history`
- `reference`

The same candidate may be:
- not applicable as `governing`;
- applicable as `history`.

Example: superseded decision.

## Unknown/unresolved applicability

Return `unresolved` when:
- scope is ambiguous;
- authority source cannot be resolved;
- lifecycle/currentness conflicts with governing relation;
- external observation freshness is required but unknown;
- multiple plausible semantic interpretations remain.

Unresolved does not silently downgrade into optional context when governance may be affected.

## Applicability versus relevance

Applicability asks:

> Is this candidate semantically eligible for this Task/use role?

Relevance asks:

> Among applicable non-mandatory candidates, how valuable is this item relative to context cost?

Therefore:
- not applicable items never enter optional ranking;
- unresolved mandatory candidates must be surfaced or cause failure;
- applicable items may still be omitted if optional and not needed for sufficiency.

## Determinism

Given the same:
- graph revision;
- candidate;
- Task/anchors;
- evaluation time;
- BindingPolicy;

the same applicability classification and reasons must result.

## Verification examples

### Active scoped policy

Policy Knowledge:
- lifecycle = active
- scope_refs includes Authentication Subsystem
- Task changes Authentication Subsystem

Result: `applicable` for governing role.

### Superseded decision

Decision Knowledge:
- lifecycle = superseded
- Task concerns current authentication

Result:
- `not_applicable` as governing;
- potentially `applicable` as history if needed.

### External pipeline snapshot

Artifact:
- authority = external
- observed_at is within declared forecast freshness threshold

Result: `applicable` as artifact/supporting input while preserving external authority.

### Unscoped unrelated policy

Policy has scope_refs pointing only to Project B; Task anchors only Project A.

Result: `not_applicable`.

## Verification gates

**PASS:** candidates have ternary applicability classification with durable reasons.

**PASS:** lifecycle transition behavior remains Phase 4; Phase 3 only interprets represented state for current binding.

**PASS:** applicability is evaluated before and independently from optional relevance ranking.

## Conclusion

Applicability semantics are fixed.

Next: **P3.05 — Define governing context, precedence, and conflict handling**.
