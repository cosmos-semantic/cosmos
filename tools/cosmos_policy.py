"""X-162: one per-repository merge policy that every agent can see and the Guard enforces.

A repository states how work may reach a protected branch in ``.cosmos/policy.json``:

* ``manual``  -- the historical behaviour: verify with ``cosmos packet verify`` and merge only after
  verification passes or the owner approves.  This is the default when no policy file exists, so a
  project Cosmos has never configured is never unexpectedly locked down.
* ``pr_only`` -- push a feature branch and open/update a pull request; the agent must not merge.
* ``gate``    -- push a feature branch and submit/wait for the automated merge gate; the agent must
  not merge.

The Guard rule ``G-MERGE-01`` reads this store on every shell command and refuses a direct
``gh pr merge``, a ``git push`` aimed at a protected branch, or a ``git merge`` on a protected branch
when the mode is ``pr_only`` or ``gate``.

This module is pure stdlib and never raises on a missing or unreadable file: a policy read failure
degrades to the safe historical default (``manual``), never to a surprise block.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "cosmos.repo-policy/1"
POLICY_RELATIVE = Path(".cosmos") / "policy.json"
VALID_MERGE_POLICIES = ("manual", "pr_only", "gate")
DEFAULT_MERGE_POLICY = "manual"
DEFAULT_PROTECTED_BRANCHES = ("main", "master")

_DIRECTIVES = {
    "manual": "Merge policy: manual - run cosmos packet verify; merge only after verification passes "
              "or the owner approves.",
    "pr_only": "Merge policy: pr_only - push your branch and open/update a pull request; do NOT merge "
               "to main yourself.",
    "gate": "Merge policy: gate - run local tests, push your PR, and submit/wait for the automated "
            "merge gate; do NOT merge manually.",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_policy() -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "merge_policy": DEFAULT_MERGE_POLICY,
        "protected_branches": list(DEFAULT_PROTECTED_BRANCHES),
        "updated_at": None,
    }


def _normalise(data: Any) -> dict[str, Any]:
    """A valid policy from arbitrary JSON, falling back field by field (never raising)."""
    if not isinstance(data, dict):
        return _default_policy()
    if data.get("schema") not in (None, SCHEMA):
        return _default_policy()
    mode = data.get("merge_policy")
    if mode not in VALID_MERGE_POLICIES:
        mode = DEFAULT_MERGE_POLICY
    raw_branches = data.get("protected_branches")
    branches: list[str] = []
    if isinstance(raw_branches, list):
        for branch in raw_branches:
            if isinstance(branch, str) and branch.strip() and branch.strip() not in branches:
                branches.append(branch.strip())
    if not branches:
        branches = list(DEFAULT_PROTECTED_BRANCHES)
    updated_at = data.get("updated_at")
    if not isinstance(updated_at, str) or not updated_at.strip():
        updated_at = None
    return {"schema": SCHEMA, "merge_policy": mode, "protected_branches": branches,
            "updated_at": updated_at}


def read_repo_policy(project_root: Path | str | None) -> dict[str, Any]:
    """The repository's policy, or the safe ``manual`` defaults when it has none or it is unreadable."""
    if project_root is None:
        return _default_policy()
    path = Path(project_root) / POLICY_RELATIVE
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return _default_policy()
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return _default_policy()
    return _normalise(data)


def write_repo_policy(project_root: Path | str, merge_policy: str,
                      protected_branches: Iterable[str] | None = None) -> dict[str, Any]:
    """Write ``.cosmos/policy.json`` atomically and return the stored policy.

    ``protected_branches=None`` keeps the branches already configured (or the defaults when the file
    is absent); pass a list to replace them.
    """
    if merge_policy not in VALID_MERGE_POLICIES:
        raise ValueError(f"merge_policy must be one of {', '.join(VALID_MERGE_POLICIES)} (got {merge_policy!r})")
    root = Path(project_root)
    current = read_repo_policy(root)
    branches = list(current["protected_branches"]) if protected_branches is None else list(protected_branches)
    policy = _normalise({
        "schema": SCHEMA,
        "merge_policy": merge_policy,
        "protected_branches": branches,
        "updated_at": _utc_now(),
    })
    path = root / POLICY_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=str(path.parent),
                                         prefix=".policy-", suffix=".tmp", delete=False)
    tmp_name = handle.name
    try:
        with handle:
            handle.write(json.dumps(policy, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return policy


def merge_policy_directive(policy: dict[str, Any] | None) -> str:
    """One plain-English line an agent can follow without interpreting a policy file."""
    mode = (policy or {}).get("merge_policy")
    return _DIRECTIVES.get(mode, _DIRECTIVES[DEFAULT_MERGE_POLICY])


def find_repo_policy_root(start: Path | str | None) -> Path | None:
    """The nearest directory at or above ``start`` that holds ``.cosmos/policy.json``.

    Used by the Guard, which is handed a command's working directory (often a
    subdirectory of the repository) rather than a bound project root. Returns
    ``None`` when no policy file exists anywhere above the path.
    """
    if start is None:
        return None
    path = Path(start)
    try:
        if path.is_file():
            path = path.parent
        path = path.resolve()
    except OSError:
        return None
    for candidate in [path, *path.parents]:
        if (candidate / POLICY_RELATIVE).is_file():
            return candidate
    return None
