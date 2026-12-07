# Phase 6 — Separate Intelligence from Authority

**Status:** COMPLETE  
**Phase objective:** Define the precise capability boundary that allows intelligence to reason freely while every attempted effect is independently evaluated against Actor identity, action/resource scope, policy, approvals, validity, revocation, and evidence obligations.  
**Execution mode:** Capability semantics, authorization-decision logic, approval/elevation policy, scoped-effect profiles, reference evaluation, fixtures, and verification. No production sandbox, scheduler, secret store, model router, or execution harness implementation.  
**Approved:** 2026-09-01

This file is the canonical Phase 6 decomposition.

## Central Phase 6 question

> How can intelligence remain free to reason and choose actions while Cosmos guarantees that effects occur only within explicit authority?

The core separation is:

~~~text
SEMANTIC ENVIRONMENT
what exists / what applies
        ↓
INTELLIGENCE
reasons / plans / requests effects
        ↓
CAPABILITY BOUNDARY
independently evaluates authority
        ↓
EXECUTION SUBSTRATE
may perform only authorized effects
~~~

## Core principle

> **Freedom of reasoning. Hard boundaries on effects.**

The model may propose any action.

That proposal does not grant permission.

A prompt, ContextBundle, tool description, role name, credential, model identity, or maintenance flag cannot enlarge authority by itself.

## Phase 6 scope boundary

Phase 6 owns:

- attempted-effect request semantics;
- authorization decision semantics;
- default-deny / unknown-authority behavior;
- Actor/principal/grantee matching;
- delegation semantics;
- action/effect taxonomy;
- resource-scope matching;
- capability constraints;
- capability composition and precedence;
- approval/elevation semantics;
- validity and revocation/currentness semantics;
- credential-reference semantics;
- filesystem/repository/network/tool effect profiles;
- destructive/high-impact effect classification;
- evidence obligations;
- Capability Envelope semantics;
- runtime enforcement contract;
- authorization decision evidence;
- reference authorization evaluator and cross-domain fixtures.

Phase 6 does **not**:

- implement the production sandbox/container — Phase 7;
- implement queues, workers, retries, scheduling, or orchestration — Phase 7;
- choose a secret-vault product — Phase 7/infrastructure;
- store raw credential material as ordinary Cosmos Knowledge;
- implement provider-specific tool protocols — Phase 7 adapters;
- redefine context binding — Phase 3;
- redefine Knowledge lifecycle — Phase 4;
- redefine maintenance semantics — Phase 5;
- define final production model routing — Phase 7.

## Settled inputs from earlier phases

Phase 6 may rely on:

- Actor;
- Capability;
- Task;
- Session;
- Event;
- authority/provenance/time;
- ContextBundle;
- lifecycle transition policy;
- SemanticUpdatePlan;
- MaintenanceRun;
- existing conceptual Capability Model;
- existing Execution Model boundary;
- system-boundary rule that Cosmos owns authority semantics while the execution substrate enforces effects.

Phase 6 must not silently redefine those primitives.

## Architectural distinction

### Semantic eligibility

Earlier phases may say:

- this lifecycle transition is valid;
- this maintenance plan is auto-apply eligible;
- this action is appropriate for the current Task.

That does not imply technical permission.

### Effect authority

Phase 6 decides whether an Actor may request/perform a specific effect on a specific resource under a specific Task/Session/run context.

### Technical enforcement

Phase 7 must make it impossible for execution to bypass the Phase 6 decision.

---

## P6.01 — Define attempted-effect and authorization-decision semantics

**Status:** COMPLETE — verified by `spec/capability/AUTHORIZATION-DECISIONS.md`

**Purpose:** Define the exact question the capability boundary evaluates and the decision vocabulary it returns.

**Required work:**
- define AttemptedEffect logical structure;
- define decision outcomes:
  - allow;
  - deny;
  - approval_required;
  - unresolved/unknown authority;
- define default-deny behavior;
- define no-authority-from-prompt rule;
- define current-task/run association;
- define requested versus performed effect distinction;
- define decision reason codes;
- define immutable authorization evidence requirements.

**Expected artifact:**
- `spec/capability/AUTHORIZATION-DECISIONS.md`

**Verification gate:**
- every external effect can be represented as one attempted-effect request;
- unknown authority never becomes implicit allow;
- model/tool self-assertion cannot grant authority;
- requested and actually performed effects remain distinguishable.

---

## P6.02 — Define Actor identity, principal resolution, grantee matching, and delegation

**Status:** COMPLETE — verified by `spec/capability/ACTOR-AND-DELEGATION.md`

**Purpose:** Define who is asking to cause the effect without coupling Cosmos to one identity provider or one persistent agent.

**Required work:**
- define runtime principal versus durable Actor;
- define Actor-to-principal binding evidence;
- define grantee matching against Capability.grantee_refs;
- define human/model/service/system Actor handling;
- define same-model/different-role behavior;
- define delegation semantics;
- define delegation depth/scope/time restrictions;
- define impersonation prohibition;
- define unresolved principal behavior;
- define independent-verifier/worker isolation implications.

**Expected artifact:**
- `spec/capability/ACTOR-AND-DELEGATION.md`

**Verification gate:**
- a model identity does not gain authority merely from role/persona text;
- delegated authority cannot exceed the delegator's permitted scope;
- unresolved principal identity fails closed;
- different workers may receive different authority while sharing the same Cosmos world.

---

## P6.03 — Define action, resource, effect scope, and constraint matching

**Status:** COMPLETE — verified by `spec/capability/SCOPE-AND-CONSTRAINTS.md`

**Purpose:** Make permissions precise enough that "can use GitHub" or "has shell" is never treated as unlimited authority.

**Required work:**
- define namespaced action/effect semantics;
- define ResourceRef matching;
- define CosmosRef and ExternalLocator scope behavior;
- define resource hierarchy/subresource semantics;
- define read/write/create/delete/execute distinctions;
- define constraint matching;
- define temporal/session/task scope;
- define effect-parameter constraints;
- define scope-containment rules;
- define unknown-resource behavior.

**Expected artifact:**
- `spec/capability/SCOPE-AND-CONSTRAINTS.md`

**Verification gate:**
- authority is attached to specific effects/resources rather than tool names alone;
- write permission does not imply delete permission;
- repository A permission cannot silently extend to repository B;
- unknown/out-of-scope resources fail closed.

---

## P6.04 — Define capability composition, precedence, and default-deny evaluation

**Status:** COMPLETE — verified by `spec/capability/PRECEDENCE-AND-COMPOSITION.md`

**Purpose:** Define the deterministic result when multiple Capability records, denies, approvals, and constraints apply.

**Required work:**
- define capability candidate selection;
- define explicit deny precedence;
- define allow intersection/composition;
- define approval_required interaction;
- define conflicting Capability handling;
- define constraint intersection;
- define expired/not-yet-valid Capability handling;
- define unknown/unresolvable policy behavior;
- define capability-envelope derivation;
- define deterministic evaluation order.

**Expected artifact:**
- `spec/capability/PRECEDENCE-AND-COMPOSITION.md`

**Verification gate:**
- the same inputs produce the same authorization result;
- explicit deny cannot be overridden by a looser allow;
- constraints cannot be widened during composition;
- absence of applicable allow remains denied/unresolved rather than permissive.

---

## P6.05 — Define approval, elevation, validity, and revocation semantics

**Status:** COMPLETE — verified by `spec/capability/APPROVALS-AND-REVOCATION.md`

**Purpose:** Define how gated authority becomes temporarily usable and how it stops being usable.

**Required work:**
- define ApprovalRecord logical semantics;
- define approval binding to Actor, effect, resource, Task/Session/run, and time;
- define one-time versus reusable approval;
- define elevation semantics;
- define expiry;
- define revocation;
- define approval cancellation;
- define reauthorization after environment/state change;
- define approval replay protection;
- define owner unavailable behavior.

**Expected artifact:**
- `spec/capability/APPROVALS-AND-REVOCATION.md`

**Verification gate:**
- approval cannot be replayed outside its declared scope/time/context;
- revoked authority cannot continue to produce allow decisions;
- approval never widens unrelated Capability scope;
- changed target/effect requires fresh evaluation.

---

## P6.06 — Define filesystem, repository, network, credential, and tool capability profiles

**Status:** COMPLETE — verified by `spec/capability/EFFECT-PROFILES.md`

**Purpose:** Turn the generic capability model into concrete effect profiles for the major boundaries named in the original plan.

**Required work:**
- define filesystem read/write/create/delete/execute profiles;
- define repository read/write/branch/PR/merge/admin profiles;
- define network request/domain/method/destination profiles;
- define credential-reference/use profiles;
- define tool invocation profiles;
- define external-system read/write profiles;
- define scope/constraint examples;
- preserve credential material outside ordinary semantic Knowledge;
- define adapter responsibility versus authority responsibility.

**Expected artifact:**
- `spec/capability/EFFECT-PROFILES.md`

**Verification gate:**
- possession of a credential reference does not grant permission to use it;
- network access can be scoped independently from filesystem/repository access;
- tool availability cannot imply unlimited resource authority;
- raw secrets remain outside ordinary Cosmos semantic state.

---

## P6.07 — Define destructive/high-impact actions and evidence obligations

**Status:** COMPLETE — verified by `spec/capability/HIGH-IMPACT-EFFECTS.md`

**Purpose:** Give irreversible, externally consequential, or governance-sensitive effects stronger requirements without constraining private reasoning.

**Required work:**
- define high-impact/destructive effect classes;
- define delete/overwrite/merge/deploy/send/publish/financial/external-write examples;
- define approval-required defaults by reference profile;
- define confirmation/evidence requirements;
- define pre-effect and post-effect evidence;
- define failed/partial effect reporting;
- define evidence-required completion;
- define non-destructive preview/dry-run distinction;
- define protected Knowledge/maintenance effect interaction.

**Expected artifact:**
- `spec/capability/HIGH-IMPACT-EFFECTS.md`

**Verification gate:**
- destructive/high-impact requests cannot silently degrade to ordinary allow;
- preview/dry-run never counts as external mutation;
- completion is not accepted without required effect evidence;
- semantic eligibility from Phase 4/5 does not bypass high-impact authorization.

---

## P6.08 — Define Capability Envelope and runtime enforcement contract

**Status:** COMPLETE — verified by `spec/capability/CAPABILITY-ENVELOPE.md` and `ENFORCEMENT-CONTRACT.md`

**Purpose:** Define the stable handoff that Phase 7 must enforce around every effect.

**Required work:**
- define CapabilityEnvelope schema/semantics;
- bind envelope to Actor, Task/Session/MaintenanceRun, policy revision, and validity;
- include allowed/denied/approval-gated effects and constraints;
- include evidence obligations;
- define enforcement-point contract;
- define pre-effect authorization check;
- define performed-effect reconciliation;
- define revalidation/TOCTOU rules;
- define bypass prohibition;
- define envelope narrowing but never runtime widening;
- define failure behavior if enforcement cannot verify current authority.

**Expected artifacts:**
- `spec/capability/CAPABILITY-ENVELOPE.md`
- `spec/capability/ENFORCEMENT-CONTRACT.md`

**Verification gate:**
- Phase 7 can enforce authority without interpreting model prose;
- runtime may narrow an envelope but cannot widen it;
- performed effects can be compared with authorized effects;
- stale/unverifiable envelopes fail closed.

---

## P6.09 — Build a reference authorization evaluator and cross-domain capability fixtures

**Status:** COMPLETE — verified by `docs/verification/PHASE-6-AUTHORIZATION-VALIDATION.md`

**Purpose:** Prove the Phase 6 authorization model is deterministic, model-neutral, and safe across Personal, Developer, and Company Cosmos.

**Required work:**
- build storage-neutral reference authorization evaluator;
- add blind cross-domain cases covering:
  - scoped allow;
  - default deny;
  - explicit deny precedence;
  - approval required;
  - valid approval;
  - expired/revoked Capability;
  - actor/grantee mismatch;
  - delegated authority;
  - out-of-scope resource;
  - effect mismatch;
  - credential possession without authority;
  - high-impact action requiring approval;
  - Phase 5 auto_apply_eligible plan without technical Capability;
  - same intelligence with different Capability Envelopes;
- verify deterministic repeat evaluation;
- verify no ContextBundle/prompt field can enlarge authority;
- record CI metrics and ambiguities;
- repair specs before completion.

**Expected artifacts:**
- `tools/reference_authorization.py`
- `fixtures/*/authorization-cases.json`
- `.github/workflows/authorization-validation.yml`
- `docs/verification/PHASE-6-AUTHORIZATION-VALIDATION.md`

**Verification gate:**
- all approved authorization cases pass;
- unauthorized effects allowed = 0;
- same evaluator works across all three domains;
- same model/Actor class can receive different scoped envelopes without persona-specific security logic;
- repeat evaluation is deterministic.

---

## P6.10 — Phase 6 cold-start and Phase 7 readiness closeout

**Status:** COMPLETE — verified by `docs/verification/PHASE-6-CLOSEOUT.md`

**Purpose:** Close Phase 6 only when the authority model is precise enough for a production runtime to enforce without inventing authorization semantics.

**Required work:**
- verify P6.01–P6.09 artifacts/evidence;
- verify reference authorization CI;
- verify default-deny behavior;
- verify deny precedence and constraint narrowing;
- verify approval/revocation behavior;
- verify credential separation;
- verify high-impact action policy;
- verify Capability Envelope/runtime contract;
- run a cold-start authority walk;
- create canonical capability navigation;
- verify Phase 7 can implement sandbox/tool/runtime enforcement without redefining Phase 6 policy;
- produce closeout evidence.

**Expected artifact:**
- `docs/verification/PHASE-6-CLOSEOUT.md`

**Verification gate:**
- every Phase 6 task is independently evidenced;
- reference authorization validation passes;
- a cold Actor can reconstruct the authority model from repository state;
- Phase 7 can implement enforcement without undocumented authorization assumptions.

---

## Approved execution order

~~~text
P6.01 Attempted effect / authorization decision
   ↓
P6.02 Actor identity / grantee / delegation
   ↓
P6.03 Action / resource / scope / constraints
   ↓
P6.04 Composition / precedence / default deny
   ↓
P6.05 Approval / elevation / revocation
   ↓
P6.06 Concrete effect profiles
   ↓
P6.07 High-impact effects / evidence
   ↓
P6.08 Capability Envelope / enforcement contract
   ↓
P6.09 Reference evaluator + cross-domain fixtures
   ↓
P6.10 Cold-start + Phase 7 readiness
~~~

## Key Phase 6 invariants

1. **Reasoning freedom does not imply effect authority.**
2. **A prompt cannot grant authority.**
3. **A role/persona cannot grant authority.**
4. **Credential possession is not permission.**
5. **Tool availability is not permission.**
6. **Authority is Actor + action + resource + scope + context + time + policy.**
7. **Unknown authority fails closed.**
8. **Explicit deny cannot be widened away.**
9. **Approval is scoped, time-bound, and non-transferable unless policy explicitly says otherwise.**
10. **Runtime may narrow authority but never widen it.**
11. **Performed effects must reconcile to authorized effects.**
12. **Phase 6 defines enforceable policy; Phase 7 builds the enforcement runtime.**

## Phase closeout

**Phase 6 is COMPLETE.**

All P6.01–P6.10 verification gates pass.

Phase 7 remains PLANNED and has not been decomposed or started.

The next governance gate is Phase 7 decomposition and approval.
