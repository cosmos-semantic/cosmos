# Cosmos Platform — Quickstart

**Keep AI coding agents inside the files you approved — enforced by local hooks, not prompts.**

Cosmos runs on your machine beside the coding agent you already use. It blocks edits you did not approve, and it checks the real diff and test output before you merge. It does not replace Claude Code, OpenCode, or Codex, it does not ask you to switch IDE, and it does not send your code through a cloud proxy.

---

## 1. The 30-second version

```bash
pip install --pre cosmos-platform
cosmos setup
cd your-repo && cosmos init .
cosmos packet contract --id task-1 --mode worker --allow src/auth.py
cosmos packet verify --contract .cosmos/contracts/task-1.json
cosmos status .
```

| Command | What it does |
|---|---|
| `pip install --pre cosmos-platform` | Installs the `cosmos` command. It changes nothing else. |
| `cosmos setup` | Connects the hooks to the coding tools installed on this machine. Run it once. |
| `cd your-repo && cosmos init .` | Creates the `.cosmos/` state inside your repository. |
| `cosmos packet contract --id task-1 --mode worker --allow src/auth.py` | Records one task and the only file it may change. |
| `cosmos packet verify --contract .cosmos/contracts/task-1.json` | Checks the real diff against that record. |
| `cosmos status .` | Shows whether Cosmos is active and what it is enforcing. |

`src/auth.py` is an example. Put the file your task actually touches in `--allow`. It accepts a comma-separated list of paths and globs, and `cosmos packet contract` also takes `--verify "python -m pytest tests/api"` when you want the merge check to run a command.

---

## 2. Install

### From PyPI (Developer Preview)

```bash
pip install --pre cosmos-platform
```

`pip install` only installs the `cosmos` CLI. It does not modify your repositories, agent settings, hooks, or MCP configuration. `cosmos setup` (section 3) is the separate, one-time activation step.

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

### From a clone

```bash
git clone https://github.com/cosmos-semantic/cosmos.git
cd Cosmos
```

Then run `sh install.sh` (Linux / macOS) or `.\install.ps1` (Windows PowerShell) from inside the clone. This installs your checkout in editable mode and runs `cosmos setup`.

---

## 3. Activate Cosmos once per machine

```bash
cosmos setup
```

`cosmos setup` writes one user-level registration per installed tool:

- **Claude Code:** the Cosmos MCP server plus the Guard (file boundary) and Watchdog (stuck-agent) hooks.
- **OpenCode:** the Cosmos MCP server plus the watchdog plugin.
- **Codex:** the Cosmos MCP server in `~/.codex/config.toml`.

Preview the changes without writing anything:

```bash
cosmos setup --print
```

Remove the registration later with `cosmos setup --remove`.

> You only need this once per machine. Every Git repository you open afterwards uses the same registration; Cosmos attaches to it on first use.

---

## 4. Add Cosmos to your repository

Navigate to any existing Git repository and run:

```bash
cd /path/to/your-project
cosmos init .
```

```powershell
cd C:\code\my-project
cosmos init .
```

Plain `cosmos init` creates the project state Cosmos works from:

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

### Choose a merge policy

A repository can declare how work may reach a protected branch:

```bash
cosmos init . --merge-policy gate
```

`manual` (the default) applies no merge-policy restriction. `pr_only` refuses a direct `gh pr merge`, a `git push` to a protected branch, and a `git merge` while on a protected branch. `gate` refuses the same direct merges (`G-MERGE-01`) and expects the automated merge gate to merge the pull request. Change it later with:

```bash
cosmos policy merge pr_only
cosmos policy show .
```

---

## 5. Run your first guarded task

Declare the task, the files it may change, and the command that proves it worked:

```bash
cd /path/to/your-project
cosmos packet contract --repo . --id rate-limit --mode worker \
  --allow "src/api/**,tests/api/**" \
  --verify "python -m pytest tests/api"
```

Now run your coding agent as usual. When it tries to edit a file outside `src/api/**` or `tests/api/**`, the installed hook blocks the edit before it reaches disk and explains why, so the agent can correct course instead of drifting further.

When the agent says it is finished, check its work:

```bash
cosmos packet verify --repo . --contract .cosmos/contracts/rate-limit.json
```

`cosmos packet verify` reads the real git diff, lists every file that changed, and runs the verification command recorded in the contract. Merge only when it passes.

---

## 6. Work with your coding tool

### Claude Code

Run `cosmos setup` once, then open the project and run `claude`. Claude Code uses the registered Cosmos MCP server. Guard and Watchdog run as installed hooks. If you prefer a project-local connection, `cosmos init . --pin` writes `CLAUDE.local.md` and `.mcp.json`.

### OpenCode

Run `cosmos setup` once. OpenCode loads the registered Cosmos MCP server and the watchdog plugin. `cosmos init . --pin` also writes a project-local `opencode.json` and `.cosmos/AGENT-RULES.md`.

### Codex

Run `cosmos setup` once to register the MCP server in `~/.codex/config.toml`. Codex loads a project's `.codex/config.toml` only when the project is trusted: accept the trust prompt, or add the project to your Codex trust settings. `cosmos init . --pin` writes that project-local config for you.

### Cursor, Cline, Roo, VS Code, Gemini CLI, Aider

These are file-based consumers. Point them at the project's `AGENTS.md` or `GEMINI.md` when it has one, plus the project state files `cosmos.environment.json` and `.cosmos/graph.json`. They do not receive an automatic MCP registration from `cosmos setup`; VS Code / GitHub Copilot can be registered with `cosmos harnesses mcp-register --registration vscode`.

---

## 7. Check status, health, and attribution

```bash
cosmos status .
cosmos doctor .
cosmos delta
cosmos report .
cosmos receipts . --kind guard.blocked --limit 10
```

- `cosmos status .` reports whether Cosmos is active and what it is enforcing.
- `cosmos doctor .` is the deeper self-check for hooks, gates, and `.cosmos/` contents. On a brand-new project it can report that no hook-status record exists yet, because Cosmos installs no Git hooks; that check is intended for projects whose harness hooks have already run.
- `cosmos delta` prints a receipt of what the agent did and what Cosmos blocked.
- `cosmos report .` prints totals, blocks by rule, contract verifications, and harness/model attribution. Add `--since 7d`, `--markdown`, or `--json` for a different window or format.
- `cosmos receipts . --kind guard.blocked` lists the blocked actions themselves.

Report a bug with:

```bash
cosmos bug "Brief description of the issue"
```

Cosmos generates a scrubbed reproduction candidate in `.cosmos/feedback/` with secret and path leakage removed.

---

## 8. Telemetry for your agent and a local audit console

The same ledger is available to your coding agent through the Cosmos MCP server. Four tools are read-only:

| MCP tool | What it returns |
|---|---|
| `cosmos_report` | Totals, blocks by rule, contracts, and harness/model attribution for a project. |
| `cosmos_receipts` | Individual receipts, filtered by kind, harness, model, or time window. |
| `cosmos_guard_events` | Blocked or detected Guard events, newest first, with the rule id and a scrubbed command preview. |
| `cosmos_model_stats` | Receipt counts per model and harness. |

`cosmos setup` registers the server with Claude Code, OpenCode, and Codex. Cursor, VS Code / GitHub Copilot, and Gemini CLI can connect to the same server through their own MCP configuration; for VS Code, `cosmos harnesses mcp-register --registration vscode` writes the project file.

For a browser view of the same data, run:

```bash
cosmos open .
```

This starts the local Receipts & Audit Console on localhost. It is read-only: activity over time, blocked actions with their rule ids, contract verifications, and model usage. Nothing is uploaded.

---

## 9. Your data stays yours

- **Your project stays yours:** code and Cosmos state stay on your machine.
- **No lock-in:** switch models or coding tools whenever you want. The project state persists.
- **Plain files, not a vault:** the durable state is `cosmos.environment.json` and the `.cosmos/` directory inside your repository. Back it up, move it, or version it with the normal Git and file tools you already use. There is no separate export step and no cloud upload.

For the deeper first-project workflow, see the [Operator Guide](OPERATOR-GUIDE.md). For the release policy, see [Versioning](VERSIONING.md).
