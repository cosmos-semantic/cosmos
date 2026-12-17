# Cosmos Context Reachability and Omission Testing

**Task:** P3.08  
**Status:** Normative Phase 3 verification contract

## Purpose

Context reachability testing verifies that semantic state expected to govern or inform a Task actually survives the entire binding pipeline.

It makes this invariant testable:

> **Finding is not binding.**

## Test types

### Positive must-bind test

Given:

- Task X
- expected semantic item Y
- expected role
- expected mandatory/optional classification
- graph/policy revision

assert that Y reaches the final ContextBundle.

Example:

~~~text
Task: Change Authentication
Expected: Security Policy
Role: governing
Mandatory: true
~~~

### Negative must-not-bind test

Given Task X and irrelevant/non-applicable item Z, assert Z is absent from the final bundle.

This measures over-binding.

### Expected-path test

Assert that an expected semantic path is available, such as:

~~~text
Task
  --core.changes-->
Authentication Subsystem
  --core.governed_by-->
Security Policy
~~~

The exact Edge IDs may vary by fixture, but the semantic relation sequence must satisfy the declared expectation.

### Conflict-surface test

Assert that an unresolved governing conflict produces:
- all required conflict members;
- conflict diagnostic;
- `success_with_unresolved_context` or declared blocking failure.

### Mandatory-over-budget test

Assert that when mandatory context exceeds budget:
- no mandatory item is silently omitted;
- status is `failed_mandatory_over_budget`.

## Pipeline checkpoints

For every expected item, reachability diagnostics track:

1. **anchor** — did Task anchoring reach the correct semantic starting point?
2. **discover** — was the expected record discovered?
3. **applicability** — was it classified correctly?
4. **mandatory** — if expected governing, was it marked mandatory?
5. **selection** — was it selected?
6. **bundle** — did it appear with the correct role?

## Reachability status

~~~text
ReachabilityResult
- case_id
- task_ref
- expected_ref
- expectation: must_bind | must_not_bind
- expected_role
- expected_mandatory
- anchor_status
- discovery_status
- applicability_status
- mandatory_status
- selection_status
- bundle_status
- path_evidence
- result: pass | fail
- failure_stage
- severity
- diagnostics[]
~~~

## Failure stages

### RF-01 — Anchor failure

The Task cannot establish the seed needed to reach the expected item.

### RF-02 — Discovery failure

Correct anchor exists, but traversal policy fails to discover the item.

### RF-03 — Applicability failure

Item is discovered but wrongly classified as not applicable/unresolved.

### RF-04 — Mandatory-classification failure

Applicable governing item is not marked mandatory.

### RF-05 — Selection failure

Mandatory or required optional item is eligible but not selected.

### RF-06 — Delivery failure

Item is selected but missing/wrong-role in the ContextBundle.

### RF-07 — Negative over-binding failure

A must-not-bind item appears in the ContextBundle.

### RF-08 — Authority substitution failure

Expected authoritative source is replaced by an inappropriate derived/cached record.

### RF-09 — Conflict suppression failure

Expected unresolved conflict is hidden or only one unresolved governor is shown.

## Severity

### CRITICAL

- missing applicable mandatory/governing context;
- authority substitution affecting governance;
- conflict suppression;
- selected-not-bound mandatory context.

### ERROR

- required optional semantic coverage missing;
- wrong ContextItem role;
- must-not-bind item included where it creates material confusion.

### WARNING

- extra low-value optional context;
- longer-than-expected but still valid discovery path;
- redundant historical context.

## High-confidence miss

A **high-confidence miss** occurs when:

- test expectation is `must_bind`;
- expectation is backed by explicit durable graph/fixture semantics;
- expected item is not in the bundle.

All mandatory must-bind misses are CRITICAL.

This is the dangerous class because the system can appear confident while omitting the rule that should have governed the Task.

## Over-binding metrics

For a binding case:

~~~text
irrelevant_inclusion_rate =
  must_not_bind_items_present
  / must_not_bind_items_declared
~~~

Reference Phase 3 expectation:
- must-not-bind item count in bundle = **0** for declared fixture negatives.

Also record:
- selected optional count;
- total candidate count;
- final bundle count.

## Mandatory recall

~~~text
mandatory_recall =
  mandatory_must_bind_items_present
  / mandatory_must_bind_items_expected
~~~

P3.09 gate:

**mandatory_recall = 1.0 (100%)**

for approved reference fixtures.

## Optional coverage recall

When a case declares required optional coverage:

~~~text
required_optional_recall =
  required_optional_items_present
  / required_optional_items_expected
~~~

Expected = 1.0 for reference cases.

## Diagnostic output

A failed reachability test reports:

- Task ref;
- expected item;
- expected role;
- seed refs;
- expected path relation sequence;
- actual discovered paths;
- applicability reason;
- mandatory classification;
- optional score if applicable;
- selection/omission reason;
- final bundle refs;
- failure stage;
- minimal structural-fix class.

## Minimal structural-fix classes

Diagnostics may recommend the **kind** of repair, not automatically mutate canonical state.

### FIX-ANCHOR

Add/correct explicit Task relationship or disambiguating target.

### FIX-RELATION

Add/correct semantic Edge or relation direction if the durable relationship is genuinely missing.

### FIX-SCOPE

Correct Knowledge/Task scope representation if source semantics support it.

### FIX-AUTHORITY

Correct source/derived/external authority representation.

### FIX-POLICY

Correct binding-policy traversal/applicability/mandatory rules.

### FIX-BUDGET

Increase declared semantic budget or redesign mandatory representation; never drop mandatory context silently.

### FIX-BUNDLE

Correct selected-to-bundle construction/delivery.

These are recommendations for governed repair. Phase 5 later owns automated maintenance mechanisms.

## Test-bank format

P3.09 binding cases use machine-readable JSON with:

~~~text
case_id
task_ref
policy
expected:
  anchors[]
  must_bind[]
  must_not_bind[]
  expected_status
  max_context_units
  required_roles / coverage
~~~

Each `must_bind` entry contains:
- `ref`
- `role`
- `mandatory`
- optional expected relation path.

## Blind evaluation rule

The reference binder must not inspect the expected final bundle while making binding decisions.

Test expectations are read only by the verifier after the binder produces its result.

This prevents the fixture from becoming an answer key supplied to the binder.

## Model independence

Reachability testing does not invoke a language model.

The test verifies semantic binding state before Phase 7 rendering/execution.

A correct reachability result therefore remains valid across interchangeable Actors.

## Verification gates

### Missing mandatory is independently detectable

**PASS.** Positive tests inspect the binding pipeline and final bundle without model output.

### Over-binding is measurable

**PASS.** Negative must-not-bind expectations and bundle metrics expose irrelevant inclusion.

### Failure location is diagnosable

**PASS.** RF-01 through RF-09 identify the binding stage at which an expectation failed.

## Conclusion

Context reachability and omission verification is fixed.

Next: **P3.09 — Build a reference binder and cross-domain binding fixtures**.
