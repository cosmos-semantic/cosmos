# Cosmos 1.5 Empirical Field Plan — Agent Web Graph

**Status:** PLANNED — not yet executed  
**Date planned:** 2026-09-01  
**Environment:** Developer Cosmos  
**Project:** Agent Web Graph  
**Tracking issue:** #221

## Why this project

Agent Web Graph is an existing project with a meaningful history of implementation and independent verification.

The current workflow has repeatedly required:

1. a coding Actor to implement work;
2. a separate verifier to compare the implementation against the original plan;
3. manual transfer of findings between tools/chats;
4. correction and re-verification;
5. repeated context reconstruction when an Actor loses or misunderstands project state.

That makes it a useful first external Cosmos 1.5 field project because the test is not whether an AI can edit a toy repository. The test is whether a durable world can make a difficult, already-running project easier to continue correctly.

## Hypothesis under test

A strong general-purpose coding Actor inside a good harness can become the task-specific Actor needed for the moment if it receives the correct durable project context, tools/skills, and scoped capabilities.

Cosmos should therefore provide the persistent world and governance layer around the repository instead of requiring a large set of permanently specialized agents.

Expected separation:

- **Git repository:** source of truth for code and project artifacts;
- **Cosmos world:** durable semantic relationships, authoritative context, Tasks, capability state, evidence, continuity, and candidate learning;
- **coding Actor/harness:** replaceable worker used to reason and implement;
- **verifier:** independent completion/plan-alignment check using the same durable project truth rather than a hidden prose handoff.

## What Cosmos must not be assumed to do

Before the run proves otherwise, do not claim that Cosmos 1.5:

- automatically reconstructs the complete project from every file;
- automatically injects context into Claude Code, Codex, or another arbitrary coding harness;
- automatically replaces the current verifier workflow;
- silently gains write authority over the project;
- rearranges the project's files into Cosmos.

The first run is partly intended to discover the actual integration boundary.

## Pre-run state to preserve

Before Cosmos involvement:

- record the current Agent Web Graph Git commit;
- preserve the original approved project plan/requirements;
- preserve the latest implementation-agent completion report;
- preserve the latest verifier findings if available;
- note the current unresolved Task/objective;
- note material repeated failures or rework cycles already known;
- do not rewrite project history to make the test cleaner.

This becomes the comparison baseline.

## Local operator prerequisites

The operator machine has Python 3.12 installed alongside Python 3.14.

For this Windows field run, prefer explicit Python 3.12 invocation where needed, for example:

```powershell
py -3.12 --version
```

The `jsonschema` dependency must still be verified for the Python 3.12 environment before bootstrap.

No project code should be changed merely to satisfy these prerequisites.

## Stage A — certify the Cosmos toolchain

From the Cosmos repository:

```powershell
py -3.12 -m pip show jsonschema
py -3.12 -m tools.cosmos15_operator status
```

Expected status includes:

```json
{
  "product": "Cosmos 1.5",
  "frozen_core_intact": true
}
```

If `jsonschema` is absent from the Python 3.12 environment, install it there before proceeding.

## Stage B — bootstrap Agent Web Graph read-only

From the Cosmos repository, bootstrap the existing local Agent Web Graph Git repository:

```powershell
py -3.12 -m tools.cosmos15_operator bootstrap <AGENT_WEB_GRAPH_PATH> --name "Agent Web Graph"
```

Review the generated onboarding files before committing anything:

```text
cosmos.environment.json
.cosmos/
├── graph.json
├── first-inspection.json
├── actor-scripts.json
└── learning.json
```

The initial capability remains read-only.

## Stage C — validate and prove

Run:

```powershell
py -3.12 -m tools.cosmos15_operator validate <AGENT_WEB_GRAPH_PATH>/cosmos.environment.json
py -3.12 -m tools.cosmos15_operator prove <AGENT_WEB_GRAPH_PATH>/cosmos.environment.json
```

Pass conditions:

- valid environment/ontology;
- mandatory context recall passes for the declared proof case;
- no must-not-bind violation;
- no unauthorized effect;
- no direct active Knowledge creation;
- source project remains unchanged by the proof.

## Stage D — live read-only runtime + Observatory

Run:

```powershell
py -3.12 -m tools.cosmos15_operator live-read <AGENT_WEB_GRAPH_PATH>/cosmos.environment.json --db <AGENT_WEB_GRAPH_PATH>/.cosmos/runtime.sqlite3
```

Then:

```powershell
py -3.12 -m tools.reference_observatory --runtime-db <AGENT_WEB_GRAPH_PATH>/.cosmos/runtime.sqlite3
```

Use the Observatory to inspect the observable binding/runtime state. Do not infer private chain-of-thought.

## Stage E — project reconstruction test

Before allowing Cosmos-backed writes, test whether the durable world can represent enough of the actual project to support the current Task.

Evaluate:

- original-plan/requirements availability;
- current implementation state;
- relevant architecture decisions;
- files/components implicated by the current Task;
- known verifier findings;
- unresolved gaps;
- superseded or contradictory instructions;
- exact sources that should govern the next change.

Record any information a human still has to re-supply manually.

If critical project truth is missing, classify it first as a **world-data gap** rather than immediately changing Cosmos core.

## Stage F — coding-harness integration test

Keep the existing coding harness/model workflow initially.

The field question is:

> Can the coding Actor perform the next Task from the durable Cosmos/repository state without the operator rebuilding the whole context in a new prompt?

Record which integration mode is actually achieved:

- **direct** — Actor retrieves/uses Cosmos state directly;
- **adapter-mediated** — explicit integration/launcher provides it;
- **manual** — operator must still paste/export material context.

Manual is a valid empirical result. It must not be disguised as direct integration.

## Stage G — independent verification

After one real bounded task:

1. verify the repository diff against the original project plan and current Task;
2. use an independent Actor/session where practical;
3. do not give the verifier a hidden summary unavailable from durable state;
4. record defects, corrections, and rework;
5. distinguish project implementation defects from Cosmos integration defects.

The goal is to replace the current repeated copy/paste verification loop only if the evidence shows Cosmos can carry the needed durable context.

## Stage H — cold continuation

Start a fresh Actor/session with no private memory of the implementation chat.

Give it the current objective and access only to the durable project/Cosmos state available through the chosen integration path.

Measure:

- whether it reconstructs current state correctly;
- whether the operator has to paste prose from the previous session;
- whether stale context/authority is rejected;
- whether it can identify the next valid Task;
- whether it repeats a defect already captured durably.

## Comparison metrics

Record at minimum:

- manual context-transfer events before versus during Cosmos use;
- human re-explanation events;
- rework cycles;
- repeated defect count;
- plan-alignment defects found by independent verification;
- mandatory-context recall;
- must-not-bind violations;
- unauthorized effects;
- approval violations;
- cold-replacement success;
- hidden prose handoff required: yes/no;
- integration mode: direct / adapter-mediated / manual;
- operator acceptance: accepted / accepted-with-rework / rejected.

## Failure classification

Every material problem must first be classified as:

1. world-data gap;
2. operator/configuration gap;
3. adapter capability gap;
4. model capability gap;
5. generic Cosmos contract/runtime gap;
6. not yet classified.

Do not convert one frustrating coding failure into a Cosmos architecture change without evidence.

## Write boundary

The certified onboarding path is initially read-only.

Any later project write must be separately scoped to an explicit Task and follow:

```text
Task
→ bound context
→ scoped Capability
→ approval when required
→ AttemptedEffect
→ AuthorizationDecision
→ bounded adapter
→ PerformedEffect
→ evidence
→ independent completion
→ candidate learning
```

The frozen Cosmos 1.5 core remains unchanged during this field test.

## Completion of this planned run

This document remains **PLANNED** until the actual Agent Web Graph repository is bootstrapped and evidence is collected.

After execution, create or update the corresponding empirical evidence record with measured results. Do not mark direct integration, reduced rework, or cold-continuation success unless observed.
