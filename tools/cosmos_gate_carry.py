"""Approval follows content (F-008 item 2, owner directive 2026-10-12; reconstruction per the reviewer, 2026-10-12).

The owner approves a PR's head SHA A. A later head B carries that approval when B is A plus merges of main, and every
merge is EXACTLY what git computes for its parents:

* A is an ancestor of B, and every commit in A..B that is not main's own is a merge of main: one parent is the PR side
  (A or an earlier commit of the same range), the other is an ancestor of main;
* for each such merge M, the gate recomputes the merge of its two parents with ``git merge-tree --write-tree``. When the
  only conflict is cosmos-memory.jsonl, the append-only union (tools/cosmos_gate_union.py) is applied to that file, the way
  the gate applies it. The recomputed tree must equal M's tree exactly.

A position change, an edit, or any other difference from the recomputed merge voids the carry-over, and the reason says
which merge differs. Nothing is stored: the check is recomputed from git each time, so a later plain commit (or a rewrite)
is never covered. The result names what was carried over, so the evidence shows it. Pure over a git clone.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Optional

from tools import cosmos_gate_union as union
from tools import cosmos_proc as subprocess

MEMORY = union.MEMORY
STAGE_LINE = re.compile(r"^\d{6} [0-9a-f]{40,64} [123]\t(.+)$")  # merge-tree's conflicted-file lines


def _git(cache: Path, args: list[str], env: Optional[dict[str, str]] = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cache), *args], capture_output=True, text=True, timeout=300,
                          env=env or os.environ.copy())


def _out(cache: Path, args: list[str], env: Optional[dict[str, str]] = None) -> str:
    done = _git(cache, args, env)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {done.stderr.strip()[:200]}")
    return done.stdout


def is_ancestor(cache: Path, ancestor: str, descendant: str) -> bool:
    return _git(cache, ["merge-base", "--is-ancestor", ancestor, descendant]).returncode == 0


def recompute(cache: Path, ours: str, theirs: str) -> tuple[str, list[str]]:
    """git's own merge of two commits: (tree, conflicted paths). The tree is written even when there are conflicts."""
    done = _git(cache, ["merge-tree", "--write-tree", "--no-messages", ours, theirs])
    if done.returncode not in (0, 1):
        raise RuntimeError(f"git merge-tree failed: {done.stderr.strip()[:200]}")
    lines = done.stdout.splitlines()
    tree = lines[0].strip()
    conflicts = sorted({match.group(1) for line in lines[1:] if (match := STAGE_LINE.match(line))})
    return tree, conflicts


def _blob_text(cache: Path, commit: str, path: str) -> str:
    done = _git(cache, ["show", f"{commit}:{path}"])
    return done.stdout if done.returncode == 0 else ""


def _union_tree(cache: Path, tree: str, ours: str, theirs: str) -> str:
    """The tree git's merge gave, with cosmos-memory.jsonl replaced by the append-only union of both sides: exactly what
    the gate's trial merge commits (tools/cosmos_gate_union.trial_merge)."""
    work = Path(tempfile.mkdtemp(prefix="cosmos-carry-"))
    try:
        blob_file = work / "union.jsonl"
        blob_file.write_bytes(union.union_text(_blob_text(cache, ours, MEMORY),
                                               _blob_text(cache, theirs, MEMORY)).encode("utf-8"))
        blob = _out(cache, ["hash-object", "-w", str(blob_file)]).strip()
        index = work / "index"
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        _out(cache, ["read-tree", tree], env)
        _out(cache, ["update-index", "--add", "--cacheinfo", f"100644,{blob},{MEMORY}"], env)
        return _out(cache, ["write-tree"], env).strip()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def approval_for(cache: Path, approved_sha: Optional[str], head: str, main: str) -> tuple[bool, dict[str, Any]]:
    """Whether the owner's approval of ``approved_sha`` covers ``head``, and the evidence (the carry-over, or the reason it
    does not carry). The caller has fetched ``head`` and ``main`` into ``cache``."""
    if not approved_sha:
        return False, {"carried": False, "reason": "no owner approval for this PR"}
    if approved_sha == head:
        return True, {"carried": False, "approved_sha": approved_sha}
    if not is_ancestor(cache, approved_sha, head):
        return False, {"carried": False, "approved_sha": approved_sha,
                       "reason": f"the approved SHA {approved_sha[:12]} is not in this head's history (a rewrite or a "
                                 "force push voids the approval)"}

    def refuse(reason: str) -> tuple[bool, dict[str, Any]]:
        return False, {"carried": False, "approved_sha": approved_sha, "reason": reason}

    # the PR's own commits and its merges of main: not main's commits, which are reachable from main
    rows = _out(cache, ["rev-list", "--parents", "--reverse", f"{approved_sha}..{head}", f"^{main}"]).splitlines()
    in_range: set[str] = set()
    merged_main: list[str] = []
    for row in rows:
        sha, *parents = row.split()
        pr_side = [p for p in parents if p == approved_sha or p in in_range]
        main_side = [p for p in parents if p not in pr_side]
        if len(parents) != 2 or len(pr_side) != 1 or len(main_side) != 1 or not is_ancestor(cache, main_side[0], main):
            return refuse(f"commit {sha[:12]} is not a merge of main into the approved change: only a merge of main "
                          "carries an approval over")
        tree, conflicts = recompute(cache, pr_side[0], main_side[0])
        if conflicts and conflicts != [MEMORY]:
            return refuse(f"the merge of main at {sha[:12]} conflicts in {', '.join(conflicts)}: only a memory-file "
                          "conflict carries an approval over")
        if conflicts:
            tree = _union_tree(cache, tree, pr_side[0], main_side[0])
        actual = _out(cache, ["rev-parse", f"{sha}^{{tree}}"]).strip()
        if tree != actual:
            return refuse(f"merge {sha[:12]} is not the merge git computes for its parents: its tree differs (an edit, "
                          "a moved line, or a change beyond main's)")
        in_range.add(sha)
        merged_main.append(main_side[0][:12])
    return True, {"carried": True, "approved_sha": approved_sha, "merged_main": merged_main,
                  "basis": "each merge is exactly the merge git computes for its parents (a memory-only conflict is "
                           "resolved as the append-only union, as the gate does)"}
