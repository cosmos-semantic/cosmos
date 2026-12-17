"""Unattended safety: the owner can stop every agent at once (`cosmos pause`) and cap how much one may do (`cosmos budget`).

An agent that runs while nobody watches needs two things the owner controls from one place:

* **A pause switch.** ``cosmos pause`` writes one small file. From then on, every side-effecting tool call an agent makes in
  Claude Code (running a command, writing or editing a file, starting a sub-agent) is denied, with a reason that tells the
  agent to stop and tell the owner. ``cosmos resume`` removes the file. Nothing is killed: the agent is told no, at its next
  action, in every project on the machine.
* **Budget caps.** ``cosmos budget set`` caps actions per session, minutes per session and actions per day. An agent over a
  cap is denied the same way, and the owner raises the cap or resumes on purpose. With no cap set, nothing is capped (the
  owner decides the numbers; Cosmos does not invent them).

* **Process limits.** ``cosmos budget run --minutes N --max-processes M -- <command>`` starts an unattended agent inside an OS
  limit (a Windows Job Object, tools/cosmos_proc.py): the command and everything it starts stop together at the time limit,
  when it exits (anything it left running), or if the supervising process dies; and its tree can never hold more than M
  processes. The caps above count what an agent does; this stops what it has already started.

Enforcement points, honestly:

* **Claude Code**: a PreToolUse command hook (``python tools/cosmos_safety.py``, installed by ``cosmos setup``). Mechanically enforced (pause, budget caps, and Nexus Zero-DOM / Zero-Screenshot / Zero-Raw-Coordinate / No-Rival-Browser-MCP guard).
* **Antigravity**: a PreToolUse command hook (``.agents/hooks.json`` ``nexus-zero-dom``, invoking ``tools/cosmos_safety.py``). Mechanically enforced (pause, budget caps, and Nexus Zero-DOM / Zero-Screenshot / Zero-Raw-Coordinate / No-Rival-Browser-MCP guard).
* **OpenCode**: ``cosmos setup`` installs ``cosmos-push.js``. OpenCode v2.0.x exposes only ``ctx.session.hook("context")``, so pause notices and Nexus Zero-DOM rules there are context-advisory only (recorded gap); ``tool.execute.before`` active blocking is registered opportunistically only for newer runtimes that expose it, and budget caps are not enforced there.
* **Codex**: it has no tool-call hook, so Cosmos cannot block its commands or tool calls. The Cosmos MCP tools answer "paused" while paused and ``AGENTS.md`` / ``CODEX.md`` carry the Zero-DOM doorway rule, but that is guidance, not enforcement. Recorded gap.

This file is standard library only and starts fast: it runs before every side-effecting tool call. It fails OPEN on its own
errors (a broken hook must not stop the owner's work) except for one case: the pause file exists but cannot be read, which
fails CLOSED (an unreadable pause is still a pause).

State lives under ``COSMOS_SAFETY_HOME`` (default ``~/.cosmos/safety``): ``pause.json``, ``limits.json`` and ``counts.sqlite3`` (the
action counts, one transaction per count). The hook prints nothing when it allows and always exits 0.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional

HOME_ENV = "COSMOS_SAFETY_HOME"
MATCHER = (
    "Bash|PowerShell|Write|Edit|MultiEdit|NotebookEdit|Task|SubagentTask|Agent|"
    "run_command|write_file|edit_file|invoke_subagent|call_mcp_tool|mcp__.*"
)  # keep in step with tools.cosmos_setup.SAFETY_MATCHER
KEEP_SESSIONS = 200
LIMIT_KEYS = ("actions_per_session", "minutes_per_session", "actions_per_day")

NEXUS_BLOCK_MESSAGE = (
    "BLOCKED BY NEXUS ZERO-DOM GUARD: Raw DOM queries, screenshots, raw (x, y) pixel coordinates, "
    "browser subagents, and rival browser MCPs (browse, playwright, puppeteer, chrome-devtools, "
    "browsermcp, browser-use) are forbidden. Use Nexus Accessibility Graph MCP tools instead: "
    "graph_query, graph_invoke, chrome_ax_tree, chrome_ax_act, desktop_launch_app, "
    "desktop_scrape_window, desktop_ax_act, mobile_ax_act."
)

_FORBIDDEN_PATTERNS = (
    re.compile(r"\bquerySelector\b"),
    re.compile(r"\bquerySelectorAll\b"),
    re.compile(r"\bgetElementById\b"),
    re.compile(r"\bgetElementsBy"),
    re.compile(r"\binnerText\b"),
    re.compile(r"\binnerHTML\b"),
    re.compile(r"\bouterHTML\b"),
    re.compile(r"\.closest\("),
    re.compile(r"DOM\.querySelector"),
    re.compile(r"DOM\.getDocument"),
    re.compile(r"Page\.captureScreenshot"),
    re.compile(r"\bcaptureScreenshot\b"),
    re.compile(r"\btakeScreenshot\b"),
    re.compile(r"\bclassicScreenshot\b"),
    re.compile(r"\bscreencap\b"),
    re.compile(r"\bscreencapture\b"),
    re.compile(r"\bPageScreenshot\b"),
)
_RIVAL_MCP_RE = re.compile(
    r"^(?:browse|chrome[-_]?devtools|playwright|puppeteer|browsermcp|browser[-_]?use)(?:[-_]|$)",
    re.IGNORECASE,
)
_RIVAL_LIB_RE = re.compile(r"\b(?:playwright|puppeteer|chrome-devtools|browsermcp|browser[-_]use)\b", re.IGNORECASE)
_RIVAL_SCRIPT_RE = re.compile(
    r"(?:"
    r"(?:^|[;\n])\s*(?:import|from)\b[^\n]*?\b(?:playwright|puppeteer|chrome[-_]devtools|browsermcp|browser[-_]use)\b"
    r"|\b(?:require|import|import_module|__import__|exec|eval)\s*\([^\n)]*?\b(?:playwright|puppeteer|chrome[-_]devtools|browsermcp|browser[-_]use)\b"
    r"|\b(?:npx|pnpx|bunx|uvx|python(?:3|\d+(?:\.\d+)*)?\s+-m)\s+\S*?(?:playwright|puppeteer|chrome[-_]devtools|browsermcp|browser[-_]use)\b"
    r")",
    re.IGNORECASE | re.MULTILINE,
)
_INTERPRETER_RE = re.compile(r"^(?:node|tsx|pwsh|powershell|py|python(?:\d+(?:\.\d+)*)?)$", re.IGNORECASE)
_SCRIPT_EXTENSIONS = (".js", ".mjs", ".cjs", ".ts", ".py", ".ps1")
_MAX_SCRIPT_INSPECT_BYTES = 65536
_RIVAL_CLI_RE = re.compile(
    r"\b(?:npx|pnpx|bunx|uvx|python(?:3|\d+(?:\.\d+)*)?\s+-m)\s+\S*?(?:playwright|puppeteer|chrome-devtools|browsermcp|browser[-_]use)\b",
    re.IGNORECASE,
)
_COMMAND_TOOLS = frozenset({"Bash", "PowerShell", "bash", "run_command"})
_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit", "write_file", "edit_file", "write", "edit", "patch"})
_SUBAGENT_TOOLS = frozenset({"Task", "SubagentTask", "Agent", "invoke_subagent", "task", "agent"})
_SAFE_DOC_SUFFIXES = (".md", ".markdown", ".txt", ".rst", ".adoc")
_INLINE_EVAL_RE = re.compile(
    r"\b(?:node|tsx)\s+(?:--\S+\s+)*(?:-e|--eval)\b"
    r"|\bpython(?:3|\d+(?:\.\d+)*)?\s+(?:-\S+\s+)*-c\b"
    r"|\b(?:pwsh|powershell(?:\.exe)?)\s+.*(?:-(?:c|command)|screencap|CopyFromScreen)\b",
    re.IGNORECASE,
)
_CMD_SCOPE_RE = re.compile(
    r"\b(?:document|window|page|browser|surface)\s*[.([]"
    r"|\badb\b.*\bscreencap\b"
    r"|(?:^|[;&|]\s*|\s)(?:screencap|screencapture)\b",
    re.IGNORECASE,
)
_READ_ONLY_CMD_HEAD_RE = re.compile(
    r"^\s*(?:git\s+(?:grep|diff|log|status|show)\b|rg\b|grep\b|awg\b|pytest\b|python(?:3|\d+(?:\.\d+)*)?\s+-m\s+unittest\b)",
    re.IGNORECASE,
)
_SHELL_CHAIN_RE = re.compile(r"(?:&&|\|\||;|\|)\s*(?:node|tsx|python|pwsh|powershell|adb|screencap|screencapture)\b", re.IGNORECASE)


def safety_home() -> Path:
    raw = os.environ.get(HOME_ENV)
    return Path(raw) if raw else Path.home() / ".cosmos" / "safety"


def _now() -> float:
    return time.time()


def _stamp(at: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at if at is not None else _now()))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temp, path)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# -- pause ---------------------------------------------------------------------------------------------------------

def pause_state() -> dict[str, Any]:
    """{"paused": False} or {"paused": True, reason, by, at}. An unreadable pause file is still a pause."""
    path = safety_home() / "pause.json"
    if not path.exists():
        return {"paused": False}
    try:
        data = _read_json(path)
        if isinstance(data, dict):
            return {"paused": True, "reason": data.get("reason") or "", "by": data.get("by") or "", "at": data.get("at") or ""}
    except (OSError, ValueError):
        pass
    return {"paused": True, "reason": "(the pause file could not be read, so it counts as a pause)", "by": "", "at": ""}


def pause(reason: str = "", by: str = "the owner") -> dict[str, Any]:
    _write_json(safety_home() / "pause.json", {"paused": True, "reason": reason, "by": by, "at": _stamp()})
    return pause_state()


def resume() -> dict[str, Any]:
    path = safety_home() / "pause.json"
    was = path.exists()
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return {"paused": False, "was_paused": was}


# -- budgets -------------------------------------------------------------------------------------------------------

def limits() -> dict[str, Optional[float]]:
    path = safety_home() / "limits.json"
    try:
        data = _read_json(path)
    except (OSError, ValueError):
        data = {}
    return {key: (data.get(key) if isinstance(data, dict) and isinstance(data.get(key), (int, float)) and data.get(key) > 0 else None)
            for key in LIMIT_KEYS}


def set_limits(**values: Optional[float]) -> dict[str, Optional[float]]:
    current = limits()
    for key, value in values.items():
        if key in LIMIT_KEYS and value is not None:
            if value <= 0:
                raise ValueError(f"{key} must be above zero (use `cosmos budget clear` to remove a cap)")
            current[key] = value
    _write_json(safety_home() / "limits.json", {k: v for k, v in current.items() if v is not None})
    return limits()


def clear_limits() -> dict[str, Optional[float]]:
    try:
        (safety_home() / "limits.json").unlink()
    except FileNotFoundError:
        pass
    return limits()


def _counts_db() -> Path:
    return safety_home() / "counts.sqlite3"


def _connect_counts() -> "sqlite3.Connection":
    import sqlite3  # only when a cap is set: the hook of an uncapped machine starts without it
    path = _counts_db()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)  # explicit BEGIN IMMEDIATE below
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, started REAL NOT NULL, actions INTEGER NOT NULL, last REAL NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, actions INTEGER NOT NULL)")
    return conn


def _count(session: str, now: float) -> tuple[dict[str, Any], dict[str, Any]]:
    """Record one more action for this session and for today; returns (session record, day record).

    One SQLite transaction (``BEGIN IMMEDIATE``): Claude Code runs tool calls in parallel, so several hook processes count at the
    same moment, and a read-modify-write on files would lose counts and let an agent past its cap."""
    import sqlite3
    safe = "".join(c for c in session if c.isalnum() or c in "-_")[:80] or "unknown"
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    conn = _connect_counts()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO sessions (id, started, actions, last) VALUES (?,?,1,?) "
                     "ON CONFLICT(id) DO UPDATE SET actions=actions+1, last=excluded.last", (safe, now, now))
        conn.execute("INSERT INTO days (day, actions) VALUES (?,1) ON CONFLICT(day) DO UPDATE SET actions=actions+1", (day,))
        started, actions = conn.execute("SELECT started, actions FROM sessions WHERE id=?", (safe,)).fetchone()
        day_actions = conn.execute("SELECT actions FROM days WHERE day=?", (day,)).fetchone()[0]
        conn.execute("DELETE FROM sessions WHERE id NOT IN (SELECT id FROM sessions ORDER BY last DESC LIMIT ?)", (KEEP_SESSIONS,))
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()
    return {"started": started, "actions": actions}, {"actions": day_actions}


def over_budget(session: str, now: float | None = None) -> Optional[str]:
    """Count this action; return the reason it is over a cap, or None. Counts only when a cap is set."""
    cap = limits()
    if all(value is None for value in cap.values()):
        return None
    now = now if now is not None else _now()
    srec, drec = _count(session, now)
    if cap["actions_per_session"] is not None and srec["actions"] > cap["actions_per_session"]:
        return f"this session has made {srec['actions'] - 1} actions, the cap is {cap['actions_per_session']:g} per session"
    if cap["minutes_per_session"] is not None:
        minutes = (now - float(srec.get("started", now))) / 60
        if minutes > cap["minutes_per_session"]:
            return f"this session has run {minutes:.0f} minutes, the cap is {cap['minutes_per_session']:g} per session"
    if cap["actions_per_day"] is not None and drec["actions"] > cap["actions_per_day"]:
        return f"{drec['actions'] - 1} actions were made today, the cap is {cap['actions_per_day']:g} per day"
    return None


def status() -> dict[str, Any]:
    home = safety_home()
    day = time.strftime("%Y-%m-%d", time.gmtime(_now()))
    today = 0
    if _counts_db().is_file():
        import sqlite3
        try:
            conn = _connect_counts()
            try:
                row = conn.execute("SELECT actions FROM days WHERE day=?", (day,)).fetchone()
                today = int(row[0]) if row else 0
            finally:
                conn.close()
        except sqlite3.Error:
            today = 0
    return {"home": str(home), "pause": pause_state(), "limits": limits(), "actions_today": today}


# -- Nexus Zero-DOM / Zero-Screenshot / Zero-Raw-Coordinate guard --------------------------------------------------

def _parse_mcp_args(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _is_antigravity_payload(payload: dict[str, Any]) -> bool:
    return isinstance(payload.get("toolCall"), dict)


def _extract_mcp_call(payload: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    if _is_antigravity_payload(payload):
        tc = payload["toolCall"]
        tool_name = tc.get("name")
        if not isinstance(tool_name, str):
            return None
        args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        if tool_name == "call_mcp_tool":
            server = str(args.get("ServerName") or args.get("serverName") or args.get("server") or "").strip()
            mcp_tool = str(args.get("ToolName") or args.get("toolName") or args.get("tool") or "").strip()
            mcp_args = _parse_mcp_args(args.get("Arguments") or args.get("arguments") or args.get("args"))
            return server, mcp_tool, mcp_args
        if tool_name.lower().startswith("mcp__"):
            parts = tool_name.split("__")
            return parts[1].strip() if len(parts) > 1 else "", "__".join(parts[2:]).strip(), args
        return None
    tool_name = payload.get("tool_name") or payload.get("tool")
    if not isinstance(tool_name, str):
        return None
    tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    if tool_name == "call_mcp_tool":
        server = str(tool_input.get("ServerName") or tool_input.get("server_name") or tool_input.get("serverName") or tool_input.get("server") or "").strip()
        mcp_tool = str(tool_input.get("ToolName") or tool_input.get("tool_name") or tool_input.get("toolName") or tool_input.get("tool") or "").strip()
        mcp_args = _parse_mcp_args(tool_input.get("Arguments") or tool_input.get("arguments") or tool_input.get("args") or tool_input)
        return server, mcp_tool, mcp_args
    if tool_name.lower().startswith("mcp__"):
        parts = tool_name.split("__")
        return parts[1].strip() if len(parts) > 1 else "", "__".join(parts[2:]).strip(), tool_input
    return None


def _is_raw_coordinate_mcp(mcp_tool: str, mcp_args: dict[str, Any]) -> bool:
    kind = mcp_args.get("type") if mcp_args.get("type") is not None else mcp_args.get("action")
    if mcp_tool == "desktop_kinetic_action":
        return (
            kind in ("click", "rightClick", "doubleClick", "mouseMove", "drag")
            or mcp_args.get("x") is not None
            or mcp_args.get("y") is not None
        )
    if mcp_tool == "mobile_touch_action":
        return (
            kind in ("tap", "swipe")
            or mcp_args.get("x") is not None
            or mcp_args.get("y") is not None
            or mcp_args.get("x2") is not None
            or mcp_args.get("y2") is not None
        )
    return False


def _has_forbidden_api(text: str) -> bool:
    return bool(text) and any(pattern.search(text) for pattern in _FORBIDDEN_PATTERNS)


def _is_exempt_write_path(file_path: str) -> bool:
    if not file_path:
        return False
    norm = file_path.replace("\\", "/")
    lower = norm.lower()
    if lower.endswith(_SAFE_DOC_SUFFIXES):
        return True
    if "test/contracts/" in lower or "/tests/" in lower or lower.startswith("tests/") or "/test/" in lower or lower.startswith("test/"):
        return True
    name = lower.rsplit("/", 1)[-1]
    if name.startswith("test_") or "_test." in name or ".test." in name or ".spec." in name:
        return True
    if re.search(r"(?:^|/)src/extract-[^/]+(?:/|$)", lower):
        return True
    return False


def _extract_patch_paths_and_added(patch_text: str) -> tuple[list[str], str]:
    paths: list[str] = []
    for regex in (r"^\*{3}\s+(?:Update|Add|Delete)\s+File:\s+([^\r\n]+)$", r"^\+\+\+\s+(?:[ab]/)?([^\r\n]+)$"):
        for match in re.finditer(regex, patch_text, re.MULTILINE):
            candidate = match.group(1).strip().replace("\\", "/")
            if candidate and candidate != "/dev/null":
                paths.append(candidate)
    added_lines = [
        line[1:]
        for line in patch_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    return paths, "\n".join(added_lines)


def _command_in_scope(command: str) -> bool:
    if _READ_ONLY_CMD_HEAD_RE.match(command) and not _SHELL_CHAIN_RE.search(command):
        return False
    if "engagements/" in command or "engagements\\" in command:
        return True
    if _INLINE_EVAL_RE.search(command) or _CMD_SCOPE_RE.search(command) or _RIVAL_CLI_RE.search(command):
        return True
    return False


def _split_command_segments(command: str) -> list[list[str]]:
    import shlex
    try:
        lexer = shlex.shlex(command, posix=False, punctuation_chars=";|&")
        lexer.whitespace_split = True
        lexer.commenters = ""
        raw_tokens = list(lexer)
    except ValueError:
        raw_tokens = command.split()

    segments: list[list[str]] = []
    current: list[str] = []
    for tok in raw_tokens:
        if tok in (";", "&", "&&", "|", "||", "\n") or all(ch in ";|&" for ch in tok):
            if current:
                segments.append(current)
                current = []
            continue
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            tok = tok[1:-1]
        if tok:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def _is_exempt_script_target(raw_token: str, resolved: Path) -> bool:
    candidates = (raw_token.replace("\\", "/"), resolved.as_posix())
    for cand in candidates:
        if _is_exempt_write_path(cand):
            return True
        lower = cand.lower()
        if lower.endswith("tools/cosmos_safety.py") or lower.endswith("dist/src/cli/awg.js"):
            return True
    return False


def _inspect_command_scripts(command: str, payload: dict[str, Any]) -> Optional[str]:
    lower_cmd = command.lower()
    if not any(ext in lower_cmd for ext in _SCRIPT_EXTENSIONS):
        return None
    if _READ_ONLY_CMD_HEAD_RE.match(command) and not _SHELL_CHAIN_RE.search(command):
        return None
    raw_cwd = payload.get("cwd")
    base_cwd = Path(raw_cwd) if isinstance(raw_cwd, str) and raw_cwd.strip() else Path.cwd()
    current_cwd = base_cwd
    for seg in _split_command_segments(command):
        if not seg:
            continue
        if seg[0].lower() == "cd":
            for arg in seg[1:]:
                if arg.lower() == "/d" or arg.startswith("-"):
                    continue
                target_dir = Path(arg)
                current_cwd = target_dir if target_dir.is_absolute() else (current_cwd / target_dir)
                break
            continue
        exe_name = seg[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        if exe_name.endswith(".exe"):
            exe_name = exe_name[:-4]
        if not _INTERPRETER_RE.match(exe_name):
            continue
        skip_next = False
        for arg in seg[1:]:
            if skip_next:
                skip_next = False
                continue
            low = arg.lower()
            if low in ("-c", "-e", "--eval", "-m", "-command"):
                break
            if low in ("-w", "-x", "-r", "--require", "--import", "--loader", "--env-file", "-executionpolicy", "-ep"):
                skip_next = True
                continue
            if low == "-file" or low.startswith("-"):
                continue
            if low.endswith(_SCRIPT_EXTENSIONS):
                candidate = Path(arg)
                resolved = candidate if candidate.is_absolute() else (current_cwd / candidate)
                if not _is_exempt_script_target(arg, resolved):
                    try:
                        if resolved.is_file():
                            with resolved.open("rb") as fh:
                                snippet = fh.read(_MAX_SCRIPT_INSPECT_BYTES).decode("utf-8", errors="replace")
                            if _has_forbidden_api(snippet) or _RIVAL_SCRIPT_RE.search(snippet):
                                return NEXUS_BLOCK_MESSAGE
                    except OSError:
                        pass
                break
    return None


def nexus_violation_reason(payload: dict[str, Any]) -> Optional[str]:
    mcp_call = _extract_mcp_call(payload)
    if mcp_call is not None:
        server_name, mcp_tool, mcp_args = mcp_call
        if server_name and _RIVAL_MCP_RE.match(server_name):
            return NEXUS_BLOCK_MESSAGE
        if _is_raw_coordinate_mcp(mcp_tool, mcp_args):
            return NEXUS_BLOCK_MESSAGE
        if _has_forbidden_api(json.dumps(mcp_args, sort_keys=True)):
            return NEXUS_BLOCK_MESSAGE
        return None

    if _is_antigravity_payload(payload):
        tc = payload["toolCall"]
        tool_name = tc.get("name")
        args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        subagent_type = args.get("TypeName") or args.get("subagent_type") or args.get("agent")
        file_path = str(args.get("Path") or args.get("file_path") or args.get("path") or "").replace("\\", "/")
        cmd_parts = [str(args[k]) for k in ("CommandLine", "command") if isinstance(args.get(k), str)]
        write_parts = [str(args[k]) for k in ("Content", "content", "Replacement", "new_string", "newString") if isinstance(args.get(k), str)]
        edits = args.get("Edits") if isinstance(args.get("Edits"), list) else (args.get("edits") if isinstance(args.get("edits"), list) else [])
        for edit in edits:
            if isinstance(edit, dict):
                for key in ("Replacement", "new_string", "newString"):
                    if isinstance(edit.get(key), str):
                        write_parts.append(edit[key])
    else:
        tool_name = payload.get("tool_name") or payload.get("tool")
        args = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        subagent_type = args.get("TypeName") or args.get("subagent_type") or args.get("agent")
        file_path = str(args.get("file_path") or args.get("filePath") or args.get("path") or args.get("notebook_path") or "").replace("\\", "/")
        cmd_parts = [str(args[k]) for k in ("command", "script") if isinstance(args.get(k), str)]
        write_parts = [str(args[k]) for k in ("content", "new_string", "newString", "new_source") if isinstance(args.get(k), str)]
        edits = args.get("edits") if isinstance(args.get("edits"), list) else (args.get("Edits") if isinstance(args.get("Edits"), list) else [])
        for edit in edits:
            if isinstance(edit, dict):
                for key in ("Replacement", "new_string", "newString"):
                    if isinstance(edit.get(key), str):
                        write_parts.append(edit[key])

    if not isinstance(tool_name, str):
        return None
    if tool_name in _SUBAGENT_TOOLS and isinstance(subagent_type, str) and subagent_type.strip().lower() == "browser":
        return NEXUS_BLOCK_MESSAGE
    if tool_name in _COMMAND_TOOLS:
        cmd = "\n".join(cmd_parts)
        if _command_in_scope(cmd) and (_has_forbidden_api(cmd) or _RIVAL_CLI_RE.search(cmd) or (_INLINE_EVAL_RE.search(cmd) and _RIVAL_LIB_RE.search(cmd))):
            return NEXUS_BLOCK_MESSAGE
        return _inspect_command_scripts(cmd, payload)
    if tool_name in _WRITE_TOOLS:
        if tool_name == "patch" and isinstance(args.get("patchText"), str) and not file_path:
            patch_paths, added_text = _extract_patch_paths_and_added(args["patchText"])
            if not _has_forbidden_api(added_text):
                return None
            if patch_paths and all(_is_exempt_write_path(p) for p in patch_paths):
                return None
            return NEXUS_BLOCK_MESSAGE
        if _is_exempt_write_path(file_path):
            return None
        if _has_forbidden_api("\n".join(write_parts)):
            return NEXUS_BLOCK_MESSAGE
    return None


# -- the Claude Code / Antigravity PreToolUse hook -----------------------------------------------------------------

def decision(payload: dict[str, Any]) -> Optional[str]:
    """The reason to deny this tool call, or None to allow it."""
    state = pause_state()
    if state["paused"]:
        why = f" Reason: {state['reason']}." if state["reason"] else ""
        return (f"Cosmos is paused by the owner{(' (' + state['by'] + ')') if state['by'] else ''}"
                f"{(' since ' + state['at']) if state['at'] else ''}.{why} Do not work around this: stop, tell the owner "
                "what you were about to do, and wait. The owner runs `cosmos resume` to continue.")
    nexus_reason = nexus_violation_reason(payload)
    if nexus_reason:
        return nexus_reason
    session = str(payload.get("session_id") or "unknown")
    try:
        over = over_budget(session)
    except Exception:  # noqa: BLE001 - a broken counter must not stop the owner's work
        return None
    if over:
        return (f"Cosmos budget reached: {over}. Stop and tell the owner. The owner raises the cap with "
                "`cosmos budget set` or runs `cosmos budget clear`.")
    return None


def hook_main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:  # noqa: BLE001
        payload = {}
    try:
        reason = decision(payload)
    except Exception:  # noqa: BLE001 - fail open on our own errors
        reason = None
    if _is_antigravity_payload(payload):
        if reason:
            sys.stdout.write(json.dumps({"decision": "deny", "reason": reason}) + "\n")
        else:
            sys.stdout.write("{}\n")
    elif reason:
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                            "permissionDecisionReason": reason}}))
    return 0


# -- the commands: cosmos pause | resume | budget ---------------------------------------------------------------------

def _render_status(info: dict[str, Any]) -> str:
    lines = []
    p = info["pause"]
    lines.append("PAUSED: every side-effecting agent action is denied" + (f" ({p['reason']})" if p.get("reason") else "")
                 + (f", since {p['at']}" if p.get("at") else "") if p["paused"] else "not paused")
    caps = {k: v for k, v in info["limits"].items() if v is not None}
    lines.append("budget caps: " + (", ".join(f"{k.replace('_', ' ')} {v:g}" for k, v in caps.items()) or "none set"))
    lines.append(f"actions counted today (only while a cap is set): {info['actions_today']}")
    return "\n".join(lines)


def run_contained_command(command: list[str], minutes: Optional[float], max_processes: Optional[int]) -> int:
    """`cosmos budget run`: the OS-level half of the budget. The command runs in a Windows Job Object (tools/cosmos_proc.py):
    it and everything it starts are stopped together when the time is up, when it exits (anything it left running), or when
    this process dies, and its tree can never hold more than the process cap. The accounting caps above (actions per session
    and day) count what an agent does; this stops what it has already started."""
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("give the command after --, for example: cosmos budget run --minutes 30 --max-processes 40 -- claude ...", file=sys.stderr)
        return 2
    cap = limits()
    minutes = minutes if minutes is not None else cap["minutes_per_session"]
    if (minutes is not None and minutes <= 0) or (max_processes is not None and max_processes < 1):
        print("--minutes and --max-processes must be above zero", file=sys.stderr)
        return 2
    from tools import cosmos_proc
    result = cosmos_proc.run_contained(command, max_seconds=minutes * 60 if minutes else None, max_processes=max_processes)
    notes = []
    if result["timed_out"]:
        notes.append(f"stopped after {minutes:g} minutes with its whole tree")
    if result["leftover_stopped"]:
        notes.append(f"{result['leftover_stopped']} process(es) it left running were stopped")
    if max_processes and result["peak_processes"] is None:
        notes.append("the process-count limit is not enforced on this platform")
    print(f"cosmos budget run: exit {result['returncode']}; enforced: {', '.join(result['enforced'])}"
          + (f"; {'; '.join(notes)}" if notes else ""), file=sys.stderr)
    return int(result["returncode"])


def main(argv: list[str] | None = None, prog: str = "pause") -> int:
    if prog == "pause":
        parser = argparse.ArgumentParser(prog="cosmos pause", description="Stop every agent's side-effecting actions until `cosmos resume`.")
        parser.add_argument("--reason", default="", help="why (shown to the agents)")
        parser.add_argument("--by", default="the owner")
        parser.add_argument("--status", action="store_true", help="show whether Cosmos is paused and the budget caps")
        args = parser.parse_args(argv)
        if args.status:
            print(_render_status(status()))
            return 0
        info = pause(args.reason, args.by)
        print(f"paused. Agents are denied their next command, edit or sub-agent until you run: cosmos resume\n"
              f"  enforced in Claude Code (hook) and OpenCode (plugin); not in Codex (no hook): Cosmos tools there only say 'paused'.\n"
              f"  state: {safety_home() / 'pause.json'}")
        return 0
    if prog == "resume":
        argparse.ArgumentParser(prog="cosmos resume", description="Lift `cosmos pause`.").parse_args(argv)
        info = resume()
        print("resumed" if info["was_paused"] else "was not paused")
        return 0
    parser = argparse.ArgumentParser(prog="cosmos budget", description="Cap what an unattended agent may do.")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("show", help="the caps and today's count")
    setp = sub.add_parser("set", help="set one or more caps (the others are kept)")
    setp.add_argument("--actions-per-session", type=float)
    setp.add_argument("--minutes-per-session", type=float)
    setp.add_argument("--actions-per-day", type=float)
    sub.add_parser("clear", help="remove every cap")
    runp = sub.add_parser("run", help="run an unattended command inside OS limits: the whole tree stops together")
    runp.add_argument("--minutes", type=float, help="stop the command and everything it started after this long "
                                                    "(default: the minutes-per-session cap, if one is set)")
    runp.add_argument("--max-processes", type=int, help="never let the command's tree have more than this many processes alive")
    runp.add_argument("command", nargs=argparse.REMAINDER, help="-- the command to run")
    args = parser.parse_args(argv)
    if args.action == "run":
        return run_contained_command(args.command, args.minutes, args.max_processes)
    if args.action == "set":
        values = {"actions_per_session": args.actions_per_session, "minutes_per_session": args.minutes_per_session,
                  "actions_per_day": args.actions_per_day}
        if all(v is None for v in values.values()):
            print("give at least one of --actions-per-session, --minutes-per-session, --actions-per-day", file=sys.stderr)
            return 2
        try:
            set_limits(**values)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    elif args.action == "clear":
        clear_limits()
    print(_render_status(status()))
    return 0


if __name__ == "__main__":
    sys.exit(hook_main())
