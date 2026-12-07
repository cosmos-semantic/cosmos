# Cosmos Runtime

**Phase:** 7 — Build the Execution Runtime  
**Baseline:** Python 3.12 + SQLite durability + explicit runtime adapters  
**Status:** Phase 7 implementation complete; canonical runtime navigation for Phase 8 proof

## Purpose

The Cosmos runtime turns an objective into bounded, evidence-backed execution without making any model, process, tool, or provider the durable source of semantic truth or authorization.

The production runtime composes the contracts settled in Phases 2–6:

```text
Objective
  -> durable Task + ExecutionPackage
  -> canonical ContextBundle / Binding Record
  -> replaceable Actor/model routing
  -> derived Capability Envelope
  -> AttemptedEffect authorization
  -> technically scoped adapter / isolated process
  -> PerformedEffect + Artifact + Event + evidence
  -> independent completion decision
  -> Candidate Intake-compatible learning
  -> maintenance handoff
```

The runtime executes those contracts. It does not redefine them.

## Cold-start route

A runtime engineer entering with no prior conversation context should read:

1. `AGENTS.md`
2. `docs/ROADMAP.md`
3. `docs/phases/PHASE-7.md`
4. `docs/verification/PHASE-7-RUNTIME-VALIDATION.md`
5. `docs/verification/PHASE-7-CLOSEOUT.md`
6. this file
7. the runtime modules below

## Package map

```text
runtime/
├── cosmos_runtime/
│   ├── config.py         # deployment/runtime configuration
│   ├── ids.py            # runtime-local identities/correlation helpers
│   ├── model.py          # Task/runtime state, events, structured errors
│   ├── store.py          # durable SQLite continuity/checkpoints/idempotency
│   ├── services.py       # dependency composition and public service entry point
│   ├── intake.py         # objective -> durable Task + ExecutionPackage
│   ├── context.py        # canonical Phase 3 binder integration
│   ├── actors.py         # Actor/model contract, adapters, model routing
│   ├── authorization.py  # Capability Envelope + pre-effect authorization gate
│   ├── effects.py        # filesystem/repository/network/tool/process/credential boundaries
│   ├── execution.py      # bounded execution loop, PerformedEffect, evidence, completion
│   ├── resilience.py     # retry, timeout, checkpoint, resume, idempotency, concurrency
│   ├── learning.py       # Candidate Intake + maintenance handoff
│   ├── cli.py            # executable health/bootstrap command
│   └── __main__.py
└── tests/
    ├── test_foundation.py
    ├── test_intake.py
    ├── test_context_binding.py
    ├── test_actor_routing.py
    ├── test_authorization_gateway.py
    ├── test_sandbox_adapters.py
    ├── test_execution_loop.py
    ├── test_resilience.py
    └── test_runtime_conformance.py
```

## Clean-checkout bootstrap

From repository root:

```bash
python -m runtime.cosmos_runtime health --db /tmp/cosmos-runtime.sqlite3
```

Expected shape:

```json
{"runtime":"cosmos","status":"ok","store":"sqlite"}
```

Full validation:

```bash
python -m pip install jsonschema
python -m unittest discover -s runtime/tests -v
python tools/validate_ontology.py
python tools/reference_context_binder.py
python tools/reference_knowledge_lifecycle.py
python tools/reference_maintenance.py
python tools/reference_authorization.py
```

The same sequence is enforced by `.github/workflows/runtime-validation.yml`.

## Runtime operating sequence

### 1. Build durable services

`build_services(RuntimeConfig(...))` creates the runtime service boundary and durable store.

### 2. Intake the objective

`ObjectiveRequest` is converted into a durable Task, ExecutionPackage, and ExecutionEpisode. Intake does not grant authority.

### 3. Bind context

`ContextBindingService` invokes the canonical Phase 3 binder and persists Binding Record evidence. Durable ExecutionPackage scope cannot be replaced by caller-provided binding anchors.

### 4. Route interchangeable intelligence

`ActorRegistry` and `ModelRouter` select an Actor/model adapter from task/runtime routing requirements. Routing is inspectable but has no authorization or semantic authority.

`DeterministicActorAdapter` provides deterministic testing. `OpenAICompatibleActorAdapter` provides a production-capable provider boundary without leaking provider syntax into canonical Cosmos semantics.

### 5. Derive and enforce authority

`AuthorizationGateway` derives the current Capability Envelope and normalizes every requested material action into an AttemptedEffect.

Only an authorization result of `allow` produces an `AuthorizedEffect` that an adapter may consume. Deny, unresolved, expired/revoked authority, and approval-required states fail closed or suspend execution as defined by Phase 6.

### 6. Execute through scoped adapters

The effect substrate includes:

- scoped filesystem operations;
- scoped repository operations;
- host/method-scoped network requests;
- generic tool adapters;
- external-system adapters;
- credential mediation;
- arbitrary process execution only through an isolation backend.

Adapter availability never creates permission. Every adapter requires an exact `AuthorizedEffect`.

### 7. Reconcile what actually happened

`ExecutionEngine` records and reconciles:

- AttemptedEffect;
- authorization decision;
- adapter result;
- PerformedEffect;
- Artifact;
- Event;
- verification evidence;
- durable execution summary.

A model saying “done” is not completion proof. Completion requires an independent verifier.

### 8. Recover safely

`resilience.py` supplies:

- bounded transient retry;
- explicit timeout signaling;
- cancellation and suspension;
- durable checkpoints;
- context/capability revision checks before resume;
- durable idempotency for protected effects;
- indeterminate-effect protection;
- isolated parallel worker contexts.

### 9. Hand completed work to learning/maintenance

`LearningMaintenanceBridge` emits Candidate Intake-compatible lifecycle evidence and a Phase 5 maintenance handoff.

Execution output never directly creates active Knowledge.

## Durable state

SQLite currently persists:

- Tasks;
- ExecutionPackages;
- ExecutionEpisodes;
- context revision;
- capability revision;
- Binding snapshots;
- runtime Event stream;
- structured errors;
- checkpoints;
- effect idempotency state.

Process memory, provider hidden state, live connections, and sandbox scratch state are not continuity authority.

SQLite is an implementation baseline, not a Cosmos semantic invariant. Phase 8 may exercise other deployment topologies without changing the runtime contracts.

## Process isolation requirement

`filesystem.execute` is deliberately stricter than ordinary filesystem/repository adapters.

Arbitrary commands **must not** run as unrestricted host subprocesses.

The current Linux isolation backend is Bubblewrap (`bwrap`):

- no host subprocess fallback;
- new process/session namespaces;
- network namespace isolated;
- workspace is the only writable host mount;
- required system runtime paths are mounted read-only;
- temporary storage is isolated;
- environment variables are allowlisted;
- command execution fails closed if no isolation backend is configured/available.

Production Linux workers that enable `filesystem.execute` must install Bubblewrap or explicitly provide a compatible isolation runner.

On platforms where Bubblewrap is unavailable, arbitrary process execution remains disabled until a platform-specific backend with equivalent guarantees is implemented. This does not weaken the contract by silently falling back to host execution.

## Credential rule

Credential references may identify secrets, but possession of a reference does not authorize use.

`CredentialBroker` requires both:

- an authorized `credential.use` effect; and
- an authorized target effect.

Secret values are passed ephemerally to the target callback and are not written to ordinary runtime events, Knowledge, or evidence.

## Network rule

Network effects are checked at two layers:

1. Phase 6 authorization against the exact requested URL/resource.
2. `NetworkAdapter` host/scheme/method scope.

Redirects are not followed across authorization boundaries; a redirect requires a newly authorized request.

## Operational assumptions

- Python 3.12 is the tested runtime interpreter.
- `jsonschema` is required for the ontology compatibility validator used by CI.
- SQLite is the initial durable execution store and must be on persistent storage for recoverability.
- Model credentials/endpoints are deployment configuration and remain outside semantic context.
- Credential material is resolved through an external resolver/broker, not stored as ordinary Cosmos Knowledge.
- Effect adapters must be registered explicitly.
- Network egress is deny-by-default through authorization plus adapter allowlists.
- Arbitrary process execution is disabled unless a real isolation backend is available.
- Horizontal workers may share the durable Cosmos world while retaining separate episode/context/capability state.
- Deployment-specific queueing, container orchestration, secret-store selection, and observability sinks may vary without redefining Cosmos semantics.

## Phase boundary

Phase 7 builds the execution machine.

Phase 8 proves that the same machine works empirically for:

1. Personal Cosmos;
2. Developer Cosmos;
3. Company Cosmos.

Phase 8 is not permission to replace runtime contracts with domain-specific implementations. Environment proof must reuse this runtime architecture and expose any genuine contract gap explicitly.
