# Cosmos Selection and Minimum Sufficiency

**Task:** P3.06  
**Status:** Normative Phase 3 context-binding contract

## Purpose

After mandatory context is secured, Cosmos selects the smallest useful set of optional applicable context.

Selection must be:

- deterministic for the same inputs/policy;
- explainable;
- budget-aware;
- authority-preserving;
- independent of private model reasoning.

## Partition first

Every applicable candidate enters exactly one selection partition:

1. **mandatory** — already protected by P3.05;
2. **optional** — eligible for relevance scoring;
3. **historical/conflict-support** — optional unless P3.05 makes it mandatory;
4. **excluded** — not applicable or invalid;
5. **unresolved** — handled according to governing/mandatory rules.

Mandatory items are not assigned a competitive relevance score.

## Reference relevance score

The Phase 3 reference policy `cosmos.binding.reference/1` scores optional candidates using discrete semantic signals.

### Score components

#### Relation/path signal

Use the strongest valid discovery path:

| Path signal | Score |
|---|---:|
| direct `core.requires`, `core.changes`, `core.implemented_in` | +40 |
| direct `core.supports`, `core.verifies`, `core.consumes`, `core.produces` | +30 |
| direct `core.about`, `core.depends_on` | +25 |
| direct `core.references`, `core.contains` | +10 |
| historical `core.supersedes` / conflict-neighbor for non-governing use | +10 |
| only weak/index lexical discovery, no supporting canonical semantic path | +0 |

`core.governed_by` normally produces mandatory context and therefore bypasses optional scoring.

#### Semantic distance

From the nearest seed:

| Hop count | Score |
|---|---:|
| 0 | +30 |
| 1 | +20 |
| 2 | +12 |
| 3 | +6 |
| 4 | +2 |

No optional candidate beyond the policy hop bound is scored.

#### Scope signal

| Scope relationship | Score |
|---|---:|
| direct Task/anchor scope match | +25 |
| accepted graph-scope match | +15 |
| no declared scope but path supports applicability | +5 |

Scope mismatch is not scored because it should have been excluded in P3.04.

#### Authority/source signal

| Authority use | Score |
|---|---:|
| authoritative source required/useful for this role | +15 |
| Cosmos-authoritative semantic context | +12 |
| external-authoritative operational source | +12 |
| derived projection with canonical source also available | +2 |

Authority score never turns an inapplicable item into an applicable one.

#### Role signal

| Proposed ContextItem role | Score |
|---|---:|
| artifact | +12 |
| supporting | +10 |
| constraint (non-mandatory) | +10 |
| reference | +5 |
| history | +3 |

#### Temporal/freshness signal

Where a BindingPolicy declares a freshness rule:

| State | Score |
|---|---:|
| current / within required freshness | +8 |
| no freshness preference applies | +0 |
| old but still applicable | -5 |

Stale/superseded governing use was already excluded by P3.04/P3.05.

### Total

~~~text
optional_score =
  path
+ distance
+ scope
+ authority
+ role
+ freshness
~~~

The score is a reference-policy mechanism, not a universal truth about relevance.

## Tie breaking

Optional candidates sort by:

1. descending relevance score;
2. ascending minimum semantic hop count;
3. ContextItem role order:
   - artifact
   - supporting
   - constraint
   - reference
   - history
4. lexicographic Cosmos ID.

This makes the reference policy deterministic.

## Redundancy and semantic duplication

Selection may omit a lower-ranked optional item as redundant when all are true:

1. it supplies no unique mandatory information;
2. it is a derivative/copy of an already selected authoritative source; or
3. its semantic contribution is fully represented by a selected item under a declared equivalence rule;
4. omission reason is recorded.

Selection-time deduplication does **not** mutate or merge canonical Knowledge.

## Semantic budget

The binding policy declares a budget in **context units**.

For the reference evaluator:

- every ContextItem costs 1 context unit;
- mandatory items consume units first;
- optional items consume one unit each.

This deliberately avoids pretending Phase 3 can predict model-specific tokenization.

A production renderer may later map context units to tokens/bytes/model limits in Phase 7.

Reference default:

~~~text
max_context_units = 8
~~~

The value is versioned policy, not an architecture invariant.

## Mandatory overflow

If:

~~~text
mandatory_item_count > max_context_units
~~~

the reference binder returns:

`failed_mandatory_over_budget`

It never removes mandatory items to force success.

## Optional selection threshold

Reference policy uses:

~~~text
minimum_optional_score = 35
~~~

Optional candidates below threshold are omitted unless needed to satisfy an explicit sufficiency requirement.

## Sufficiency requirements

A binding request/policy may declare semantic coverage requirements such as:

- at least one relevant Artifact for a change/review Task;
- at least one supporting/verifying record for an audit Task;
- required implementation target for a code-change Task;
- required operational source for a forecasting Task.

These requirements are defined by Task/binding policy, not invented by ranking after the fact.

## Selection algorithm

Reference algorithm:

1. select all mandatory items;
2. if mandatory exceeds budget → fail;
3. classify and score optional applicable candidates;
4. remove recorded redundancies;
5. sort deterministically;
6. add highest-ranked candidates while:
   - score meets threshold; and
   - budget remains;
7. check semantic sufficiency requirements;
8. if a requirement is unmet, add the highest-ranked applicable candidate that satisfies it if budget remains;
9. if required semantic coverage still cannot be satisfied, return `failed_integrity` / binding-policy-specific insufficiency failure;
10. perform removal test on optional selected items to verify minimum sufficiency.

## Removal test

For each selected optional item, from lowest rank upward:

Temporarily remove it.

If all declared sufficiency requirements remain satisfied:
- remove the item permanently;
- record `redundant_for_sufficiency`.

Repeat until no optional item can be removed without violating declared sufficiency.

This produces a **1-minimal** sufficient optional set under the declared requirements.

It does not claim a globally optimal solution for every possible context utility function.

## Minimum-sufficient definition in the reference policy

The final bundle is minimum sufficient when:

- all applicable mandatory items are present;
- all declared semantic coverage requirements are met;
- every remaining optional item is necessary to preserve at least one declared coverage requirement or exceeds the policy threshold as an explicitly allowed supplemental item;
- no redundant derivative duplicate remains when its authoritative source is selected;
- budget is respected.

The reference policy default disables supplemental optional items after sufficiency is met. Therefore the P3.09 evaluator produces compact bundles.

## Model-specific cost separation

Phase 3 operates on semantic units.

It does not:
- tokenize prompts;
- select model context windows;
- compact model messages;
- summarize source payloads for a specific provider.

Those belong to Phase 7 render/runtime behavior.

## Metrics

Selection records:

- mandatory_count;
- optional_candidate_count;
- selected_optional_count;
- omitted_optional_count;
- context_units_used;
- context_units_available;
- over_budget flag;
- each optional score and component breakdown;
- each omission reason.

## Failure prevention

This contract targets:

- BF-01 under-binding;
- BF-03 over-binding;
- BF-09 budget-induced mandatory loss;
- BF-10 non-reproducible binding.

## Verification examples

### Mandatory + optional artifact

Budget = 4.

Mandatory:
- Security Policy.

Optional:
- Repository Artifact score 87;
- old design note score 28;
- unrelated reference excluded earlier.

If sufficiency requires an implementation Artifact:
- select policy + repository;
- omit old note;
- bundle uses 2 units.

### Budget smaller than mandatory set

Budget = 2; mandatory items = 3.

Result: `failed_mandatory_over_budget`.

No mandatory record is dropped.

## Verification gates

**PASS:** the reference scoring/tie policy is deterministic and every selected optional item has a recorded score/reason.

**PASS:** minimum sufficiency is evaluated from semantic coverage and removal tests, not model answer quality.

**PASS:** budget is applied only after mandatory protection and cannot silently remove mandatory context.

## Conclusion

Optional relevance, ranking, budget, and minimum-sufficiency semantics are fixed.

Next: **P3.07 — Define ContextBundle construction and Binding Record traceability**.
