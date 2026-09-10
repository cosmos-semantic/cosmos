# Original Cosmos Plan — Immutable Record

The plan below is preserved verbatim from the approved founding conversation. It is historical memory, not a living specification. Do not edit the quoted plan to match later implementation; record changes elsewhere.

---

Yes. Before we touch the repo, here is the build plan.

## Cosmos

**Cosmos = a Semantic Operating Environment for Interchangeable Intelligence.**

Its job is not to be another “agent.” Its job is to create a durable world that any capable model can enter, understand, act inside, improve, and leave behind for another model.

The core equation is:

**Intelligence = Model + Bound Context + Capabilities + Current Objective**

The model can disappear. Cosmos persists.

### Phase 1 — Establish the architecture

First commit is documentation only. No premature runtime code.

```text
Cosmos/
├── README.md
├── AGENTS.md
├── CLAUDE.md
│
├── docs/
│   ├── VISION.md
│   ├── ARCHITECTURE.md
│   ├── PRINCIPLES.md
│   ├── TERMINOLOGY.md
│   └── ROADMAP.md
│
├── spec/
│   ├── SEMANTIC-GRAPH.md
│   ├── CONTEXT-BINDING.md
│   ├── KNOWLEDGE-LIFECYCLE.md
│   ├── CAPABILITY-MODEL.md
│   └── EXECUTION-MODEL.md
│
├── research/
│   └── README.md
│
└── examples/
    └── README.md
```

`AGENTS.md` will be the model-neutral canonical entry point. `CLAUDE.md` should point to it rather than becoming a second independently maintained set of instructions.

---

## Phase 2 — Define the Cosmos primitives

We need a precise ontology before building software.

The first primitives should be:

- **Node** — a durable noun: person, project, team, system, decision, policy, artifact, concept.
- **Edge** — a typed relationship: owns, governs, consumes, produces, depends-on, supersedes, contradicts.
- **Artifact** — a file/output generated or consumed through work.
- **Event** — something that happened.
- **Task** — a temporary objective.
- **Capability** — something intelligence is permitted to do.
- **Knowledge** — durable information with provenance and lifecycle.
- **Context Bundle** — the minimal knowledge bound to a particular task.
- **Session** — an execution episode.
- **Actor** — human, model, service, or system performing an action.

This becomes the semantic language of Cosmos.

---

## Phase 3 — Solve the central problem: context binding

This is more important than retrieval.

The critical Cosmos question is:

> **Does the right knowledge reach the model at the moment it becomes relevant?**

Cosmos should therefore distinguish:

```text
finding knowledge
      ↓
determining applicability
      ↓
binding it to the task
      ↓
giving it to the model
```

That prevents the giant-prompt problem.

If the task is:

> “Change authentication in Project A.”

Cosmos should not load the entire company.

It follows relevant graph relationships:

```text
Project A
   ↓
Authentication
   ↓
Security Policy
   ↓
Session Model
   ↓
Previous Decision
   ↓
Relevant Repository
```

and constructs the minimum sufficient context bundle.

---

## Phase 4 — Design durable learning

This is where Cosmos becomes much more than static folders.

After work finishes, Cosmos evaluates what was learned.

Not everything becomes permanent knowledge.

New information can become:

```text
candidate
   ↓
validated
   ↓
active
   ↓
stale
   ↓
superseded
```

Every durable knowledge object needs things such as:

- source/provenance
- creation date
- last verified date
- confidence
- scope
- what it governs
- what supersedes it
- contradictions
- evidence
- responsible owner

This lets Cosmos actually **accrete knowledge without simply accumulating junk**.

---

## Phase 5 — The maintenance loop

Cosmos needs environmental maintenance jobs.

For example:

```text
New work occurs
      ↓
Extract durable learning
      ↓
Connect nodes/edges
      ↓
Detect duplicate knowledge
      ↓
Detect contradictions
      ↓
Check staleness
      ↓
Rebuild indexes
      ↓
Test context reachability
```

An especially important test will be:

> Given task X, does rule Y actually reach X?

That can eventually become an automated Cosmos test.

---

## Phase 6 — Separate intelligence from authority

Cosmos should give models freedom of reasoning without unlimited authority.

Three layers:

```text
SEMANTIC ENVIRONMENT
What exists and what is relevant

        ↓

INTELLIGENCE
Model reasons and chooses actions

        ↓

CAPABILITY BOUNDARY
What it is actually permitted to do
```

The model isn't micromanaged through prompts.

But runtime policy can still enforce:

- filesystem scope
- repository scope
- network access
- credentials
- tool permissions
- destructive actions
- approval requirements

**Freedom of reasoning. Hard boundaries on effects.**

---

## Phase 7 — Execution runtime

Only after the semantic model is settled do we build the runtime.

The runtime eventually needs approximately:

```text
User objective
      ↓
Task interpreter
      ↓
Graph traversal
      ↓
Context binder
      ↓
Model selection
      ↓
Capability assignment
      ↓
Sandbox
      ↓
Execution
      ↓
Artifacts/events
      ↓
Learning extraction
      ↓
Graph update
```

Notice that **model routing is below Cosmos rather than defining Cosmos**.

Claude, GPT, Gemini, local models, or future models should be interchangeable.

---

## Phase 8 — Prove it with three environments

Rather than starting with abstract benchmarks, we'll build three increasingly difficult examples.

**Personal Cosmos:** projects, decisions, research, tasks, preferences and history.

**Developer Cosmos:** repositories, architecture, requirements, decisions, dependencies, code changes and lessons learned.

**Company Cosmos:** people, teams, processes, policies, data, customers, products, projects and workflows.

If the same primitives support all three, we've likely found the right abstraction.

---

## Phase 9 — Cosmos builds Cosmos

This is important.

The Cosmos repository itself should become the first Cosmos environment.

Every major architectural decision becomes a node. Research gets provenance. Design decisions link to the problems they resolve. Superseded ideas remain historically accessible. Tasks consume existing knowledge and produce new artifacts.

Eventually we should be able to open a fresh model and say:

> **“Continue building Cosmos.”**

And without our current conversation, it should determine:

- what Cosmos is,
- why it exists,
- what has been decided,
- what remains unresolved,
- what changed recently,
- what knowledge applies,
- and what should happen next.

**That will be our first serious proof that Cosmos works.**

### First action

I recommend that **Commit 1** establishes only the foundation:

`README.md`, `AGENTS.md`, `CLAUDE.md`, `docs/VISION.md`, `docs/ARCHITECTURE.md`, `docs/PRINCIPLES.md`, and `docs/TERMINOLOGY.md`.

Then we read that foundation cold and challenge it before defining schemas or writing code.
