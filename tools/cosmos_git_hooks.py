"""core.hooksPath that silently disables the repository's hooks (F-020: the commit and push guard needs git to run them).

git runs hooks from core.hooksPath when it is set, and not from the repository's own hooks folder. A value of "false", or a
folder that does not exist, means no repository hook ever runs: the guard is installed and never fires. This module finds such
a setting in the scopes git reads, and unsets it in the scope where it is set. Nothing else is changed. `cosmos setup` and
`cosmos self-repair` call it, so the fix is made by Cosmos, not by hand.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from tools import cosmos_proc as proc

SETTING = "core.hooksPath"


def _config(args: list[str], cwd: Optional[Path]) -> Optional[str]:
    done = proc.run(["git", "config", *args, "--get", SETTING], capture_output=True, text=True, timeout=30,
                    cwd=str(cwd) if cwd else None)
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def broken(repo: Optional[Path] = None) -> list[dict[str, Any]]:
    """Each scope whose core.hooksPath disables the hooks: {scope, value, why}. Empty when the hooks can run."""
    found: list[dict[str, Any]] = []
    scopes = [("global", ["--global"], None)]
    if repo is not None:
        scopes += [("local", ["--local"], repo), ("worktree", ["--worktree"], repo)]
    for scope, args, cwd in scopes:
        value = _config(args, cwd)
        if value is None:
            continue
        if value.lower() == "false":
            found.append({"scope": scope, "value": value, "why": "false: git runs no hooks from this setting"})
            continue
        folder = Path(value) if Path(value).is_absolute() else ((cwd or Path(".")) / value)
        if not folder.is_dir():
            found.append({"scope": scope, "value": value, "why": "the folder does not exist: git runs no hooks"})
    return found


def ensure(repo: Optional[Path] = None) -> dict[str, Any]:
    """Unsets each broken core.hooksPath. Returns what was found and fixed, and what remains (so a failure is reported)."""
    problems = broken(repo)
    fixed, remaining = [], []
    for problem in problems:
        args = {"global": ["--global"], "local": ["--local"], "worktree": ["--worktree"]}[problem["scope"]]
        cwd = repo if problem["scope"] != "global" else None
        done = proc.run(["git", "config", *args, "--unset", SETTING], capture_output=True, text=True, timeout=30,
                        cwd=str(cwd) if cwd else None)
        (fixed if done.returncode == 0 else remaining).append(problem)
    if not problems:
        return {"status": "ok", "detail": "core.hooksPath does not disable the hooks"}
    if remaining:
        return {"status": "failed", "fixed": fixed, "remaining": remaining,
                "detail": "could not unset core.hooksPath in: " + ", ".join(p["scope"] for p in remaining)}
    return {"status": "repaired", "fixed": fixed,
            "detail": "unset core.hooksPath (" + "; ".join(f"{p['scope']}={p['value']}: {p['why']}" for p in fixed) + ")"}
