# Agentic Ecosystem Research & Sovereign Shell Architecture (2026)

> **Repository Location:** `research/agentic-ecosystem-and-shell-architecture-2026.md`  
> **Classification:** Canonical Research & Architectural Model Synthesis  
> **Date:** September 2026  
> **Author:** Antigravity (Cosmos Pair Programmer) & Cosmos Operator  
> **Constitutional Baseline:** Invariants I-01 through I-12; docs/monetization-posture.md

---

## 1. Executive Summary & Problem Space

In 2025–2026, the developer tooling landscape split into two diverging paths:
1. **Proprietary IDE Tollbooths (Cursor, Windsurf):** Forking VS Code and placing subscription paywalls around context routing, memory, and model access.
2. **Fragmented Open-Source Agent Tooling (16 Repositories Analyzed):** Markdown skills, persistent memory scrapers, TDD hooks, and multi-agent harnesses that suffer from prompt rot, context stuffing, and zero durable state.

Cosmos rejects both traps. The durable semantic graph (`.cosmos/graph.json`) is the single source of truth. Models are interchangeable runtime workers. The operator directed the creation of a free, open, sovereign platform meeting developers across all three working styles (CLI, VS Code extension, and Cosmos Studio desktop/cloud shell).

---

## 2. Master System Architecture & Drawings

### Figure 1: Cosmos Multi-Surface Architecture

```mermaid
flowchart TD
    subgraph CorePlatform ["Cosmos Platform (The Durable Engine)"]
        GRAPH[".cosmos/graph.json
(Single Source of Truth)"]
        RUNTIME["Cosmos Runtime Daemon
(sqlite3 + Watcher)"]
        CURATOR["Curator & Competitor Radar
(AC-020 & AC-023)"]
        CATALOGS["Domain Catalogs
(UI/UX, Schemas, Palettes)"]
    end

    subgraph IntelligenceHarness ["BYOM Harness & Modality Guard (AC-024)"]
        MOD_GUARD["Modality Guard Engine
(Text vs Vision vs Voice)"]
        BYOM_ROUTER["BYOM Router
(DeepSeek / Claude / Gemini / Ollama)"]
        STAGING["Upstream Workbench Staging Buffer"]
    end

    subgraph Surfaces ["User Working Surfaces"]
        CLI["CLI Doorways
(AGENTS.md, Gemini CLI, Aider)"]
        STUDIO["Cosmos Studio Desktop Shell (AC-021)
(Monaco + Chat + 3D Observatory)"]
        CLOUD["Cosmos Cloud Web Studio (AC-022)
(Zero-Install Web Client)"]
    end

    GRAPH --> RUNTIME
    RUNTIME --> CURATOR
    RUNTIME --> CATALOGS

    RUNTIME <--> CLI
    RUNTIME <--> STUDIO
    RUNTIME <--> CLOUD

    STUDIO --> MOD_GUARD
    CLOUD --> MOD_GUARD
    MOD_GUARD --> BYOM_ROUTER
    BYOM_ROUTER --> STAGING
```

### Figure 2: The Observatory vs. Sovereign Studio Shell Separation

```mermaid
flowchart TD
    subgraph Observatory ["Cosmos Observatory (Dedicated Visualization)"]
        SKY["3D Semantic Sky
(Canvas Orbit & Zoom)"]
        WORLDS["Multi-World & Project Navigation
(Universe / Prime / Developer / Company)"]
        HUD["HUD & Metrics
(Nodes · Edges · Active Bindings)"]
        TRACE["Trace Drawer
(Observable Effects & Decoupled Privacy)"]
    end

    subgraph StudioShell ["Cosmos Studio Shell / Harness (AC-021 & AC-024)"]
        EDITOR["Monaco Code Editor"]
        BYOM["Bring-Your-Own-Model Selector
(DeepSeek / Claude / Gemini)"]
        MODGUARD["Modality Guard & Affordances
(Text-Only vs Vision vs Voice)"]
        SUBATOMIC["Subatomic Plan Tracker
(Real-Time Subatomic PR Progress)"]
    end

    subgraph PlatformEngine ["Cosmos Platform & Intelligence (AC-020 & AC-023)"]
        CURATOR_TOOL["tools/cosmos_curator.py
(Radar + Capability Evaluator)"]
        CATALOG_FILE["catalogs/ui-ux-catalog.json
(Design Systems & Palettes)"]
        MODALITY_REG["catalogs/model-modalities.json
(Modality Registry & Schema)"]
    end

    StudioShell -.->|embeds as dockable/expandable view| Observatory
    PlatformEngine --> Observatory
    PlatformEngine --> StudioShell
```

---

## 3. The 16 External Repositories Investigated

| Category | Repositories Analyzed | Core Architectural Takeaway | Cosmos Decision |
|---|---|---|---|
| **Memory & Knowledge Graphs** | `thedotmack/claude-mem`<br>`letta-ai/claude-subconscious`<br>`HKUDS/LightRAG` | Dual-level retrieval (low-level specific + high-level thematic) is valuable, but scraping raw chat messages creates hallucination rot. | Adopted semantic dual-level graph indexing; rejected automatic chat transcript scraping without operator review. |
| **Domain Catalogs & Skills** | `nextlevelbuilder/ui-ux-pro-max-skill`<br>`kepano/obsidian-skills`<br>`czlonkowski/n8n-mcp` | Providing models with pre-baked design rules, WCAG color scales, and node schemas levels the playing field for cheaper models. | **Adopted AC-020:** Built `catalogs/ui-ux-catalog.json` as the "Model Equalizer". |
| **Context Packaging** | `yamadashy/repomix`<br>`gsd-build/get-shit-done` | Full-repo flat dumps waste 200k+ tokens, cause needle-in-haystack degradation, and blow model context budgets. | **Rejected flat dumping (Invariant I-03).** Built targeted context binding and tree-sitter compression instead. |
| **Harnesses & Multi-Agent** | `obra/superpowers`<br>`wshobson/agents`<br>`smtg-ai/claude-squad`<br>`affaan-m/everything-claude-code`<br>`hesreallyhim/awesome-claude-code`<br>`nizos/tdd-guard`<br>`microsoft/playwright-mcp`<br>`DeepSeek Harness` | 200 named persona agents create brittle prompts. However, dual-actor workflows (Planner + Executor) and TDD exit-code gating work brilliantly. | **Adopted AC-023:** Dual-actor workflows & Competitor Radar in `tools/cosmos_curator.py`. Rejected persona fleets (Invariant I-02). |

---

## 4. Architecture Candidate Registry Reference

All formal candidates resulting from this research are canonically tracked in `docs/ARCHITECTURE-CANDIDATES.md`:

1. **AC-020: Autonomous Capability Curation & Domain Catalogs**
   - Implemented via `tools/cosmos_curator.py` and `catalogs/ui-ux-catalog.json`.
2. **AC-021: Sovereign Desktop Shell (Cosmos Studio) with BYOM**
   - Free desktop workbench wrapping Monaco Editor, BYOM chat, and dockable 3D Observatory.
3. **AC-022: Cosmos Cloud (Zero-Install Hosted World & Web Studio)**
   - Browser-based web studio backed by hosted open-weights (Ollama/vLLM) and containerized `.cosmos/` workspaces.
4. **AC-023: Automated Competitor Benchmarking Radar & Multi-Actor Collaboration**
   - Background surveillance of external agent UX patterns tested against Invariants I-01 through I-12.
5. **AC-024: Model Modality Profiling & Adaptive Input Affordances**
   - Client-side defensive gating of text-only (DeepSeek) vs. vision (Claude) vs. voice/audio (Gemini).

---

## 5. Model Modality Profiles Reference

Defined in `schemas/model-modality-profile.schema.json` and cataloged in `catalogs/model-modalities.json`:

| Model ID | Provider | Modalities Supported | Media Upload | Voice / Audio | Purpose & Behavior |
|---|---|---|---|---|---|
| `deepseek-v4-pro` | DeepSeek | `["text"]` | **Disabled** | **Disabled** | High-efficiency text/code reasoning. Media drops blocked client-side to prevent 400 API errors. |
| `deepseek-r1` | DeepSeek | `["text"]` | **Disabled** | **Disabled** | RL chain-of-thought deep reasoning. Pure text modality. |
| `claude-3-7-sonnet` | Anthropic | `["text", "image"]` | **Enabled** | **Disabled** | Hybrid reasoning with visual architecture analysis. |
| `gemini-2-5-flash` | Google | `["text", "image", "audio", "video"]` | **Enabled** | **Enabled** | Real-time multimodal reasoning with bidirectional voice/audio streaming. |
| `ollama-local` | Ollama | `["text"]` | Configurable | Configurable | Local air-gapped sovereign offline inference. |

---

## 6. Staging Buffer & Desktop Shell Delivery Plan

To prevent upstream workbench modifications from breaking custom Cosmos views:
- **Upstream Staging Buffer (`tools/harness_staging_sync.py`):** Pulls upstream workbench updates into an isolated branch, runs automated smoke tests against Cosmos overlays, and only promotes to production when verified.
- **Pure Python / Web Container Host (`tools/cosmos_studio_app.py`):** Launches the local Cosmos environment, binds the Continuous Watcher, and serves the workbench locally with zero external build toolchain prerequisites.
