# Cosmos Platform — 2-Minute Quickstart

**Give your coding agent a World.**

Cosmos is not another agent. It is a **Semantic Operating Environment for Interchangeable Intelligence**.  
You bring your preferred coding agent (Cursor, Claude Code, Cline, Codex, or Aider) and your preferred LLM (Claude, Gemini, DeepSeek, or local Ollama). Cosmos provides the durable world, graph memory, safety boundaries, and cross-model continuity.

---

## 1. Installation

### One-Line Install:

**Linux / macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/cosmos-semantic/cosmos/main/install.sh | sh
```

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/cosmos-semantic/cosmos/main/install.ps1 | iex
```

The installer reports success only after the installed `cosmos` command has run. If it prints an error, nothing was installed.

### From PyPI (Developer Preview):

```bash
pip install --pre cosmos-platform
```

`1.6.0.dev1` is a Developer Preview pre-release; use `--pre` so pip selects it.

### From a clone:

```bash
git clone https://github.com/cosmos-semantic/cosmos.git
cd Cosmos
```

Then run `sh install.sh` (Linux / macOS) or `.\install.ps1` (Windows PowerShell) from inside the clone. This installs your checkout in editable mode.

---

## 2. Initialize Cosmos in Any Git Repository

Navigate to any existing Git repository on your machine and run:

```bash
cd /path/to/your-project
cosmos init .
```

### What Cosmos does automatically:
1. **Creates the World:** Analyzes your project structure and generates `cosmos.environment.json` and `.cosmos/graph.json`.
2. **Installs Git Hooks:** Registers `.githooks/` (`post-commit`, `post-checkout`, `post-merge`) so your World automatically stays synchronized as you commit or switch branches.
3. **Binds Agent Doorways:** Binds standard doorways (`AGENTS.md`, `.cursorrules`, `CLAUDE.md`, `CODEX.md`) so any agent instantly inherits the project context and boundaries.
4. **Activates Local Provenance:** Initializes `.cosmos/runtime.sqlite3` with zero external cloud dependencies.

---

## 3. Work with Your Favorite Agent

Cosmos works out of the box with major developer tools:

### Cursor
Open the project in Cursor (`cursor .`). Cursor automatically reads `.cursorrules` and `@.cosmos/graph.json`. The agent now understands your project invariants, decisions, and active task.

### Claude Code
Run Claude Code in your workspace (`claude`). Claude Code reads the `CLAUDE.local.md` doorway. If Claude tries to write outside the approved boundary or run a destructive command, the Cosmos Effect Broker intercepts and enforces safety rules.

### Cline / Roo / VS Code
Open the repository in VS Code with Cline or Roo. Cline reads `AGENTS.md` and receives the active Cosmos session brief.

---

## 4. Explore Your World

Launch the local visual workbench at any time:

```bash
# Launch Cosmos Studio
cosmos open .

# Or launch the read-only Cosmos Observatory
cosmos open . --observatory
```

- **Cosmos Studio (localhost:8766):** Interactive workbench with model/harness selector, effect logs, and approval recovery UX.
- **Cosmos Observatory (localhost:7777):** Read-only visualizer for graph nodes, dependency edges, and reachability signals.

---

## 5. Check Attribution & Cosmos Delta

Want to see what Cosmos contributed to your session? Run:

```bash
cosmos delta
```

Cosmos outputs an auditable, evidence-backed receipt:
```text
Cosmos Delta — attribution report
  effects: 14 submitted | 1 denied | 13 executed | 0 failed
  model dispatches attributed: 12 (anthropic/claude-3.7-sonnet: 12)
  tripartite attribution:
    environment (Cosmos): 1 rogue effects denied | 2 stale facts isolated
    harnesses: cursor (14 events)
    models: anthropic/claude-3.7-sonnet (12 dispatches)
```

---

## 6. Reporting Feedback & Bugs

Found an issue or want to suggest a feature?

```bash
cosmos bug "Brief description of the issue"
```

Cosmos generates a scrubbed reproduction candidate in `.cosmos/feedback/` with zero secret or path leakage, ready for the Continuous Hygiene loop.

---

## 7. The Cosmos Guarantee

- **Your World is yours:** Your code and world data remain 100% on your machine.
- **Zero Lock-In:** Switch models or harnesses whenever you want. Cosmos persists.
- **Export at any time:** Run `python -m tools.cosmos_cloud_bundle` to export your entire sovereign workspace.
