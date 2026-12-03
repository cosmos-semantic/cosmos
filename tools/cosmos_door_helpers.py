"""Helpers shared by the Claude Code doorway and the project adapter registry.

The doorway and the adapter registry each need to discover the project root,
talk to Git, and add the adapter's target file to `.git/info/exclude`. These
helpers used to live in `cosmos_claude_door.py`, but the registry now imports
from the doorway and the doorway wraps the registry, so a leaf module breaks
the import cycle without changing behavior.
"""

from __future__ import annotations

from tools import cosmos_proc as subprocess
from pathlib import Path

# W1.02: bounded git children in the shared door helper.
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
        raise ValueError("Cosmos door requires an existing Git repository") from exc


def _exclude_local_file(root: Path, relative_path: str) -> None:
    """Append `relative_path` to `.git/info/exclude` so it never gets committed."""
    exclude_path = root / ".git" / "info" / "exclude"
    if not exclude_path.is_file():
        return
    current = exclude_path.read_text(encoding="utf-8")
    needle = relative_path.replace("\\", "/")
    existing_lines = [line.strip() for line in current.splitlines()]
    if needle in existing_lines:
        return
    suffix = "" if current.endswith("\n") or not current else "\n"
    exclude_path.write_text(
        current + suffix + needle + "\n",
        encoding="utf-8",
    )
