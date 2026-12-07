"""Memory collisions (F-008 item 3, owner directive 2026-10-12).

Two PRs that both append to cosmos-memory.jsonl conflict with each other on the same lines. When a merge conflicts ONLY in
that file, the gate resolves it as an append-only union: every line of both sides, de-duplicated by the row's id (a line
without an id is de-duplicated by its text). It pushes the result to the PR branch as a merge of main, and the gate checks
the new head like any other. Any other conflict is reported and never resolved: the owner resolves it.

Feature PRs merge before the gate's own lessons PR (tools/cosmos_gate.py run_once), so the lessons PR is the one that
usually meets a conflict.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from tools import cosmos_proc as subprocess

MEMORY = "cosmos-memory.jsonl"


def _key(line: str) -> str:
    try:
        row = json.loads(line)
    except ValueError:
        return "line:" + line
    if isinstance(row, dict) and "id" in row:
        return "id:" + str(row["id"])
    return "line:" + line


def union_text(ours: str, theirs: str) -> str:
    """The append-only union: all lines of ``ours``, then the lines of ``theirs`` that are not already there. Nothing is
    edited. Correct only for the memory file, whose rows are appended and never rewritten."""
    seen: set[str] = set()
    out: list[str] = []
    for line in ours.splitlines() + theirs.splitlines():
        if not line.strip():
            continue
        key = _key(line)
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
    return "\n".join(out) + "\n"


def _git(args: list[str], cwd: Path, timeout: int = 600, check: bool = True) -> subprocess.CompletedProcess:
    from tools.cosmos_gate import GIT_ENV  # lazy: tools/cosmos_gate imports this module
    import os
    done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **GIT_ENV}, stdin=subprocess.DEVNULL)
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {done.stderr.strip()[:300]}")
    return done


def trial_merge(remote: str, branch: str, head_sha: str, main_sha: str) -> dict[str, Any]:
    """Merge main into the PR head in a temporary clone (nothing is pushed here).

    Returns {"state": "clean" | "already-current" | "memory-union" | "conflict", ...}. For "memory-union" the resolved merge
    commit is in ``merged``, unpushed; the caller pushes it with push_merge, so a refused push never leaves a half state."""
    work = Path(tempfile.mkdtemp(prefix="cosmos-union-"))
    keep = False  # the clone stays only for a memory union, which push_merge pushes and then removes
    try:
        m = work / "m"
        _git(["clone", "-q", remote, str(m)], work)
        _git(["checkout", "-q", "--detach", head_sha], m)
        if _git(["merge-base", "--is-ancestor", main_sha, head_sha], m, check=False).returncode == 0:
            return {"state": "already-current"}
        done = _git(["merge", "--no-ff", "--no-commit", "-q", main_sha], m, check=False)
        if done.returncode == 0:
            _git(["merge", "--abort"], m, check=False)
            return {"state": "clean"}
        files = [f for f in _git(["diff", "--name-only", "--diff-filter=U"], m).stdout.splitlines() if f]
        if files != [MEMORY]:
            _git(["merge", "--abort"], m, check=False)
            return {"state": "conflict", "files": files}
        ours = _git(["show", f":2:{MEMORY}"], m).stdout
        theirs = _git(["show", f":3:{MEMORY}"], m).stdout
        (m / MEMORY).write_text(union_text(ours, theirs), encoding="utf-8")
        _git(["add", MEMORY], m)
        _git(["commit", "-q", "--no-edit", "-m",
              f"cosmos gate: append-only union of {MEMORY} with {main_sha[:12]} (memory collision, F-008)"], m)
        merged = _git(["rev-parse", "HEAD"], m).stdout.strip()
        keep = True
        return {"state": "memory-union", "files": [MEMORY], "merged": merged, "clone": str(m), "work": str(work)}
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)


def push_merge(result: dict[str, Any], branch: str) -> str:
    """Push the trial merge's resolved commit to the PR branch, then remove its clone. Returns the new head SHA."""
    work = Path(result["work"])
    try:
        _git(["push", "-q", "origin", f"{result['merged']}:refs/heads/{branch}"], Path(result["clone"]), timeout=900)
        return str(result["merged"])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def discard(result: dict[str, Any]) -> None:
    """Remove a trial clone that will not be pushed."""
    if result.get("work"):
        shutil.rmtree(result["work"], ignore_errors=True)
