from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

from tools.cosmos_developer_world import (
    CURRENT_RELATIVE,
    STATE_RELATIVE,
    refresh_project_world,
)
from tools.reference_environment_harness import load_environment_pack


START_MARKER = "<!-- COSMOS-CLAUDE-DOOR:START -->"
END_MARKER = "<!-- COSMOS-CLAUDE-DOOR:END -->"
MANIFEST_NAME = "cosmos.environment.json"
LOCAL_MEMORY_NAME = "CLAUDE.local.md"
NAVIGATOR_RELATIVE = ".cosmos/cosmos-world.ps1"


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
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

powershell -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} current
powershell -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} neighborhood <cosmos-ref> --hops 2
powershell -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} follow <cosmos-ref>
powershell -NoProfile -ExecutionPolicy Bypass -File {NAVIGATOR_RELATIVE} search <terms>

The navigator refreshes the generic Developer Cosmos projection before answering. The full graph remains at {graph_path}. Claude Code permissions, tools, model, and gateway are unchanged.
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


def _write_navigator_wrapper(root: Path) -> Path:
    cosmos_root = Path(__file__).resolve().parents[1]
    escaped = str(cosmos_root).replace("'", "''")
    path = root / NAVIGATOR_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        (
            "param(\n"
            "  [Parameter(ValueFromRemainingArguments=$true)]\n"
            "  [string[]]$CosmosArgs\n"
            ")\n"
            "$ErrorActionPreference = 'Stop'\n"
            "$projectRoot = Split-Path -Parent $PSScriptRoot\n"
            f"$cosmosRoot = '{escaped}'\n"
            "$exitCode = 0\n"
            "Push-Location $cosmosRoot\n"
            "try {\n"
            "  & py -3.12 -m tools.cosmos_developer_world $projectRoot @CosmosArgs\n"
            "  $exitCode = $LASTEXITCODE\n"
            "} finally {\n"
            "  Pop-Location\n"
            "}\n"
            "exit $exitCode\n"
        ),
        encoding="utf-8",
    )
    return path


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
    navigator_path = _write_navigator_wrapper(root)

    memory_path = root / LOCAL_MEMORY_NAME
    _update_local_memory(
        memory_path,
        _managed_block(pack.environment_id, graph_path),
    )
    for relative in (
        LOCAL_MEMORY_NAME,
        CURRENT_RELATIVE,
        STATE_RELATIVE,
        NAVIGATOR_RELATIVE,
    ):
        _exclude_local_file(root, relative)

    runtime_db = root / ".cosmos" / "runtime.sqlite3"
    return {
        "connected": True,
        "project_root": str(root),
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "claude_memory": str(memory_path),
        "manifest": str(manifest_path),
        "graph": str(graph_file),
        "current_world": str(root / CURRENT_RELATIVE),
        "navigator": str(navigator_path),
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
