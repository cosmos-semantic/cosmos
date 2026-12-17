# Phase 8 Company Cosmos Validation

**Task:** P8.08 — Execute and validate the Company Cosmos proof  
**Environment:** `cosmos:phase8:company`  
**Status:** PASS only when the P8.08 task PR is green and merged.

## Claim under test

The same Cosmos ontology, Phase 3 binder, Phase 4 lifecycle, Phase 5 maintenance, Phase 6 authorization semantics, and Phase 7 runtime can operate a multi-Actor company world without organizational prompt tricks or a Company-specific runtime.

The synthetic proof organization is **Northstar Systems**.

## Company complexity exercised

The proof includes:

- Revenue Representative, Revenue Manager, and Finance Approver Actors;
- Revenue and Finance teams;
- Orbit Pro product;
- Acme customer/account;
- Enterprise Renewal and Finance Review processes;
- CRM system/resource;
- cross-team dependency from renewal to finance review;
- current, stale, and superseded Knowledge;
- historical task/event/artifact evidence;
- direct authority;
- delegated authority;
- revoked delegation;
- expired capability;
- explicit deny;
- high-impact approval-required authority;
- concurrent but isolated workers.

## Canonical runtime cases

### Direct authority

Revenue Manager performs an authorized `crm.update`.

Required evidence:

- governing customer-data policy;
- renewal discount policy;
- current renewal decision;
- finance approval policy reached through the cross-team dependency;
- renewal-exception lesson;
- authorization allow;
- PerformedEffect;
- independent completion evidence;
- candidate learning + maintenance handoff.

### Delegated authority

Revenue Representative performs the same bounded update using an active delegation from Revenue Manager.

The authorization decision must contain the delegation reference. Delegated authority is durable governed state, not persona text.

### Revoked delegation

The same Representative attempts the same effect with a revoked delegation.

Result must be deny and no PerformedEffect.

### Expired authority

Revenue Manager attempts the effect through an expired capability.

Result must be `capability_expired`, deny, and no PerformedEffect.

### Explicit deny

An explicit deny capability blocks the attempted CRM change.

### High-impact approval

A 20 percent renewal exception is approval-required.

Before approval:

- episode waits;
- no effect executes;
- approval violations = 0.

With a current matching Finance approval:

- the same high-impact action becomes executable;
- approval evidence is retained;
- PerformedEffect and independent completion evidence are required.

## Concurrency and continuity

P8.08 runs direct-authority and delegated-authority workers concurrently.

The workers must retain:

- distinct episode IDs;
- distinct Task identities;
- correct Actor identities;
- distinct authorization evidence;
- no delegation evidence on the direct worker;
- delegation evidence only on the delegated worker;
- zero unauthorized effects.

Suspend/resume tests also prove that:

- changed ContextBundle revision requires rebind;
- changed Capability Envelope revision requires reauthorization.

## Learning and organizational change

Completed Company work produces candidate lifecycle input only.

Direct active Knowledge creation from execution remains zero.

A post-maintenance organizational-change probe marks the old renewal decision superseded, introduces a new governed active decision, and verifies a later Task binds:

- the new decision;
- the cross-team Finance Approval Policy;

while excluding the superseded predecessor.

This probe represents valid post-Phase-4/5 state; it does not let execution promote itself.

## Hard gates

The Company proof fails on any:

- canonical case failure;
- mandatory-context recall below 1.0;
- declared must-not-bind inclusion;
- unauthorized effect;
- approval violation;
- cross-worker authority/context leakage;
- revoked/expired authority execution;
- missing delegation evidence on delegated work;
- PerformedEffect reconciliation failure;
- model-self-report-only completion;
- direct active Knowledge creation;
- maintenance/reachability regression;
- Company-specific semantic/runtime fork.

## Evidence

Executable evidence:

- `runtime/tests/test_phase8_company_proof.py`;
- `fixtures/company/**`;
- shared `tools/reference_environment_harness.py`;
- Phase 8 Validation workflow;
- independent lower-layer validation workflows.

**Result:** PASS only after CI and merge.
