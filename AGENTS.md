# Cosmos Agent Entry Point

This file is the mandatory cold-start route for any model or human continuing Cosmos.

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

The long form — including what counts as "high-risk," empirical evidence, and candidate history — is recorded in `docs/TRUST-AND-ASSURANCE-MANDATE.md` and AC-032/AC-033 in `docs/ARCHITECTURE-CANDIDATES.md`.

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
