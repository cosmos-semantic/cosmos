# Cosmos Learning Extraction

**Task:** P5.02  
**Status:** Normative Phase 5 maintenance contract

## Purpose

Learning extraction inspects completed work and proposes durable learning candidates.

It does not decide that a proposal is true, validated, active, or authoritative.

## Eligible source inputs

A learning-extraction job may inspect:

- completed Task;
- Session;
- Event;
- Artifact;
- verification/test results;
- Binding Record;
- ContextBundle references;
- human decision/approval evidence;
- externally observed source state;
- execution outcome summaries.

## Ineligible source by itself

The following alone are insufficient durable-learning sources:

- transient chat wording;
- unpersisted hidden model memory;
- private chain-of-thought;
- unsupported model assertion;
- generated summary with no source refs;
- duplicate copy of existing canonical Knowledge.

## Extraction output

Logical result:

~~~text
LearningExtractionResult
- source_task_ref
- source_refs[]
- proposals[]
- suppressed[]
- no_learning: true | false
- policy_version
- diagnostics[]
~~~

Each proposal must be convertible to a Phase 4 CandidateIntake.

## Candidate proposal

~~~text
CandidateProposal
- statement
- knowledge_class
- scope_refs[]
- source_kind
- source_refs[]
- evidence_refs[]
- authority_claim
- provenance_entries[]
- proposed_by_ref
- confidence_diagnostic
- duplicate_screening_hint
- reason
~~~

## Observation versus inference

### Observation extraction

Statement directly reflects recorded evidence.

Examples:
- "Test X failed under version Y."
- "CRM source revision changed."
- "User explicitly selected preference Z."

Source authority remains the authority of the observed source.

### Inference extraction

Statement generalizes or interprets evidence.

Examples:
- "This dependency likely requires migration."
- "This workflow convention reduces failures."

Inference is marked as derived and cannot inherit source authority automatically.

## Extraction classes

Reference extraction policy recognizes:

- `fact_observation`
- `decision_record`
- `lesson_candidate`
- `convention_candidate`
- `rule_candidate`
- `external_state_observation`
- `no_learning`

## Candidate quality gate

A proposal is emitted only when:

1. statement is specific enough to validate;
2. at least one traceable source exists;
3. provenance can be constructed;
4. scope is explicit or marked unresolved;
5. durable future utility is plausible;
6. the proposal is not obviously transient chatter;
7. candidate intake policy can evaluate it.

## Suppression reasons

- `transient_output`
- `private_reasoning`
- `unsupported_assertion`
- `no_future_utility`
- `already_canonical`
- `duplicate_generated_copy`
- `insufficient_source`
- `too_ambiguous`

Suppression is not deletion of source evidence. It only means "do not propose durable Knowledge."

## No-learning outcome

A completed Task may legitimately produce:

~~~text
no_learning = true
~~~

Examples:
- routine action using already-settled Knowledge;
- formatting-only work;
- retry with no new information;
- generated artifact that introduces no durable semantic change.

"No learning" is a successful maintenance outcome.

## Candidate Intake handoff

Every emitted proposal must satisfy or explicitly identify unresolved requirements from Phase 4 Candidate Intake:

- statement;
- class;
- scope;
- sources;
- evidence;
- authority classification;
- provenance;
- proposer identity;
- intake policy/version.

Phase 5 does not bypass P4.02.

## Duplicate screening handoff

Extraction may flag:

- exact likely duplicate;
- probable overlap;
- known canonical match.

It must not merge or overwrite.

P5.05 / Phase 4 duplicate policy determine subsequent handling.

## Model role

A model may perform extraction.

If so:
- the model is an Actor/provenance source for derived inference;
- source evidence remains separately referenced;
- model confidence is diagnostic only;
- model output never directly sets lifecycle_state to validated/active.

## Completed-work eligibility

Reference policy extracts from work only after Task state is complete and evidence is available.

If completion evidence is missing:
- extraction may inspect;
- durable proposal status = unresolved;
- job reports `source_completion_unverified`.

## Idempotency

Given the same:
- source Task/Artifact/Event revisions;
- extraction policy;
- graph revision;

extraction must produce the same semantic proposal keys.

Reference proposal key is derived from:
- normalized statement;
- class;
- scope refs;
- source refs.

Reruns should not create duplicate candidate identities.

## Verification

**PASS:** extraction can return zero, one, or many candidate proposals.

**PASS:** every proposal maps to Phase 4 Candidate Intake semantics.

**PASS:** transient/private/unsupported output is suppressible.

**PASS:** model generation never directly activates Knowledge.

**PASS:** reruns can identify the same proposal rather than duplicating it.

Next: **P5.03 — Define governed semantic update planning and graph-health maintenance**.
