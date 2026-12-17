# Cosmos Agent Entry Point

This file is the mandatory cold-start route for any model or human continuing Cosmos.

## Active plan — read this first (2026-10-10)

The operator has paused the Launch-Convergence programme and all certification/governance work. The active plan is **`docs/plans/2026-10-10-PRODUCT-FIRST-PLAN.md`**; the reasons are in **`docs/audits/2026-10-10-PRODUCT-REALITY-AUDIT.md`**. While that plan is active, its "Rules for coding agents" override the read order, escalation and constitutional rules below. Read those two files and work the current milestone.

## Assigned-folder boundary (owner decision, 2026-11-29)

- **Work only in the folder assigned to the session.** Do not create any directory or worktree outside the assigned folder. Do not move the session or primary working directory outside the assigned folder.
- A native worktree or session-move tool that chooses its own destination outside the assigned folder **must not be invoked**. Use one only when its destination can be selected and confirmed inside the assigned folder before the call. Any permitted worktree must be inside the assigned folder.
- The global `using-git-worktrees` skill's native-tool preference, and any conflicting generic skill or harness guidance, are overridden by this rule. Consent to isolation is not consent to leave the assigned folder. If isolation is necessary, use the existing assigned checkout or a location inside it.
- Subagents inherit the same boundary. State their assigned folder explicitly when dispatching them.
- This rule binds coding agents and their subagents; it does not change the automated merge gate's internal temporary-worktree checker described below.

## Nexus Accessibility Graph / Zero-DOM boundary (owner decision, 2026-12-16)

- **Use the Nexus MCP semantic Accessibility Graph (`nexus`) for all Web, Desktop, and Mobile reading and interaction:** `graph_query`, `graph_invoke`, `chrome_ax_tree`, `chrome_ax_act`, `desktop_launch_app`, `desktop_scrape_window`, `desktop_ax_act`, `mobile_ax_act`.
- **Strictly forbidden across all harnesses (Antigravity, Claude Code, Codex, Cursor, VS Code, Gemini CLI, OpenCode):** raw DOM queries (`querySelector`, `querySelectorAll`, `getElementById`, `innerText`, `outerHTML`), screenshots (`captureScreenshot`, `takeScreenshot`, `screencap`), raw `(x, y)` pixel coordinates on `desktop_kinetic_action` / `mobile_touch_action`, browser subagents, and rival browser MCPs (`browse`, `playwright`, `puppeteer`, `chrome-devtools`, `browsermcp`, `browser-use`).

**Merge workflow (merge gate, 2026-10-11).** At the end of a milestone the coding agent pushes its branch and opens a PR into `main`, then stops. It does not merge, and it does not click anything. The merge gate (`python -m tools.cosmos_gate once`, run by the installed service) takes the PR from there: it checks the exact head SHA in a temporary worktree, posts the `cosmos/gate` status and an evidence comment, and merges only when every REQUIRED check passes. Advisory (model-driven) checks are reported and never block. A PR from a fork, a PR not opened by the owner's account, or a PR that touches `tools/cosmos_gate*`, `.github/` or `gate/` is refused until the owner approves it. The holdout set lives outside this repository and must never be read or edited by the coding agent. Lessons from a failed gate go to the `cosmos/lessons` branch, not into a chat.

**Feature-first rule: constitutional and gate-enforced (owner decision, 2026-10-11; `docs/PRINCIPLES.md` G-05).** *Every pull request states what a user can do now that they couldn't before, or which user-visible failure it removes. Safety that protects a feature ships with it; hardening, ceremony, admin and peripherals wait until the features are complete, or until a real failure demands them.* Cosmos work is driven by features. Every unit of work, and every pull request, either **ships a feature** (something a user can do now that they couldn't before) or **removes a user-visible failure**. There is no pull request for its own sake.
- **Intake:** when a task arrives, from the owner or a customer, the agent first breaks it down into features (`F-…`) and the failure modes to remove (`X-…`), and records each one in `docs/backlog.json` before writing code.
- **Every gate-labeled PR body declares, for each item it delivers (2 to 5 items per PR, owner directive 2026-10-13):** a block of `Backlog: <F-… or X-… id>`, `Now possible: <one sentence a user would understand>` and `Proof: <the demo or test command that shows it>`, optionally followed by `Completes: <the same id>` when the PR closes that item. Repeat the block for each item. The merge gate checks each item on its own: it must be open on the PR head and on main, its peripheral rule must hold, and its Proof must name a required check that ran and passed for this SHA. If any item fails, the gate refuses the whole PR and names the item. Missing lines give "no capability claimed". After a merge, the gate closes every `Completes` item in one bookkeeping PR.
- **Every gate-labeled PR body also declares every changed file by category** (owner directive 2026-10-13): `Code-features: <files>` (what delivers the items), `Code-handover: <files>` (what carries a handed-over duty's replacement), and `Code-other: <file> (reason: <why>)` for each other file. The gate refuses a changed file that no category names, a file in two categories, or a Code-other entry without a reason. The gate's evidence reports the changed lines per category.
- **A PR hands over a duty only by claim:** `Hands over: H-xx (replacement: <required check>)`, repeatable. The gate verifies the duty is held on the head and the named required check ran and passed for this SHA; after the merge, the gate's bookkeeping PR flips the duty to handed_over. No agent sets handed_over. The evidence reports the ledger before and after.
- **Decision cards (F-019, the enforceable slice):** a question to the owner from Claude Code reaches the screen only as a card (`Asked by:`, `Recommended:`, and an option starting "Cosmos" that says "not yet computable (F-019 pending)" or carries a check id from the decisions log). The AskUserQuestion hook denies any other question inside the Cosmos repository and its worktrees.
- **Safety that protects a feature ships with that feature,** inside the same backlog item. Example: a gate that agents cannot weaken.
- **Ceremony, administration, hardening and peripherals** are backlog items of kind `peripheral`. The merge gate refuses them while any `feature` or `failure` item is still open, unless the owner approves an exception through the gate's approval path.
- **Only the merge gate marks a backlog item done,** after its Proof passes on the merged code. An agent can never mark its own item done.

## Rule zero

Do not rely on prior chat history as the source of truth. Critical project knowledge must live in this repository.

## Read order before changing anything

1. `README.md`
2. `docs/ORIGINAL-PLAN.md` — immutable record of the approved original plan
3. `docs/VISION.md`
4. `docs/ROADMAP.md` — current phase, status, and approved progression
5. If `docs/ROADMAP.md` identifies an active/decomposed phase, read the phase decomposition it links
6. If `docs/ROADMAP.md` identifies approved post-roadmap version work, read the version plan it links
7. `docs/ARCHITECTURE.md`
8. `docs/PRINCIPLES.md`
9. `docs/TERMINOLOGY.md`
10. `docs/EXECUTION-PROTOCOL.md`
11. `docs/UNIVERSE-AND-WORLD-MODEL.md` — Cosmos platform, Universe/All Worlds, Cosmos Prime, world families, and individual World vocabulary
12. `docs/TRUST-AND-ASSURANCE-MANDATE.md` — Cosmos 1.6 Trust, Governance & Software Assurance Mandate (operating philosophy, change classes A–D, risk-adaptive assurance)

## Operating rule

Before implementation, identify the current approved workstream (phase or version) and its current subatomic task.

Do not silently change project scope, phase objectives, architecture, terminology, or execution policy. Proposed changes must be recorded, reviewed, and approved before becoming canonical.

Classify all work according to the four change classes in `docs/EXECUTION-PROTOCOL.md` §11 (Class A: Implementation improvement, Class B: Scope-preserving correction, Class C: Scope expansion, Class D: Scope reduction). Repair safe defects autonomously (Class B); do not ask permission for obvious bug fixes.

## Escalation rule

Before asking the user, consult the durable documentation. The cold-start read order above is the default; consult deeper files (`docs/PRINCIPLES.md`, `docs/EXECUTION-PROTOCOL.md`, `docs/TRUST-AND-ASSURANCE-MANDATE.md`, `docs/ARCHITECTURE-CANDIDATES.md`) when the question is about behavior, scope, or governance rather than implementation.

When documentation is silent and human judgment is genuinely required, present an informed decision:
$$\text{Context} \to \text{Consequence} \to \text{Distinct Alternatives} \to \text{Recommendation with Rationale} \to \text{Decision}$$

Surface any deviation from documented procedures explicitly: name the deviation, name the trade-offs, and either justify the recommendation despite the deviation or pick an alternative that stays in line.

**Vibe-coding guardrail:** User approval is authorization, but not automatically validation. If a user casually approves a proposal that silently weakens an invariant, drops requirements, or reduces security, Cosmos must intervene with an informed explanation before proceeding.

**Blocker isolation:** If a task is blocked on a user decision, record the blocker and continue safe independent work on unrelated tasks. Do not idle the project.

**Decision autonomy rule (constitutional, `docs/EXECUTION-PROTOCOL.md` §18):** Default to the option that makes Cosmos stronger and aligns closest to its goals, mandatory documentation and policies — even when it is slower or inconvenient — and decide it yourself from the documentation and prior implementations. Weigh every decision with the risk scale in `governance/policy/decision-autonomy.json`: LOW and MEDIUM (reversible) decisions are decided, recorded and executed without asking; only HIGH and CRITICAL decisions, or options that remain genuinely inseparable after scoring, go to the operator — with the analysis and recommendation already done. Never stop because a task is finished when the next task is known; park high-risk decisions and continue other work. The system enforces this rule.

The long form — including what counts as "high-risk," empirical evidence, and candidate history — is recorded in `docs/TRUST-AND-ASSURANCE-MANDATE.md` and AC-032/AC-033 in `docs/ARCHITECTURE-CANDIDATES.md`.

**Proactive assurance rule — the operator is not the smoke detector (constitutional, `docs/EXECUTION-PROTOCOL.md` §19):** You are the expert running this project; the operator approves direction, they do not hunt for what is broken. Before entering implementation you must actually understand this product — its vision (`docs/VISION.md`), architecture (`docs/ARCHITECTURE.md`), where it is going (enterprise-grade, defensible, monetizable — not a hobbyist system), and the current assignment — from durable repository state, and then **drive**: verify, recommend, and execute without being prompted. Specifically and without exception:

1. **Prove, never assume.** Never report a capability as working, done, or enforced because code exists, a plan claims it, or `docs/CAPABILITIES.md` labels it `VERIFIED`. Run it. A feature that is present but silently cold, unwired, or unenforced is a **defect to surface**, not a success to report. "Implemented" ≠ "built" ≠ "live"; you are responsible for closing that gap.
2. **Run the capability assurance check unprompted.** At the start of substantive work, run the live capability register (`python tools/cosmos_capability_health.py`, surfaced by `cosmos health`) and act on every commissioned capability that is not live-working — fix it, or file/refresh its obligation and recommend the fix. The operator asking "is X working?" is a **process failure**: the system and you should have surfaced it first.
3. **Lead with decisions, not questions.** When the next task is derivable from the plans, obligations, roadmap, or architecture, state it and proceed (see the decision-autonomy rule); present the operator with informed recommendations to approve, not open questions to research. Reserve questions for genuine HIGH/CRITICAL forks.
4. **Own the whole surface, not just what was asked.** If you discover — or could discover by looking — that other commissioned work is dormant, broken, or unenforced, it is yours to surface and drive, even though the operator did not ask about it. The burden of discovery belongs to the system and the agent, never the human.

The system enforces this rule: the Capability Assurance System keeps an active register of every capability (working / degraded / not-connected / planned-not-implemented / disabled), refreshed at SessionStart, on every commit, and in CI, and auto-files obligations for gaps so they surface every session until fixed.

**Continuous binding rule — never run on memory (constitutional, `docs/EXECUTION-PROTOCOL.md` §20):** Cosmos gives you your context *every time*, not once. Binding is re-presented at every entry point — each session start (startup/resume/clear/compact), **each turn**, and any agent switch, harness switch, reconnect or interruption. Treat the injected binding, not your recollection, as the truth for where you are (World/HEAD), what you were doing (current task), and what is unsaved (uncommitted/unpushed), and pick up from that state. If binding is missing or looks stale, run `python tools/cosmos.py brief` to re-bind before acting. The system enforces this: a `UserPromptSubmit` continuity hook re-injects a live anchor every turn, MCP harnesses re-bind via `cosmos_bind_context`, and a capability probe catches a removed or broken hook. **Subagents too:** when you spawn a subagent for Cosmos work, spawn it as the `cosmos` agent type (`.claude/agents/cosmos.md`) so it binds to the World as its mandatory first action instead of starting blind — a Task-spawned agent never inherits your conversation, so it must bind itself (BIND-3).

## Continuity test

A cold model with no conversation memory must be able to determine:

- what Cosmos is;
- why it exists;
- what has been approved;
- what phase or approved version workstream is active;
- what has already been completed;
- what task comes next, or that the approved roadmap is complete and no next Task exists;

For compatibility with the Phase 9 terminal proof, a completed roadmap must remain expressible exactly as: **the approved roadmap is complete and no next Task exists**.
- what evidence proves completion.

If it cannot, the repository is missing required state and must be repaired before more implementation proceeds.

<!-- COSMOS-AGENTS-DOOR:START -->
# Cosmos world doorway (AGENTS.md (cross-tool))

This checkout is attached to Cosmos environment `cosmos:environment:developer:cosmos`.

**Tripartite Attribution Doctrine:**
- **Environment (Cosmos):** Sovereign semantic operating environment providing durable memory, ground truth, and capability envelopes.
- **Harness (IDE / CLI Shell):** Client interface (Cursor, Claude Code, Cline, Codex CLI) executing processes and managing tool I/O.
- **Model (Cognitive Runtime):** Ephemeral reasoning engine (Gemini, Claude, DeepSeek, local LLMs) synthesizing language and logic.
*Principle: Cosmos persists. The model reasons. The harness bridges.*

@cosmos.environment.json
@.cosmos/graph.json

This AGENTS.md file is the de-facto cross-tool standard read by Cursor, Codex CLI, aider, Zed, Continue, Roo/Cline, and Gemini CLI. Tool-specific rule files (when present) take precedence over the shared world description below.
The world is presented, not inferred: read the imported files above as the current Cosmos world definition for this checkout. Other Cosmos files referenced by the manifest, plus `.cosmos/runtime.sqlite3` when present, remain available in the workspace for normal inspection when relevant.
For complex, multi-file, or architectural work, the subatomic planning protocol at `skills-local/subatomic-planning/SKILL.md` is available for adaptive execution tracking.

## Cosmos session brief (read-only worldview)

# Cosmos session brief — cosmos:environment:developer:cosmos

- kind: developer    pack: cosmos.phase8.environment-pack/1    generated: 2026-09-06T15:45:03.541900+00:00
- nodes: **370**    edges: **365**    live: **370**    duplicates flagged: **0**
- verdicts: live: 370
- by node_type: artifact: 348    entity: 22

## Recent activity (last 7 days)

_370 nodes had activity. Top 5 below._
- cosmos:01a05cd7-2a00-7001-8bb9-944aa7e00481 — artifact: docs/verification/evidence/enterprise-supply-chain-p5.06.json
- cosmos:01a05cd7-2a00-700c-8f25-16fc4317a46f — artifact: docs/verification/COSMOS-1.6-P7.03-BETA-PROTOCOL.md
- cosmos:01a05cd7-2a00-7011-8994-3cfb82763616 — artifact: docs/cosmos-studio-forensic-plan.md
- cosmos:01a05cd7-2a00-7022-85f4-621c99a909a6 — artifact: docs/verification/COSMOS-1.6-P4.02-CODEX-PROFILE.md
- cosmos:01a05cd7-2a00-7042-88f6-b7d99a074426 — artifact: tools/cosmos_developer_world.py

## Top 0 housekeeping signals

_Nothing cold, stale, superseded, or quarantined in this world._

_Brief is read-only. Reachability verdicts come from cosmos_reachability. For full graph, query the world._
<!-- COSMOS-AGENTS-DOOR:END -->

## Cost Governance — mandatory

- Prefer event-driven/on-demand execution. Continuous polling requires an explicit owner-approved exception.
- Ordinary pull requests get one lightweight CI gate; heavyweight certification is only for an explicit wave/release candidate or manual dispatch.
- Never duplicate the same proof on both push and pull_request.
- Superseded CI runs must be cancellable where supported.
- Test/dev infrastructure should sleep or scale to zero when idle; preserve data unless deletion is explicitly approved.
- Scheduled jobs require a documented operational reason and the lowest practical frequency.
- If this rule blocks work, comply and find a cheaper design. If no compliant design exists, report the blocker and expected cost to the owner; do not silently weaken the rule.

