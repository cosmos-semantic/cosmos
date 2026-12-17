"""Zero-step attach, part 1: one global Cosmos MCP registration per installed tool (``cosmos setup``).

The registration names the server only: ``<python> -m tools.cosmos_mcp_server``. It has no pinned folder and
no ``COSMOS_GRAPH``. Each tool starts the server in the folder it is working in, and the server finds that
project's world from the client's roots (tools/cosmos_mcp_server.py, ``resolve_project``).

Targets (the user's own configs; ``--home`` redirects them, which is how the demos test without touching
the real files):

* Claude Code: ``~/.claude.json``, top-level ``mcpServers``, entry ``cosmos``.
* OpenCode: ``~/.config/opencode/opencode.jsonc``, ``mcp.cosmos`` (type ``local``).
* Codex CLI: ``~/.codex/config.toml``, ``[mcp_servers.cosmos]``.

Every write backs the file up first (``<name>.cosmos-backup-<timestamp>`` beside it), edits only the
``cosmos`` entry, keeps every other entry, and is idempotent. A stale ``cosmos`` entry (for example Codex's
old one pointing at ``~/.cosmos/serving``) is replaced. A file that cannot be parsed is never rewritten.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from tools import cosmos_attach
from tools.cosmos_mcp_registration import (
    NEXUS_SERVE_ARGS,
    NEXUS_SERVER_NAME,
    _has_codex_nexus_table,
    _is_nexus_server_entry,
    nexus_cli_path,
)

SERVER_NAME = "cosmos"
SERVER_MODULE = "tools.cosmos_mcp_server"
TOOLS = ("claude", "opencode", "codex")


def user_home(home: str | Path | None = None) -> Path:
    if home is not None:
        return Path(home).resolve()
    return Path(os.path.expanduser("~")).resolve()


def config_paths(home: Path) -> dict[str, Path]:
    return {
        "claude": home / ".claude.json",
        "opencode": home / ".config" / "opencode" / "opencode.jsonc",
        "codex": home / ".codex" / "config.toml",
    }


def _claude_entry(python: str) -> dict[str, Any]:
    return {"type": "stdio", "command": hook_python(python), "args": ["-m", SERVER_MODULE]}


def _claude_nexus_entry(awg_cli: str) -> dict[str, Any]:
    return {"type": "stdio", "command": "node", "args": [awg_cli, *NEXUS_SERVE_ARGS]}


def _opencode_entry(python: str) -> dict[str, Any]:
    return {"type": "local", "command": [hook_python(python), "-m", SERVER_MODULE], "enabled": True}


def _opencode_nexus_entry(awg_cli: str) -> dict[str, Any]:
    return {"type": "local", "command": ["node", awg_cli, *NEXUS_SERVE_ARGS], "enabled": True}


def _toml_literal_or_dquote(value: str) -> str:
    if "'" not in value and "\n" not in value and "\r" not in value:
        return f"'{value}'"
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _codex_block(python: str) -> str:
    return (f"[mcp_servers.{SERVER_NAME}]\n"
            f"command = {_toml_literal_or_dquote(hook_python(python))}\n"
            f"args = ['-m', '{SERVER_MODULE}']\n"
            f"startup_timeout_sec = 60\n")


def _codex_nexus_block(awg_cli: str) -> str:
    args = ", ".join(_toml_literal_or_dquote(item) for item in (awg_cli, *NEXUS_SERVE_ARGS))
    return (f"[mcp_servers.{NEXUS_SERVER_NAME}]\n"
            f"command = 'node'\n"
            f"args = [{args}]\n"
            f"startup_timeout_sec = 60\n")


def _is_cosmos_server_entry(entry: Any) -> bool:
    """True for a cosmos MCP entry (ours or an older Cosmos install), so remove never touches someone else's."""
    text = json.dumps(entry) if not isinstance(entry, str) else entry
    return "cosmos_mcp_server" in text


def _load_json_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    # JSON configuration files on Windows are sometimes saved with a UTF-8 BOM.
    # Consume it on input; every writer below still emits plain UTF-8.
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not contain a JSON object")
    return data


def _without_codex_server(text: str) -> str:
    kept: list[str] = []
    mode: str | None = None
    nexus_buf: list[str] = []
    cosmos_headers = {f"[mcp_servers.{SERVER_NAME}]", f"[mcp_servers.{SERVER_NAME}.env]"}
    nexus_headers = {f"[mcp_servers.{NEXUS_SERVER_NAME}]", f"[mcp_servers.{NEXUS_SERVER_NAME}.env]"}

    def _flush_nexus() -> None:
        nonlocal nexus_buf
        if nexus_buf and not _is_nexus_server_entry("".join(nexus_buf)):
            kept.extend(nexus_buf)
        nexus_buf = []

    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            header = stripped.split("#", 1)[0].strip()
            if header in cosmos_headers:
                if mode == "nexus":
                    _flush_nexus()
                mode = "cosmos"
            elif header in nexus_headers:
                mode = "nexus"
            else:
                if mode == "nexus":
                    _flush_nexus()
                mode = None
        if mode == "cosmos":
            continue
        if mode == "nexus":
            nexus_buf.append(line)
            continue
        kept.append(line)
    if mode == "nexus":
        _flush_nexus()
    return "".join(kept)


def _plan_claude(path: Path, python: str, remove: bool) -> dict[str, Any]:
    data = _load_json_object(path)
    servers = data.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError(f"'mcpServers' in {path} must be a JSON object")
    before = json.dumps(data, sort_keys=True)
    if remove:
        if SERVER_NAME in servers and _is_cosmos_server_entry(servers[SERVER_NAME]):
            del servers[SERVER_NAME]
        if NEXUS_SERVER_NAME in servers and _is_nexus_server_entry(servers[NEXUS_SERVER_NAME]):
            del servers[NEXUS_SERVER_NAME]
    else:
        servers[SERVER_NAME] = _claude_entry(python)
        awg = nexus_cli_path()
        if awg and (NEXUS_SERVER_NAME not in servers or _is_nexus_server_entry(servers[NEXUS_SERVER_NAME])):
            servers[NEXUS_SERVER_NAME] = _claude_nexus_entry(awg)
    data["mcpServers"] = servers
    after = json.dumps(data, sort_keys=True)
    text = json.dumps(data, indent=2) + "\n"
    return {"changed": before != after, "text": text, "entry": servers.get(SERVER_NAME)}


def _plan_opencode(path: Path, python: str, remove: bool) -> dict[str, Any]:
    data = _load_json_object(path)
    mcp = data.get("mcp", {})
    if not isinstance(mcp, dict):
        raise ValueError(f"'mcp' in {path} must be a JSON object")
    before = json.dumps(data, sort_keys=True)
    if remove:
        if SERVER_NAME in mcp and _is_cosmos_server_entry(mcp[SERVER_NAME]):
            del mcp[SERVER_NAME]
        if NEXUS_SERVER_NAME in mcp and _is_nexus_server_entry(mcp[NEXUS_SERVER_NAME]):
            del mcp[NEXUS_SERVER_NAME]
    else:
        mcp[SERVER_NAME] = _opencode_entry(python)
        awg = nexus_cli_path()
        if awg and (NEXUS_SERVER_NAME not in mcp or _is_nexus_server_entry(mcp[NEXUS_SERVER_NAME])):
            mcp[NEXUS_SERVER_NAME] = _opencode_nexus_entry(awg)
    data["mcp"] = mcp
    if "$schema" not in data:
        data["$schema"] = "https://opencode.ai/config.json"
    after = json.dumps(data, sort_keys=True)
    text = json.dumps(data, indent=2) + "\n"
    return {"changed": before != after, "text": text, "entry": mcp.get(SERVER_NAME)}


def _plan_codex(path: Path, python: str, remove: bool) -> dict[str, Any]:
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    awg = None if remove else nexus_cli_path()
    # Keep existing user/custom nexus entry untouched when Nexus build is absent during setup/repair,
    # unless remove=True (when our awg.js nexus entry is cleaned up).
    if remove or awg:
        kept = _without_codex_server(current).rstrip()
    else:
        # Strip only cosmos tables so any unrelated entry survives.
        kept_lines: list[str] = []
        skipping = False
        cosmos_headers = {f"[mcp_servers.{SERVER_NAME}]", f"[mcp_servers.{SERVER_NAME}.env]"}
        for line in current.splitlines(keepends=True):
            stripped = line.strip()
            if stripped.startswith("["):
                skipping = stripped.split("#", 1)[0].strip() in cosmos_headers
            if not skipping:
                kept_lines.append(line)
        kept = "".join(kept_lines).rstrip()
    if remove:
        text = (kept + "\n") if kept.strip() else ""
    else:
        write_nexus = bool(awg) and not _has_codex_nexus_table(kept)
        blocks = _codex_block(python) + ("\n" + _codex_nexus_block(awg) if write_nexus else "")
        text = (kept + "\n\n" if kept else "") + blocks
        try:
            import tomllib  # Python 3.11+
        except ModuleNotFoundError:  # Python 3.10, the declared floor (tomli backport)
            import tomli as tomllib
        tomllib.loads(text)  # never write what Codex cannot parse
    return {"changed": current != text, "text": text, "entry": _codex_block(python) if not remove else None}


def plan(home: Path, python: str, *, remove: bool = False, with_push: bool = False) -> dict[str, Any]:
    """What ``apply`` would write, per tool, without writing anything. Raises ValueError for a file it cannot
    edit safely."""
    paths = config_paths(home)
    result: dict[str, Any] = {}
    for tool in TOOLS:
        path = paths[tool]
        try:
            if tool == "claude":
                planned = _plan_claude(path, python, remove)
            elif tool == "opencode":
                planned = _plan_opencode(path, python, remove)
            else:
                planned = _plan_codex(path, python, remove)
            result[tool] = {"path": str(path), "exists": path.is_file(), **planned}
        except (ValueError, json.JSONDecodeError) as exc:
            result[tool] = {"path": str(path), "exists": path.is_file(), "changed": False, "error": str(exc)}
    claude_settings = home / ".claude" / "settings.json"
    try:
        planned = _plan_claude_hooks(claude_settings, python, remove, _watchdog_port(), with_push)
        result["watchdog_claude"] = {"path": str(claude_settings), "exists": claude_settings.is_file(), **planned}
    except (ValueError, json.JSONDecodeError) as exc:
        result["watchdog_claude"] = {"path": str(claude_settings), "exists": claude_settings.is_file(),
                                     "changed": False, "error": str(exc)}
    try:
        planned = _plan_opencode_push(home, python, remove, _watchdog_port(), with_push)
        result["watchdog_opencode"] = {**planned}
    except (ValueError, OSError) as exc:
        result["watchdog_opencode"] = {"path": str(home / ".config" / "opencode" / "plugins" / OPENCODE_PLUGIN_NAME),
                                       "exists": False, "changed": False, "error": str(exc)}
    return result


def apply(home: Path, python: str, *, remove: bool = False, with_push: bool = False) -> dict[str, Any]:
    """Write the registration (or remove it). Backs up each changed file first. Returns a report per tool."""
    planned = plan(home, python, remove=remove, with_push=with_push)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    report: dict[str, Any] = {}
    for tool, item in planned.items():
        path = Path(item["path"])
        if "error" in item:
            report[tool] = {"status": "refused", "path": str(path), "detail": item["error"]}
            continue
        if not item["changed"]:
            report[tool] = {"status": "unchanged", "path": str(path)}
            continue
        if item.get("delete"):
            path.unlink(missing_ok=True)
            report[tool] = {"status": "removed", "path": str(path)}
            continue
        backup = None
        if path.is_file():
            backup = path.with_name(f"{path.name}.cosmos-backup-{stamp}")
            shutil.copy2(path, backup)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(item["text"], encoding="utf-8")
        report[tool] = {"status": "removed" if remove else "written", "path": str(path),
                        "backup": str(backup) if backup else None}
    return report


def printable(home: Path, python: str, with_push: bool = False) -> dict[str, Any]:
    """What ``cosmos setup`` would write, for review or for a demo's temporary configs. Writes nothing."""
    planned = plan(home, python, with_push=with_push)
    out: dict[str, Any] = {"parts": parts_status(home), "server": {"command": python, "args": ["-m", SERVER_MODULE],
                                      "pinned_folder": None, "environment": {}}}
    for tool, item in planned.items():
        out[tool] = {"path": item["path"], "changed": item.get("changed"), "error": item.get("error"),
                     "entry": item.get("entry")}
    out["claude"]["mcpServers"] = {SERVER_NAME: _claude_entry(python)}
    out["opencode"]["mcp"] = {SERVER_NAME: _opencode_entry(python)}
    out["codex"]["toml"] = _codex_block(python)
    awg = nexus_cli_path()
    if awg:
        out["claude"]["mcpServers"][NEXUS_SERVER_NAME] = _claude_nexus_entry(awg)
        out["opencode"]["mcp"][NEXUS_SERVER_NAME] = _opencode_nexus_entry(awg)
        out["codex"]["toml"] += "\n" + _codex_nexus_block(awg)
    return out


def doctor(home: Path, folder: Path) -> dict[str, Any]:
    """Which tools have the global registration, and which world a tool would get in ``folder``."""
    paths = config_paths(home)
    registrations: dict[str, Any] = {}
    for tool in TOOLS:
        path = paths[tool]
        entry: Any = None
        nexus_entry: Any = None
        error = None
        try:
            if tool == "codex":
                entry = _codex_block_text(path)
                nexus_entry = _codex_block_text(path, server_name=NEXUS_SERVER_NAME)
            else:
                data = _load_json_object(path)
                section = data.get("mcpServers" if tool == "claude" else "mcp", {})
                if isinstance(section, dict):
                    entry = section.get(SERVER_NAME)
                    nexus_entry = section.get(NEXUS_SERVER_NAME)
        except (ValueError, json.JSONDecodeError) as exc:
            error = str(exc)
        pinned = bool(entry) and "COSMOS_GRAPH" in json.dumps(entry)
        stale = bool(entry) and "serving" in json.dumps(entry)
        registrations[tool] = {"path": str(path), "registered": bool(entry), "nexus_registered": bool(nexus_entry),
                               "pinned_to_a_folder": pinned, "points_at_old_install": stale, "error": error}
    folder = folder.resolve()
    top = cosmos_attach.git_top(folder)
    refusal = cosmos_attach.refusal_reason(folder)
    if refusal:
        world = {"folder": str(folder), "status": "refused", "detail": refusal}
    elif top is None:
        world = {"folder": str(folder), "status": "not_git", "detail": "run `git init` in the folder to attach it"}
    else:
        state = cosmos_attach.state(top)
        world = {"folder": str(folder), "git_top": str(top), "status": state,
                 "detail": "would attach on first use" if state == "absent" else ""}
    claude_settings = home / ".claude" / "settings.json"
    watchdog = {"claude_hooks": claude_settings.is_file() and (
        WATCHDOG_MARK in claude_settings.read_text(encoding="utf-8")
        or WATCHDOG_URL_MARK in claude_settings.read_text(encoding="utf-8"))}
    return {"registrations": registrations, "world_for_folder": world, "watchdog": watchdog,
            "parts": parts_status(home), "nexus_cli_path": nexus_cli_path()}


def _codex_block_text(path: Path, *, server_name: str = SERVER_NAME) -> str | None:
    """The named cosmos/nexus tables as written in the Codex config (their text, so a stale command can be seen), or None."""
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    headers = {f"[mcp_servers.{server_name}]", f"[mcp_servers.{server_name}.env]"}
    kept: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            inside = stripped.split("#", 1)[0].strip() in headers
        if inside:
            kept.append(line)
    return "".join(kept) or None


WATCHDOG_MARK = "tools.cosmos_watchdog"
WATCHDOG_URL_MARK = "cosmos-watchdog"
DECISION_GUARD_MARK = "cosmos_decision_guard"  # F-019 (the enforceable slice): the AskUserQuestion hook, a Cosmos entry
SELF_REPAIR_MARK = "cosmos_self_repair"  # F-014: the SessionStart self-repair, quiet unless something was repaired
STOP_GUARD_MARK = "cosmos_stop_guard"  # F-018 (G-11): the Stop hook that refuses a reply proposing to weaken Cosmos
SAFETY_MARK = "cosmos_safety.py"  # unattended safety: the pause and budget PreToolUse hook, a Cosmos entry
SAFETY_MATCHER = (
    "Bash|PowerShell|Write|Edit|MultiEdit|NotebookEdit|Task|SubagentTask|Agent|"
    "run_command|write_file|edit_file|invoke_subagent|call_mcp_tool|mcp__.*"
)  # keep in step with tools.cosmos_safety.MATCHER


def _watchdog_port() -> int:
    from tools import cosmos_watchdog
    return cosmos_watchdog.default_port()


def _is_watchdog_entry(entry: Any) -> bool:
    text = json.dumps(entry)
    return (WATCHDOG_MARK in text or WATCHDOG_URL_MARK in text or DECISION_GUARD_MARK in text or STOP_GUARD_MARK in text
            or SELF_REPAIR_MARK in text or SAFETY_MARK in text)


def hook_python(python: str) -> str:
    """The interpreter for the SessionStart hook: pythonw.exe beside it on Windows, so the hook process has no console of
    its own and opens no window. (The daemon it starts is launched by tools/cosmos_proc with CREATE_NO_WINDOW.)"""
    if os.name == "nt":
        candidate = Path(python).with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return python


def _watchdog_entries(python: str, port: int, push: bool = False) -> dict[str, list[dict[str, Any]]]:
    """Claude Code hooks: the event daemon gets every tool call over local HTTP (no process starts per call), and
    SessionStart makes sure the daemon is running. The prompt hook (the context push) only with ``push``."""
    from tools import cosmos_watchdog
    url = cosmos_watchdog.daemon_url(port)
    entries: dict[str, list[dict[str, Any]]] = {
        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "http", "url": url, "timeout": 10}]},
                       # X-112: mediate file-edit, PowerShell, Read, subagent, and MCP write/exec routes through the daemon's PreToolUse guard
                       {"matcher": "PowerShell|Edit|Write|MultiEdit|NotebookEdit|Read|Task|SubagentTask|Agent|mcp__.*",
                        "hooks": [{"type": "http", "url": url, "timeout": 10}]},
                       # F-019 (the enforceable slice): an agent's question reaches the owner only as a card. Exec form
                       # (command + args) through pythonw, so the hook opens no window.
                       {"matcher": "AskUserQuestion",
                        "hooks": [{"type": "command", "command": hook_python(python),
                                   "args": [str(Path(__file__).resolve().with_name("cosmos_decision_guard.py"))],
                                   "timeout": 10}]},
                       # Unattended safety: `cosmos pause` and the budget caps deny side-effecting tool calls. Exec form
                       # through pythonw (no window); it starts fast and fails open on its own errors.
                       {"matcher": SAFETY_MATCHER,
                        "hooks": [{"type": "command", "command": hook_python(python),
                                   "args": [str(Path(__file__).resolve().with_name("cosmos_safety.py"))],
                                   "timeout": 10}]}],
        "PostToolUse": [{"matcher": "*", "hooks": [{"type": "http", "url": url, "timeout": 10}]}],
        "SessionStart": [{"hooks": [{"type": "command",
                                     "command": f'"{hook_python(python)}" -m tools.cosmos_watchdog ensure --port {port}',
                                     "timeout": 30}]},
                         # F-014: restore Cosmos's own configs, hooks and services at session start, headless (tools/cosmos_self_repair.py)
                         {"hooks": [{"type": "command", "command": hook_python(python),
                                     "args": [str(Path(__file__).resolve().with_name("cosmos_self_repair.py")), "--session-start"],
                                     "timeout": 60}]}],
        # F-018 (G-11): a reply that proposes to weaken Cosmos is refused at the Stop event (tools/cosmos_stop_guard.py)
        "Stop": [{"hooks": [{"type": "command", "command": hook_python(python),
                             "args": [str(Path(__file__).resolve().with_name("cosmos_stop_guard.py"))], "timeout": 10}]}],
    }
    if push:
        entries["UserPromptSubmit"] = [{"hooks": [{"type": "http", "url": url, "timeout": 10}]}]
    return entries


def _plan_claude_hooks(path: Path, python: str, remove: bool, port: int, push: bool = False) -> dict[str, Any]:
    """Claude Code user settings: the watchdog hooks (and the prompt hook with ``push``). Other hooks are kept.
    Every watchdog entry is rewritten, so a push hook left by an earlier --with-push install is removed."""
    data = _load_json_object(path)
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"'hooks' in {path} must be a JSON object")
    before = json.dumps(data, sort_keys=True)
    wanted_by_event = _watchdog_entries(python, port, push)
    for event in ("PreToolUse", "PostToolUse", "SessionStart", "UserPromptSubmit", "Stop"):
        wanted = wanted_by_event.get(event, [])
        entries = hooks.get(event, [])
        if not isinstance(entries, list):
            raise ValueError(f"'hooks.{event}' in {path} must be a JSON list")
        kept = [entry for entry in entries if not _is_watchdog_entry(entry)]
        if not remove:
            kept.extend(wanted)
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event, None)
    if hooks:
        data["hooks"] = hooks
    else:
        data.pop("hooks", None)
    after = json.dumps(data, sort_keys=True)
    return {"changed": before != after, "text": json.dumps(data, indent=2) + "\n"}


# OpenCode: the automatic context push plugin, installed in OpenCode's global plugin folder (OpenCode loads every file
# there; no config entry is needed). The source is tools/cosmos_opencode_push.js; setup fills in the Python and port.
OPENCODE_PLUGIN_SOURCE = Path(__file__).with_name("cosmos_opencode_push.js")
OPENCODE_PLUGIN_NAME = "cosmos-push.js"
OPENCODE_PLUGIN_MARK = "Cosmos automatic context push for OpenCode"


def _opencode_plugin_text(python: str, port: int, push: bool = False) -> str:
    template = OPENCODE_PLUGIN_SOURCE.read_text(encoding="utf-8")
    mode = "push" if push else "watchdog"
    return (template.replace("__PYTHON__", json.dumps(hook_python(python))).replace("__PORT__", str(port))
            .replace("__MODE__", json.dumps(mode)))


def _plan_opencode_push(home: Path, python: str, remove: bool, port: int, push: bool = False) -> dict[str, Any]:
    path = home / ".config" / "opencode" / "plugins" / OPENCODE_PLUGIN_NAME
    current = path.read_text(encoding="utf-8") if path.is_file() else None
    if current is not None and OPENCODE_PLUGIN_MARK not in current:
        raise ValueError(f"{path} exists and is not the Cosmos push plugin; move it aside first")
    if remove:
        return {"path": str(path), "exists": current is not None, "changed": current is not None, "text": None,
                "delete": True}
    text = _opencode_plugin_text(python, port, push)
    return {"path": str(path), "exists": current is not None, "changed": current != text, "text": text,
            "delete": False, "mode": "push" if push else "watchdog"}


def parts_status(home: Path) -> dict[str, Any]:
    """Which parts are installed in this home: the progress watchdog, and the context push (opt-in). Read from the
    files setup writes, so ``cosmos setup --print`` and ``cosmos status`` say the same thing."""
    settings = home / ".claude" / "settings.json"
    claude_text = settings.read_text(encoding="utf-8") if settings.is_file() else ""
    plugin = home / ".config" / "opencode" / "plugins" / OPENCODE_PLUGIN_NAME
    plugin_text = plugin.read_text(encoding="utf-8") if plugin.is_file() else ""
    owned = OPENCODE_PLUGIN_MARK in plugin_text
    mode_match = re.search(r'const MODE = "(push|watchdog)"', plugin_text) if owned else None
    opencode_mode = mode_match.group(1) if mode_match else None
    claude_watch = bool(claude_text) and "SessionStart" in claude_text and WATCHDOG_URL_MARK in claude_text
    claude_push = bool(claude_text) and '"UserPromptSubmit"' in claude_text and WATCHDOG_URL_MARK in claude_text
    watch_installed = claude_watch or opencode_mode is not None
    push_installed = claude_push or opencode_mode == "push"
    watchdog = {
        "installed": watch_installed,
        "claude_code_hooks": claude_watch,
        "opencode_plugin": opencode_mode in ("watchdog", "push"),
        "summary": ("watchdog: installed (Claude Code hooks: %s; OpenCode plugin: %s)"
                    % ("yes" if claude_watch else "no", "yes" if opencode_mode else "no")) if watch_installed
        else "watchdog: NOT installed (cosmos setup installs it)",
    }
    push = {
        "installed": push_installed,
        "claude_code_prompt_hook": claude_push,
        "opencode_binds_prompts": opencode_mode == "push",
        "summary": ("push: installed (Claude Code prompt hook: %s; OpenCode binds prompts: %s)"
                    % ("yes" if claude_push else "no", "yes" if opencode_mode == "push" else "no")) if push_installed
        else "push: not installed (opt-in: cosmos setup --with-push)",
    }
    return {"watchdog": watchdog, "push": push}


def default_python() -> str:
    return sys.executable


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _verify_repo_head(repo: Path, expect_head: str) -> str:
    expected = (expect_head or "").strip().lower()
    if not re.match(r"^[0-9a-f]{40}$", expected):
        raise ValueError("expect_head must be a full 40-hex commit SHA")
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, timeout=20, check=False,
    )
    if proc.returncode != 0:
        raise ValueError(f"git rev-parse HEAD failed in {repo}: {(proc.stderr or '').strip()}")
    actual = proc.stdout.strip().lower()
    if actual != expected:
        raise ValueError(f"source commit mismatch in {repo}: expected {expected}, got {actual}")
    return actual


def activate_claude_hooks(
    settings_path: Path,
    *,
    backup_path: Path,
    repo: Path | None = None,
    expect_head: str | None = None,
    python: str | None = None,
    port: int | None = None,
    with_push: bool = False,
) -> dict[str, Any]:
    """Exact-source-bound activation of Claude Code watchdog/guard hooks only (X-113).

    Does not touch MCP server configs, OpenCode plugins, git hooks, or services.
    Verifies ``expect_head`` when provided, writes a SHA-256-verified backup to ``backup_path``
    (failing loudly on any backup error), and updates only the Cosmos hook entries in ``settings_path``.
    """
    verified_head: str | None = None
    if expect_head is not None:
        target_repo = Path(repo).resolve() if repo is not None else Path(__file__).resolve().parents[1]
        verified_head = _verify_repo_head(target_repo, expect_head)
    py_exe = python or default_python()
    wd_port = int(port) if port is not None else _watchdog_port()

    planned = _plan_claude_hooks(settings_path, py_exe, remove=False, port=wd_port, push=with_push)
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    had_existing = settings_path.is_file()
    before_sha256: str | None = None
    if had_existing:
        before_sha256 = _sha256_file(settings_path)
        shutil.copy2(settings_path, backup_path)
        if not backup_path.is_file() or _sha256_file(backup_path) != before_sha256:
            raise RuntimeError(f"backup verification failed for {backup_path}")
    else:
        backup_path.write_text(json.dumps({"__cosmos_absent_before__": True}) + "\n", encoding="utf-8")
        if not backup_path.is_file():
            raise RuntimeError(f"backup marker creation failed for {backup_path}")

    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(planned["text"], encoding="utf-8")
    after_sha256 = _sha256_file(settings_path)
    return {
        "status": "activated",
        "settings_path": str(settings_path),
        "backup_path": str(backup_path),
        "had_existing": had_existing,
        "before_sha256": before_sha256,
        "after_sha256": after_sha256,
        "verified_head": verified_head,
        "changed": bool(planned["changed"]),
    }


def rollback_claude_hooks(settings_path: Path, *, backup_path: Path) -> dict[str, Any]:
    """Narrowly restore ``settings_path`` from its SHA-256-verified ``backup_path`` (X-113)."""
    if not backup_path.is_file():
        raise FileNotFoundError(f"verified backup file not found: {backup_path}")
    raw = backup_path.read_text(encoding="utf-8")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"backup file {backup_path} is not valid JSON: {exc}") from exc
    if isinstance(parsed, dict) and parsed.get("__cosmos_absent_before__") is True:
        settings_path.unlink(missing_ok=True)
        return {
            "status": "rolled_back_to_absent",
            "settings_path": str(settings_path),
            "backup_path": str(backup_path),
        }
    expected_sha = _sha256_file(backup_path)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(backup_path, settings_path)
    restored_sha = _sha256_file(settings_path)
    if restored_sha != expected_sha:
        raise RuntimeError(f"rollback SHA-256 mismatch for {settings_path}: expected {expected_sha}, got {restored_sha}")
    return {
        "status": "rolled_back",
        "settings_path": str(settings_path),
        "backup_path": str(backup_path),
        "restored_sha256": restored_sha,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos_setup", description="Scoped Cosmos setup & hook activation CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    act = sub.add_parser("activate-hooks", help="exact-source-bound activation of Claude Code watchdog/guard hooks only")
    act.add_argument("--settings", required=True, help="Path to Claude Code settings.json")
    act.add_argument("--backup", required=True, help="Explicit path for the verified backup file")
    act.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]), help="Cosmos repository root")
    act.add_argument("--expect-head", required=True, help="Exact 40-hex commit SHA required at repo HEAD")
    act.add_argument("--python", default=None, help="Explicit Python interpreter path")
    act.add_argument("--port", type=int, default=None, help="Watchdog daemon port")
    act.add_argument("--with-push", action="store_true", help="Include UserPromptSubmit context push hook")

    rb = sub.add_parser("rollback-hooks", help="restore Claude Code settings.json from a verified backup file")
    rb.add_argument("--settings", required=True, help="Path to Claude Code settings.json")
    rb.add_argument("--backup", required=True, help="Path to the verified backup file")

    args = parser.parse_args(argv)
    try:
        if args.command == "activate-hooks":
            report = activate_claude_hooks(
                Path(args.settings),
                backup_path=Path(args.backup),
                repo=Path(args.repo),
                expect_head=args.expect_head,
                python=args.python,
                port=args.port,
                with_push=args.with_push,
            )
            print(json.dumps(report, indent=2))
            return 0
        if args.command == "rollback-hooks":
            report = rollback_claude_hooks(Path(args.settings), backup_path=Path(args.backup))
            print(json.dumps(report, indent=2))
            return 0
    except Exception as exc:
        sys.stderr.write(f"cosmos_setup {args.command}: {exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
