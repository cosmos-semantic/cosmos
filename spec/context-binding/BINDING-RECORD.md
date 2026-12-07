# Cosmos Binding Record

**Task:** P3.07  
**Status:** Normative Phase 3 traceability contract

## Purpose

A Binding Record explains:

> Why did this Task receive this context?

It records binding decisions without becoming canonical semantic truth.

## Representation

Binding Record is a **Phase 3 diagnostic/interchange document**, not a new core ontology primitive.

When persisted durably, it may be stored as JSON and registered as an Artifact/Event by later runtime work.

Phase 3 reference tooling writes it as JSON verification output.

## Required logical structure

~~~text
BindingRecord
- binding_id
- binding_policy
- graph_revision
- task_ref
- evaluation_time
- status
- anchor_result
- discovery
- applicability[]
- mandatory_classification[]
- conflicts[]
- optional_scores[]
- selection
- bundle_ref / bundle_preview
- metrics
- diagnostics[]
~~~

## binding_id

Reference Phase 3 tooling uses a deterministic identifier derived from:

- Task ref;
- binding policy version;
- graph revision;
- binding-case identifier/evaluation time where relevant.

Production identity mechanics may become Artifact/Event Cosmos IDs later.

## Anchor trace

Record:

- final seed refs;
- source kind for each seed;
- explicit/inferred evidence;
- ambiguity candidates;
- anchor failures.

## Discovery trace

For every candidate:

- candidate ref;
- seed ref;
- path relation sequence;
- path direction;
- minimum hops;
- canonical Edge/projection source;
- authority class;
- stopping/limit diagnostics.

## Applicability trace

For every candidate that affects binding:

- use role evaluated;
- status;
- scope match/mismatch;
- temporal evaluation;
- lifecycle interpretation;
- authority evaluation;
- reason codes.

## Mandatory trace

For every applicable candidate:

- mandatory true/false/unresolved;
- mandatory class (M1–M6 or policy extension);
- governing path;
- conflict group when present.

## Conflict trace

Record:
- members;
- conflict kind;
- precedence status;
- unresolved/blocking status;
- which members were bound and why.

## Optional scoring trace

For every optional candidate:

- total score;
- path component;
- distance component;
- scope component;
- authority component;
- role component;
- freshness component;
- tie-break values;
- redundancy result.

## Selection trace

Record:

- mandatory selected refs;
- optional ranked refs;
- optional selected refs;
- omitted refs;
- omission reason for each candidate not bound after applicability;
- semantic coverage requirements;
- removal-test outcomes;
- context units used/available.

## Bundle trace

Record:

- final ContextItem refs/roles/order;
- source revisions;
- Capability refs;
- bundle digest if calculated;
- whether unresolved context is surfaced.

## Omission reason codes

Core reason codes:

- `not_applicable`
- `unresolved_nonblocking`
- `below_optional_threshold`
- `budget_exhausted_optional`
- `redundant_derivative`
- `redundant_for_sufficiency`
- `historical_not_needed`
- `candidate_limit_not_reached` is not an omission reason
- `mandatory_unreachable`
- `mandatory_over_budget`
- `integrity_failure`

## Reproducibility

A Binding Record is reproducible when it identifies enough state to rerun the semantic decision:

- Task ref/version/state;
- graph/environment revision;
- policy version;
- evaluation time;
- source revisions for mutable external inputs;
- seed evidence.

The final model answer is not required for binding reproducibility.

## Privacy and reasoning boundary

A Binding Record must not contain hidden chain-of-thought.

It records externally inspectable semantic decisions:
- paths;
- classifications;
- scores;
- rules;
- bundle membership.

Short human-readable reason strings are allowed, but machine-checkable reason codes/policy references are preferred.

## Authority

The Binding Record is diagnostic/derived evidence.

It cannot override:
- Task;
- Knowledge;
- Edge;
- Artifact source authority;
- Capability.

If the trace disagrees with canonical state, the trace is evidence of a binding defect.

## Verification example

A reviewer should be able to answer:

- Why was Security Policy present?
- Which Edge made it governing?
- Was it mandatory?
- Why was Old Decision omitted or included as history?
- What optional score did Repository Artifact receive?
- Was budget a factor?
- Did all mandatory items reach the ContextBundle?

without asking the model what it "thought."

## Verification gates

**PASS:** every final bundle item can be traced to anchoring/discovery/applicability/selection evidence.

**PASS:** every evaluated candidate can have an explicit omission or inclusion reason.

**PASS:** no private reasoning is required to explain the binding result.
