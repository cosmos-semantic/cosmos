# Incident 2026-09-16 — `powershell` shadowed by a markdown file in System32

**Detected:** 2026-09-16 during the Assurance Kernel program (W1a.01 live verification)
**Severity:** High (arbitrary CLI invocation from agent/hook shells; Cosmos navigator broken for Git Bash agents)
**Status:** Resolved (file deleted by operator 2026-09-16); prevention live (guard G-EXEC-01/G-EXEC-02/G-FS-01 blocking)

## What happened
`C:\Windows\System32\powershell` — an extensionless 27,824-byte UTF-8 markdown file ("Cosmos Universal World Layer — Productization Specification"), created 2026-09-07 20:42 — sits on PATH before `WindowsPowerShell\v1.0\powershell.exe`. Git Bash resolves extensionless files, so every `powershell ...` invocation from Git Bash (the shell Claude Code uses on Windows) executed the document as a shell script since 2026-09-07.

## Impact
- The Cosmos navigator instruction in `CLAUDE.local.md`, `.cosmos/CURRENT.md` and the AGENTS.md doorway (`powershell -NoProfile ... cosmos-world.ps1 current`) never reached the navigator for Git Bash agents — a direct cause of "Cosmos is not discoverable".
- Document lines resolving to real commands would run with prose as arguments: `claude`, `codex` (agent CLIs), `agent` (Grok), `cursor`, `control` (Control Panel), `connect`, `cosmos`; lines starting with `>` create stray files in the caller's working directory.
- Observed in this session: `claude` (not logged in, exited), `cosmos` usage errors, one 0-byte stray file `**Cosmos` in the repo root (removed). Earlier invocations by other sessions cannot be reconstructed from available records.

> **Correction (2026-09-16, later same session):** the agent's navigator call did **not** stop at ~line 70 as first reported. Closing the output pipe only stops a process when it next writes; silent lines kept executing for about two more minutes. Evidence: 0-byte redirect artifacts created in the repo root at 22:26:23 (`**Work`), 22:26:40 (`A`), 22:27:02 (`freedom`), 22:27:47 (two files named after document sentences), all removed after documentation. The run may therefore have reached lines invoking `codex`, the Grok `agent`, `cursor` and `control`. Findings of the activity search (22:20–22:35): no files under `~/.codex`, `~/.grok` or Hermes were modified; **the document's line "Claude Code, Cline, Codex, …" started a real Claude Code session** in this project (`~/.claude/projects/C--Users-Harvey-Cosmos/5f1a688a-0713-4069-b69b-90aaf1ee61b7.jsonl`, first prompt `Code,` at 22:25:40) — that session ran **no tools** and ended with "Not logged in · Please run /login"; Cursor started a new log session at 22:29:44 (consistent with the `Cursor adapter` line, not provable — no file named `adapter` was opened or created).
>
> **Resolution:** the operator deleted `C:\Windows\System32\powershell` on 2026-09-16; `cosmos doctor` command-shadowing check now passes. **Prevention now live:** the Cosmos guard (D30 Option A, PR #264) is installed for this checkout and blocks G-EXEC-01 (shadowed critical commands), G-EXEC-02 (elevation) and G-FS-01 (OS-directory writes) — verified live when it denied the agent's own `sudo --version`. Creating a file in System32 requires elevation, so an earlier agent session ran elevated; OS-level isolation (D30 Option B) is the durable floor.
- No data loss: the content is byte-identical (after line-ending normalization) to the committed `docs/research/2026-09-07-productization-conversations/cosmos-world-layer-productization-spec.txt`.

## Root cause class
Untracked machine state with a critical-command name on PATH; instructions invoking bare command names; no health check for command resolution.

## Remediation (rule R-0)
1. **Code (W1a.00):** all generated navigator instructions use `powershell.exe` (explicit executable name, not shadowable by extensionless files).
2. **Detector:** `cosmos doctor` check `command-shadowing` fails when a non-executable file resolves before critical commands (powershell, pwsh, python, py, git, cosmos, node, npm, claude, codex). Verified to detect this incident live.
3. **Regression guard:** `runtime/tests/test_cosmos_doctor_command_shadowing.py`; doctor tests made hermetic (`path_env`).
4. **Operator action (pending):** in an administrator PowerShell:
   `Move-Item -LiteralPath 'C:\Windows\System32\powershell' -Destination "$env:USERPROFILE\Desktop\System32-powershell-stray-2026-09-07.md"`
   The agent's attempt to move it was denied (no elevation attempted).
