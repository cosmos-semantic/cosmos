# Cosmos Platform — 5-Minute Quickstart

**Give your coding agent a World.**

Cosmos is not another agent. It is a **Semantic Operating Environment for Interchangeable Intelligence**.
You bring your preferred coding agent (Claude Code, OpenCode, Codex, Cursor, Cline, or Aider) and your preferred model (Claude, Gemini, DeepSeek, or a local model). Cosmos provides the durable World, graph memory, safety boundaries, and cross-model continuity.

---

## 1. Install

### One-line installer (tracks `main`)

**Linux / macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/cosmos-semantic/cosmos/main/install.sh | sh
```

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/cosmos-semantic/cosmos/main/install.ps1 | iex
```

The installer installs from the `main` branch of this repository, runs `cosmos setup`, and reports success only after the installed `cosmos` command has run. If it prints an error, nothing was installed.

### From PyPI (Developer Preview, pinned)

```bash
pip install --pre cosmos-platform==1.6.0.dev1
cosmos setup
```

`pip install` only installs the `cosmos` CLI. It does not modify your repositories, agent settings, hooks, or MCP configuration. `cosmos setup` is the separate, one-time activation step (section 2).

### From a clone

```bash
git clone https://github.com/cosmos-semantic/cosmos.git
cd Cosmos
```

Then run `sh install.sh` (Linux / macOS) or `.\install.ps1` (Windows PowerShell) from inside the clone. This installs your checkout in editable mode and runs `cosmos setup`.

---

## 2. Activate Cosmos once per machine

```bash
cosmos setup
```

`cosmos setup` writes one user-level registration per installed tool:

- **Claude Code:** the Cosmos MCP server plus the Guard and Watchdog hooks.
- **OpenCode:** the Cosmos MCP server plus the watchdog plugin.
- **Codex:** the Cosmos MCP server in `~/.codex/config.toml`.

Preview the changes without writing anything:

```bash
cosmos setup --print
```

Remove the registration later with `cosmos setup --remove`.

> You only need this once per machine. Every Git repository you open afterwards uses the same registration; Cosmos attaches to it on first use.

---

## 3. Attach a World to your repository

Navigate to any existing Git repository and run:

```bash
cd /path/to/your-project
cosmos init .
```

```powershell
cd C:\code\my-project
cosmos init .
```

Plain `cosmos init` creates the World:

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

It is idempotent. It does **not** install Git hooks, and it does **not** write per-project tool configuration. Cosmos attaches through the global `cosmos setup` registration instead.

If you want the project to carry its own connection, use `cosmos init . --pin`. It additionally writes:

```text
.mcp.json
CLAUDE.local.md
opencode.json
.codex/config.toml
.cosmos/CURRENT.md
.cosmos/AGENT-RULES.md
```

Launch the local workbench at any time:

```bash
cosmos open .
```

---

## 4. Work with your agent

Cosmos works with the tools you already use. The connection method differs by tool.

### Claude Code

Run `cosmos setup` once, then open the project and run `claude`. Claude Code uses the registered Cosmos MCP server. Guard and Watchdog run as installed hooks. If you prefer a project-local connection, `cosmos init . --pin` writes `CLAUDE.local.md` and `.mcp.json`.

### OpenCode

Run `cosmos setup` once. OpenCode loads the registered Cosmos MCP server and the watchdog plugin. `cosmos init . --pin` also writes a project-local `opencode.json` and `.cosmos/AGENT-RULES.md`.

### Codex

Run `cosmos setup` once to register the MCP server in `~/.codex/config.toml`. Codex loads a project's `.codex/config.toml` only when the project is trusted: accept the trust prompt, or add the project to your Codex trust settings. `cosmos init . --pin` writes that project-local config for you.

### Cursor, Cline, Roo, VS Code, Aider

These are file-based consumers. Point them at the project's `AGENTS.md` when it has one, plus the World files `cosmos.environment.json` and `.cosmos/graph.json`. They do not receive an automatic MCP registration from `cosmos setup`.

---

## 5. First win: a brief, a contract, and a health check

**bash (macOS / Linux):**

```bash
cd /path/to/your-project
cosmos packet brief --repo . --task "Add rate limiting to the API"
cosmos packet contract --repo . --id rate-limit --mode worker \
  --allow "src/api/**,tests/api/**" \
  --verify "python -m pytest tests/api"
cosmos status .
```

**PowerShell (Windows):**

```powershell
cd C:\code\my-project
cosmos packet brief --repo . --task "Add rate limiting to the API"
cosmos packet contract --repo . --id rate-limit --mode worker `
  --allow "src/api/**,tests/api/**" `
  --verify "python -m pytest tests/api"
cosmos status .
```

- `cosmos packet brief` builds a dependency-aware execution brief from the World.
- `cosmos packet contract` locks the write allowlist and verification command for a task.
- `cosmos packet verify --repo . --contract .cosmos/contracts/rate-limit.json` checks the real diff against that contract.
- `cosmos status .` reports World health and activation state.

`cosmos doctor .` is the deeper self-check for hooks, gates, and `.cosmos/` contents. On a brand-new project it can report that no hook-status record exists yet, because Cosmos installs no Git hooks; that check is intended for projects whose harness hooks have already run.

---

## 6. Explore your World

```bash
# Launch Cosmos Studio
cosmos open .

# Or launch the read-only Cosmos Observatory
cosmos open . --observatory
```

- **Cosmos Studio (localhost:8766):** interactive workbench with harness/model selection, effect logs, and approval recovery.
- **Cosmos Observatory (localhost:7777):** read-only visualizer for graph nodes, dependency edges, and reachability signals.

---

## 7. Check attribution with Cosmos Delta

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
    harnesses: opencode (14 events)
    models: anthropic/claude-3.7-sonnet (12 dispatches)
```

---

## 8. Report feedback and bugs

```bash
cosmos bug "Brief description of the issue"
```

Cosmos generates a scrubbed reproduction candidate in `.cosmos/feedback/` with secret and path leakage removed.

---

## 9. Your data stays yours

- **Your World is yours:** project code and World data stay on your machine.
- **No lock-in:** switch models or harnesses whenever you want. The World persists.
- **Plain files, not a vault:** the durable state is `cosmos.environment.json` and the `.cosmos/` directory inside your repository. Back it up, move it, or version it with the normal Git and file tools you already use. There is no separate export step and no cloud upload.

For the deeper first-project workflow, see the [Operator Guide](OPERATOR-GUIDE.md).
