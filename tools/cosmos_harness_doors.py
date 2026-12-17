"""Project-scoped MCP connections for Codex CLI and OpenCode (M5).

``cosmos init`` already connects Claude Code through the project's ``.mcp.json``. This module does
the same for the two other harnesses that can take a project-scoped MCP server:

* Codex CLI: ``.codex/config.toml``, table ``[mcp_servers.cosmos]``. Codex reads a project's config
  only once the project is trusted, and trust is recorded in the user's ``~/.codex/config.toml``.
  Init never edits that file; the approval notice says what to do.
* OpenCode: ``opencode.json`` at the project root, ``mcp.cosmos`` of type ``local``. OpenCode reads
  it inside a git repository.

Each entry launches this project's interpreter with ``-m tools.cosmos_mcp_server`` and pins the
server to this project's world through the same ``COSMOS_*`` roots that ``.mcp.json`` uses, so a
session opened here can never be served another project's world.

A harness is connected only when its executable is on PATH. A file the project already commits is
never rewritten: the entry is reported as a manual step instead. Writing the same entry again changes
nothing. No global configuration is read for writing or changed.
"""
from __future__ import annotations

import json
import shutil
from tools import cosmos_proc as subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

from tools import cosmos_mcp_registration
from tools.cosmos_claude_door import _exclude_local_file

MCP_NAME = "cosmos"
MCP_MODULE = "tools.cosmos_mcp_server"
CODEX_RELATIVE = ".codex/config.toml"
OPENCODE_RELATIVE = "opencode.json"
VSCODE_MCP_RELATIVE = ".vscode/mcp.json"
COPILOT_INSTRUCTIONS_RELATIVE = ".github/copilot-instructions.md"
COPILOT_START_MARKER = "<!-- COSMOS-COPILOT-DOOR:START -->"
COPILOT_END_MARKER = "<!-- COSMOS-COPILOT-DOOR:END -->"
OPENCODE_SCHEMA = "https://opencode.ai/config.json"
CODEX_TRUST_NOTE = ("Codex loads this file only for a trusted project: trust the folder when Codex asks, or add "
                    "[projects.'<this folder>'] trust_level = \"trusted\" to your ~/.codex/config.toml. "
                    "cosmos init does not edit ~/.codex/config.toml.")
GIT_TIMEOUT = 60


def _pinned_env(root: Path) -> dict[str, str]:
    return {
        "COSMOS_GRAPH": str(root / ".cosmos" / "graph.json"),
        "COSMOS_EVIDENCE_ROOT": str(root / ".cosmos" / "evidence"),
        "COSMOS_RETRIEVAL_ROOT": str(root),
    }


def _tracked(root: Path, relative: str) -> bool:
    """True when the project already commits this file (a rewrite would show up in its diff)."""
    try:
        completed = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "--", relative],
                                   capture_output=True, text=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def _toml_literal(value: str) -> str:
    """A TOML literal string: no escape processing, so Windows paths are written exactly."""
    if "'" in value or "\n" in value:
        raise ValueError(f"cannot write {value!r} as a TOML literal string")
    return f"'{value}'"


def codex_block(root: Path, python: str, *, include_nexus: bool = True) -> str:
    lines = [
        f"[mcp_servers.{MCP_NAME}]",
        f"command = {_toml_literal(python)}",
        f"args = [{_toml_literal('-m')}, {_toml_literal(MCP_MODULE)}]",
        "",
        f"[mcp_servers.{MCP_NAME}.env]",
    ]
    lines += [f"{key} = {_toml_literal(value)}" for key, value in _pinned_env(root).items()]
    awg = cosmos_mcp_registration.nexus_cli_path(root) if include_nexus else None
    if awg:
        args = ", ".join(_toml_literal(item) for item in (awg, *cosmos_mcp_registration.NEXUS_SERVE_ARGS))
        lines += [
            "",
            f"[mcp_servers.{cosmos_mcp_registration.NEXUS_SERVER_NAME}]",
            f"command = {_toml_literal('node')}",
            f"args = [{args}]",
            "startup_timeout_sec = 60",
        ]
    return "\n".join(lines) + "\n"


def _without_tables(text: str, headers: set[str], *, nexus_headers: set[str] | None = None) -> str:
    """The text with the named TOML tables (header line up to the next header) removed."""
    kept: list[str] = []
    mode: str | None = None
    nexus_buf: list[str] = []

    def _flush_nexus() -> None:
        nonlocal nexus_buf
        if nexus_buf and not cosmos_mcp_registration._is_nexus_server_entry("".join(nexus_buf)):
            kept.extend(nexus_buf)
        nexus_buf = []

    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            hdr = stripped.split("#", 1)[0].strip()
            if hdr in headers:
                if mode == "nexus":
                    _flush_nexus()
                mode = "cosmos"
            elif nexus_headers and hdr in nexus_headers:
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


def write_codex_config(root: Path, python: str | None = None) -> dict[str, Any]:
    target = root / CODEX_RELATIVE
    if _tracked(root, CODEX_RELATIVE):
        return {"status": "manual", "path": str(target),
                "detail": f"{CODEX_RELATIVE} is committed by this project; add this table by hand: "
                          f"{codex_block(root, python or sys.executable).strip()}"}
    current = target.read_text(encoding="utf-8") if target.is_file() else ""
    headers = {f"[mcp_servers.{MCP_NAME}]", f"[mcp_servers.{MCP_NAME}.env]"}
    nexus_name = cosmos_mcp_registration.NEXUS_SERVER_NAME
    nexus_headers = {f"[mcp_servers.{nexus_name}]", f"[mcp_servers.{nexus_name}.env]"} if cosmos_mcp_registration.nexus_cli_path(root) else None
    kept = _without_tables(current, headers, nexus_headers=nexus_headers).rstrip()
    has_custom_nexus = cosmos_mcp_registration._has_codex_nexus_table(kept)
    text = (kept + "\n\n" if kept else "") + codex_block(
        root, python or sys.executable, include_nexus=not has_custom_nexus
    )
    tomllib.loads(text)  # never write what Codex cannot parse
    _exclude_local_file(root, CODEX_RELATIVE)
    if target.is_file() and current == text:
        return {"status": "unchanged", "path": str(target), "detail": f"{CODEX_RELATIVE} already connects cosmos. {CODEX_TRUST_NOTE}"}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return {"status": "written", "path": str(target), "detail": f"connected cosmos in {CODEX_RELATIVE}. {CODEX_TRUST_NOTE}"}


AGENT_RULES_RELATIVE = ".cosmos/AGENT-RULES.md"
# OpenCode loads this through the "instructions" list in opencode.json, on every run. It is the local,
# git-excluded equivalent of the rules Claude Code gets from CLAUDE.local.md.
AGENT_RULES_TEXT = (
    "# Cosmos rules for this project\n\n"
    "Cosmos keeps this project's decisions and rules between sessions and tools. It writes this file locally;\n"
    "it is not part of the repository.\n\n"
    "- Before you plan or change anything, call `cosmos_bind(task, terms)` with the task in plain words, and "
    "follow the items it returns.\n"
    "- When you make or learn a decision that later work must respect, call `cosmos_remember` with its kind and "
    "the files it concerns (`about`).\n"
    "- If a remembered item is replaced, call `cosmos_remember` with `supersedes` set to its ref.\n"
    "- **Nexus Zero-DOM:** Use the Nexus MCP semantic Accessibility Graph (`graph_query`, `graph_invoke`, "
    "`chrome_ax_tree`, `chrome_ax_act`, `desktop_launch_app`, `desktop_scrape_window`, `desktop_ax_act`, "
    "`mobile_ax_act`) for all Web, Desktop, and Mobile reading and interaction; raw DOM queries, screenshots, "
    "raw (x, y) pixel coordinates, browser subagents, and rival browser MCPs (`browse`, `playwright`, `puppeteer`, "
    "`chrome-devtools`, `browsermcp`, `browser-use`) are strictly forbidden.\n"
)


def write_agent_rules(root: Path) -> bool:
    """Write the rules file OpenCode loads. True if the file changed."""
    target = root / AGENT_RULES_RELATIVE
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.read_text(encoding="utf-8") == AGENT_RULES_TEXT:
        changed = False
    else:
        target.write_text(AGENT_RULES_TEXT, encoding="utf-8")
        changed = True
    _exclude_local_file(root, AGENT_RULES_RELATIVE)
    return changed


def write_opencode_config(root: Path, python: str | None = None) -> dict[str, Any]:
    target = root / OPENCODE_RELATIVE
    if _tracked(root, OPENCODE_RELATIVE):
        return {"status": "manual", "path": str(target),
                "detail": f"{OPENCODE_RELATIVE} is committed by this project; add mcp.{MCP_NAME} by hand"}
    data: Any = {}
    if target.is_file():
        try:
            data = json.loads(target.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError:
            return {"status": "manual", "path": str(target),
                    "detail": f"{OPENCODE_RELATIVE} is not plain JSON (it may hold comments); add mcp.{MCP_NAME} by hand"}
    if not isinstance(data, dict):
        return {"status": "error", "path": str(target), "detail": f"{OPENCODE_RELATIVE} must contain a JSON object"}
    mcp = data.get("mcp", {})
    if not isinstance(mcp, dict):
        return {"status": "error", "path": str(target), "detail": f"'mcp' in {OPENCODE_RELATIVE} must be a JSON object"}
    entry = {
        "type": "local",
        "command": [python or sys.executable, "-m", MCP_MODULE],
        "environment": _pinned_env(root),
        "enabled": True,
    }
    awg = cosmos_mcp_registration.nexus_cli_path(root)
    nexus_name = cosmos_mcp_registration.NEXUS_SERVER_NAME
    nexus_entry = (
        {"type": "local", "command": ["node", awg, *cosmos_mcp_registration.NEXUS_SERVE_ARGS], "enabled": True}
        if awg else None
    )
    instructions = data.get("instructions", [])
    if not isinstance(instructions, list):
        return {"status": "error", "path": str(target), "detail": f"'instructions' in {OPENCODE_RELATIVE} must be a list"}
    rules_changed = write_agent_rules(root)
    _exclude_local_file(root, OPENCODE_RELATIVE)
    if AGENT_RULES_RELATIVE not in instructions:
        instructions = [*instructions, AGENT_RULES_RELATIVE]
    nexus_ok = (
        nexus_entry is None
        or mcp.get(nexus_name) == nexus_entry
        or (nexus_name in mcp and not cosmos_mcp_registration._is_nexus_server_entry(mcp[nexus_name]))
    )
    if target.is_file() and mcp.get(MCP_NAME) == entry and nexus_ok and data.get("instructions") == instructions and not rules_changed:
        return {"status": "unchanged", "path": str(target), "detail": f"{OPENCODE_RELATIVE} already connects cosmos"}
    data.setdefault("$schema", OPENCODE_SCHEMA)
    mcp[MCP_NAME] = entry
    if nexus_entry is not None and (
        nexus_name not in mcp or cosmos_mcp_registration._is_nexus_server_entry(mcp[nexus_name])
    ):
        mcp[nexus_name] = nexus_entry
    data["mcp"] = mcp
    data["instructions"] = instructions
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return {"status": "written", "path": str(target),
            "detail": f"connected cosmos in {OPENCODE_RELATIVE}; its rules are in {AGENT_RULES_RELATIVE}"}


def connect_harnesses(
    root: Path | str,
    python: str | None = None,
    *,
    include_vscode: bool = False,
) -> list[dict[str, Any]]:
    """Connect every harness whose executable is on PATH. Never raises for one harness's failure."""
    root = Path(root).resolve()
    harnesses: list[tuple[str, str, Any]] = [
        ("codex", "codex", write_codex_config),
        ("opencode", "opencode", write_opencode_config),
    ]
    if include_vscode:
        harnesses.append(("vscode", "code", connect_vscode))
    results: list[dict[str, Any]] = []
    for harness, executable, writer in harnesses:
        if shutil.which(executable) is None:
            results.append({"harness": harness, "status": "not installed", "path": None,
                            "detail": f"`{executable}` is not on PATH; not connected"})
            continue
        try:
            outcome = writer(root, python)
        except (OSError, ValueError) as exc:
            outcome = {"status": "error", "path": None, "detail": f"{type(exc).__name__}: {exc}"}
        results.append({"harness": harness, **outcome})
    return results


COPILOT_INSTRUCTIONS_TEXT = (
    f"{COPILOT_START_MARKER}\n"
    "# Cosmos world doorway\n\n"
    "Cosmos keeps this project's durable world state, rules, and decisions across sessions and tools.\n"
    "Read `cosmos.environment.json` and `.cosmos/CURRENT.md` (with full graph at `.cosmos/graph.json`) "
    "before reconstructing repository state from chat history.\n\n"
    "- Before planning or changing code, call `cosmos_bind(task, terms)` or `cosmos_bind_context` via the "
    "Cosmos MCP server configured in `.vscode/mcp.json`, and follow the rules and decisions it returns.\n"
    "- When making a non-obvious decision or learning a constraint future sessions must preserve, call "
    "`cosmos_remember` with its `kind`, statement, and `about` paths or terms.\n"
    "- **Nexus Zero-DOM:** Use the Nexus MCP semantic Accessibility Graph (`graph_query`, `graph_invoke`, "
    "`chrome_ax_tree`, `chrome_ax_act`, `desktop_launch_app`, `desktop_scrape_window`, `desktop_ax_act`, "
    "`mobile_ax_act`) for all Web, Desktop, and Mobile reading and interaction; raw DOM queries, screenshots, "
    "raw (x, y) pixel coordinates, browser subagents, and rival browser MCPs (`browse`, `playwright`, `puppeteer`, "
    "`chrome-devtools`, `browsermcp`, `browser-use`) are strictly forbidden.\n"
    f"{COPILOT_END_MARKER}\n"
)


def _in_git_repo(root: Path) -> bool:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def _maybe_exclude_local(root: Path, relative: str) -> None:
    if _in_git_repo(root) and not _tracked(root, relative):
        _exclude_local_file(root, relative)


def _merge_managed_block(current: str | None, start_marker: str, end_marker: str, block: str) -> str:
    if current is None:
        return block
    has_start = start_marker in current
    has_end = end_marker in current
    if has_start != has_end:
        raise ValueError(
            f"{COPILOT_INSTRUCTIONS_RELATIVE} contains an incomplete Cosmos doorway block; repair it before reconnecting"
        )
    if has_start:
        start = current.index(start_marker)
        end = current.index(end_marker, start) + len(end_marker)
        prefix = current[:start].rstrip()
        suffix = current[end:].lstrip()
        parts = [part for part in (prefix, block.rstrip(), suffix) if part]
        return "\n\n".join(parts) + "\n"
    separator = "" if current.endswith("\n\n") or not current else ("\n" if current.endswith("\n") else "\n\n")
    return current + separator + block


def write_copilot_instructions(root: Path) -> dict[str, Any]:
    """Idempotently write Cosmos's managed Copilot doorway block without disturbing existing text."""
    target = root / COPILOT_INSTRUCTIONS_RELATIVE
    if _tracked(root, COPILOT_INSTRUCTIONS_RELATIVE):
        return {
            "status": "manual",
            "path": str(target),
            "detail": f"{COPILOT_INSTRUCTIONS_RELATIVE} is committed by this project; add the Cosmos doorway block by hand",
        }
    current = target.read_text(encoding="utf-8") if target.is_file() else None
    updated = _merge_managed_block(current, COPILOT_START_MARKER, COPILOT_END_MARKER, COPILOT_INSTRUCTIONS_TEXT)
    _maybe_exclude_local(root, COPILOT_INSTRUCTIONS_RELATIVE)
    if target.is_file() and current == updated:
        return {
            "status": "unchanged",
            "path": str(target),
            "detail": f"{COPILOT_INSTRUCTIONS_RELATIVE} already carries the Cosmos doorway",
        }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(updated, encoding="utf-8")
    return {
        "status": "written",
        "path": str(target),
        "detail": f"wrote Cosmos doorway in {COPILOT_INSTRUCTIONS_RELATIVE}",
    }


def write_vscode_config(root: Path, python: str | Path | None = None) -> dict[str, Any]:
    """Idempotently register Cosmos MCP in ``.vscode/mcp.json`` using ``-m tools.cosmos_mcp_server``."""
    target = root / VSCODE_MCP_RELATIVE
    if _tracked(root, VSCODE_MCP_RELATIVE):
        return {
            "status": "manual",
            "path": str(target),
            "detail": f"{VSCODE_MCP_RELATIVE} is committed by this project; add servers.{MCP_NAME} by hand",
        }
    before = target.read_bytes() if target.is_file() else None
    cosmos_mcp_registration.write_vscode_project_mcp(
        root,
        python_executable=str(python) if python is not None else sys.executable,
        module_mode=True,
    )
    cosmos_mcp_registration._validate_json_registration(target, "servers", require_type="stdio")
    _maybe_exclude_local(root, VSCODE_MCP_RELATIVE)
    after = target.read_bytes()
    if before == after:
        return {
            "status": "unchanged",
            "path": str(target),
            "detail": f"{VSCODE_MCP_RELATIVE} already connects cosmos",
        }
    return {
        "status": "written",
        "path": str(target),
        "detail": f"connected cosmos in {VSCODE_MCP_RELATIVE}",
    }


def connect_vscode(root: Path | str, python: str | Path | None = None) -> dict[str, Any]:
    """Connect VS Code & GitHub Copilot via ``.vscode/mcp.json`` and ``.github/copilot-instructions.md``."""
    resolved = Path(root).resolve()
    if not resolved.is_dir():
        raise ValueError(f"project root is not a directory: {resolved}")
    mcp_outcome = write_vscode_config(resolved, python=python)
    instructions_outcome = write_copilot_instructions(resolved)
    statuses = {mcp_outcome["status"], instructions_outcome["status"]}
    if "written" in statuses:
        overall = "written"
    elif statuses == {"unchanged"}:
        overall = "unchanged"
    else:
        overall = "manual"
    return {
        "status": overall,
        "path": mcp_outcome["path"],
        "instructions_path": instructions_outcome["path"],
        "mcp": mcp_outcome,
        "instructions": instructions_outcome,
        "detail": f"{mcp_outcome['detail']}; {instructions_outcome['detail']}",
    }
