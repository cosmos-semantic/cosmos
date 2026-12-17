# Harness / Orchestration Ecosystem Comparison (8 repos)

## Source identity

- Source type: External technical research (comparative survey of public GitHub repositories)
- Title: Comparative analysis of 8 harness / orchestration repositories, framed as 12 layers and a convergence synthesis
- Author / organization: External analysis provided to Cosmos by user (provenance: user-attached file be110645-e08d-47a3-a2ef-9e02136021a4-analysis.txt in this session, 1,773 lines, no upstream publication identified)
- Published/version date: Not published. Generation date: this session.
- Accessed date: 2025 (this session)
- Stable locator: session-local attachment, not persistent
- Version / commit / revision: N/A
- Local evidence artifact, if any: This research record. No canonical decision links yet.

## Repositories surveyed (8)

1. ultraworkers/claw-code (Rust + Python reference workspace) - primary study repo
2. AdityaSaroj/clawd-code - Python structural rewrite of "Project Clawd Code"
3. AnthonyAlcaraz/claude-code-python-rewrite - Python + Rust clean-room reimplementation
4. linwumeng/clawd-code - independent Python feature port
5. GPT-AGI/Clawd-Code - executable Python reconstruction (same base + 83 additional files)
6. code-yeongyu/lazycodex (and underlying code-yeongyu/oh-my-openagent / "OmO")
7. Yeachan-Heo/gajae-code - packages/{ai,agent,coding-agent} layered platform
8. anthropics/claude-code - official public surface (plugins only; closed core)

Note: per the analysis, repos 2 + 3 share byte-identical Python src/ trees (98/98 identical). Repo 4 shares 87/98 with that base. After deduplication, the eight repo names correspond to roughly five genuinely different sources of architectural insight.

## External claims

### Claim R-01 - 12-layer decomposition of the agent harness problem

The analysis decomposes agent-harness design into twelve layers, each independently solvable:

1. Runtime loop
2. Context compiler
3. Tool layer
4. Governance
5. Planning
6. Multi-agent orchestration
7. Verification
8. Memory/context longevity
9. Model routing
10. Control plane
11. Failure recovery
12. Evaluation

Evidence locator: analysis file lines ~49-68.

### Claim R-02 - Convergence on a small set of architectural patterns

Despite being different systems, all surveyed repos converge on a small pattern set:

| Pattern | Claude public | GPT-AGI | Ultra | OmO | Gajae |
| --- | :-: | :-: | :-: | :-: | :-: |
| Separate understanding from mutation | Y | partial | partial | Y | Y |
| Parallel exploration | Y | partial | Y | Y | Y |
| Specialist roles | Y | Y | Y | Y | Y |
| External state/tasks | Y | Y | Y | Y | Y |
| Pre/post tool hooks | Y | partial | Y | Y | Y |
| Permission layer around actions | Y | Y | Y | Y | Y |
| Independent verification | Y | partial | Y | Y | Y |
| Context compaction | (product) | Y | Y | Y | Y |
| Persistent task state | Y | Y | Y | Y | Y |
| Model routing | (product) | (provider abstraction) | Y | Y | Y |
| Stop/completion enforcement | Y | limited | Y | Y | Y |
| Knowledge passed between workers | partial | partial | Y | Y | Y |
| Isolated multi-agent work | (product) | partial | Y | Y | Y |

Evidence locator: analysis file lines ~1444-1462.

### Claim R-03 - "Deterministic software to remove reasoning tasks from the LLM"

Repeated across projects: wherever state, ordering, or policy can be expressed deterministically, the harness does it rather than asking the model. Specific examples cited:

- Ultraworkers' post-compaction health probe (test runtime is healthy before continuing)
- Gajae's compaction-as-state-object (not a text blob; a structured record of conversation + summaries + branch state + custom context + active task)
- Gajae's auto-continuation only if deterministic state says unfinished work exists
- Anthropic's hookify Stop event can block a model that says "Done." when tests were not run

Evidence locator: analysis file lines ~306, 491-520, 1088-1207, 1382-1414.

### Claim R-04 - Context engineering as a first-class subsystem

Gajae distinguishes conversation history, compaction summaries, branch summaries, custom context, active task state, and treats compaction as a structured state object. Prune tool output before compacting. Spill large content into artifacts and pass compressed references into the model.

Evidence locator: analysis file lines ~1088-1207.

### Claim R-05 - Plan-before-mutation is the consensus sequencing

Multiple independent systems converge on the same pipeline:

```
UNDERSTAND -> RESOLVE AMBIGUITY -> PLAN -> CRITIQUE PLAN -> AUTHORIZE MUTATION -> EXECUTE -> VERIFY
```

- Claude feature-dev: discover -> explore -> clarify -> design -> approve -> implement -> review -> summarize
- OmO: research/interview -> plan -> review plan -> then execute
- Gajae: deep interview -> plan -> critique -> approval -> mutation

Evidence locator: analysis file lines ~1020-1085.

### Claim R-06 - Role selection is not model selection

OmO and Gajae both route by cognitive role (quick / deep / ultrabrain / visual-engineering or default / planner / architect / critic / executor) and let a routing policy map roles to whatever model is currently best for that role. The orchestrator should not know that "Qwen X is good at Y today"; that is configuration.

Evidence locator: analysis file lines ~745-796, 1212-1256.

### Claim R-07 - Completion is a deterministic state predicate, not a sentence

Multiple systems implement "the model does not own completion." The runtime checks for unfinished state (active goal, pending todo, queued work, length stop, active workflow) before allowing stop. Anthropic's hookify example can deny Stop and force continuation if tests were not run.

Evidence locator: analysis file lines ~1182-1207, 1382-1414.

### Claim R-08 - Operational control plane should be outside the reasoning context

A coding agent should not consume reasoning tokens on: checking whether a Telegram reply arrived, formatting progress notifications, monitoring worker health, managing remote session IDs, reconciling network status. These are pushed to SDK / session / Coordinator MCP / notification surfaces (Gajae, ultraworkers' clawhip).

Evidence locator: analysis file lines ~1259-1294.

### Claim R-09 - Knowledge must be externalized between workers

OmO's Atlas extracts post-run lessons into categories (conventions, successes, failures, gotchas, commands) and persists them in learnings.md / decisions.md / issues.md / problems.md. Subsequent workers receive the artifact, not the conversation.

Evidence locator: analysis file lines ~798-848.

### Claim R-10 - Independent verification is required; the same agent is not the authority for its own work

Anthropic's code-reviewer assigns confidence and only surfaces high-confidence findings. OmO uses bounded review rounds (Momus, Oracle) that can reject and force revision. Verification failures trigger recovery/retry rather than completion.

Evidence locator: analysis file lines ~1344-1378, 705-743.

### Claim R-11 - "Use deterministic software to remove reasoning tasks from the LLM" recurs as the unifying principle

The most concise statement of the field's direction. Maps directly onto Cosmos 1.5's own doctrine (the persistent graph is a deterministic world model that removes reasoning burden from the agent).

Evidence locator: analysis file line 306 and passim.

### Claim R-12 - A system capability is a function of more than the model

The analysis proposes a non-linear capability function:

```
System Capability = f(Model, Context, Tools, Workflow, State, Verification, Recovery, Routing)
```

Suggests a Harness Research Matrix experiment: same tasks, multiple models, layered harness additions, measure deltas.

Evidence locator: analysis file lines ~1633-1648, 1678-1740.

## Cosmos interpretation

### Interpretation I-01 - Cosmos 1.5's architectural surface is mostly orthogonal to "harness" layers, not identical to them

Mapping the 12 layers onto Cosmos 1.5:

| Layer (R-01) | Cosmos 1.5 status |
| --- | --- |
| 1. Runtime loop | Deferred to the agent. Cosmos is not a runtime. |
| 2. Context compiler | **Direct match.** The world graph + context bundles + authority + evidence are Cosmos's compiled-context product. |
| 3. Tool layer | **Partially native.** Capabilities (`cosmos.capability/1`) declare what the agent may do. Tool hooks are an *adapter* concern. |
| 4. Governance | **Direct match.** Authority, evidence, capability citation, mutation ledger. This is Cosmos 1.5's strongest layer. |
| 5. Planning | Deferred. Plan is a `cosmos.task/1` graph, but Cosmos does not synthesize plans. |
| 6. Multi-agent orchestration | Deferred. Sessions + actors + relations provide a substrate, not a scheduler. |
| 7. Verification | **Direct match.** Invariants, eval, reconciliation, durable state. Cosmos 1.5 has a native verification surface (AC-017). |
| 8. Memory/context longevity | **Direct match.** The graph is the long-term memory. |
| 9. Model routing | Deferred. Routing is an adapter / agent concern. |
| 10. Control plane | **Direct match in part.** The operator workflow (`status`, `bootstrap`, `validate`, `prove`, `live-read`, `observatory`) is a control plane. |
| 11. Failure recovery | **Partially native.** Idempotent graph ops + invariants + reconciliation provide recovery, but Cosmos does not retry. |
| 12. Evaluation | **Direct match.** AC-017 probe-set driver + invariant checker. |

Status: interpretation, not decision.

### Interpretation I-02 - Cosmos 1.5's "world layer not code-writer" doctrine matches R-03 and R-11

R-11's "deterministic software to remove reasoning tasks from the LLM" is the same sentence Cosmos expresses as "the graph is the world; the agent is replaceable." Cosmos's world-graph IS the deterministic-software product the field is converging toward. The match is structural, not coincidental.

Status: interpretation, not decision.

### Interpretation I-03 - The Plan-then-Mutate pattern (R-05) is partially native to Cosmos

Cosmos's `bootstrap -> validate -> prove -> live-read` is a plan-then-authorize-then-execute-then-verify sequence at the *project* level. It does not prescribe that agents follow the same pattern *within* a session. The Operator Guide provides the harness layer for the project; the agent's internal workflow is still free-form.

Status: interpretation, not decision.

### Interpretation I-04 - R-04 (context engineering as first-class subsystem) is partially served by `cosmos.context_bundle/1`

The `cosmos.context_bundle/1` record is exactly the "spill large content into an artifact; pass a compressed reference" idea. Cosmos already supports this primitive. Whether adapters actually use it for compaction-style decisions is an open question.

Status: interpretation, not decision.

### Interpretation I-05 - R-09 (knowledge externalized between workers) is the natural use case for `cosmos.knowledge/1`

OmO's `learnings.md` / `decisions.md` are exactly what `cosmos.knowledge/1` is for. Cosmos 1.5 already has the record type. The missing piece is the *adapter* that writes learnings to the graph when a worker session ends.

Status: interpretation, not decision.

### Interpretation I-06 - The Harness Research Matrix (R-12) is the right next experiment, but it does NOT belong in Cosmos 1.5

A matrix that measures `f(model, harness-layers)` on coding tasks would produce useful evidence about *which harness layers matter most*. But it is a *measurement instrument*, not a Cosmos primitive. The right home is a separate `experiments/` or `benchmarks/` surface that consumes Cosmos's primitive set.

Status: interpretation, not decision.

### Interpretation I-07 - The 8 surveyed repos do not collectively disprove Cosmos's value proposition

None of the surveyed systems provides a durable, governed, evidence-anchored, **independently-queryable** project world. They provide:

- *better harnesses* (Ultra, Gajae, OmO)
- *better prompts* (most)
- *better workflows* (Claude `feature-dev`)
- *better tool governance* (Ultra)

But none of them make the *project's own world state* a first-class, queryable, governance-anchored object that any tool, any agent, any human can inspect at any time without going through the agent. That is Cosmos's slot.

Status: interpretation, not decision.

## Cosmos decisions

None.

This is a comparative survey, not a proposal. The interpretations above may motivate future decisions but are not decisions.

If a future research file derives a concrete design change, it must:

1. Identify the specific 1.5 surface affected (graph, schema, operator, adapter, doc).
2. Identify which existing record type or invariant is touched.
3. Be accompanied by an approved operator plan (bootstrap / mutation / readonly) before any change to project state.
4. Land as a separate decision record linked from this research file.

## Unresolved hypotheses

### Hypothesis H-01 - Cosmos 1.5 already covers governance, verification, and memory longevity strongly; agents in the field (Claude Code, Codex CLI, Gemini CLI) can consume the world without major new Cosmos work

What would support it: AC-018 (filesystem capture) + AC-019 (reconcile daemon) + an adapter that surfaces `cosmos.context_bundle/1` as a slash command or MCP tool is enough to get *read-side* integration working. Write-side (where the agent creates graph nodes) is already covered by existing operator workflow.

What would falsify or weaken it: a real Claude Code session attempting to consume a `cosmos.context_bundle` fails because the bundle's payload is too large, too small, too structured, or not structured in the way the agent expects.

### Hypothesis H-02 - R-04 (context engineering) is the highest-leverage addition Cosmos 1.5 could make on the write-side

What would support it: a `cosmos.context_bundle/1` workflow that compiles project state for a specific task (e.g., "implement AC-018") and the bundle is small enough to fit in a model prompt AND the agent actually uses it to skip re-discovery.

What would falsify or weaken it: agents ignore the bundle and re-discover the project from scratch, OR the bundle becomes a maintenance burden because its scope cannot be predicted.

### Hypothesis H-03 - R-10 (independent verification) is the layer Cosmos 1.5 already wins on, and a competitive positioning argument

What would support it: a real cross-tool evaluation where Cosmos invariants catch a regression that the agent (or any other harness) did not catch. The AC-017 probe set is a step toward this.

What would falsify or weaken it: invariants pass for both correct and incorrect state because the schema is too permissive.

### Hypothesis H-04 - The Harness Research Matrix is worth running, but as a separate experiment, not as Cosmos 1.5 work

What would support it: a single small matrix run on agent-web-graph (one task, two models, two harness configurations) produces a measurable delta that informs which Cosmos adapters to prioritize.

What would falsify or weaken it: deltas are smaller than variance and the matrix produces no signal.

### Hypothesis H-05 - Cosmos 1.5 should resist absorbing layers 1, 5, 6, 9 (runtime loop, planning, multi-agent orchestration, model routing) into its own surface

These are *adapter / agent* concerns. If Cosmos tries to own them, it stops being a world layer and becomes a harness - which is what every other repo in the survey is already doing, with mixed success. Cosmos's value is the *thing they all lack*: an independently-queryable, governance-anchored project world.

What would support it: 6 months of operation show that adapters for Claude Code, Codex, and Gemini can all consume the same Cosmos world without Cosmos knowing which agent is asking.

What would falsify or weaken it: agents consistently fail to use the world without Cosmos telling them how - at which point Cosmos will have to grow a richer "agent onboarding" surface, which starts to look like a runtime.

## Limitations

- The analysis file is **session-local** (user-attached), not a published artifact. No version/commit can be cited.
- The analysis makes claims about specific files/lines in external repos, but Cosmos has not independently verified those claims against the live repositories. Treat line citations as paraphrases of the user's analysis, not as direct evidence.
- The 8 repos are all active; the field is moving. Any specific claim about "what ultraworkers does today" may be stale within months.
- AC-018 (filesystem capture) and AC-019 (reconcile daemon) are still in progress; the empirical question "can Claude Code consume Cosmos context?" is still open.
- This research does not propose any change to Cosmos 1.5. It is a landscape note.
- The claim that "no surveyed system provides a durable, queryable, governance-anchored project world" is the most contestable interpretation. If anyone in the survey does provide that, it would weaken I-07.

## Next research to commission

If the user wants to validate the most contestable claim (I-07), the next research target is a single-question check against each of the 8 repos:

> "Does this repository maintain a persistent, queryable, governance-anchored representation of the project state that is independent of any single agent's conversation history?"

Expected answers (preliminary, not verified):
- Aditya/Anthony/linwumeng: no, in-memory state only
- GPT-AGI: no, in-memory state only
- ultraworkers: partial (task registry + lane events, but session-scoped)
- OmO: yes for *learning* artifacts (`learnings.md`), but not governance-anchored
- Gajae: yes for *compaction state*, but not governance-anchored
- anthropics/claude-code: hidden inside closed core

If this preliminary mapping survives verification, Cosmos 1.5's slot is the **governance-anchored** dimension - the one that none of the field provides.

## Open question for the user

Where should the next harness research land?
- A follow-up `research/` note (e.g. `research/harness-claim-verification-2025.md`) confirming or falsifying the 8-repo answers above?
- A new `experiments/` directory for the Harness Research Matrix (H-04)?
- A `spec/governance-differentiation.md` capturing the slot argument (I-07) as a formal Cosmos doctrine reference?

Each option has a different cost and lifetime. Research notes are cheap and disposable; spec files are authoritative. H-04 is the most expensive and produces the most useful evidence.
