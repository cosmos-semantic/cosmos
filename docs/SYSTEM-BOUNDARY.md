# Cosmos System Boundary

**Task:** P1.02 — Define the Cosmos system boundary  
**Parent phase:** Phase 1 — Establish the Architecture  
**Status:** Phase 1 architectural contract  
**Implementation choices:** intentionally deferred

## Boundary statement

Cosmos is the **durable semantic and control environment** in which interchangeable intelligence can orient, receive task-relevant context, operate through bounded capabilities, leave evidence, and hand work to future intelligence.

Cosmos does **not** own the model, the user interface, the external systems being acted on, or the physical execution infrastructure.

Cosmos owns the durable semantic state and architectural contracts that make those replaceable parts able to participate coherently.

## Boundary rule

A responsibility is **inside Cosmos** when Cosmos must preserve it durably so that a different capable actor can later recover the same meaning, state, constraints, and continuity.

A responsibility is **outside Cosmos** when it can be replaced without changing Cosmos's semantic truth.

A responsibility **crosses the boundary** when Cosmos exchanges context, intent, authority, observations, artifacts, or evidence with an external participant.

## Inside Cosmos

Cosmos is responsible for the durable representation and governance of:

- semantic entities and relationships;
- canonical project/environment state;
- durable knowledge and its provenance;
- decisions and their status;
- task state required for continuity;
- artifacts and references to artifacts;
- events and execution evidence required for reconstruction;
- the meaning of capabilities and the scope requested or granted to actors;
- context-binding contracts and the evidence of what context was supplied;
- lifecycle and maintenance metadata needed to identify stale, superseded, contradictory, or unverified knowledge;
- indexes and routing surfaces that let an actor find the authoritative source;
- phase/task/project continuity state for environments managed by Cosmos.

Cosmos owns the **meaning and durable record** of these things, not a particular storage technology.

## Outside Cosmos

The following are not intrinsically part of Cosmos:

### Model providers and model weights

Claude, GPT, Gemini, local models, future models, and human operators are actors. Cosmos must not depend on one actor remaining available.

Cosmos does not own or modify model weights.

### User interfaces and application surfaces

Chat interfaces, IDEs, dashboards, mobile apps, command lines, voice interfaces, and other clients are surfaces through which objectives or observations may enter Cosmos.

No single UI is the Cosmos architecture.

### External systems of record

Source repositories, CRM systems, ERP systems, calendars, email, databases, document stores, ticketing systems, and other business applications may remain authoritative for their own operational data.

Cosmos may reference, observe, summarize, or synchronize selected information, but does not automatically become the authoritative source for every external datum.

### Tools and services

Browsers, shells, APIs, compilers, search services, code hosts, SaaS products, databases, and other tools are capabilities exposed to an actor.

They are not part of Cosmos merely because Cosmos can invoke them.

### Execution substrate

Containers, virtual machines, sandboxes, workers, serverless runtimes, operating systems, queues, schedulers, and process managers provide execution.

Cosmos defines the semantic and authority requirements that execution must honor; the concrete execution technology is a later design concern.

### Physical and cloud infrastructure

Compute, storage hardware, regions, cloud providers, networking equipment, and deployment platforms are implementation infrastructure.

Cosmos must remain architecturally valid across infrastructure choices.

### Credential material

Secrets, API keys, passwords, private keys, and tokens should not become ordinary semantic knowledge.

Cosmos may hold references, scopes, policy, or capability metadata concerning credentials, while secure secret storage and secret-handling mechanisms are implementation concerns outside the Phase 1 semantic boundary.

## Boundary-crossing participants

| Participant | Into Cosmos | Out of Cosmos |
|---|---|---|
| Human/user | objectives, corrections, approvals, observations | explanations, artifacts, status, requests for approval |
| Model/actor | reasoning results, proposed actions, extracted learning, evidence | objective, bound context, capability description, constraints |
| Application/UI | commands, selections, user-provided material | state views, context views, artifacts, progress |
| External knowledge source | observations, documents, metadata, evidence | queries or read requests |
| External system of record | current operational facts and action results | permitted commands or writes |
| Tool/service | result data, logs, errors | bounded invocation requests |
| Execution environment | execution evidence, outputs, failure state | task package, capability envelope, context/artifact references |
| Infrastructure | operational signals when relevant | deployment/runtime requirements in later phases |

## Durable versus ephemeral state

### Durable state

State is durable when losing the current process or model would make the next actor unable to reconstruct correct meaning or continue safely.

Examples include:

- approved requirements;
- architecture decisions;
- semantic graph relationships;
- canonical knowledge;
- provenance;
- task completion state;
- unresolved blockers;
- artifact identity and authoritative location;
- supersession and contradiction records;
- evidence required to verify completed work.

Durable does not mean immutable. It means changes must themselves be traceable.

### Ephemeral state

State is ephemeral when it is useful only to a current execution and can be discarded without changing durable truth.

Examples include:

- temporary scratch reasoning;
- transient tool output not promoted to evidence;
- process-local caches;
- intermediate runtime buffers;
- temporary sandbox files;
- model-specific hidden state;
- short-lived connection state.

Ephemeral state may produce durable artifacts or events, but it does not become durable merely because it existed.

## Ownership verbs

Cosmos uses five boundary verbs:

### Owns

Cosmos is the canonical authority for the semantic/control record.

### Observes

Cosmos receives information from an external authority without claiming authority over the source.

### References

Cosmos stores identity/location/provenance needed to reach an external or separately authoritative artifact.

### Delegates

Cosmos asks another system or actor to perform work that Cosmos itself does not execute.

### Constrains

Cosmos defines semantic/policy limits that a runtime or external boundary must enforce.

These verbs must not be conflated. In particular, **observing external data does not make Cosmos its source of truth**, and **constraining an action does not mean Markdown alone enforces it**.

## Authority and enforcement boundary

Cosmos may define:

- what capability is required;
- what resource scope is permitted;
- what approvals are required;
- what evidence must be returned;
- what actions are forbidden by policy.

A future runtime must enforce those boundaries.

Therefore:

> Cosmos owns the authority model; the execution substrate enforces effects.

This preserves the approved principle: **freedom of reasoning, hard boundaries on effects**.

The exact enforcement architecture belongs to Phase 6 and Phase 7.

## Model and vendor neutrality

Cosmos is actor-neutral by design.

No durable semantic object may require a particular model's:

- private memory;
- hidden chain of thought;
- vendor-specific session identifier as its sole identity;
- proprietary prompt syntax as its only representation;
- model-specific tool protocol as its only executable interface.

Adapters may support vendor-specific interfaces, but Cosmos's canonical semantic state and contracts must remain vendor-independent.

A model can be replaced without rewriting the semantic environment.

## Application neutrality

Cosmos is not a chat product, coding product, project-management product, or company dashboard by definition.

Those are applications over Cosmos.

A Personal Cosmos, Developer Cosmos, and Company Cosmos should be different environments/use cases over the same underlying architectural concepts, not three different Cosmos implementations.

## Explicit non-goals

Phase 1 does not define Cosmos as:

- a foundation model;
- a model-training system;
- a replacement operating system kernel;
- a universal database;
- a universal source of truth for all external systems;
- a single agent persona;
- a mandatory multi-agent framework;
- a workflow engine that must own every branch or queue;
- a UI framework;
- a credential vault;
- a sandbox implementation;
- a cloud deployment platform;
- a graph-database product;
- a substitute for external authorization, identity, or infrastructure controls.

Some future Cosmos implementation may integrate with systems in these categories. Integration does not move their entire responsibility inside the Cosmos boundary.

## Representative classification test

| Responsibility | Classification | Reason |
|---|---|---|
| Preserve that Project A uses an approved authentication policy | INSIDE | durable semantic/control knowledge |
| Store the GitHub repository's source code as the canonical Git database | OUTSIDE | GitHub/repository remains source authority; Cosmos may reference it |
| Record which repository and files implement Project A auth | INSIDE / REFERENCE | durable relationship to an external authoritative artifact |
| Decide which knowledge governs a task | INSIDE conceptually | Cosmos owns the binding contract; detailed algorithm is Phase 3 |
| Generate model tokens | OUTSIDE | performed by model provider/runtime |
| Present a mobile dashboard | OUTSIDE | application surface |
| State that an actor may write only to repository X | INSIDE | authority/capability semantics |
| Actually prevent writes to repository Y | OUTSIDE enforcement boundary | runtime must enforce; Phase 6/7 |
| Record that a task completed and link its verification evidence | INSIDE | durable continuity state |
| Hold temporary compiler output during one run | EPHEMERAL / OUTSIDE durable state | promote only if required as artifact/evidence |
| Store an API secret as ordinary Markdown knowledge | OUTSIDE / PROHIBITED AS SEMANTIC KNOWLEDGE | secrets need a dedicated secure mechanism |
| Record a credential reference and allowed scope | INSIDE | semantic authority metadata, not secret material |
| Choose PostgreSQL vs graph DB vs files | DEFERRED | implementation technology, not Phase 1 boundary |

## Boundary invariants

1. Replacing a model must not invalidate canonical Cosmos state.
2. Replacing a UI must not invalidate canonical Cosmos state.
3. Replacing an execution substrate must not change the semantic meaning of a task or capability.
4. External operational systems may remain authoritative for their own data.
5. Cosmos must distinguish references to external truth from Cosmos-owned canonical truth.
6. Ephemeral execution state must not silently become durable knowledge.
7. Durable state must remain reconstructable without private model memory.
8. Semantic constraints are not treated as technical enforcement by themselves.

## Deferred questions

This document intentionally does not decide:

- the precise primitive schemas — Phase 2;
- the context-binding algorithm — Phase 3;
- knowledge promotion and lifecycle mechanics — Phase 4;
- environmental maintenance implementation — Phase 5;
- capability enforcement mechanisms — Phase 6;
- execution/sandbox/model-routing implementation — Phase 7;
- empirical validation across environments — Phase 8.

## P1.02 verification

### Gate 1 — Cold classification

**PASS.** The representative classification table distinguishes inside, outside, boundary-crossing, and deferred responsibilities.

### Gate 2 — Vendor/application neutrality

**PASS.** Models and application surfaces are external participants; canonical Cosmos state does not depend on a vendor or UI.

### Gate 3 — No premature runtime technology

**PASS.** No storage engine, graph database, queue, sandbox, cloud, or runtime technology is selected.

## Conclusion

The Cosmos system boundary is sufficiently explicit for Phase 1 architectural work.

The next approved task is **P1.03 — Define the architectural component model**.
