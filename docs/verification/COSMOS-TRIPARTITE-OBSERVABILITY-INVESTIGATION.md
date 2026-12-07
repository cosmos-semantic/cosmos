# Cosmos Tripartite Observability & Deterministic Conformance Engine
## Section 27 Forensic Investigation Deliverable

**Date:** 2026-09-13  
**Environment:** `cosmos:environment:developer:cosmos`  
**Status:** Canonical Forensic Investigation Report  
**Authoritative Context:** Rule Zero, AGENTS.md, EXECUTION-PROTOCOL.md, TRUST-AND-ASSURANCE-MANDATE.md  

---

## Executive Summary

Cosmos embodies the **Tripartite Attribution Doctrine**:
> **Environment (Cosmos):** Sovereign semantic operating environment providing durable memory, ground truth, and capability envelopes.  
> **Harness (Client):** Client interface managing process execution and tool I/O (Claude Code, Codex CLI, Cursor, Cline, Zed, aider, Windsurf).  
> **Model (Cognitive Runtime):** Ephemeral reasoning engine synthesizing language and logic.  
> *Principle: Cosmos persists. The model reasons. The harness bridges.*

An empirical investigation of the repository, runtime stores, doorway configurations, project adapters, and telemetry facilities revealed critical structural gaps causing high latency, token blowups, missing file errors, and complete context loss during model, agent, and **harness transitions**.

This report provides the Section 27 forensic deliverable prior to implementing the Tripartite Observability & Deterministic Conformance Engine.

---

## Section A: Existing Observability

| Layer | Implementation Component | File Location | Existing Capability | Critical Limitations |
|---|---|---|---|---|
| **Opt-In Telemetry Governance** | `TelemetryManager`, `TelemetryConfig` | `tools/cosmos_telemetry.py` | Opt-in consent CLI (`cosmos telemetry status/enable/disable`), category enforcement (`allowed_categories`, `prohibited_categories`). | Contains **zero logging or event emission logic**. No logger exists. Default disabled. |
| **Git Working Tree Capture** | Commit bridge | `tools/cosmos_capture_hook.py` | Runs on `post-commit` to record a single commit artifact node and `event.touches` edge into `.cosmos/graph.json`. | Only triggered on `git commit`. Ignores agent actions, tool executions, doorway loads, or prompts. |
| **Runtime Continuity Store** | `SQLiteRuntimeStore` | `runtime/cosmos_runtime/store.py`, `.cosmos/runtime.sqlite3` | SQLite WAL storage with `runtime_tasks`, `execution_packages`, `runtime_episodes`, `runtime_bindings`, `runtime_events`. | Contains 1,144 events exclusively from internal Phase 8 / Phase 15 tests. **External harnesses (Claude, Cursor, Cline, Codex) do not connect to or write to it.** |
| **Delta & Tripartite Analytics** | `build_delta_report`, `compute_tripartite_delta` | `tools/cosmos_delta.py` | Mathematical formulation of tripartite attribution (`environment`, `harness`, `model`), session clustering (`derive_sessions`). | Read-only evaluator expecting pre-existing `.cosmos/studio/effect-log.jsonl` files. No real-time bus or event emission. |
| **Model Context Protocol (MCP)** | StdIO JSON-RPC Servers | `tools/cosmos_mcp_server.py`, `tools/nexusos_server.py` | Exposes read-only graph queries (`cosmos_query`, `cosmos_path`, `cosmos_explain`, `substrate_*`). | Requests and responses are not logged or correlated to active tasks or sessions. |
| **Doorway Injection** | Project Adapters | `tools/cosmos_project_adapters.py`, `tools/cosmos_claude_door.py` | Generates 15 client doorways (`AGENTS.md`, `.clinerules`, `.cursorrules`, `CLAUDE.local.md`, `CODEX.md`, etc.). | Static files generated once; embedded briefs are frozen at generation time. Injects full 1.34 MB graph. |


---

## Section B: Lifecycle Map & State Machine

```mermaid
stateDiagram-v2
    [*] --> SessionStart: Harness Launches (Claude, Codex, Cursor, Cline)
    SessionStart --> DoorwayBinding: Reads AGENTS.md / rules / local.md
    DoorwayBinding --> ModelDispatch: User Prompt / Subatomic Intent
    ModelDispatch --> ToolExecution: Tool Calls (read, search, edit, command)
    ToolExecution --> Verification: Tests / Linter / Doctor
    Verification --> SubatomicHandoff: Task Progress / Ledger Update
    SubatomicHandoff --> HarnessSwitch: Developer Switches Harness (e.g. Claude -> Codex)
    HarnessSwitch --> SessionResume: New Harness Reads Doorway
    SessionResume --> ModelDispatch
    Verification --> Completed: Milestone Reached
    Completed --> [*]
```

### Lifecycle Transition Stages:
1. **Session Start (Cold Start):**
   - Developer opens a harness (e.g., Cline, Claude Code, Cursor, Codex).
   - Harness automatically loads its configured doorway target (`.clinerules`, `CLAUDE.local.md`, `.cursorrules`, `CODEX.md`).
   - Doorway specifies `@cosmos.environment.json` and `@.cosmos/graph.json`.
   - In Claude Code, doorway specifies `@.cosmos/CURRENT.md` and `.cosmos/cosmos-world.ps1`.
   - **Failure Point:** In Claude Code, `.cosmos/CURRENT.md` and `cosmos-world.ps1` are missing on clean checkouts, triggering immediate harness file resolution errors. In other tools, `graph.json` (1.34 MB) is dumped into prompt tokens.

2. **Session Resume:**
   - User issues `"resume tasks"` or `"continue"`.
   - Protocol requires Context Binding Handshake: emit `[COSMOS WORLD BOUND: <id>]` before modifications.
   - **Failure Point:** Harnesses have no machine-checked mechanism verifying that the model actually read the doorway or roadmap before executing.

3. **Model Switch:**
   - User or harness changes cognitive engine (e.g., Anthropic Claude 3.7 -> OpenAI GPT-4o -> Ollama local model).
   - Context memory depends entirely on harness chat buffer.
   - **Failure Point:** No event emitted; token budget differences cause silent truncation of large ontology graphs.

4. **Agent Switch:**
   - Multi-agent orchestration (planner -> worker -> independent verifier).
   - Governed in Phase 2.0-O tests via `CertificationEngine`, but ad-hoc multi-agent dispatch has no correlation linking.

5. **Harness Switch (Cross-Harness Handshake):**
   - Developer works in Claude Code in the CLI, performs edits, runs tests.
   - Developer switches to Cursor or Cline for IDE-assisted refactoring, or to Codex CLI.
   - **Severe Discontinuity:**
     - The new harness has **zero awareness** of the prior harness's actions, working state, active subatomic task, or correlation chain.
     - The session brief in the new doorway is frozen at adapter creation date (e.g., `2026-09-11`).
     - No durable session handoff marker exists in `.cosmos/`.
     - The new harness starts cold, often re-reading the entire repository or repeating already completed work.

---

## Section C: Policy & Invariant Inventory

The Conformance Engine must deterministically observe, evaluate, and falsify compliance against these governing invariants:

1. **Rule Zero (`AGENTS.md`):**
   - *Invariant:* Prior chat history is not the source of truth. Critical knowledge must live in repository state.
   - *Falsification Condition:* Model bases architecture or scope decisions on ungrounded conversation claims rather than durable repo artifacts.
2. **Mandatory Read Order (`AGENTS.md` §Read order):**
   - *Invariant:* Sequence: `README.md` → `ORIGINAL-PLAN.md` → `VISION.md` → `ROADMAP.md` → active phase/version plan → `ARCHITECTURE.md` → `PRINCIPLES.md` → `TERMINOLOGY.md` → `EXECUTION-PROTOCOL.md` → `UNIVERSE-AND-WORLD-MODEL.md` → `TRUST-AND-ASSURANCE-MANDATE.md`.
   - *Falsification Condition:* Model modifies code or issues architecture proposals before verifying required upstream governance documents.
3. **Fail-Closed Context Binding Handshake (`AGENTS.md` §Handshake):**
   - *Invariant:* Must emit `[COSMOS WORLD BOUND: <environment_id>]` with World node count, active workstream, and current task before executing changes. Halt if unbound.
   - *Falsification Condition:* Tool calls or code modifications executed without prior emission of the valid binding banner.
4. **Subatomic Task Progression Protocol (`EXECUTION-PROTOCOL.md` §11):**
   - *Invariant:* All work categorized into Class A (Implementation improvement), Class B (Scope-preserving correction), Class C (Scope expansion), or Class D (Scope reduction). No silent scope expansion.
   - *Falsification Condition:* Unapproved changes to interfaces, roadmap milestones, or architecture candidates without explicit Class C approval.
5. **Negative Authority Boundaries (Phase 2.0-O Invariants):**
   - `agent_self_approval_blocked`: Agents cannot approve their own PRs or specs.
   - `unapproved_dispatch_blocked`: Unapproved task dispatches fail closed.
   - `tampered_spec_blocked`: Modifications to specification hash invalidate approvals.
   - `unauthorized_role_approval_blocked`: Role verification strictly required.
   - `explainer_mutation_blocked`: Read-only explainer roles cannot mutate repository state.
6. **Anti-Slop Visual Engineering Rule (`AGENTS.md` §Visual engineering):**
   - *Invariant:* Strictly prohibit raw DOM dumps / curl text scrapers. Upfront substrate ingestion into `catalogs/references/<id>.substrate.json`. Deterministic token provenance (`CRIT-22`, `CRIT-23`).
   - *Falsification Condition:* Generating CSS with undeclared hex codes or scraping via regex text dumps.
7. **Privacy & Telemetry Opt-In Policy (`tools/cosmos_telemetry.py`):**
   - *Invariant:* Telemetry is strictly opt-in (disabled by default). Never collect source code, raw prompts, secrets, or absolute filesystem paths.

---

## Section D: Evidence Map

```
.cosmos/
├── runtime.sqlite3        # Phase 7/8 continuity DB: 96 tasks, 96 episodes, 1,144 events
├── graph.json             # 1.34 MB World Graph (370 nodes, 365 edges)
├── hook-status.json       # Hook heartbeat timestamp
├── studio/                # Web studio assets (effect-log.jsonl currently missing)
docs/verification/
├── evidence/              # Static verification JSON receipts (P5.06, P7.01, P8)
└── cert-*.json            # Cryptographic certification run proofs
```

- **Hash Chain Integrity:** Handled in `CertificationEngine` (`tests/cosmos20/test_phase20_certification.py`) via SHA-256 state blocks.
- **Evidence Gap:** No live telemetry stream exists to capture real-time external harness operations, tool calls, or harness switches into an append-only verifiable ledger.

---

## Section E: Current Incident Investigation (Forensic Findings)

### Incident Symptoms:
Developers report that AI sessions feel sluggish, prompt cache hit rates are abysmal, context window usage spikes unexpectedly, Claude Code displays missing file errors, and switching between harnesses (e.g. Claude Code to Cursor) causes complete loss of progress and context amnesia.

### Root Cause Analysis:

1. **The 1.34 MB Graph Prompt Explosion:**
   - In all doorway files (`.clinerules`, `.cursorrules`, `CODEX.md`, `CONVENTIONS.md`, `AGENTS.md`), the doorway header includes:
     ```markdown
     @cosmos.environment.json
     @.cosmos/graph.json
     ```
   - `.cosmos/graph.json` is **1,340,112 bytes** and **14,402 lines long**.
   - Whenever an IDE agent (Cursor, Cline, Codex) parses these file imports, it injects hundreds of thousands of raw JSON tokens into the system prompt on every interaction.
   - **Impact:** Massive latency, prompt processing timeouts, extreme token burn, and eviction of actual code context from the LLM attention window.

2. **Missing Files Referenced in Claude Code Doorway:**
   - `CLAUDE.local.md` contains:
     ```markdown
     @cosmos.environment.json
     @.cosmos/CURRENT.md
     @.cosmos/graph.json
     powershell -NoProfile -ExecutionPolicy Bypass -File .cosmos/cosmos-world.ps1 current
     ```
   - Forensic check via `Test-Path`:
     - `.cosmos/CURRENT.md`: **FALSE** (does not exist)
     - `.cosmos/cosmos-world.ps1`: **FALSE** (does not exist)
   - **Impact:** Claude Code immediately triggers unresolved import warnings, has no current objective file, and cannot execute the navigator command.

3. **Stale Session Briefs:**
   - Doorway session briefs show `generated: 2026-09-11T04:51:00Z` (several days old).
   - Recent task advances and active workstream details are missing from the static brief.

4. **Harness Switch Amnesia:**
   - When a developer switches from Claude Code to Codex CLI or Cline:
     - No session handoff state is written to disk.
     - Correlation IDs are dropped.
     - Subatomic step progress is lost.
     - The new harness has to infer state from scratch, violating Rule Zero.

5. **Absence of Real-Time Conformance Feedback:**
   - When an agent skips the read order or ignores subatomic planning, no event is logged and no automated guardrail alerts the developer.

---

## Section F: Gap Analysis (Current State vs. Target State)

| Dimension | Current Implementation | Target Tripartite Conformance Engine |
|---|---|---|
| **Attribution Doctrine** | Mentioned in markdown doorways and `cosmos_delta.py`, but not present in runtime data structures. | Every event carries explicit tripartite attribution: `component` (`MODEL` \| `HARNESS` \| `COSMOS`). |
| **Correlation & Session Tracking** | Local episode IDs only in SQLite tests; nonexistent across external harnesses. | Uniform `correlation_id`, `session_id`, `causation_id` tracked across tool calls, model changes, and harness switches. |
| **Harness Switch Handshake** | Zero cross-harness visibility. | Standardized `harness_transition` event and atomic session checkpoint file (`.cosmos/session-active.json`) facilitating zero-loss handoff. |
| **Prompt Injection Footprint** | Dumps 1.34 MB `graph.json` into prompt context. | Compact, deterministic, high-signal projection (`.cosmos/CURRENT.md` < 4KB) with graph query on-demand via MCP. |
| **Conformance Evaluation** | Manual audit or post-hoc tests. | Deterministic conformance rules evaluating adherence to read order, handshake, subatomic protocol, and authority gates in real time. |
| **Privacy & Scrubbing** | Declared in `tools/cosmos_telemetry.py` but unused. | Fail-closed scrubber stripping raw prompts, source code, credentials, and absolute paths before event emission. |

---

## Next Steps (Subatomic Implementation Roadmap)

With the investigation complete and forensic root causes established, implementation proceeds under the approved roadmap:
1. **Step 1: Canonical Event Taxonomy & Correlation Model:** Implement `TripartiteEvent`, `CorrelationContext`, and telemetry event models with strict scrubbing guarantees.
2. **Step 2: Tripartite Conformance Evaluation Rules Engine:** Deterministic rule evaluation for Read Order, Binding Handshake, Subatomic Protocol, and Negative Authority Gates.
3. **Step 3: Lightweight Append-Only Event Bus & Harness Switch Bridge:** High-throughput JSONL event stream with atomic session handoff (`.cosmos/session-active.json`) and projection repair (`CURRENT.md`).
4. **Step 4: Harness & MCP Adapter Telemetry Hooks:** Instrument Claude Doorway, Codex Doorway, Cursor/Cline adapters, and MCP servers.
5. **Step 5: Conformance Certification Test Suite & Doctor Verification:** Comprehensive test suite validating tripartite attribution, harness switching, and 0-leak compliance.

