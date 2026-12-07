#!/usr/bin/env python3
"""Cosmos serving plane — live sessions run merged `main`, never a development branch (W0.5.18, decision D29).

Before this, every Claude Code / Codex session on the machine ran Cosmos hooks
and the Cosmos MCP server straight out of the development checkout, so whatever
branch happened to be checked out (including unreviewed work) served every
session, and a bad edit broke them all.

This tool keeps a **serving worktree** — a detached git worktree of the
repository pinned to ``origin/main`` — outside the development checkout
(default ``~/.cosmos/serving/main``) and points the live integrations at it:

* project hooks in ``<project>/.claude/settings.local.json``: SessionStart
  binding, Stop / SessionEnd lifecycle, and the guard (reinstalled from the
  serving copy);
* the Cosmos MCP server in Claude Code local scope for the project and user
  scope (``~/.claude.json``), and in Codex (``~/.codex/config.toml``).

Every configuration file is backed up before it is changed
(``~/.cosmos/serving/backups/<timestamp>/``).

``update`` fetches ``origin``; when ``origin/main`` moved it checks out the new
commit in the serving worktree, runs health checks (session brief renders
against the project; MCP server answers ``initialize`` and ``tools/list``) and
rolls back to the previous commit if any check fails. State is recorded in
``~/.cosmos/serving/state.json`` and every action in ``events.jsonl``.

CLI::

    python tools/cosmos_serving.py install --project <path> [--ref origin/main]
    python tools/cosmos_serving.py update  --project <path>
    python tools/cosmos_serving.py status
    python tools/cosmos_serving.py rollback --project <path>
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import cosmos_proc as subprocess  # noqa: E402
from tools import cosmos_background as bg  # noqa: E402

EVENT_SCHEMA = "cosmos.serving-event/1"
GIT_TIMEOUT = 120
HEALTH_TIMEOUT = 60
MCP_SERVER_NAME = "cosmos"


class ServingError(Exception):
    """Serving plane failure (the previous serving state is kept)."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def serving_home(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".cosmos" / "serving"


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ, MSYS_NO_PATHCONV="1", GIT_TERMINAL_PROMPT="0")
    completed = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT, env=env)
    if check and completed.returncode != 0:
        raise ServingError(f"git {' '.join(args)} failed: {(completed.stderr or completed.stdout).strip()[:500]}")
    return completed


def _record(home: Path | None, event: dict[str, Any]) -> None:
    path = serving_home(home) / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps({"schema": EVENT_SCHEMA, "at": _utc_now(), **event}, sort_keys=True) + "\n")


def load_state(home: Path | None = None) -> dict[str, Any]:
    path = serving_home(home) / "state.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_state(home: Path | None, state: dict[str, Any]) -> None:
    path = serving_home(home) / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- worktree


def ensure_worktree(project: Path, worktree: Path, commit: str) -> None:
    """Create the detached serving worktree or move it to ``commit`` (never touches the project checkout)."""
    if (worktree / ".git").exists():
        status = _git(worktree, "status", "--porcelain", "--untracked-files=no").stdout.strip()
        if status:
            raise ServingError(f"serving worktree {worktree} has local modifications; refusing to overwrite:\n{status[:500]}")
        _git(worktree, "checkout", "--detach", "--quiet", commit)
        return
    if worktree.exists() and any(worktree.iterdir()):
        raise ServingError(f"{worktree} exists and is not a git worktree; refusing to overwrite")
    worktree.parent.mkdir(parents=True, exist_ok=True)
    _git(project, "worktree", "add", "--detach", str(worktree), commit)


def resolve_commit(project: Path, ref: str, fetch: bool) -> str:
    if fetch:
        _git(project, "fetch", "--quiet", "origin")
    return _git(project, "rev-parse", "--verify", f"{ref}^{{commit}}").stdout.strip()


# --------------------------------------------------------------------------- health


def health_check(worktree: Path, project: Path) -> dict[str, Any]:
    """The serving copy must render a session binding for the project and serve MCP."""
    results: dict[str, Any] = {}
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    env["PYTHONIOENCODING"] = "utf-8"
    brief = worktree / "tools" / "cosmos_session_start.py"
    if brief.is_file():
        completed = subprocess.run([sys.executable, str(brief), "brief", "--root", str(project)], capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=HEALTH_TIMEOUT, env=env, cwd=str(project))
        ok = completed.returncode == 0 and "Cosmos session binding" in completed.stdout
        results["session_brief"] = {"ok": ok, "detail": (completed.stderr or completed.stdout)[-400:] if not ok else "rendered"}
    else:
        results["session_brief"] = {"ok": False, "detail": "tools/cosmos_session_start.py missing in serving copy"}
    server = worktree / "tools" / "cosmos_mcp_server.py"
    requests = "\n".join(json.dumps(r) for r in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                                                                        "clientInfo": {"name": "cosmos-serving-health", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )) + "\n"
    try:
        completed = subprocess.run([sys.executable, str(server)], input=requests, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=HEALTH_TIMEOUT, env=env, cwd=str(project))
        responses = {}
        for line in completed.stdout.splitlines():
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and "id" in message:
                responses[message["id"]] = message
        tools = ((responses.get(2) or {}).get("result") or {}).get("tools") or []
        ok = "result" in (responses.get(1) or {}) and len(tools) > 0
        results["mcp_server"] = {"ok": ok, "tools": len(tools), "detail": "" if ok else (completed.stderr or completed.stdout)[-400:]}
    except subprocess.TimeoutExpired:
        results["mcp_server"] = {"ok": False, "tools": 0, "detail": "MCP server did not answer within timeout"}
    results["ok"] = all(v.get("ok") for k, v in results.items() if isinstance(v, dict))
    return results


# --------------------------------------------------------------------------- configuration


def _backup(home: Path | None, files: list[Path], stamp: str) -> Path:
    target = serving_home(home) / "backups" / stamp
    target.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for index, path in enumerate(files):
        if path.is_file():
            copy = target / f"{index:02d}-{path.name}"
            shutil.copy2(path, copy)
            manifest[str(path)] = copy.name
        else:
            manifest[str(path)] = None
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return target


def _mcp_entry(worktree: Path, project: Path) -> dict[str, Any]:
    return {"command": sys.executable, "args": [str(worktree / "tools" / "cosmos_mcp_server.py")], "cwd": str(project)}


def _project_key(projects: dict[str, Any], project: Path) -> str:
    wanted = str(project.resolve()).replace("\\", "/").rstrip("/").lower()
    for key in projects:
        if key.replace("\\", "/").rstrip("/").lower() == wanted:
            return key
    return str(project.resolve()).replace("\\", "/")


def configure_claude(claude_json: Path, worktree: Path, project: Path) -> None:
    data = json.loads(claude_json.read_text(encoding="utf-8")) if claude_json.is_file() else {}
    entry = _mcp_entry(worktree, project)
    data.setdefault("mcpServers", {})[MCP_SERVER_NAME] = entry
    projects = data.setdefault("projects", {})
    key = _project_key(projects, project)
    projects.setdefault(key, {}).setdefault("mcpServers", {})[MCP_SERVER_NAME] = entry
    tmp = claude_json.with_name(claude_json.name + ".cosmos-tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, claude_json)


def configure_codex(config_toml: Path, worktree: Path) -> bool:
    if not config_toml.is_file():
        return False
    text = config_toml.read_text(encoding="utf-8")
    block = re.search(r"^\[mcp_servers\.cosmos\]\s*\n(?:(?!\[).*\n?)*", text, re.MULTILINE)
    python = sys.executable.replace("\\", "\\\\")
    script = str(worktree / "tools" / "cosmos_mcp_server.py").replace("\\", "\\\\")
    replacement = f'[mcp_servers.cosmos]\nargs = ["{script}"]\ncommand = "{python}"\n\n'
    text = text[:block.start()] + replacement + text[block.end():] if block else text.rstrip("\n") + "\n\n" + replacement
    config_toml.write_text(text, encoding="utf-8")
    return True


def install_hooks(worktree: Path, project: Path) -> dict[str, Any]:
    """Run the serving copy's own installers so hook commands point at serving paths."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    done = {}
    for script, args in (("cosmos_session_start.py", ["install", str(project)]),
                         ("cosmos_session_lifecycle.py", ["install", str(project)]),
                         ("cosmos_guard.py", ["install", str(project)])):
        path = worktree / "tools" / script
        if not path.is_file():
            done[script] = "missing in serving copy"
            continue
        completed = subprocess.run([sys.executable, str(path), *args], capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=HEALTH_TIMEOUT, env=env, cwd=str(project))
        if completed.returncode != 0:
            raise ServingError(f"{script} install failed: {(completed.stderr or completed.stdout)[-400:]}")
        done[script] = "installed"
    return done


# --------------------------------------------------------------------------- commands


def install(project: Path, *, ref: str = "origin/main", fetch: bool = True, home: Path | None = None,
            claude_json: Path | None = None, codex_toml: Path | None = None) -> dict[str, Any]:
    project = project.resolve()
    home_dir = home or Path.home()
    worktree = serving_home(home) / "main"
    claude_json = claude_json or home_dir / ".claude.json"
    codex_toml = codex_toml or home_dir / ".codex" / "config.toml"
    previous = load_state(home)
    commit = resolve_commit(project, ref, fetch)
    ensure_worktree(project, worktree, commit)
    health = health_check(worktree, project)
    if not health["ok"]:
        if previous.get("commit"):
            ensure_worktree(project, worktree, previous["commit"])
        _record(home, {"action": "install", "result": "health-failed", "commit": commit, "health": health})
        raise ServingError(f"serving copy at {commit[:12]} failed health checks; nothing was repointed: {json.dumps(health)[:600]}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    settings = project / ".claude" / "settings.local.json"
    backup = _backup(home, [claude_json, codex_toml, settings], stamp)
    hooks = install_hooks(worktree, project)
    configure_claude(claude_json, worktree, project)
    codex = configure_codex(codex_toml, worktree)
    state = {"commit": commit, "previous_commit": previous.get("commit"), "ref": ref, "worktree": str(worktree),
             "project": str(project), "installed_at": _utc_now(), "health": health, "backup": str(backup),
             "hooks": hooks, "codex_configured": codex}
    _save_state(home, state)
    _record(home, {"action": "install", "result": "ok", "commit": commit, "backup": str(backup)})
    return state


def update(project: Path, *, ref: str = "origin/main", fetch: bool = True, home: Path | None = None) -> dict[str, Any]:
    project = project.resolve()
    state = load_state(home)
    if not state.get("commit"):
        raise ServingError("serving plane is not installed; run install first")
    worktree = Path(state["worktree"])
    commit = resolve_commit(project, ref, fetch)
    if commit == state["commit"]:
        return {"updated": False, "commit": commit}
    ensure_worktree(project, worktree, commit)
    health = health_check(worktree, project)
    if not health["ok"]:
        ensure_worktree(project, worktree, state["commit"])
        _record(home, {"action": "update", "result": "rolled-back", "attempted": commit, "kept": state["commit"], "health": health})
        return {"updated": False, "rolled_back": True, "attempted": commit, "commit": state["commit"], "health": health}
    install_hooks(worktree, project)  # hook commands are path-stable; reinstall refreshes the guard's hash-pinned copy
    state.update({"previous_commit": state["commit"], "commit": commit, "updated_at": _utc_now(), "health": health})
    _save_state(home, state)
    _record(home, {"action": "update", "result": "ok", "commit": commit, "previous": state["previous_commit"]})
    return {"updated": True, "commit": commit, "previous_commit": state["previous_commit"]}


def rollback(project: Path, *, home: Path | None = None) -> dict[str, Any]:
    state = load_state(home)
    if not state.get("previous_commit"):
        raise ServingError("no previous serving commit recorded")
    worktree = Path(state["worktree"])
    ensure_worktree(project.resolve(), worktree, state["previous_commit"])
    state["commit"], state["previous_commit"] = state["previous_commit"], state["commit"]
    state["rolled_back_at"] = _utc_now()
    _save_state(home, state)
    _record(home, {"action": "rollback", "result": "ok", "commit": state["commit"]})
    return state


def main(argv: list[str] | None = None) -> int:
    # W3.04: the serving update is launched detached by SessionStart; contain
    # its whole subtree (git fetch/health/rollback children included).
    bg.enforce_containment()
    parser = argparse.ArgumentParser(description="Cosmos serving plane (D29)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("install", "update", "rollback"):
        p = sub.add_parser(name)
        p.add_argument("--project", required=True)
        if name != "rollback":
            p.add_argument("--ref", default="origin/main")
            p.add_argument("--no-fetch", action="store_true")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    try:
        if args.command == "install":
            result = install(Path(args.project), ref=args.ref, fetch=not args.no_fetch)
        elif args.command == "update":
            result = update(Path(args.project), ref=args.ref, fetch=not args.no_fetch)
        elif args.command == "rollback":
            result = rollback(Path(args.project))
        else:
            result = load_state() or {"installed": False}
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (ServingError, subprocess.TimeoutExpired, OSError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
