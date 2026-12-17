# Phase 7 — Build the Execution Runtime

**Status:** COMPLETE  
**Phase objective:** Build the production execution runtime that turns a user objective into a bounded, evidence-backed execution episode using the already-settled ontology, context binding, knowledge lifecycle, maintenance, and authorization contracts.  
**Execution mode:** Runtime architecture, durable execution state, model/Actor adapters, context/capability packaging, sandboxed tool execution, authorization enforcement, evidence capture, retries/concurrency, completion handling, learning/maintenance handoff, and end-to-end verification.  
**Approved:** 2026-09-01

This file is the canonical Phase 7 decomposition.

## Central Phase 7 question

> How does Cosmos turn an objective into real work while preserving context correctness, interchangeable intelligence, hard effect boundaries, durable continuity, and evidence-backed completion?

The runtime flow is:

~~~text
User objective
      ↓
Task interpretation
      ↓
Task + execution package
      ↓
Context binding
      ↓
Model / Actor selection
      ↓
Capability Envelope
      ↓
Sandboxed execution loop
      ↓
AttemptedEffect → authorization → adapter/tool
      ↓
PerformedEffect + artifacts + events + evidence
      ↓
Task completion decision
      ↓
candidate learning
      ↓
maintenance input
~~~

## Core principle

> **The runtime executes contracts; it does not redefine them.**

Phase 7 may choose concrete implementation technologies.

It may not reinterpret:
- ontology — Phase 2;
- context-binding semantics — Phase 3;
- Knowledge lifecycle — Phase 4;
- maintenance policy — Phase 5;
- capability/authorization semantics — Phase 6.

If a lower-layer contract cannot be implemented faithfully, that is an explicit architecture gap to resolve—not permission for the runtime to improvise.

## Phase 7 scope boundary

Phase 7 owns:

- production execution runtime architecture;
- durable execution/session state required for continuity;
- objective/task intake and execution packaging;
- runtime Actor/model adapter interface;
- model selection/routing implementation;
- Capability Envelope consumption;
- sandbox/process isolation implementation;
- filesystem/repository/network/tool enforcement adapters;
- credential mediation/injection;
- pre-effect authorization enforcement;
- TOCTOU/currentness revalidation;
- PerformedEffect capture and reconciliation;
- artifact/event/evidence recording;
- execution error/failure state;
- retry/backoff/timeout semantics;
- concurrency and worker isolation;
- cancellation/interruption/resume;
- Task completion integration;
- candidate-learning output;
- Phase 5 maintenance handoff;
- runtime observability;
- end-to-end runtime conformance tests.

Phase 7 does **not**:

- redefine the semantic graph;
- redefine context binding;
- redefine lifecycle/maintenance/authorization rules;
- prove final usefulness across all three environments — Phase 8;
- claim the Cosmos repository can yet fully self-run itself — Phase 9;
- make a UI or graph visualization a runtime dependency.

## Settled inputs from earlier phases

Phase 7 may rely on:

- Task, Session, Actor, Capability, Event, Artifact, Knowledge, ContextBundle;
- Binding Record and context-reachability semantics;
- Candidate Intake and lifecycle policy;
- MaintenanceRun / SemanticUpdatePlan contracts;
- Capability Envelope;
- AttemptedEffect / authorization decision;
- concrete effect profiles;
- high-impact action/evidence requirements;
- runtime enforcement contract.

## Runtime design rule

The runtime must preserve four independent truths:

1. **What the Task is.**
2. **What context applies.**
3. **What the Actor may do.**
4. **What actually happened.**

No one of these may substitute for another.

---

## P7.01 — Define and implement the execution-runtime foundation

**Status:** COMPLETE — verified by Runtime Validation CI and `runtime/tests/test_foundation.py`

**Purpose:** Establish the concrete runtime boundary, package structure, interfaces, lifecycle, and technology baseline before wiring model/tool execution.

**Required work:**
- choose and record the runtime implementation baseline;
- define runtime module/component boundaries;
- define ExecutionEpisode / RuntimeRun semantics;
- define runtime states:
  - created;
  - preparing;
  - ready;
  - running;
  - waiting_for_approval;
  - retry_wait;
  - suspended;
  - failed;
  - cancelled;
  - completed;
- define durable versus ephemeral runtime state;
- define configuration loading;
- define dependency injection/adapters;
- define runtime IDs and correlation IDs;
- define structured error model;
- define runtime event/log contract;
- provide executable bootstrap/health command.

**Expected artifacts:**
- runtime package/source tree;
- runtime architecture document;
- executable bootstrap/health test.

**Verification gate:**
- runtime starts deterministically from clean checkout;
- module boundaries map to settled Cosmos responsibilities;
- critical continuity state is not process-memory-only;
- implementation does not couple Cosmos to one model provider.

---

## P7.02 — Implement objective intake, Task interpretation, and execution packaging

**Status:** COMPLETE — verified by Runtime Validation CI and `runtime/tests/test_intake.py`

**Purpose:** Convert user/app objectives into a durable Task and execution-ready package without encoding unnecessary reasoning scripts.

**Required work:**
- define objective intake interface;
- validate/normalize objective metadata;
- create/resolve Task identity;
- bind Actor/requester identity;
- attach target environment/scope;
- distinguish objective from execution plan;
- create ExecutionPackage referencing:
  - Task;
  - objective;
  - Actor;
  - environment revision;
  - required modality/tool hints where known;
  - completion/evidence criteria;
- preserve unstructured user intent without forcing role-persona prompts;
- support cancellation/idempotent intake;
- record Task creation/intake evidence.

**Expected artifacts:**
- Task intake service/module;
- ExecutionPackage schema/implementation;
- intake tests.

**Verification gate:**
- same objective can be reconstructed from durable state;
- duplicate/idempotent intake does not create uncontrolled duplicate Tasks;
- objective intake does not grant capability authority;
- Task interpretation stays separate from private model reasoning.

---

## P7.03 — Integrate context binding and runtime input assembly

**Status:** COMPLETE — verified by Runtime Validation CI and `runtime/tests/test_context_binding.py`

**Purpose:** Make Phase 3 context binding the production source of task-relevant semantic context.

**Required work:**
- invoke the canonical binder from runtime;
- resolve Task anchors;
- obtain ContextBundle + Binding Record;
- persist binding revision/evidence;
- assemble actor-facing runtime input from:
  - objective;
  - ContextBundle;
  - allowed capability descriptions;
  - current execution status;
- enforce minimum-sufficient context boundary;
- detect binding failure / missing mandatory governors;
- prevent stale/superseded governing Knowledge from being treated as current;
- support rebind after material semantic state change;
- keep ContextBundle derived/non-authoritative.

**Expected artifacts:**
- runtime context-binding adapter;
- production binding integration tests;
- binding-failure handling.

**Verification gate:**
- runtime does not bypass the Phase 3 binder with ad-hoc repository stuffing;
- required governors reach the execution input;
- binding evidence is durable and traceable;
- rebind occurs when declared material changes invalidate prior context.

---

## P7.04 — Implement interchangeable Actor/model adapters and model routing

**Status:** COMPLETE — verified by Runtime Validation CI and `runtime/tests/test_actor_routing.py`

**Purpose:** Allow capable models to be swapped or routed without changing durable Cosmos semantics or security policy.

**Required work:**
- define model/Actor adapter contract;
- implement at least one production-capable adapter and a deterministic test adapter;
- normalize:
  - model input;
  - tool/action requests;
  - model output;
  - usage/timing/error signals;
- implement model-selection interface;
- support routing inputs such as:
  - Task requirements;
  - modality;
  - cost/latency policy;
  - model availability;
  - quality/reliability policy;
  - context capacity;
- keep routing below Cosmos semantic authority;
- support same model in different roles/envelopes;
- support model replacement between resumed executions where safe;
- ensure adapter-specific prompt/tool syntax remains outside canonical semantics.

**Expected artifacts:**
- Actor/model adapter interface;
- routing module;
- test adapter + production adapter;
- routing tests.

**Verification gate:**
- runtime can swap adapters without rewriting Task/ContextBundle/Capability state;
- persona text cannot affect authorization;
- same model can execute different Tasks with different Capability Envelopes;
- model-routing choice is inspectable but does not become semantic authority.

---

## P7.05 — Implement Capability Envelope generation/consumption and pre-effect enforcement

**Status:** COMPLETE — verified by Runtime Validation CI and `runtime/tests/test_authorization_gateway.py`

**Purpose:** Make the Phase 6 authority model an unavoidable runtime gate around effects.

**Required work:**
- derive/load Capability Envelope for the execution;
- bind it to Actor, Task/Session/run, policy revision, validity;
- normalize every model/tool action into AttemptedEffect;
- run authorization before effect;
- allow only `allow`;
- handle:
  - deny;
  - approval_required;
  - unresolved;
- suspend/wait for approval where appropriate;
- revalidate current authority before material effect;
- detect expired/revoked/stale envelope;
- prohibit adapters from bypassing the gate;
- record authorization decision evidence.

**Expected artifacts:**
- runtime authorization gateway;
- approval wait/resume integration;
- enforcement tests.

**Verification gate:**
- no effect-capable adapter path exists around authorization;
- default deny is preserved;
- revoked/expired authority blocks execution;
- approval-required effect cannot execute before valid approval.

---

## P7.06 — Implement sandbox, tool/resource adapters, and credential mediation

**Status:** COMPLETE — verified by Runtime Validation CI and `runtime/tests/test_sandbox_adapters.py`; P7.10 hardened arbitrary process isolation to fail closed

**Purpose:** Enforce real effect boundaries at the execution substrate instead of trusting model compliance.

**Required work:**
- implement sandbox/process isolation baseline;
- implement scoped filesystem adapter;
- implement repository adapter;
- implement network request adapter;
- implement generic tool adapter interface;
- implement external-system adapter pattern;
- implement credential reference resolution and short-lived injection/mediation;
- ensure raw secrets do not enter ordinary semantic context/logs;
- enforce resource/action scope at adapter boundary;
- implement high-impact dry-run/preview path;
- record adapter input/output/errors;
- prevent tool availability from becoming authority.

**Expected artifacts:**
- sandbox/execution substrate;
- concrete effect adapters;
- credential broker/mediator abstraction;
- adapter conformance tests.

**Verification gate:**
- out-of-scope filesystem/repository/network attempts are blocked technically;
- credential possession/reference alone cannot create effect permission;
- raw secrets are not written to normal Cosmos Knowledge/evidence;
- tool adapters cannot widen Capability Envelope authority.

---

## P7.07 — Implement the execution loop, PerformedEffect reconciliation, artifacts/events, and completion

**Status:** COMPLETE — verified by Runtime Validation CI and `runtime/tests/test_execution_loop.py`

**Purpose:** Execute bounded work and produce a durable, auditable account of what actually occurred.

**Required work:**
- implement actor/model execution loop;
- process model outputs/action requests;
- execute authorized effects;
- capture PerformedEffect;
- reconcile requested/authorized/performed effect;
- capture:
  - Artifact;
  - Event;
  - tool result;
  - error;
  - verification evidence;
- enforce high-impact post-effect evidence requirements;
- detect effect mismatch;
- define execution success/failure;
- integrate Task completion rules;
- ensure model claim of success is not completion proof;
- produce durable execution summary.

**Expected artifacts:**
- execution-loop implementation;
- performed-effect reconciliation module;
- artifact/event recorder integration;
- completion tests.

**Verification gate:**
- performed effects are reconciled against authorized effects;
- required evidence is present before verified completion;
- model self-report cannot mark Task complete;
- failure/interruption leaves reconstructable durable state.

---

## P7.08 — Implement retries, timeouts, cancellation, concurrency, and resumability

**Status:** COMPLETE — verified by Runtime Validation CI and `runtime/tests/test_resilience.py`

**Purpose:** Make the runtime operationally robust without sacrificing semantic isolation or authority boundaries.

**Required work:**
- define transient versus terminal runtime errors;
- implement bounded retry/backoff;
- implement timeout/deadline handling;
- implement cancellation;
- implement suspension/resume;
- implement durable checkpoint/recovery;
- implement worker execution identity;
- implement concurrency isolation;
- prevent stale ContextBundle/Capability Envelope reuse after resume;
- implement idempotency keys for effectful operations where possible;
- prevent duplicate side effects on retry;
- support parallel workers for true parallelism/independent verification;
- keep shared durable Cosmos world while isolating execution state/capabilities.

**Expected artifacts:**
- retry/resume/concurrency subsystem;
- worker isolation tests;
- duplicate-effect protection tests.

**Verification gate:**
- interrupted execution can resume from durable state where policy permits;
- retries do not duplicate protected effects;
- concurrent workers cannot leak capabilities/context across execution boundaries;
- parallelism remains an execution choice, not separate semantic worlds.

---

## P7.09 — Integrate learning/maintenance handoff and build end-to-end runtime conformance tests

**Status:** COMPLETE — verified by Runtime Validation CI, lower-layer compatibility checks, `runtime/tests/test_runtime_conformance.py`, and `docs/verification/PHASE-7-RUNTIME-VALIDATION.md`

**Purpose:** Close the runtime loop from objective through execution into candidate learning and maintenance using the existing Phase 4/5 contracts.

**Required work:**
- emit completed execution outputs to learning extraction;
- produce Candidate Intake-compatible proposals;
- trigger/queue maintenance input;
- preserve Task/Session/Artifact/Event/provenance links;
- ensure execution output never directly creates active Knowledge;
- build end-to-end conformance scenarios that cover:
  - objective intake;
  - context binding;
  - model selection;
  - scoped Capability Envelope;
  - allowed effect;
  - denied effect;
  - approval-gated effect;
  - tool/sandbox enforcement;
  - artifact/evidence recording;
  - failure/retry;
  - completion;
  - candidate learning;
  - maintenance handoff;
- verify existing Phase 3–6 validation suites still pass;
- record runtime metrics and remaining gaps.

**Expected artifacts:**
- learning/maintenance integration;
- runtime conformance test suite;
- `docs/verification/PHASE-7-RUNTIME-VALIDATION.md`

**Verification gate:**
- full runtime path works without bypassing any Phase 3–6 contract;
- unauthorized effects executed = 0;
- active Knowledge is never created directly by execution;
- all durable outputs retain provenance;
- runtime failures remain reconstructable.

---

## P7.10 — Phase 7 cold-start and Phase 8 readiness closeout

**Status:** COMPLETE — verified by final Runtime Validation CI, `runtime/README.md`, and `docs/verification/PHASE-7-CLOSEOUT.md`

**Purpose:** Close Phase 7 only when the runtime is executable, recoverable, policy-conformant, and ready to be proven in the three real environment classes.

**Required work:**
- verify P7.01–P7.09 artifacts/evidence;
- verify clean-checkout bootstrap;
- verify runtime conformance suite;
- verify authorization/sandbox enforcement;
- verify model interchangeability;
- verify retry/resume/concurrency;
- verify artifact/evidence/completion behavior;
- verify learning/maintenance handoff;
- run a cold-start runtime walk;
- create canonical runtime navigation;
- document operational/deployment assumptions;
- verify Phase 8 can test Personal/Developer/Company use without redefining runtime semantics;
- produce closeout evidence.

**Expected artifact:**
- `docs/verification/PHASE-7-CLOSEOUT.md`

**Verification gate:**
- every Phase 7 task is independently evidenced;
- production runtime starts from clean checkout;
- end-to-end runtime validation passes;
- a cold Actor/runtime engineer can reconstruct and operate the runtime from repository state;
- Phase 8 can focus on empirical environment proof rather than unfinished runtime architecture.

---

## Approved execution order

~~~text
P7.01 Runtime foundation
   ↓
P7.02 Objective intake / Task packaging
   ↓
P7.03 Context-binding integration
   ↓
P7.04 Model adapters / routing
   ↓
P7.05 Capability enforcement gateway
   ↓
P7.06 Sandbox / tools / credentials
   ↓
P7.07 Execution loop / evidence / completion
   ↓
P7.08 Retries / concurrency / resumability
   ↓
P7.09 Learning-maintenance handoff + end-to-end validation
   ↓
P7.10 Cold-start + Phase 8 readiness
~~~

## Key Phase 7 invariants

1. **Runtime executes settled contracts; it does not redefine them.**
2. **Durable continuity does not depend on one process or model session.**
3. **Context comes through the binder, not arbitrary context stuffing.**
4. **Model selection is below Cosmos and remains replaceable.**
5. **Every effect passes the Phase 6 authorization boundary.**
6. **Tool availability and credential possession never equal permission.**
7. **Sandbox/adapters enforce effect scope technically.**
8. **Performed effects reconcile to authorized effects.**
9. **Model self-report is not completion evidence.**
10. **Execution output becomes candidate learning, not automatic truth.**
11. **Retries/concurrency must not duplicate effects or leak authority.**
12. **Parallel workers share one Cosmos world while keeping execution state and capability boundaries isolated.**
13. **Runtime failure must leave enough durable evidence to recover safely.**
14. **Phase 7 builds the machine; Phase 8 proves it in real environment classes.**

## Closeout

Phase 7 is closed by `docs/verification/PHASE-7-CLOSEOUT.md` after the final P7.10 validation gate.

**Phase 8 remains PLANNED.** Its decomposition/execution requires the next approved phase action; Phase 7 completion does not silently start Phase 8.
