"""Cosmos does not install git hooks into user projects.

Earlier versions of ``cosmos init`` wrote blocking hooks into ``.githooks/`` and set the
project's ``core.hooksPath`` to it. The commit-msg hook then rejected commits without a
``Work-Unit:`` trailer, and the pre-commit hook ran paused certification checks. Binding does
not depend on hooks (the world is read at call time), so Cosmos installs none.

``retire_cosmos_hooks`` cleans up after earlier versions. It removes only files whose
header carries the ``# cosmos-managed:`` marker, leaves every other file in ``.githooks/``
alone, and unsets the local ``core.hooksPath`` only when it is ``.githooks`` and no
non-Cosmos hook remains in that directory (so a user's own hooks keep working).
"""
from __future__ import annotations

from tools import cosmos_proc as subprocess
from pathlib import Path
from typing import Any

MARKER = "# cosmos-managed:"
HOOK_DIRECTORY = ".githooks"
GIT_TIMEOUT = 60
# The names Cosmos ever wrote (the templates in tools/cosmos15_operator.py).
KNOWN_HOOK_NAMES = ("pre-commit", "pre-push", "commit-msg", "post-commit", "post-checkout", "post-merge")


def is_cosmos_managed(path: Path) -> bool:
    try:
        head = path.read_text(encoding="utf-8", errors="replace").splitlines()[:6]
    except OSError:
        return False
    return any(line.strip().startswith(MARKER) for line in head)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL,
    )


def local_hooks_path(root: Path) -> str | None:
    completed = _git(root, "config", "--local", "--get", "core.hooksPath")
    value = completed.stdout.strip() if completed.returncode == 0 else ""
    return value or None


def _committed_hook_files(root: Path) -> set[str]:
    """Hook files this project commits (``.githooks/<name>`` as git spells it)."""
    completed = _git(root, "ls-files", "--", HOOK_DIRECTORY)
    return {line.strip() for line in completed.stdout.splitlines() if line.strip()} if completed.returncode == 0 else set()


def retire_cosmos_hooks(root: Path | str) -> dict[str, Any]:
    """Delete the hook files earlier Cosmos versions wrote. Never commits: a hook that the project
    tracks is reported as ``deleted_committed`` so the owner can commit the deletion."""
    root = Path(root)
    directory = root / HOOK_DIRECTORY
    removed: list[str] = []
    kept: list[str] = []
    committed = _committed_hook_files(root) if directory.is_dir() else set()
    if directory.is_dir():
        for path in sorted(directory.iterdir()):
            if not path.is_file():
                kept.append(path.name)
            elif is_cosmos_managed(path):
                path.unlink()
                removed.append(path.name)
            else:
                kept.append(path.name)
        if not any(directory.iterdir()):
            directory.rmdir()
    deleted_committed = [name for name in removed if f"{HOOK_DIRECTORY}/{name}" in committed]

    remaining_user_hooks = directory.is_dir() and any(directory.iterdir())
    hooks_path = local_hooks_path(root)
    unset = False
    if hooks_path == HOOK_DIRECTORY and not remaining_user_hooks:
        _git(root, "config", "--local", "--unset", "core.hooksPath")
        unset = True
    return {
        "removed": removed,
        "deleted_committed": deleted_committed,
        "kept_user_files": kept,
        "hooks_path_before": hooks_path,
        "hooks_path_unset": unset,
        "hooks_path_now": local_hooks_path(root),
    }


def cosmos_hooks_installed(root: Path | str) -> list[str]:
    directory = Path(root) / HOOK_DIRECTORY
    if not directory.is_dir():
        return []
    return [p.name for p in sorted(directory.iterdir()) if p.is_file() and is_cosmos_managed(p)]
