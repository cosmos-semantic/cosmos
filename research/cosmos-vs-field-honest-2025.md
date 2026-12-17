# Cosmos 1.5 vs the field: an honest comparison

## Purpose

User asked: what do we take from the 8 surveyed harness/orchestration repos, what do we keep, what is genuinely strong, what is weak, what are others doing wrong, do we need to change anything.

This file is a direct answer. It is not a doctrine file. It is the *honest take* the user requested, structured so the answer is checkable.

Doctrine: P1.08 (four-class research record). Decisions, if any, are flagged explicitly. Interpretations are flagged explicitly. No claim is silently elevated to a decision.

## What we are, in one sentence

Cosmos 1.5 is a **durable, governance-anchored project world** that any agent (or human) can read from and write to under explicit authority. It is not a harness. It is not a runtime. It is not a model router.

The 8 surveyed systems (Ultra, OmO/LazyCodex, Gajae, Aditya/Anthony/linwumeng rewrites, GPT-AGI, anthropics/claude-code) are all **harnesses/runtimes/orchestrators** that try to do agent work well. They differ from each other in layers 1, 5, 6, 9 (runtime loop, planning, multi-agent, routing) but converge on the rest.

## What we are genuinely strong on (the field does not have these)

### 1. Governance is a graph, not a config

R-04 (context engineering) and R-05 (plan-before-mutation) are real patterns in the field, but the field implements them as *runtime gates* — check the role, check the plan, run the tool, audit later. Cosmos implements them as *world-state* — every action that changes anything is a graph node with provenance, authority, and effect recorded against an identifier that is queryable forever.

**Why this matters**: when the agent (or another agent, or a human) wants to know "did this change get approved?" or "who ran this and why?", the answer is a single graph query, not a forensic reconstruction from logs and conversation history.

**Field equivalent**: the field relies on tool-call logs, JSONL audit trails, and post-hoc review. Some of the rewrites (Ultra) have hooks for this. None have it as a queryable world.

### 2. Memory longevity with a real schema

The field's "memory" is mostly one of:

- Conversation history (lost on compaction)
- A `learnings.md` file (OmO) or per-run memory file (Gajae)
- A vector store (some rewrites)
- The closed core of anthropics/claude-code (invisible)

Cosmos's `cosmos.knowledge/1` and `cosmos.evidence/1` records have a JSON Schema. They are validated. They are versioned. They survive agent replacement, model upgrade, IDE restart, and operator rotation.

**Why this matters**: the field's memory is fragile to *the very event the harness is trying to handle* — long sessions, multiple agents, multi-day tasks. When the conversation gets compacted or the agent restarts, the memory is the first casualty. Cosmos's memory lives in a SQLite file in `.cosmos/`; it is not in the conversation at all.

### 3. Independent verification is native, not bolted on

R-10 (the same agent is not the authority for its own work) is the most important principle in the survey and the field handles it badly. Most rewrites either:

- Skip it (single-agent model)
- Implement it as "ask another model" (which is not independence, it's just a different model)
- Defer it to CI (which catches syntax, not intent)

Cosmos's `cosmos.evidence/1` and the I1/I2/I3 invariants are independent by construction. The agent that created the change is not the same identity as the verifier. The invariants run deterministically against a schema. AC-017 (probe set + graph invariant checker) demonstrated this end-to-end: a malformed write was rejected before the schema saw it, and the schema rejected a second malformed write because the provenance shape was wrong, and the field's "agents" would have let both through.

**Why this matters**: AC-017 is not a toy. It caught a real bug. The bug had a 3-class fix: field names, authority/provenance shape, and ID generation. Each fix was a separate discipline. None of the surveyed harnesses have this discipline.

### 4. Separation of role from model is enforced

R-06 (role selection is not model selection) is acknowledged in the field as good practice but rarely enforced. OmO's role taxonomy (Prometheus, Metis, Momus, Oracle, Atlas) is descriptive — it tells you what each role is for, but nothing prevents you from using Opus for Momus. Gajae's 4 roles are similar.

Cosmos 1.5's capability envelope is *capability-named, not model-named*. A task that needs `read-only` and `filesystem-snapshot` does not care whether it is run by Claude, Gemini, or a human. This is what makes model portability real rather than aspirational.

**Why this matters**: every harness in the survey will have to be re-integrated when the next model comes out. Cosmos adapters will not, because the contract is on capabilities, not models.

### 5. The world is a single source of truth, not a per-agent scratch pad

R-09 (knowledge must be externalized between workers) is correct but the field's externalization is per-session or per-run. OmO's `learnings.md` accumulates; Gajae's compaction state is per-run; Ultra's task registry is session-scoped. None of them survive a clean reinstall of the agent.

Cosmos's graph is a single file (`.cosmos/graph.json` for now, eventually a SQLite/PostgreSQL backend) that all agents and humans share. AC-017 produced a single new node, written once, queryable by any future tool.

**Why this matters**: the field's "knowledge externalization" solves a within-session problem. Cosmos's graph solves an across-everything problem.

## What the field does that we do not (and why that is OK)

### A. A live runtime loop (layer 1)

Ultra, OmO, Gajae, anthropics/claude-code all have a runtime loop that drives the agent conversation. They have an event loop, a turn scheduler, a tool dispatcher, a streaming response handler.

**Cosmos does not have this and should not get it.**

The runtime loop is an agent concern, not a world concern. The agent brings the loop. Cosmos holds the world the loop reads from and writes to. If Cosmos owned the loop, it would be a harness, and we would have one more harness in a field that already has too many.

**What we do instead**: AC-019 (the reconcile daemon) is a *read loop*, not an agent loop. It watches the world and the filesystem and reconciles them. It does not drive a conversation. AC-018 (the filesystem capture) is a *write hook*, not an agent hook. It observes file changes and proposes graph updates; it does not generate text.

### B. Planning as a structured output (layer 5)

OmO's Metis plans. Gajae plans. anthropics/claude-code has plan mode. They all output a plan, sometimes with structured phases, sometimes not.

**Cosmos does not have a planner and should not get one.**

Plans in the field are a *run-time* artifact: a model reads context, emits a plan, the runtime executes it, and the plan is consumed in the same session. The plan is not durable. If the session ends, the plan is gone.

**What we do instead**: a plan in Cosmos is a *graph proposal* with an authority chain. It is a node like any other node. It is queryable. It can be rejected before any effect is performed. It can be revised. It does not depend on the agent that produced it continuing to exist. This is better than a runtime plan because it survives across the boundary that the field's plans do not.

**Honest gap**: the field's planners are *generative* — they produce rich, multi-step plans with rationale. Our graph proposals are *structured* — they have a `proposed_effect` and an `authority` and a `provenance`. We are weaker on the *why* of a plan. We are stronger on the *what* and the *who*.

**Should we fix this?** Not in 1.5. Plans need rationale to be useful, but adding a `rationale` field to a proposal is a 1.6 concern. The current 1.5 surface is correct: a proposal is a *contract*, not an *explanation*. If we want explanations, we can layer them on top later without changing the contract.

### C. Multi-agent orchestration (layer 6)

OmO has Prometheus/Metis/Momus/Oracle/Atlas — five named roles that pass work to each other. Gajae has 4 strong roles. Ultra has hooks. anthropics/claude-code has sub-agents.

**Cosmos does not have an orchestrator and should not get one.**

The field's multi-agent systems are *intra-session* — they are subroutines of one agent's reasoning. They do not survive across sessions, they do not share state with other agents, and they have no concept of "an agent that came before me".

**What we do instead**: AC-019 (reconcile daemon) and the operator workflow allow multiple human operators and multiple agents to take turns touching the same world. The world holds the continuity. The agents do not have to know about each other.

**Honest gap**: the field's multi-agent systems are good at *specialization within a single task*. OmO's Prometheus plans, Metis reasons, Momus reviews. Cosmos has no equivalent: a single agent does all of it (or a human does all of it).

**Should we fix this?** No. If a user wants multi-agent specialization, they can run multiple agents that all talk to the same Cosmos world. That is the whole point of the design. Adding a Prometheus role to Cosmos would be a regression: it would re-introduce the very coupling we are trying to avoid.

### D. Model routing (layer 9)

Some rewrites route to different models based on task type or cost.

**Cosmos does not have a router and should not get one.**

Routing is an economic concern (cost vs. capability) and a quality concern (specialized model vs. general model). Both concerns belong to the agent, not to the world. The world does not care which model asked the question.

**What we do instead**: the capability envelope is the abstraction. A task that needs `filesystem-snapshot` + `read-only` will be done by whichever agent accepts that envelope. Routing happens above the world.

**Honest gap**: none. Routing is not our concern.

## What we are genuinely weak on (be honest)

### W1. Read-side ergonomics for agents

The field's big win is **agent ergonomics**. Slash commands, MCP tools, inline tool calls, streaming responses, edit previews, plan displays. An agent in Claude Code today is *easy to use*.

Cosmos is not. The current operator workflow is `python -m tools.cosmos15_operator prove --read-only` and similar CLI invocations. An agent has to be told "run this command and read the JSON" before it can use Cosmos. That is two steps (instruct + run) when it should be one (call).

**This is the real reason context hand-off to Claude Code is still manual.** AC-018 + AC-019 + a thin adapter that surfaces `cosmos.context_bundle/1` as an MCP tool or a slash command is the read-side integration story. None of it exists yet.

**Field equivalent**: every surveyed system has this. It is the table-stakes feature of a harness.

**Should we fix this?** Yes. The user already approved capture bridge (option 1A) + query + evaluate in a prior turn. That is exactly this fix.

### W2. Streaming and incremental output

The field streams tokens. Cosmos returns JSON files. This is not a bug — it is a category difference. A world is a snapshot, not a stream. A stream is what an agent's runtime does to a world.

**But**: humans and agents both expect feedback while something is happening. Today, "running a Cosmos proof" is fire-and-wait. There is no "the graph is being built" indicator.

**Field equivalent**: every surveyed system has a streaming UX.

**Should we fix this?** Only if it becomes a usability problem. The proof/prove commands are intentionally offline. Live reads are intentionally atomic. Adding streaming inside the world layer would be premature. If a user wants progress feedback, AC-019's reconcile daemon will surface "world changed since last read" — that is the right level of granularity.

### W3. No first-class plan artifact

Field plans are rich. They have phase decomposition, rationale, dependencies, and rollback steps. Cosmos proposals have a `proposed_effect` and a `provenance`. The missing `rationale` field is the W3 gap.

**Should we fix this?** Not in 1.5. The plan is a contract, not a story. If the user wants a story, the agent that proposed the plan can write the story into the `description` field of a `cosmos.evidence/1` node. That is what evidence is for. We are not weak on the *explanation*; we are weak on the *narrative*. The fix is to use evidence for narrative, not to add narrative to plans.

### W4. Adoption cost is real

The field's agents work on day 1. Open Claude Code, point at a repo, and it does things. Cosmos requires:

1. Bootstrap (creates `.cosmos/`)
2. Validate (checks the world)
3. Prove (runs invariants)
4. Live-read (a one-shot snapshot)
5. Repeat

That is 4 steps before anything useful happens. AC-018 + AC-019 reduce this to "AC-019 is running in the background and AC-018 captures changes; you can live-read anytime." But that is still 3-4 operator commands to even start.

**Field equivalent**: zero setup.

**Should we fix this?** Yes, but carefully. The 4-step workflow is the cost of *correctness*. We are not going to skip steps; we are going to automate them. AC-018 + AC-019 is exactly that automation. The next step is a single `cosmos init` command that does bootstrap + validate + start the daemon. That is a 1.5.1 patch, not a 1.6 redesign.

## What the field is doing wrong (the part the user explicitly asked about)

### X1. Treating memory as inside the agent

OmO's `learnings.md`, Gajae's compaction state, the rewrites' in-memory context — all of these are *inside the agent's process*. The moment the process dies, the memory is gone. The field's "long-running" agents are not actually long-running; they are *restartable* agents that lose memory on restart.

Cosmos's world is *outside* the process. It is a file. The agent can die; the world lives.

### X2. Confusing logging with memory

Tool-call logs are not memory. They are a paper trail. The field's "post-hoc review" is a *forensic* tool, not a *planning* tool. Cosmos's graph is both: it is the past (who did what, when, why) and the future (what is pending, what is approved, what is rejected). The same record serves both directions.

### X3. Coupling identity to model

The field assigns work to a *model name*: "Opus plans, Sonnet reviews". Cosmos assigns work to a *capability envelope*. When the model landscape changes, the field has to re-train the team. Cosmos has to re-evaluate which agent satisfies which envelope. The first is a migration; the second is a configuration change.

### X4. No governance graph

The field's "plan before mutation" is a runtime check, not a world-state. It does not survive the run. It does not compose with other runs. It does not become part of a project's history.

Cosmos's governance is a graph: every action has a node, every node has a provenance, every provenance is queryable. The plan-before-mutation pattern is *enforced* in Cosmos by the schema, not by a runtime gate. A plan that doesn't match the schema is rejected. A mutation that doesn't have an approved plan is rejected. This is structurally different from a runtime check, and structurally stronger.

### X5. Inventing the wheel every session

Every agent session in the field re-discovers the project. Read files, parse structure, build a mental model, plan, execute. Every. Single. Session. The `learnings.md` files are an attempt to amortize this cost, but they are append-only and untyped, so each new session re-reads everything and re-decides what is current.

Cosmos's graph is typed, queryable, and *current*. A new agent session can ask: "what is the current state of the world's facts and the world's pending plans?" and get a 5-line answer. The field's equivalent is a 50,000-token context dump.

## What we should take from the field (and what we should not)

### Take

1. **R-04 (context engineering as a first-class subsystem)**: a `cosmos.context_bundle/1` workflow. This is the read-side integration story. Without it, agents cannot consume the world. With it, they can. Approved in prior turn as option 1A.
2. **R-03 (deterministic software to remove reasoning)**: the `cosmos_invariants.py` and the schema are already deterministic. We can go further: pre-built `cosmos.*/1` templates for common operations (e.g., "bootstrap a Node project", "approve a plan", "mark an effect as verified") would let agents do common things without reasoning about the schema. This is a 1.5.1 patch.
3. **R-07 (completion as a deterministic state predicate)**: we already have this in the I1/I2/I3 invariants. A plan is "complete" when the expected effects appear as evidence nodes and the invariants still pass. This is a feature of Cosmos, not a debt. Document it.

### Do not take

1. **R-08 (control plane outside reasoning)**: we already have this. The control plane is the operator workflow, the schema, and the operator. The reasoning is the agent. This is already done.
2. **R-12 (Harness Research Matrix)**: do not run this in Cosmos. Run it as a separate experiment. Cosmos is the world; the matrix is about agents.
3. **Multi-agent roles**: do not add Prometheus/Metis/Momus to Cosmos. They are *agent roles*. The Cosmos equivalent is *graph queries* ("who is the planner for this task?" — answered by querying the graph for the `cosmos.authority/1` node that has the `plan` capability).

## What we should change

In priority order:

### Change 1 (highest leverage): ship AC-018 + AC-019 + the context_bundle adapter

This is the read-side integration. Without it, the rest is theoretical. The user has already approved this work; we just need to land it.

### Change 2 (medium leverage): add `cosmos init` to collapse the bootstrap sequence

One command instead of four. It runs `bootstrap --readonly` if not done, then `validate`, then starts the daemon. This is a 1.5.1 patch, not a 1.6 redesign.

### Change 3 (low leverage but real): add a `description` field to `cosmos.authority/1` for the rationale gap

W3 above. The `description` field already exists in many record types; making it standard on `cosmos.authority/1` lets humans and agents read the *why* of a plan without changing the schema. This is a one-line schema patch and a documentation update.

### Change 4 (do not do): a Cosmos-native plan-generation feature

The field's rich plans are tempting. They are also a slippery slope to "Cosmos becomes a planner". The fix for W3 is to *use evidence for narrative*, not to add narrative to plans.

## Decision

**No architecture change to Cosmos 1.5.**

The honest take is: Cosmos 1.5 is doing the *right* thing differently from the field, and the field confirms the slot is unfilled. The work needed is *integration* (AC-018, AC-019, context_bundle), not *redesign*.

If the user wants changes, the three changes above (init, description on authority, context_bundle adapter) are 1.5.1 patches. None of them are 1.6.

## Hypotheses

- **H-CO-01**: AC-018 + AC-019 + context_bundle is sufficient to make Claude Code (or any agent) consume Cosmos without further Cosmos surface work. Supports I-01 (Cosmos directly covers 5/12 layers) and the slot argument (I-07).
- **H-CO-02**: the field's multi-agent systems are *intra-session* and will not become cross-session without a world layer. If this holds, the field's eventual convergence is "build a Cosmos". If it does not hold, the field is going to invent something equivalent to Cosmos under a different name.
- **H-CO-03**: the field's memory and Cosmos's world are solving overlapping problems, but Cosmos solves a *strictly larger* problem (cross-session, cross-agent, cross-tool, cross-human). The intersection is "agent memory". The difference is "project world". The intersection is what the field is reaching for. The difference is what Cosmos already has.

## Limitations

- This comparison is a *single analyst's* take, not a multi-analyst review. Bias toward "Cosmos is correct" is real.
- The "field" is 8 systems surveyed by a single user-attached analysis. The actual field is hundreds of systems.
- I have not run any of the 8 systems. The claims about them are from the user's analysis (research/harness-comparison-2025.md) and from prior chat. I have not independently verified.
- The "W1-W4 weaknesses" are real but their severity is judgment. A user who has never used a harness might consider W1 minor. A user who lives in Claude Code might consider W1 blocking.

## What I would do next, if the user asks

1. Ship AC-018 + AC-019 (in_progress in todos).
2. Build the `cosmos.context_bundle/1` workflow (the read-side integration).
3. Add `cosmos init` as a 1.5.1 patch.
4. Document the comparison in OPERATOR-GUIDE.md as a "Why Cosmos is different" section (so future operators don't have to re-derive it).

## Open question

Is the user OK with this take? Specifically: do you agree that AC-018 + AC-019 + context_bundle is the right next move, and that we should not run the Harness Research Matrix as Cosmos 1.5 work?

## User disposition (2026-09-02)

> "There's genuinely nothing for us to take from there it is fine. We don't have to force things we're just doing research."

User disposition: **approved as research only**.

Implications:

- The three "Change" items in this file (init command, description on authority, context_bundle adapter) are *not* approved for implementation. They are documented as available ideas, not as a backlog.
- The "Take" items are recorded as research findings, not as a roadmap. We are not adopting R-04, R-03, or R-07 features because of this survey. We may independently arrive at the same conclusions for other reasons.
- The "Do not take" items stand.
- This file's status changes from "decision-candidate" to "research record". It is now a comparative note, not a proposal.

**This is the correct outcome.** The user explicitly said: don't force things. The survey was to confirm we are not missing anything obvious. We are not. The slot is the slot. Cosmos 1.5 continues as-is.
