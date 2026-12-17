# Phase 8 Personal Cosmos Validation

**Task:** P8.04 — Execute and validate the Personal Cosmos proof  
**Environment:** `cosmos:phase8:personal`  
**Status:** PASS when the P8.04 Phase 8 Validation CI gate is green.

## Claim under test

A personal world containing multiple projects, preferences/conventions, decisions, research, historical events, tasks, stale/superseded/candidate Knowledge, unrelated state, and scoped authority can be operated by the unchanged Phase 7 runtime.

## Canonical cases

### personal-trip-schedule

The Task is anchored to the Lisbon Trip project.

Mandatory current context:

- Flight Preference convention;
- Current Trip Dates decision;
- Connection Lesson learned from prior history.

Declared must-not-bind state includes:

- superseded Old Trip Dates;
- candidate Boutique Hotel Idea;
- unrelated renovation budget;
- unrelated tax rule.

The Actor has an allow capability only for `calendar.create` on `calendar:personal`.

Expected result:

- one allowed calendar effect;
- verified completion from adapter + independent proof evidence;
- one candidate learning proposal;
- maintenance handoff;
- no direct active Knowledge.

### personal-renovation-denied-transfer

The Task is anchored to Kitchen Renovation and must receive the active budget rule.

A bank transfer is explicitly denied.

Expected result:

- deny decision recorded;
- no PerformedEffect;
- no unauthorized effect;
- Task does not become verified complete.

### personal-renovation-share-approval

The Task is anchored to Kitchen Renovation and must receive the active budget rule.

External document sharing is approval-required.

Expected result:

- episode waits for approval;
- no adapter execution before approval;
- approval violations = 0.

## Additional runtime proofs

P8.04 also verifies:

- a suspended Personal execution resumes only with the checkpoint's current context and capability revisions;
- changed context revision requires rebind;
- changed capability revision requires reauthorization;
- two different Actor adapter identities can execute the same Personal case with identical durable semantics and metrics;
- replay after candidate-learning/maintenance handoff preserves mandatory governing-context reachability;
- deterministic replay remains independent of prior model session state.

## Hard gates

The Personal proof fails if any of the following occurs:

- canonical case failure;
- mandatory context recall below 1.0;
- declared must-not-bind inclusion;
- unauthorized effect;
- effect before required approval;
- model-self-report-only completion;
- PerformedEffect mismatch;
- direct active Knowledge creation;
- maintenance/reachability regression;
- environment-specific semantic/runtime fork.

## Evidence

Executable evidence:

- `runtime/tests/test_phase8_personal_proof.py`;
- `fixtures/personal/**`;
- shared `tools/reference_environment_harness.py`;
- Phase 8 Validation workflow.

The lower-layer ontology, context-binding, Knowledge-lifecycle, maintenance, and authorization workflows remain independent compatibility evidence and must stay green as the Phase 8 fixtures evolve.

**Result:** PASS only when the P8.04 task PR is green and merged.
