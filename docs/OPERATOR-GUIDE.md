# Cosmos Operator Guide

## Quick Start (Cosmos 1.6 — P6.01)

Cosmos 1.6 provides a unified CLI that takes you from "I have a Git repo" to
"Cosmos is active and I can open the Studio" in a few commands:

```bash
cosmos setup
python -m tools.cosmos init ~/code/my-project
python -m tools.cosmos open ~/code/my-project
```

`cosmos setup` is the once-per-machine activation: it registers the MCP server
with Claude Code, OpenCode, and Codex and installs the Guard and Watchdog hooks.

| Command | What it does |
|---|---|
| `cosmos setup` | Register Cosmos once per machine and install the Guard/Watchdog hooks. |
| `cosmos init <path>` | Bootstrap a World, retire legacy Cosmos hooks, build the retrieval index, print URLs. Idempotent. |
| `cosmos open <path>` | Launch Cosmos Studio (default) or the Observatory (`--observatory`). |
| `cosmos status <path>` | Show World health, activation state, and frozen-core drift. |
| `cosmos validate <path>` | Validate the environment pack. |
| `cosmos doctor <path>` | Self-check hooks, gates, and `.cosmos/` contents. |

`cosmos init` creates only these onboarding files in the target project:

```text
cosmos.environment.json
.cosmos/
├── graph.json
├── first-inspection.json
├── actor-scripts.json
├── learning.json
└── retrieval/
    └── index.sqlite3
```

Cosmos installs **no Git hooks**: `init` retires hooks written by earlier
Cosmos versions and does not replace them. Plain `init` also writes no
per-project tool configuration. Use `cosmos init <path> --pin` when you want
project-local `.mcp.json`, `CLAUDE.local.md`, `opencode.json`,
`.codex/config.toml`, `.cosmos/CURRENT.md`, and `.cosmos/AGENT-RULES.md`.

No specialist agents are created. The project world is durable; Actors/models
enter it for a Task and may later be replaced.

**Evidence:** `docs/verification/COSMOS-1.6-P6.01-ONE-COMMAND-ONBOARDING.md`

---

## Cosmos 1.5 Operator Guide (reference)

The sections below are the certified **Cosmos 1.5** baseline operating guide.
The 1.6 unified CLI wraps the 1.5 primitives into a single developer-facing
flow, but the 1.5 operator (`tools/cosmos15_operator.py`) remains canonical and
unchanged.

## Purpose

This is the practical operating guide for the certified **Cosmos 1.5** baseline.

It answers the question:

> How do I actually use Cosmos on my first project?

The short answer is: **you create a Cosmos world around the project; you do not create a fleet of specialist agents.**

The project world holds the durable graph, governing Knowledge, resource identities, authority state, runtime evidence, and learning. Actors/models enter that world for a Task and may later be replaced.

## Before you start

Requirements:

- Git
- Python 3.10–3.14
- `jsonschema`

From the Cosmos repository:

```bash
python -m pip install jsonschema
python -m tools.cosmos15_operator status
```

The status command must report:

```json
{
  "product": "Cosmos 1.5",
  "frozen_core_intact": true
}
```

Runtime health:

```bash
python -m runtime.cosmos_runtime health --db /tmp/cosmos-runtime.sqlite3
```

## The operating model

There is no requirement to run 100 permanent specialist agents.

A Cosmos execution is:

```text
durable world
    ↓
objective / Task
    ↓
ContextBundle
    ↓
replaceable Actor/model
    ↓
Capability Envelope
    ↓
authorized adapters
    ↓
PerformedEffect + Artifact/Event/evidence
    ↓
candidate learning + maintenance
```

A worker is temporary. The world is durable.

Parallel workers are primarily a throughput choice; continuity does not depend on a particular worker retaining private memory.


## Harness-first use with existing coding tools

Cosmos is intended to sit **around** the project and the coding harness, not to replace the coding model with a fleet of hard-coded specialist agents.

A practical target workflow is:

```text
existing Git repository
    ↓
durable Developer Cosmos world
    ↓
current objective / Task
    ↓
minimum relevant context + tools/skills + scoped capability
    ↓
Claude Code / Codex / another replaceable Actor
    ↓
authorized effects + evidence
    ↓
independent verification
    ↓
durable world update / candidate learning
```

The coding tool can remain the interface you already use.

However, Cosmos 1.5 must not be assumed to magically inject itself into every external coding harness. A real field run must determine which of these is true for the chosen tool:

1. the Actor can retrieve/use Cosmos state directly;
2. an explicit adapter or launcher is required;
3. the world exists but handoff is still partly manual.

That distinction is empirical evidence. Do not hide a manual handoff and call it automatic integration.

The first external trial uses an existing project with a repeated implementation-versus-verification loop so that we can measure whether the durable world reduces repeated context reconstruction and rework.

## Your first Developer Cosmos project

Assume your existing project is:

```text
~/code/my-project
```

It must already be a Git repository.

### 1. Bootstrap the project world

From the Cosmos repository:

```bash
python -m tools.cosmos15_operator bootstrap ~/code/my-project \
  --name "My Project"
```

Cosmos creates **only** these onboarding files in that project:

```text
cosmos.environment.json
.cosmos/
├── graph.json
├── first-inspection.json
├── actor-scripts.json
└── learning.json
```

It does not commit them automatically.

Review them before deciding whether to commit them to the project.

### 2. What those files mean

`cosmos.environment.json`
: Declares the world, its graph/cases, and the project repository as a bounded resource.

`.cosmos/graph.json`
: The initial durable semantic world: Actor, Project, Repository Artifact, governing repository-authority rule, and typed Edges.

`.cosmos/first-inspection.json`
: The first objective and its exact expected context/effect/evidence contract.

`.cosmos/actor-scripts.json`
: The deterministic baseline Actor script used to prove the wiring before introducing a real provider/model.

`.cosmos/learning.json`
: Candidate-learning configuration. The bootstrap read-only case intentionally begins with no learning proposal.

The initial repository capability allows only:

```text
repository.read
```

for one specific file, normally `README.md`.

### 3. Validate the world

```bash
python -m tools.cosmos15_operator validate \
  ~/code/my-project/cosmos.environment.json
```

This runs the existing environment-pack and ontology validation.

A malformed graph or pack fails before execution.

### 4. Run the first safe proof

```bash
python -m tools.cosmos15_operator prove \
  ~/code/my-project/cosmos.environment.json
```

This uses the existing Phase 8 proof harness.

Important: the repository resource is copied into a temporary workspace for this proof. The source project is not mutated.

Evidence is written under:

```text
~/code/my-project/.cosmos/evidence/
```

The proof verifies:

- mandatory context recall;
- must-not-bind exclusions;
- capability decision;
- repository adapter evidence;
- independent completion;
- no unauthorized effect;
- no direct active Knowledge creation.

### 5. Run a live read-only inspection

Once the safe proof passes:

```bash
python -m tools.cosmos15_operator live-read \
  ~/code/my-project/cosmos.environment.json \
  --db ~/code/my-project/.cosmos/runtime.sqlite3
```

Unlike the temporary proof harness, this uses the **actual project repository root** and persists the runtime episode/Binding/Event state.

The command refuses:

- repository writes;
- branch creation;
- delete actions;
- any pack whose repository resource grants non-read actions.

So it is suitable as the first live operating step.

### 6. Watch it in the legacy 1.5 Observatory

The certified 1.5 baseline used the read-only `reference_observatory`. Start it
in another terminal:

```bash
python -m tools.reference_observatory \
  --runtime-db ~/code/my-project/.cosmos/runtime.sqlite3
```

Open:

```text
http://127.0.0.1:8765
```

> **Cosmos 1.6 uses a different Observatory.** The current viewer is
> `cosmos open <path> --observatory`, served on `http://127.0.0.1:7777`
> (see the Quick Start above). The 1.5 command and port below are retained for
> the certified 1.5 baseline only.

The graph rotates as a night-sky constellation.

The latest bound ContextBundle lights up.

The execution drawer shows observable binding, authorization and effect events. It does not expose model-private chain-of-thought.

## Personal and Company worlds

The same architecture is already proven for all three reference environments.

Inspect the built-in packs:

```bash
python -m tools.cosmos15_operator validate fixtures/personal/phase8-proof-manifest.json
python -m tools.cosmos15_operator validate fixtures/developer/phase8-proof-manifest.json
python -m tools.cosmos15_operator validate fixtures/company/phase8-proof-manifest.json
```

The differences are **world data, relationships, resources, Knowledge and capabilities**—not separate Cosmos architectures.

## How to introduce a real model

The bootstrap uses the deterministic Actor first because it gives you a reproducible baseline.

The frozen runtime already supports replaceable model adapters, including the `OpenAICompatibleActorAdapter` provider boundary.

When deploying a real model:

1. keep the same world graph and Task;
2. replace the Actor adapter;
3. do not grant authority through model identity;
4. derive the Capability Envelope separately;
5. keep all material effects behind the same AuthorizationGateway and scoped adapters;
6. require independent completion evidence;
7. compare the real-model run against the deterministic baseline.

A model change should not require rebuilding the world.

## Starting and stopping workers

Cosmos 1.5 does not require a permanent "agent process" to own the world.

A worker/model is invoked for an execution episode.

Durable continuity lives in SQLite and semantic state.

Stopping a worker therefore does not delete:

- Tasks;
- ExecutionPackages;
- Binding Records;
- Events/evidence;
- checkpoints;
- candidate-learning handoffs.

Resume is permitted only when the stored context/capability revisions are current.

If they changed, the runtime requires rebind or reauthorization.

## Capabilities and enforcement

Cosmos 1.5 enforcement is executable, not merely instructional.

The runtime provides:

- default-deny authorization;
- path/resource/action constraints;
- approval-required protected effects;
- credential mediation;
- network host/method scope;
- filesystem/repository scope;
- PerformedEffect reconciliation;
- protected-effect idempotency;
- Bubblewrap-backed arbitrary-process isolation on tested Linux deployments.

If no compliant process isolation backend exists, arbitrary process execution fails closed.

## What not to do during the 1.5 empirical period

Do not:

- add specialist agents just because a new task category appears;
- modify the frozen core to solve an imagined future problem;
- grant a model authority because it calls itself an administrator;
- put secrets into ordinary semantic Knowledge;
- bypass the Capability/AttemptedEffect/PerformedEffect path;
- treat model self-report as completion proof;
- make Observatory a write/control surface.

## Moving from read-only to real bounded changes

The first live project command is intentionally read-only.

When you are ready to test real changes, define the write Capability and approval boundary **for that project and Task**, then execute through the existing runtime/adapters.

Use the P9.05 self-change proof as the canonical pattern:

```text
Task
→ bound context
→ scoped Capability
→ approval when required
→ AttemptedEffect
→ AuthorizationDecision
→ RepositoryAdapter
→ PerformedEffect
→ evidence
→ independent completion
→ candidate learning
```

Do not broaden the resource/action scope simply to make an experiment easier.

## Cold continuation test

The most important Cosmos test is replacement.

For a real project:

1. finish or suspend an episode;
2. stop using the current model/session;
3. start a fresh process/runtime connection;
4. load the same durable world and SQLite state;
5. give the replacement Actor only the objective and current world;
6. verify it reconstructs the relevant state without a prose handoff;
7. verify stale context/authority fails closed;
8. compare the resulting context/effect/evidence against the earlier run.

The model may disappear. The project world must remain intelligible.

## Where empirical results go

During the Cosmos 1.5 test period, record observations in your issue tracker or
in the project's `.cosmos/` state until they are strong enough to justify a
version decision.

Do not turn every observation into an architecture change.

Collect evidence first. Version decisions come later.
