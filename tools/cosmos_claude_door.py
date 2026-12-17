from __future__ import annotations

import argparse
import json
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
from pathlib import Path
from typing import Any

from tools.cosmos_developer_world import (
    CURRENT_RELATIVE,
    STATE_RELATIVE,
    refresh_project_world,
    write_navigator_wrapper,
)
from tools.reference_environment_harness import load_environment_pack


START_MARKER = "<!-- COSMOS-CLAUDE-DOOR:START -->"
END_MARKER = "<!-- COSMOS-CLAUDE-DOOR:END -->"
MANIFEST_NAME = "cosmos.environment.json"
LOCAL_MEMORY_NAME = "CLAUDE.local.md"
NAVIGATOR_RELATIVE = ".cosmos/cosmos-world.ps1"
MCP_CONFIG_NAME = ".mcp.json"
MCP_SERVER_NAME = "cosmos"

# W1.02: bounded git children in the door flows.
GIT_TIMEOUT = 60


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
    )
    return completed.stdout.strip()


def _project_root(path: Path | str) -> Path:
    candidate = Path(path).resolve()
    if not candidate.is_dir():
        raise ValueError(f"project root is not a directory: {candidate}")
    try:
        return Path(_git(candidate, "rev-parse", "--show-toplevel")).resolve()
    except subprocess.CalledProcessError as exc:
        raise ValueError("Claude Code doorway requires an existing Git repository") from exc


def _managed_block(environment_id: str, graph_path: str) -> str:
    graph_path = Path(graph_path).as_posix()
    return f"""{START_MARKER}
# Cosmos world doorway

This checkout is attached to Cosmos environment {environment_id}.

@{MANIFEST_NAME}
@{CURRENT_RELATIVE}

Claude Code remains the external coding environment. Use all of your normal Claude Code tools and workflow in this project.

Cosmos owns the durable project world. The current task and its nearest project signals are imported above. Do not reconstruct the whole project by default. When more context is needed, traverse the Cosmos graph with the local navigator:

powershell.exe -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} current
powershell.exe -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} neighborhood <cosmos-ref> --hops 2
powershell.exe -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} follow <cosmos-ref>
powershell.exe -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} search <terms>

The navigator refreshes the generic Developer Cosmos projection before answering. The full graph remains at {graph_path}. Claude Code permissions, tools, model, and gateway are unchanged.

At the start of each task, call the Cosmos `cosmos_bind` MCP tool with a plain-words description of the task (for example `cosmos_bind(task="change how login sessions expire")`). Add `terms` with the likely technical words and synonyms for the task (for example, for \"users are getting kicked out\" pass session, token, auth, logout). It returns the rules, decisions and files of this project that matter for that task, best first, each with its reason. Read those before you change anything. Whenever you make a decision or learn something non-obvious about this project, call the Cosmos `cosmos_remember` MCP tool with the statement, its kind (decision, rule, fact or lesson) and `about` (the paths or terms it concerns), so later sessions and other agents get it through cosmos_bind.
{END_MARKER}
"""


def _update_local_memory(path: Path, block: str) -> None:
    if path.exists():
        current = path.read_text(encoding="utf-8")
        has_start = START_MARKER in current
        has_end = END_MARKER in current
        if has_start != has_end:
            raise ValueError(
                f"{path.name} contains an incomplete Cosmos doorway block; repair it before reconnecting"
            )
        if has_start:
            start = current.index(START_MARKER)
            end = current.index(END_MARKER, start) + len(END_MARKER)
            prefix = current[:start].rstrip()
            suffix = current[end:].lstrip()
            parts = [part for part in (prefix, block.rstrip(), suffix) if part]
            path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
            return
        separator = "" if current.endswith("\n\n") or not current else (
            "\n" if current.endswith("\n") else "\n\n"
        )
        path.write_text(current + separator + block, encoding="utf-8")
        return
    path.write_text(block, encoding="utf-8")


def _local_exclude_path(root: Path) -> Path:
    raw = _git(root, "rev-parse", "--git-path", "info/exclude")
    path = Path(raw)
    if not path.is_absolute():
        path = (root / path).resolve()
    return path


def _exclude_local_file(root: Path, relative_path: str) -> None:
    exclude = _local_exclude_path(root)
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    entries = {line.strip() for line in existing.splitlines() if line.strip()}
    if relative_path in entries:
        return
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    exclude.write_text(existing + prefix + relative_path + "\n", encoding="utf-8")


def write_project_mcp_config(root: Path, *, python: str | None = None) -> Path:
    """Register this project's Cosmos MCP server in the project-scoped ``.mcp.json``.

    The server is launched with the interpreter that has Cosmos installed and is
    pinned to this project's world through ``COSMOS_GRAPH`` (plus the evidence and
    retrieval roots), so an agent opened in this project can never be served the
    Cosmos repository's world. Other servers already in the file are kept. Writing
    the same entry again changes nothing.
    """
    path = root / MCP_CONFIG_NAME
    if path.exists():
        try:
            config = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} is not valid JSON; repair or remove it, then run cosmos init again") from exc
        if not isinstance(config, dict):
            raise ValueError(f"{path} must contain a JSON object")
    else:
        config = {}
    servers = config.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError(f"'mcpServers' in {path} must be a JSON object")
    from tools.cosmos_mcp_registration import (
        NEXUS_SERVE_ARGS,
        NEXUS_SERVER_NAME,
        _is_nexus_server_entry,
        nexus_cli_path,
    )
    entry = {
        "command": python or sys.executable,
        "args": ["-m", "tools.cosmos_mcp_server"],
        "env": {
            "COSMOS_GRAPH": str(root / ".cosmos" / "graph.json"),
            "COSMOS_EVIDENCE_ROOT": str(root / ".cosmos" / "evidence"),
            "COSMOS_RETRIEVAL_ROOT": str(root),
        },
    }
    awg = nexus_cli_path(root)
    nexus_entry = {"type": "stdio", "command": "node", "args": [awg, *NEXUS_SERVE_ARGS]} if awg else None
    nexus_ok = (
        nexus_entry is None
        or servers.get(NEXUS_SERVER_NAME) == nexus_entry
        or (NEXUS_SERVER_NAME in servers and not _is_nexus_server_entry(servers[NEXUS_SERVER_NAME]))
    )
    if servers.get(MCP_SERVER_NAME) == entry and nexus_ok and path.exists():
        return path
    servers[MCP_SERVER_NAME] = entry
    if nexus_entry is not None and (
        NEXUS_SERVER_NAME not in servers or _is_nexus_server_entry(servers[NEXUS_SERVER_NAME])
    ):
        servers[NEXUS_SERVER_NAME] = nexus_entry
    config["mcpServers"] = servers
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return path


USER_SCOPE_FIX = "claude mcp remove cosmos -s user"


def user_scope_cosmos_server(home: Path | None = None) -> dict[str, Any] | None:
    """The user-scope "cosmos" MCP entry in ~/.claude.json, or None. Read-only.

    Claude Code gives a user-scope server precedence over a project's .mcp.json server
    of the same name, so a user-scope entry shadows this project's world. This only
    reads the file; removing the entry is the owner's decision (see USER_SCOPE_FIX).
    """
    path = (home or Path.home()) / ".claude.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if isinstance(servers, dict) and isinstance(servers.get(MCP_SERVER_NAME), dict):
        return servers[MCP_SERVER_NAME]
    return None


def project_scope_cosmos_server(root: Path | str) -> dict[str, Any] | None:
    """The project-scoped "cosmos" entry in .mcp.json, or None when the file has no Cosmos server."""
    path = _project_root(root) / MCP_CONFIG_NAME
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
    except (OSError, json.JSONDecodeError):
        return None
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    if isinstance(servers, dict) and isinstance(servers.get(MCP_SERVER_NAME), dict):
        return servers[MCP_SERVER_NAME]
    return None


def claude_shadow_status(root: Path | str, home: Path | None = None) -> dict[str, Any]:
    """Whether the user-scope Cosmos server actually replaces this project's intended world.

    A project .mcp.json without a Cosmos entry cannot be shadowed. A user entry pinned to this project's
    own graph serves the right world even when Claude Code prefers it, so it is not a conflict. An entry
    pinned elsewhere is always a conflict; an unpinned entry is one only when a real project Cosmos server
    loses precedence to it.
    """
    root = _project_root(root)
    shadow = user_scope_cosmos_server(home)
    project_server = project_scope_cosmos_server(root)
    shadow_env = shadow.get("env") if shadow is not None else None
    pinned_graph = shadow_env.get("COSMOS_GRAPH") if isinstance(shadow_env, dict) else None
    pinned_here = False
    pinned_elsewhere = False
    if isinstance(pinned_graph, str) and pinned_graph.strip():
        pinned = Path(pinned_graph)
        if not pinned.is_absolute():
            pinned = root / pinned
        pinned_here = pinned.resolve() == (root / ".cosmos" / "graph.json").resolve()
        pinned_elsewhere = not pinned_here
    shadows_project = shadow is not None and (pinned_elsewhere or (project_server is not None and not pinned_here))
    return {
        "project_mcp_config": (root / MCP_CONFIG_NAME).is_file(),
        "project_scope_cosmos_server": project_server is not None,
        "user_scope_cosmos_server_shadows_project": shadows_project,
        "warning": shadow_warning(pinned_elsewhere=pinned_elsewhere) if shadows_project else None,
    }


def shadow_warning(*, pinned_elsewhere: bool = False) -> str:
    if pinned_elsewhere:
        return (
            "WARNING: the user-scope 'cosmos' MCP server in ~/.claude.json is pinned by COSMOS_GRAPH "
            "to a different world, so Claude Code would serve that world here. "
            f"Remove the pin or the entry with: {USER_SCOPE_FIX}"
        )
    return (
        "WARNING: a user-scope 'cosmos' MCP server in ~/.claude.json takes precedence over this project's "
        ".mcp.json Cosmos server, so the project entry is not used. An unpinned user entry still serves this "
        "project's current world; remove it only if you need the project-level registration: "
        f"{USER_SCOPE_FIX}"
    )


def connect_claude_code(project_root: Path | str) -> dict[str, Any]:
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"Cosmos world manifest not found: {manifest_path}. Attach the project to Cosmos first."
        )

    pack = load_environment_pack(manifest_path)
    graph_path = str(pack.manifest["graph"])
    graph_file = (root / graph_path).resolve()
    if not graph_file.is_file():
        raise FileNotFoundError(f"Cosmos world graph not found: {graph_file}")

    projection = refresh_project_world(root)
    navigator_path = write_navigator_wrapper(root)
    mcp_config_path = write_project_mcp_config(root)

    from tools.cosmos_project_adapters import attach_adapter
    adapter_result = attach_adapter("claude-code", root)

    for relative in (
        CURRENT_RELATIVE,
        STATE_RELATIVE,
        NAVIGATOR_RELATIVE,
        MCP_CONFIG_NAME,  # absolute, machine-specific paths: local only, never committed by accident
    ):
        _exclude_local_file(root, relative)

    runtime_db = root / ".cosmos" / "runtime.sqlite3"
    shadow_status = claude_shadow_status(root)
    return {
        "connected": True,
        "project_root": str(root),
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "claude_memory": adapter_result["target_file"],
        "claude_memory_includes_brief": adapter_result["memory_includes_brief"],
        "claude_memory_brief_error": adapter_result["memory_brief_error"],
        "manifest": str(manifest_path),
        "graph": str(graph_file),
        "current_world": str(root / CURRENT_RELATIVE),
        "navigator": str(navigator_path),
        "project_mcp_config": str(mcp_config_path),
        "user_scope_cosmos_server_shadows_project": shadow_status["user_scope_cosmos_server_shadows_project"],
        "claude_shadow_warning": shadow_status["warning"],
        "current_task_ref": projection["current_task_ref"],
        "current_objective": projection["current_objective"],
        "projected_node_count": projection["node_count"],
        "projected_edge_count": projection["edge_count"],
        "runtime_database": str(runtime_db),
        "runtime_database_present": runtime_db.is_file(),
        "claude_settings_changed": False,
        "claude_permissions_changed": False,
        "claude_tools_changed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos-claude-door",
        description=(
            "Expose an existing Developer Cosmos world to Claude Code without changing "
            "Claude Code tools, permissions, model, or gateway configuration."
        ),
    )
    parser.add_argument("project_root", type=Path)
    args = parser.parse_args()

    result = connect_claude_code(args.project_root)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
