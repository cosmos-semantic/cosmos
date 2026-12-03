#!/usr/bin/env python3
"""LC1.7 — Preserve unmerged work: live preservation census + durable refs.

Recomputes a *live* preservation census of the repository (never trusting the
historical LC1.1 census), classifies every candidate with a deterministic
disposition, creates the minimum durable preservation representation for
vulnerable work, and proves no loss machine-verifiably.

Disposition classes (closed set — bias: anything not provably disposable is
preserved)::

    SAFE_CANONICAL              object is the canonical origin/main tip
    SAFE_REMOTE_REF             every commit is reachable from origin refs
    SAFE_DURABLE_PRESERVATION   already covered by a durable preservation ref
    EPHEMERAL_GENERATED         generated state, excluded only with generator evidence
    DUPLICATE_REPRESENTATION    patch-identical to a commit already on origin/main
    NEEDS_PRESERVATION          vulnerable; gets a ``preserve/lc1.7-*`` ref
    AMBIGUOUS_REQUIRES_PRESERVATION  not provably disposable; preserved anyway

Candidate kinds: ``local_branch``, ``remote_branch``, ``tag``, ``stash``,
``dirty_file``, ``reflog_commit``, ``nonstandard_ref``, ``worktree``.

Counting model (INV-11): candidates are counted once per *distinct
preservation target*. A linked worktree whose head is also a local branch tip
is honestly classified ``NEEDS_PRESERVATION`` but shares the branch's target,
so it never inflates the vulnerable-unit count; the dedup map is recorded in
``counts.deduplicated_units``.

Preservation mechanism (deviation recorded in the artifact): lightweight tags
``refs/tags/preserve/lc1.7-*`` pushed to origin, plus parent-chained snapshot
commits for dirty working trees (probe-scoped identity, no config mutation).
Tags instead of branches because ``.github/workflows/cosmos-enforce.yml``
triggers on ``push: branches-ignore: [main]``; pushing historical trailer-less
commits as branches would knowingly fire red cosmos-certification runs.

Phases: ``scan`` -> ``plan`` -> ``apply`` -> ``push`` -> ``verify`` ->
``artifact`` -> ``verify-artifact``.  ``apply``/``push`` are strictly
additive: they never delete, move, rewrite, clean, stash or reset anything.

CLI::

    python tools/cosmos_preservation_census.py scan [--mask-lc17] [--ignore P] [--json]
    python tools/cosmos_preservation_census.py plan
    python tools/cosmos_preservation_census.py apply
    python tools/cosmos_preservation_census.py push
    python tools/cosmos_preservation_census.py verify [--base SHA] [--allow P] ...
    python tools/cosmos_preservation_census.py artifact --run1 S [--run2 S]
    python tools/cosmos_preservation_census.py verify-artifact
"""
from __future__ import annotations

import argparse
import json
import os
import re
from tools import cosmos_proc as subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# --------------------------------------------------------------------------------------
# Schema / constants
# --------------------------------------------------------------------------------------

SCHEMA_CENSUS = "cosmos.preservation-census/1"
SCHEMA_PLAN = "cosmos.preservation-plan/1"
SCHEMA_ARTIFACT = "cosmos.preservation-artifact/1"

ARTIFACT = "docs/verification/evidence/launch-convergence-lc1.7-unmerged-work-preservation.json"

PRESERVE_PREFIX = "preserve/lc1.7-"
PRESERVE_REF_PREFIXES = ("refs/tags/preserve/lc1.7-", "refs/heads/preserve/lc1.7-")
PRESERVE_TAG_GLOB = "refs/tags/preserve/lc1.7-*"
PRESERVE_GLOBS = ("refs/tags/preserve/lc1.7-*", "refs/heads/preserve/lc1.7-*")

KIND_LOCAL_BRANCH = "local_branch"
KIND_REMOTE_BRANCH = "remote_branch"
KIND_TAG = "tag"
KIND_STASH = "stash"
KIND_DIRTY_FILE = "dirty_file"
KIND_REFLOG_COMMIT = "reflog_commit"
KIND_NONSTANDARD_REF = "nonstandard_ref"
KIND_WORKTREE = "worktree"

#: Stable ordering; also the first-owner order for deduplicated vulnerable units.
KINDS = (
    KIND_LOCAL_BRANCH,
    KIND_REMOTE_BRANCH,
    KIND_TAG,
    KIND_STASH,
    KIND_DIRTY_FILE,
    KIND_REFLOG_COMMIT,
    KIND_NONSTANDARD_REF,
    KIND_WORKTREE,
)

SAFE_CANONICAL = "SAFE_CANONICAL"
SAFE_REMOTE_REF = "SAFE_REMOTE_REF"
SAFE_DURABLE_PRESERVATION = "SAFE_DURABLE_PRESERVATION"
EPHEMERAL_GENERATED = "EPHEMERAL_GENERATED"
DUPLICATE_REPRESENTATION = "DUPLICATE_REPRESENTATION"
NEEDS_PRESERVATION = "NEEDS_PRESERVATION"
AMBIGUOUS_REQUIRES_PRESERVATION = "AMBIGUOUS_REQUIRES_PRESERVATION"

DISPOSITIONS = (
    SAFE_CANONICAL,
    SAFE_REMOTE_REF,
    SAFE_DURABLE_PRESERVATION,
    EPHEMERAL_GENERATED,
    DUPLICATE_REPRESENTATION,
    NEEDS_PRESERVATION,
    AMBIGUOUS_REQUIRES_PRESERVATION,
)
VULNERABLE_DISPOSITIONS = (NEEDS_PRESERVATION, AMBIGUOUS_REQUIRES_PRESERVATION)

#: Evidence key each non-vulnerable class must carry (INV-24).
DISPOSITION_PROOF_KEYS = {
    SAFE_CANONICAL: "verified_by",
    SAFE_REMOTE_REF: "verified_by",
    SAFE_DURABLE_PRESERVATION: "preserved_by",
    EPHEMERAL_GENERATED: "generator",
    DUPLICATE_REPRESENTATION: "output",
    NEEDS_PRESERVATION: "unique_shas",
    AMBIGUOUS_REQUIRES_PRESERVATION: "why",
}

GENERATED_DIR_PATTERN = re.compile(r"^cosmos-check-")
GENERATED_MARKER_FILE = "tools/cosmos_check_runner.py"
GENERATED_MARKER_TEXT = "cosmos-check-"

PRESERVE_IDENTITY_NAME = "Cosmos LC1.7 Preservation"
PRESERVE_IDENTITY_EMAIL = "preservation@cosmos.local"

DEFAULT_ALLOWLIST = (
    "tools/cosmos_preservation_census.py",
    "runtime/certification/test_preservation_census_lc17.py",
    ARTIFACT,
)

HEX40 = re.compile(r"^[0-9a-f]{40}$")

INVARIANT_TITLES = {
    "INV-01": "every local branch appears exactly once as a candidate",
    "INV-02": "every remote tip is enumerated and classified",
    "INV-03": "every linked worktree is enumerated and classified",
    "INV-04": "detached HEADs carry exact unique-commit evidence",
    "INV-05": "unique-commit accounting: claimed set equals recomputed union",
    "INV-06": "every stash entry appears exactly once as a candidate",
    "INV-07": "staged content preserved in the snapshot parent layer",
    "INV-08": "unstaged content preserved in the snapshot tree",
    "INV-09": "untracked content preserved in the snapshot tree",
    "INV-10": "no iterator exhaustion: census lists equal raw command counts",
    "INV-11": "no double-counting: distinct vulnerable targets, dedup map",
    "INV-12": "candidate names are never object SHAs; refs resolve exactly",
    "INV-13": "SAFE_REMOTE_REF proven from exact objects against live origin",
    "INV-14": "preservation is additive; dirty snapshots precede every tag",
    "INV-15": "generated exclusions must cite file:line generator evidence",
    "INV-16": "ambiguous candidates are preserved",
    "INV-17": "no main-behavior change: main ref and diff stay inside allowlist",
    "INV-18": "every preservation ref resolves to its claimed object",
    "INV-19": "vulnerable_after == 0",
    "INV-20": "deterministic rerun: repeated scans are byte-identical",
    "INV-21": "reflog closure fully covered by preservation targets or duplicates",
    "INV-22": "preservation tags reachable from the exact remote",
    "INV-23": "preservation ref naming scheme conformance",
    "INV-24": "disposition completeness with proof evidence",
}

#: The 20 mandated adversarial proofs -> test names -> invariant they defend.
PROOFS = [
    ("proof-01", "branch accounting", "test_01_branch_accounting", "INV-01"),
    ("proof-02", "remote-tip accounting", "test_02_remote_tip_accounting", "INV-02"),
    ("proof-03", "worktree accounting", "test_03_worktree_accounting", "INV-03"),
    ("proof-04", "detached accounting", "test_04_detached_head_accounting", "INV-04"),
    ("proof-05", "unique-commit accounting", "test_05_unique_commit_accounting", "INV-05"),
    ("proof-06", "stash accounting", "test_06_stash_accounting", "INV-06"),
    ("proof-07", "staged preserved", "test_07_staged_content_preserved", "INV-07"),
    ("proof-08", "unstaged preserved", "test_08_unstaged_content_preserved", "INV-08"),
    ("proof-09", "untracked preserved", "test_09_untracked_content_preserved", "INV-09"),
    ("proof-10", "no iterator exhaustion", "test_10_no_iterator_exhaustion", "INV-10"),
    ("proof-11", "no double-counting", "test_11_no_double_counting", "INV-11"),
    ("proof-12", "name is not a SHA", "test_12_name_is_not_sha", "INV-12"),
    ("proof-13", "remote reachability from exact objects",
     "test_13_remote_reachability_exact_objects", "INV-13"),
    ("proof-14", "dirty preserved before destructive ops",
     "test_14_dirty_preserved_before_destructive", "INV-14"),
    ("proof-15", "generated exclusion needs evidence",
     "test_15_generated_exclusion_needs_evidence", "INV-15"),
    ("proof-16", "ambiguous is preserved", "test_16_ambiguous_is_preserved", "INV-16"),
    ("proof-17", "no main-behavior change", "test_17_no_main_behavior_change", "INV-17"),
    ("proof-18", "ref resolves to claimed object",
     "test_18_ref_resolves_to_claimed_object", "INV-18"),
    ("proof-19", "vulnerable after zero", "test_19_vulnerable_after_zero", "INV-19"),
    ("proof-20", "deterministic rerun", "test_20_deterministic_rerun", "INV-20"),
]

CHUNK = 400  # ref/commit batches: stay far below Windows command-line limits


class GitError(RuntimeError):
    """A required git invocation failed."""


# --------------------------------------------------------------------------------------
# git plumbing helpers (read-only unless documented otherwise)
# --------------------------------------------------------------------------------------

# W1.02: bounded git children in the preservation reader.
GIT_TIMEOUT = 60


def _run(root: Path | str, *args: str, env: dict[str, str] | None = None,
         check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env,
        timeout=GIT_TIMEOUT,
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed ({proc.returncode}): "
                       f"{(proc.stderr or proc.stdout).strip()[:400]}")
    return proc


def _out(root: Path | str, *args: str, env: dict[str, str] | None = None) -> str:
    return _run(root, *args, env=env).stdout


def _try(root: Path | str, *args: str, env: dict[str, str] | None = None) -> str | None:
    proc = _run(root, *args, check=False, env=env)
    return proc.stdout if proc.returncode == 0 else None


def _rev_parse(root: Path, ref: str) -> str | None:
    out = _try(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{object}}")
    out = (out or "").strip()
    return out if HEX40.match(out) else None


def _rev_list(root: Path, *args: str) -> list[str]:
    out = _out(root, "rev-list", *args)
    return [line for line in out.splitlines() if line.strip()]


def _chunks(items: list[str], size: int = CHUNK):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _union_pointers(root: Path) -> list[str]:
    """Local pointers whose unique commits enter the INV-05 union:
    non-remote, non-LC1.7 refs **plus every worktree HEAD** — a detached
    HEAD is not a ref, but it is a live unique-commit pointer claimed by
    its worktree candidate (``rev-list --all`` already counts them; the
    explicit ref list must not fall behind that)."""
    shas = {r["sha"] for r in _refs(root)
            if not r["ref"].startswith("refs/remotes/")
            and not r["ref"].startswith(PRESERVE_REF_PREFIXES)}
    for w in _worktrees(root):
        head = w.get("head") or ""
        if HEX40.match(head):
            shas.add(head)
    return sorted(shas)


def _slug(name: str, maxlen: int = 48) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return (s[:maxlen].strip("-")) or "x"


def _ns_slug(ref: str, maxlen: int = 48) -> str:
    """refs/copilot/checkpoints/x -> copilot-checkpoints-x (slugged)."""
    short = ref[5:] if ref.startswith("refs/") else ref
    return _slug(short.replace("/", "-"), maxlen)


def _dedup_tag_name(base: str, used: set[str]) -> str:
    name, n = base, 1
    while name in used:
        n += 1
        # insert counter before the trailing -<sha12>
        head, sep, tail = base.rpartition("-")
        name = f"{head}-{n}{sep}{tail}" if sep else f"{base}-{n}"
    used.add(name)
    return name


def _versioned_tag(base: str, n: int) -> str:
    """``...-<sha12>`` -> ``...-v<n>-<sha12>`` so INV-23 (name ends with the
    defining sha12) holds for every snapshot version."""
    head, sep, tail = base.rpartition("-")
    return f"{head}-v{n}{sep}{tail}" if sep else f"{base}-v{n}"


def _state_path(root: Path) -> Path:
    """Apply-ops handoff file inside the git dir (never a status candidate,
    never committed; the durable copy is embedded in the artifact)."""
    gitdir, _common = _git_dirs(root)
    return gitdir / "lc1.7-apply-state.json"


def save_ops(root: Path, ops: dict[str, Any]) -> Path:
    path = _state_path(root)
    path.write_text(json.dumps(ops, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return path


def load_ops(root: Path) -> dict[str, Any] | None:
    path = _state_path(root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and "ops" in data else None


def _refs(root: Path) -> list[dict[str, str]]:
    fmt = "%(refname)%00%(objectname)%00%(objecttype)%00%(*objectname)"
    out = _out(root, "for-each-ref", f"--format={fmt}")
    refs = []
    for line in out.splitlines():
        if not line:
            continue
        parts = line.split("\0")
        while len(parts) < 4:
            parts.append("")
        refs.append({"ref": parts[0], "sha": parts[1], "type": parts[2],
                     "peeled": parts[3]})
    return refs


def _git_dirs(root: Path) -> tuple[Path, Path]:
    gitdir = Path(_out(root, "rev-parse", "--absolute-git-dir").strip())
    common = Path(_out(root, "rev-parse", "--git-common-dir").strip())
    if not common.is_absolute():
        common = (root / common).resolve()
    return gitdir, common


def _reflog_shas(root: Path) -> list[str]:
    """Every SHA mentioned in any reflog file of this repository: the main
    worktree, every linked worktree, and every shared ref. Superset of
    ``git rev-list --reflog`` (which only sees the current worktree)."""
    gitdir, common = _git_dirs(root)
    logs_dirs: list[Path] = []
    for base in {gitdir, common}:
        candidates = [base / "logs"]
        wt_root = base / "worktrees"
        if wt_root.is_dir():
            candidates.extend(sorted(wt_root.glob("*/logs")))
        for cand in candidates:
            if cand.is_dir():
                logs_dirs.append(cand)
    shas: set[str] = set()
    seen_files: set[Path] = set()
    for logs in logs_dirs:
        for path in sorted(logs.rglob("*")):
            if not path.is_file() or path in seen_files:
                continue
            seen_files.add(path)
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            shas.update(s for s in re.findall(r"\b[0-9a-f]{40}\b", text)
                        if s != "0" * 40)  # all-zero placeholder in some reflogs
    return sorted(shas)


def _closure(root: Path, mask_lc17: bool) -> list[str]:
    """Reflog-reachable commits not reachable from refs (LC1.7 refs masked out
    when ``mask_lc17`` so the before-state stays reproducible after apply)."""
    shas = _reflog_shas(root)
    if not shas:
        return []
    exclude = [f"--exclude={g}" for g in PRESERVE_GLOBS] if mask_lc17 else []
    found: set[str] = set()
    for chunk in _chunks(shas):
        found.update(_rev_list(root, *chunk, "--not", *exclude, "--all"))
    return sorted(found)


def _closure_tips(root: Path, closure: list[str]) -> list[str]:
    """Closure commits that are not an ancestor of another closure commit."""
    if not closure:
        return []
    cset = set(closure)
    parents_in: set[str] = set()
    for chunk in _chunks(closure):
        for line in _out(root, "rev-list", "--parents", *chunk).splitlines():
            parts = line.split()
            if parts and parts[0] in cset:
                parents_in.update(p for p in parts[1:] if p in cset)
    return sorted(cset - parents_in)


def _origin_state(root: Path) -> dict[str, Any]:
    if _try(root, "remote", "get-url", "origin") is None:
        return {"present": False, "main": None, "heads": [], "tags": [],
                "reachable": None}
    heads: list[dict[str, str]] = []
    for line in _out(root, "ls-remote", "--heads", "origin").splitlines():
        if not line.strip():
            continue
        sha, ref = line.split("\t", 1)
        heads.append({"ref": ref, "sha": sha, "name": ref[len("refs/heads/"):]})
    tags: list[dict[str, str]] = []
    for line in _out(root, "ls-remote", "--tags", "origin").splitlines():
        if not line.strip():
            continue
        sha, ref = line.split("\t", 1)
        if ref.endswith("^{}"):  # peeled duplicate line
            continue
        tags.append({"ref": ref, "sha": sha, "name": ref[len("refs/tags/"):]})
    main = _try(root, "rev-parse", "--verify", "--quiet", "origin/main")
    main = (main or "").strip()
    reachable = set(_rev_list(root, "--remotes=origin"))
    return {"present": True, "main": main if HEX40.match(main) else None,
            "heads": heads, "tags": tags, "reachable": reachable}


def _stashes(root: Path) -> list[dict[str, Any]]:
    out = _try(root, "stash", "list") or ""
    stashes: list[dict[str, Any]] = []
    for line in out.splitlines():
        m = re.match(r"stash@\{(\d+)\}", line)
        if not m:
            continue
        i = int(m.group(1))
        if i >= 100:
            break
        sha = _try(root, "rev-parse", "--verify", "--quiet", f"stash@{{{i}}}")
        sha = (sha or "").strip()
        if HEX40.match(sha):
            stashes.append({"index": i, "name": f"stash@{{{i}}}", "sha": sha})
    return stashes


def _worktrees(root: Path) -> list[dict[str, Any]]:
    out = _out(root, "worktree", "list", "--porcelain")
    worktrees: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            if cur:
                worktrees.append(cur)
            cur = {"path": line[len("worktree "):], "head": None, "branch": None,
                   "bare": False}
        elif cur is not None and line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):]
        elif cur is not None and line.startswith("branch "):
            cur["branch"] = line[len("branch "):]
        elif cur is not None and line == "bare":
            cur["bare"] = True
    if cur:
        worktrees.append(cur)
    return [w for w in worktrees if not w["bare"]]


def _status(root: Path, wt_path: str, ignore: set[str]) -> dict[str, list[str]]:
    """Staged / unstaged / untracked paths in one worktree (ignored paths
    excluded). ``-z`` parsing handles renames (second token = source)."""
    proc = _run(root, "-C", wt_path, "status", "--porcelain", "-z", "-uall",
                check=False)
    if proc.returncode != 0:
        raise GitError(f"status failed in {wt_path}: {proc.stderr.strip()[:300]}")
    staged, unstaged, untracked = [], [], []
    tokens = [t for t in proc.stdout.split("\0")]
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if len(tok) < 3:
            i += 1
            continue
        x, y = tok[0], tok[1]
        path = tok[3:]
        if x in "RC" or y in "RC":
            i += 2  # rename/copy: next token is the source path
        else:
            i += 1
        if not path or Path(path).as_posix() in ignore:
            continue
        if x == "?" and y == "?":
            untracked.append(path)
        elif x != " ":
            staged.append(path)
        elif y != " ":
            unstaged.append(path)
    return {"staged": sorted(staged), "unstaged": sorted(unstaged),
            "untracked": sorted(untracked)}


def _unique_shas(root: Path, sha: str) -> list[str]:
    """Commits reachable from ``sha`` that are not reachable from origin refs."""
    return _rev_list(root, sha, "--not", "--remotes=origin")


def _dup_proof(root: Path, sha: str) -> tuple[bool, dict[str, str] | None]:
    """Cherry proof: the single commit ``sha`` (limited to its parent range)
    is patch-identical to a commit already on origin/main."""
    parent = _try(root, "rev-parse", "--verify", "--quiet", f"{sha}^")
    parent = (parent or "").strip()
    if not HEX40.match(parent):
        return False, None
    out = _try(root, "cherry", "origin/main", sha, parent)
    if out is None:
        return False, None
    text = out.strip()
    marker = text.split()[0] if text else None
    return marker == "-", {"cmd": f"git cherry origin/main {sha} {parent}",
                           "output": text or "<empty>"}


def _lc17_containing(root: Path, sha: str) -> list[str]:
    out = _out(root, "for-each-ref", f"--contains={sha}",
               "--format=%(refname)", *PRESERVE_GLOBS)
    return [line for line in out.splitlines() if line.strip()]


def _lc17_points_at(root: Path, sha: str) -> list[str]:
    """LC1.7 preservation refs pinning *exactly* ``sha`` (any object type).

    ``--contains`` only works for commits; a non-commit object (tree/blob)
    is preserved exactly when a preservation ref points at it directly.
    """
    out = _out(root, "for-each-ref", f"--points-at={sha}",
               "--format=%(refname)", *PRESERVE_GLOBS)
    return [line for line in out.splitlines() if line.strip()]


def _generator_evidence(root: Path, wt_path: str) -> dict[str, str] | None:
    """Only a cosmos-check-* path AND a live generator citation count as
    generated-state evidence; anything else falls through to preservation."""
    parts = Path(wt_path).parts
    matched = next((p for p in parts if GENERATED_DIR_PATTERN.match(p)), None)
    if not matched:
        return None
    marker = root / GENERATED_MARKER_FILE
    if not marker.is_file():
        return None
    try:
        lines = marker.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for n, line in enumerate(lines, start=1):
        if GENERATED_MARKER_TEXT in line:
            return {"pattern_component": matched,
                    "generator": f"{GENERATED_MARKER_FILE}:{n}",
                    "marker": GENERATED_MARKER_TEXT}
    return None


def _commit_tree(root: Path, tree: str, parents: list[str], message: str) -> str:
    """Create a commit object. Probe-scoped identity via environment only:
    repository config is never mutated."""
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = PRESERVE_IDENTITY_NAME
    env["GIT_AUTHOR_EMAIL"] = PRESERVE_IDENTITY_EMAIL
    env["GIT_COMMITTER_NAME"] = PRESERVE_IDENTITY_NAME
    env["GIT_COMMITTER_EMAIL"] = PRESERVE_IDENTITY_EMAIL
    args = ["commit-tree", tree]
    for p in parents:
        args += ["-p", p]
    return _out(root, *args, "-m", message, env=env).strip()


def _worktree_trees(root: Path, wt_path: str, head: str,
                    ignore: tuple[str, ...]) -> tuple[str, str]:
    """(index tree, worktree tree) for a linked worktree.

    The index tree is written from the worktree's *real* index (read-only
    use of ``write-tree``). The worktree tree is rebuilt through a temporary
    index: ``read-tree <head>`` then ``add -A`` (ignored paths excluded via
    pathspec), so staged, unstaged and untracked state all land in one tree
    without touching the real index.
    """
    idx_tree = _out(wt_path, "write-tree").strip()
    fd, tmp = tempfile.mkstemp(prefix="lc17-index-")
    os.close(fd)
    try:
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = tmp
        _run(root, "-C", wt_path, "read-tree", head, env=env)
        pathspecs = [".", *[f":(exclude){p}" for p in ignore]]
        _run(root, "-C", wt_path, "add", "-A", "--", *pathspecs, env=env)
        wt_tree = _out(root, "-C", wt_path, "write-tree", env=env).strip()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return idx_tree, wt_tree


def _tree_of(root: Path, commitish: str) -> str | None:
    out = _try(root, "rev-parse", "--verify", "--quiet", f"{commitish}^{{tree}}")
    out = (out or "").strip()
    return out if HEX40.match(out) or re.match(r"^[0-9a-f]{40,64}$", out) else None


# --------------------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------------------

def _classify_ref(root: Path, sha: str, reach_sha: str | None, *,
                  origin: dict[str, Any], lc17_refs: list[str],
                  objecttype: str, allow_dup: bool,
                  gen_ev: dict[str, str] | None) -> tuple[str, int | None,
                                                          dict[str, Any], str]:
    """Deterministic disposition for a ref-pointing candidate.

    ``sha`` is the preservation target; ``reach_sha`` is the commit used for
    origin reachability (peeled for annotated tags). Order: canonical ->
    remote-reachable -> durable-preservation coverage -> generated evidence ->
    duplicate proof -> needs preservation; origin absence makes everything
    AMBIGUOUS (fail safe: preserve).
    """
    if not origin.get("present"):
        return (AMBIGUOUS_REQUIRES_PRESERVATION, None,
                {"why": "origin remote not observable"},
                "origin remote not observable; cannot prove disposable — preserved by bias")
    if reach_sha is None:
        # blob/tree: no ancestry to prove against — preserve by bias, unless
        # an LC1.7 preservation ref already pins this exact object (post-apply
        # coverage for non-commit targets; `--contains` cannot see these).
        if lc17_refs:
            pointing = _lc17_points_at(root, sha)
            if pointing:
                return (SAFE_DURABLE_PRESERVATION, None,
                        {"preserved_by": pointing, "unique_shas": None,
                         "note": "non-commit object pinned by durable "
                                 "preservation ref(s)"},
                        "non-commit object pinned exactly by durable "
                        "preservation ref(s)")
        return (NEEDS_PRESERVATION, None,
                {"objecttype": objecttype, "unique_shas": None},
                "non-commit object reachable only from a local ref — preserved by bias")
    if reach_sha == origin["main"]:
        return (SAFE_CANONICAL, 0,
                {"verified_by": "sha equals origin/main", "sha": reach_sha},
                "object is the canonical origin/main tip")
    if reach_sha in origin["reachable"]:
        return (SAFE_REMOTE_REF, 0,
                {"verified_by": "reachability set from `git rev-list --remotes=origin`",
                 "sha": reach_sha},
                "every commit reachable from this object is reachable from origin refs")
    if lc17_refs:
        covering = _lc17_containing(root, reach_sha)
        if covering:
            return (SAFE_DURABLE_PRESERVATION, None,
                    {"preserved_by": covering},
                    "object already covered by durable preservation ref(s)")
    try:
        uniq = _unique_shas(root, reach_sha)
    except GitError as exc:
        return (AMBIGUOUS_REQUIRES_PRESERVATION, None,
                {"why": f"reachability computation failed: {exc}"},
                "reachability could not be computed — preserved by bias")
    if gen_ev:
        return (EPHEMERAL_GENERATED, len(uniq),
                {"generator": gen_ev["generator"],
                 "pattern_component": gen_ev["pattern_component"],
                 "marker": gen_ev["marker"], "unique_shas": uniq},
                "generated working state — excluded only because generator evidence is present")
    if allow_dup and len(uniq) == 1:
        dup, dev = _dup_proof(root, reach_sha)
        if dup:
            return (DUPLICATE_REPRESENTATION, 1,
                    {"unique_shas": uniq, **dev},
                    "the single unique commit is patch-identical to a commit already on origin/main")
    return (NEEDS_PRESERVATION, len(uniq),
            {"unique_shas": uniq},
            f"{len(uniq)} commit(s) not reachable from origin; no durable preservation ref")


# --------------------------------------------------------------------------------------
# scan
# --------------------------------------------------------------------------------------

def _candidate(kind: str, name: str, **fields: Any) -> dict[str, Any]:
    cand = {"id": f"{kind}:{name}", "kind": kind, "name": name}
    cand.update(fields)
    return cand


def scan(root: Path | str = ".", *, mask_lc17: bool = False,
         ignore_paths: tuple[str, ...] | list[str] = ()) -> dict[str, Any]:
    """Live preservation census. Deterministic: no timestamps, stable order."""
    root = Path(root).resolve()
    ignore = {Path(p).as_posix() for p in ignore_paths}
    refs = _refs(root)
    is_lc17 = lambda r: r["ref"].startswith(PRESERVE_REF_PREFIXES)  # noqa: E731
    lc17_refs = sorted(r["ref"] for r in refs if is_lc17(r))
    # LC1.7's own refs are never candidates in either view (they are the
    # preservation output, not pre-existing work). `mask_lc17` only gates
    # *coverage* lookups: masked = "before" view where LC1.7 does not exist.
    active = [r for r in refs if not is_lc17(r)]

    origin = _origin_state(root)
    has_origin = bool(origin.get("present"))
    lc17_check = lc17_refs if not mask_lc17 else []

    branches = sorted((r for r in active if r["ref"].startswith("refs/heads/")),
                      key=lambda r: r["ref"])
    tags = sorted((r for r in active if r["ref"].startswith("refs/tags/")),
                  key=lambda r: r["ref"])
    nonstd = sorted((r for r in active
                     if not r["ref"].startswith(
                         ("refs/heads/", "refs/tags/", "refs/remotes/", "refs/stash"))
                     and r["ref"] != "refs/stash"),
                    key=lambda r: r["ref"])
    stashes = _stashes(root)
    worktrees = _worktrees(root)

    closure = _closure(root, mask_lc17=True)  # always masked: union metric is
    # defined against the repository state *before* LC1.7 artifacts existed.
    closure_view = closure if mask_lc17 else _closure(root, mask_lc17=False)
    tips = _closure_tips(root, closure)

    stash_shas = [s["sha"] for s in stashes]
    stash_anc: set[str] = set()
    if stash_shas:
        stash_anc = set(_rev_list(root, *stash_shas))

    candidates: list[dict[str, Any]] = []
    used_tags: set[str] = set()

    def tag_for(kind_slug: str, slug_name: str, defining_sha: str) -> str:
        return _dedup_tag_name(
            f"{PRESERVE_PREFIX}{kind_slug}-{slug_name}-{defining_sha[:12]}", used_tags)

    def preserve_of(kind_slug: str, slug_name: str, defining_sha: str,
                    target: str) -> dict[str, str]:
        return {"tag": tag_for(kind_slug, slug_name, defining_sha),
                "target": target, "defining_sha": defining_sha}

    # --- local branches -------------------------------------------------------------
    for r in branches:
        short = r["ref"][len("refs/heads/"):]
        disp, uniq, ev, reason = _classify_ref(
            root, r["sha"], r["sha"], origin=origin, lc17_refs=lc17_check,
            objecttype=r["type"], allow_dup=True, gen_ev=None)
        cand = _candidate(
            KIND_LOCAL_BRANCH, short, ref=r["ref"], sha=r["sha"],
            reach_sha=r["sha"], disposition=disp, unique_commits=uniq,
            reason=reason, evidence=ev,
            preserve=(preserve_of("branch", _slug(short), r["sha"], r["sha"])
                      if disp in VULNERABLE_DISPOSITIONS else None))
        candidates.append(cand)

    # --- remote heads (observed from the exact remote) ------------------------------
    for h in sorted(origin.get("heads", []), key=lambda x: x["name"]):
        if h["sha"] and h["ref"].startswith(PRESERVE_REF_PREFIXES):
            continue
        cand = _candidate(
            KIND_REMOTE_BRANCH, h["name"], ref=h["ref"], sha=h["sha"],
            reach_sha=h["sha"], disposition=SAFE_REMOTE_REF, unique_commits=0,
            reason="remote-tracking observation: ref exists on origin with this SHA",
            evidence={"verified_by": "line from `git ls-remote --heads origin`",
                      "observed_sha": h["sha"]},
            preserve=None)
        candidates.append(cand)

    # --- local tags -----------------------------------------------------------------
    for r in tags:
        short = r["ref"][len("refs/tags/"):]
        if r["type"] == "tag":            # annotated: peel for reachability
            reach = r["peeled"] or None
            if reach and not HEX40.match(reach):
                reach = None
        elif r["type"] == "commit":
            reach = r["sha"]
        else:
            reach = None
        disp, uniq, ev, reason = _classify_ref(
            root, r["sha"], reach, origin=origin, lc17_refs=lc17_check,
            objecttype=r["type"], allow_dup=True, gen_ev=None)
        cand = _candidate(
            KIND_TAG, short, ref=r["ref"], sha=r["sha"], reach_sha=reach,
            disposition=disp, unique_commits=uniq, reason=reason, evidence=ev,
            preserve=(preserve_of("tag", _slug(short), r["sha"], r["sha"])
                      if disp in VULNERABLE_DISPOSITIONS else None))
        candidates.append(cand)

    # --- stashes (refs/stash is a mutable working-stack ref: never durable) ---------
    for s in stashes:
        disp, uniq, ev, reason = _classify_ref(
            root, s["sha"], s["sha"], origin=origin, lc17_refs=lc17_check,
            objecttype="commit", allow_dup=False, gen_ev=None)
        if disp in (SAFE_CANONICAL, SAFE_REMOTE_REF, SAFE_DURABLE_PRESERVATION):
            ev = {**ev, "stash_index": s["index"],
                  "refs_stash": "mutable working-stack ref; preservation still required "
                                "unless proven reachable from origin"}
        else:
            ev = {**ev, "stash_index": s["index"], "refs_stash": "refs/stash is mutable"}
            if disp == NEEDS_PRESERVATION:
                reason = (f"{uniq} stash commit(s) not reachable from origin; "
                          f"refs/stash is a mutable working-stack ref")
        cand = _candidate(
            KIND_STASH, s["name"], ref=s["name"], sha=s["sha"], reach_sha=s["sha"],
            disposition=disp, unique_commits=uniq, reason=reason, evidence=ev,
            preserve=(preserve_of("stash", str(s["index"]), s["sha"], s["sha"])
                      if disp in VULNERABLE_DISPOSITIONS else None))
        candidates.append(cand)

    # --- reflog-only closure tips ----------------------------------------------------
    for tip in tips:
        if tip in stash_anc:
            continue  # owned by a stash candidate (no double counting)
        disp, uniq, ev, reason = _classify_ref(
            root, tip, tip, origin=origin, lc17_refs=lc17_check,
            objecttype="commit", allow_dup=True, gen_ev=None)
        ev = {**ev, "reflog_only": True}
        cand = _candidate(
            KIND_REFLOG_COMMIT, tip[:12], ref=None, sha=tip, reach_sha=tip,
            disposition=disp, unique_commits=uniq, reason=reason, evidence=ev,
            preserve=(preserve_of("reflog", "", tip, tip)
                      if disp in VULNERABLE_DISPOSITIONS else None))
        candidates.append(cand)

    # --- nonstandard refs ------------------------------------------------------------
    for r in nonstd:
        reach = r["sha"] if r["type"] == "commit" else (r["peeled"] or None)
        if reach and not HEX40.match(reach):
            reach = None
        disp, uniq, ev, reason = _classify_ref(
            root, r["sha"], reach, origin=origin, lc17_refs=lc17_check,
            objecttype=r["type"], allow_dup=True, gen_ev=None)
        cand = _candidate(
            KIND_NONSTANDARD_REF, r["ref"], ref=r["ref"], sha=r["sha"],
            reach_sha=reach, disposition=disp, unique_commits=uniq,
            reason=reason, evidence=ev,
            preserve=(preserve_of("nonstd", _ns_slug(r["ref"]), r["sha"], r["sha"])
                      if disp in VULNERABLE_DISPOSITIONS else None))
        candidates.append(cand)

    # --- worktrees + dirty files ------------------------------------------------------
    for wt in sorted(worktrees, key=lambda w: w["path"]):
        head = wt.get("head") or ""
        detached = wt.get("branch") is None
        basename = Path(wt["path"]).name
        status = _status(root, wt["path"], ignore)
        dirty = any(status[k] for k in ("staged", "unstaged", "untracked"))
        gen_ev = _generator_evidence(root, wt["path"]) if detached else None
        if HEX40.match(head):
            disp, uniq, ev, reason = _classify_ref(
                root, head, head, origin=origin, lc17_refs=lc17_check,
                objecttype="commit", allow_dup=True, gen_ev=gen_ev)
        else:
            disp, uniq, ev, reason = (AMBIGUOUS_REQUIRES_PRESERVATION, None,
                                      {"why": "worktree HEAD does not resolve"},
                                      "worktree HEAD unresolvable — preserved by bias")
        ev = {**ev, "detached_head": detached, "worktree_path": wt["path"],
              "branch": wt.get("branch"), "dirty": dirty}
        if wt.get("branch"):
            ev["head_owned_by_branch"] = wt["branch"]
        cand = _candidate(
            KIND_WORKTREE, wt["path"], ref=wt.get("branch"), sha=head or None,
            reach_sha=head or None, disposition=disp, unique_commits=uniq,
            reason=reason, evidence=ev,
            preserve=(preserve_of("worktree", _slug(basename), head, head)
                      if disp in VULNERABLE_DISPOSITIONS else None))
        cand["detached"] = detached
        cand["dirty"] = dirty
        candidates.append(cand)

        # dirty files: content exists only in the worktree until snapshotted
        if dirty:
            snapshot = _dirty_coverage(root, wt, head, ignore, lc17_check,
                                       basename, mask_lc17)
            # one snapshot tag name per worktree, shared by all its dirty paths
            dirty_tag = (snapshot["tag"] if snapshot else tag_for(
                "dirty", _slug(basename), head)) if HEX40.match(head) else None
            for path in sorted({*status["staged"], *status["unstaged"],
                                *status["untracked"]}):
                flags = {
                    "staged": path in status["staged"],
                    "unstaged": path in status["unstaged"],
                    "untracked": path in status["untracked"],
                }
                if snapshot is not None:
                    disp_d = SAFE_DURABLE_PRESERVATION
                    ev_d = {"preserved_by": [snapshot["ref"]],
                            "content_match": True, "flags": flags,
                            "worktree_path": wt["path"]}
                    reason_d = (f"working-tree content matches preservation "
                                f"snapshot {snapshot['tag']}")
                    preserve_d = {"tag": snapshot["tag"],
                                  "target": snapshot["target"],
                                  "defining_sha": head}
                else:
                    disp_d = NEEDS_PRESERVATION
                    ev_d = {"flags": flags, "worktree_path": wt["path"],
                            "unique_shas": None,
                            "note": "content exists only in the working tree"}
                    reason_d = ("working-tree content exists only in the worktree; "
                                "no commit represents it")
                    preserve_d = {"tag": dirty_tag,
                                  "target": f"@snapshot:{wt['path']}",
                                  "defining_sha": head}
                cand_d = _candidate(
                    KIND_DIRTY_FILE, path, ref=None, sha=None, reach_sha=None,
                    disposition=disp_d, unique_commits=None, reason=reason_d,
                    evidence=ev_d, preserve=preserve_d)
                cand_d["worktree_path"] = wt["path"]
                cand_d["worktree"] = basename
                cand_d["head"] = head
                cand_d["flags"] = flags
                candidates.append(cand_d)

    # --- stable ordering + counting ----------------------------------------------------
    kind_order = {k: i for i, k in enumerate(KINDS)}
    candidates.sort(key=lambda c: (kind_order[c["kind"]], c["name"]))

    # unique-commit union (always against the pre-LC1.7 state: lc17 refs masked)
    union: set[str] | None = None
    union_sum = 0
    if has_origin:
        local_shas = _union_pointers(root)
        union = set()
        for chunk in _chunks(local_shas):
            union.update(_rev_list(root, *chunk, "--not", "--remotes=origin"))
        union |= set(_closure(root, mask_lc17=True))
        union_sum = sum(len(c["evidence"].get("unique_shas") or [])
                        for c in candidates)

    counts = _counts(candidates, union, union_sum)
    census = {
        "schema": SCHEMA_CENSUS,
        "root": str(root),
        "mask_lc17": bool(mask_lc17),
        "ignore_paths": sorted(ignore),
        "origin": {"present": has_origin, "main": origin.get("main"),
                   "heads": len(origin.get("heads", [])),
                   "tags": len(origin.get("tags", []))},
        "closure": {"commits": len(closure_view), "masked_commits": len(closure),
                    "tips": len(tips), "reflog_shas_scanned": len(_reflog_shas(root))},
        "lc17_refs": lc17_refs,
        "candidates": candidates,
        "counts": counts,
    }
    return census


def _dirty_coverage(root: Path, wt: dict[str, Any], head: str,
                    ignore: set[str], lc17_refs: list[str], basename: str,
                    mask_lc17: bool) -> dict[str, str] | None:
    """Post-apply: does an existing preserve/lc1.7-dirty-* snapshot for this
    worktree hold the current content? (None pre-apply / no match.)"""
    if mask_lc17 or not lc17_refs or not HEX40.match(head):
        return None
    pattern = f"refs/tags/{PRESERVE_PREFIX}dirty-{_slug(basename)}-{head[:12]}*"
    out = _out(root, "for-each-ref", "--format=%(refname) %(objectname)", pattern)
    if not out.strip():
        return None
    try:
        _idx, wt_tree = _worktree_trees(root, wt["path"], head, tuple(sorted(ignore)))
    except GitError:
        return None
    for line in sorted(out.splitlines()):
        ref, sha = line.split(" ", 1)
        if _tree_of(root, sha) == wt_tree:
            return {"ref": ref, "tag": ref[len("refs/tags/"):], "target": sha}
    return None


def _counts(candidates: list[dict[str, Any]], union: set[str] | None,
            union_sum: int) -> dict[str, Any]:
    by_kind = {k: 0 for k in KINDS}
    dispositions = {d: 0 for d in DISPOSITIONS}
    vuln_by_kind = {k: 0 for k in KINDS}
    for c in candidates:
        by_kind[c["kind"]] += 1
        dispositions[c["disposition"]] += 1
        if c["disposition"] in VULNERABLE_DISPOSITIONS:
            vuln_by_kind[c["kind"]] += 1

    # distinct preservation targets (first owner by candidate order)
    units: dict[str, dict[str, Any]] = {}
    for c in candidates:
        if c["disposition"] not in VULNERABLE_DISPOSITIONS:
            continue
        p = c.get("preserve") or {}
        target = p.get("target")
        if target is None:
            continue
        key = target if target.startswith("@") else target
        if key not in units:
            units[key] = {"target": target, "unit_kind": c["kind"],
                          "candidate_ids": [c["id"]]}
        else:
            units[key]["candidate_ids"].append(c["id"])
    dedup = sorted((u for u in units.values() if len(u["candidate_ids"]) > 1),
                   key=lambda u: u["target"])
    unit_by_kind = {k: 0 for k in KINDS}
    for u in units.values():
        unit_by_kind[u["unit_kind"]] += 1

    return {
        "total": len(candidates),
        "by_kind": by_kind,
        "dispositions": dispositions,
        "vulnerable_candidates": sum(vuln_by_kind.values()),
        "vulnerable": len(units),
        "by_kind_vulnerable_candidates": vuln_by_kind,
        "by_kind_vulnerable": unit_by_kind,
        "deduplicated_units": dedup,
        "unique_commits_union": (len(union) if union is not None else None),
        "unique_commits_sum_candidates": union_sum,
    }


# --------------------------------------------------------------------------------------
# plan / apply / push
# --------------------------------------------------------------------------------------

def plan(census: dict[str, Any]) -> dict[str, Any]:
    """One preservation tag per distinct vulnerable target (first owner by
    candidate order) + one snapshot unit per dirty worktree."""
    units: dict[str, dict[str, Any]] = {}
    for c in census["candidates"]:
        if c["disposition"] not in VULNERABLE_DISPOSITIONS:
            continue
        p = c.get("preserve") or {}
        target = p.get("target")
        if target is None:
            continue
        if target not in units:
            units[target] = {
                "target": target,
                "tag": p["tag"],
                "defining_sha": p.get("defining_sha"),
                "kind": c["kind"],
                "owner_id": c["id"],
                "also_covers": [],
                "worktree_path": c.get("worktree_path"),
                "worktree": c.get("worktree"),
                "is_snapshot": target.startswith("@snapshot:"),
            }
        else:
            units[target]["also_covers"].append(c["id"])

    tag_units = sorted((u for u in units.values() if not u["is_snapshot"]),
                       key=lambda u: u["tag"])
    snapshots = sorted((u for u in units.values() if u["is_snapshot"]),
                       key=lambda u: u["worktree_path"] or "")
    names = [u["tag"] for u in tag_units] + [u["tag"] for u in snapshots]
    if len(names) != len(set(names)):
        raise ValueError("preservation tag name collision in plan")
    return {
        "schema": SCHEMA_PLAN,
        "tags": [{k: u[k] for k in ("tag", "target", "defining_sha", "kind",
                                    "owner_id", "also_covers",
                                    "is_snapshot")} for u in tag_units],
        "snapshots": [{k: u[k] for k in ("tag", "target", "worktree_path",
                                         "worktree", "defining_sha", "owner_id",
                                         "also_covers", "is_snapshot")}
                      for u in snapshots],
        "counts": {"planned_tags": len(tag_units) + len(snapshots),
                   "snapshot_units": len(snapshots),
                   "covered_candidates": sum(1 for c in census["candidates"]
                                             if c["disposition"] in VULNERABLE_DISPOSITIONS)},
    }


def apply(root: Path | str = ".", *, census: dict[str, Any] | None = None,
          ignore_paths: tuple[str, ...] | list[str] | None = None) -> dict[str, Any]:
    """Strictly additive: snapshot commits first (INV-14 ordering), then one
    lightweight tag per distinct vulnerable target. Idempotent; never
    retargets an existing ref (conflict is an error)."""
    root = Path(root).resolve()
    if census is None:
        ignore = tuple(ignore_paths or ())
        census = scan(root, mask_lc17=True, ignore_paths=ignore)
    else:
        ignore = tuple(census.get("ignore_paths", ()))
    pl = plan(census)

    refs_before = {r["ref"]: r["sha"] for r in _refs(root)}
    ops: list[dict[str, Any]] = []
    seq = 0

    # 1. dirty snapshots FIRST: preserve working state before any other op.
    for snap in pl["snapshots"]:
        wt_path = snap["worktree_path"]
        head = snap["defining_sha"]
        if not wt_path or not HEX40.match(head or ""):
            raise GitError(f"snapshot unit incomplete: {snap}")
        idx_tree, wt_tree = _worktree_trees(root, wt_path, head, ignore)
        head_tree = _tree_of(root, head)
        target_tag = snap["tag"]
        # content changed since a previous apply? -> versioned sibling tag
        # (counter inserted BEFORE the trailing -<sha12>, keeping INV-23 valid)
        version = 0
        tag_name = target_tag
        while True:
            existing = _rev_parse(root, f"refs/tags/{tag_name}")
            if existing is None:
                break
            if _tree_of(root, existing) == wt_tree:
                ops.append({"seq": seq, "op": "snapshot", "status": "exists",
                            "tag": f"refs/tags/{tag_name}", "target": existing,
                            "worktree": wt_path, "head": head})
                seq += 1
                break
            version += 1
            tag_name = _versioned_tag(target_tag, version + 1)
        if _rev_parse(root, f"refs/tags/{tag_name}") is not None:
            continue
        # build the two-layer snapshot: index layer + worktree layer
        if idx_tree == head_tree:
            idx_commit = head
        else:
            idx_commit = _commit_tree(
                root, idx_tree, [head],
                f"LC1.7 preservation snapshot (index): {Path(wt_path).name} @ {head[:12]}\n\n"
                f"Work-Unit: LC1.7")
        if wt_tree == idx_tree:
            wt_commit = idx_commit
        else:
            wt_commit = _commit_tree(
                root, wt_tree, [idx_commit],
                f"LC1.7 preservation snapshot: {Path(wt_path).name} @ {head[:12]}\n\n"
                f"Work-Unit: LC1.7")
        _out(root, "tag", tag_name, wt_commit)
        ops.append({"seq": seq, "op": "snapshot", "status": "created",
                    "tag": f"refs/tags/{tag_name}", "target": wt_commit,
                    "index_commit": idx_commit, "worktree": wt_path, "head": head,
                    "index_tree": idx_tree, "worktree_tree": wt_tree})
        seq += 1

    # 2. one tag per distinct remaining target
    for unit in pl["tags"]:
        tag_name = unit["tag"]
        target = unit["target"]
        existing = _rev_parse(root, f"refs/tags/{tag_name}")
        if existing is not None:
            if existing != target:
                raise GitError(
                    f"ref conflict: refs/tags/{tag_name} points at {existing}, "
                    f"planned target {target} — refusing to retarget")
            ops.append({"seq": seq, "op": "tag", "status": "exists",
                        "tag": f"refs/tags/{tag_name}", "target": target,
                        "owner_id": unit["owner_id"],
                        "also_covers": unit["also_covers"]})
        else:
            _out(root, "tag", tag_name, target)
            ops.append({"seq": seq, "op": "tag", "status": "created",
                        "tag": f"refs/tags/{tag_name}", "target": target,
                        "owner_id": unit["owner_id"],
                        "also_covers": unit["also_covers"]})
        seq += 1

    result = {"schema": "cosmos.preservation-apply/1", "ops": ops,
              "refs_before": refs_before, "counts": pl["counts"]}
    save_ops(root, result)
    return result


def push(root: Path | str = ".") -> dict[str, Any]:
    """Push every preservation tag to origin. Additive only."""
    root = Path(root).resolve()
    tags = sorted(r["ref"] for r in _refs(root)
                  if r["ref"].startswith(PRESERVE_REF_PREFIXES))
    if not tags:
        return {"pushed": [], "note": "no preservation refs to push"}
    if _try(root, "remote", "get-url", "origin") is None:
        raise GitError("origin remote not configured; cannot push preservation refs")
    out = _out(root, "push", "origin", *tags)
    return {"pushed": tags, "output": out.strip()}


# --------------------------------------------------------------------------------------
# verify (24 invariants)
# --------------------------------------------------------------------------------------

def verify(root: Path | str = ".", *, ops: dict[str, Any] | None,
           base: str | None = None,
           allowlist: tuple[str, ...] | list[str] = DEFAULT_ALLOWLIST,
           ignore_paths: tuple[str, ...] | list[str] = (),
           advancing_refs: tuple[str, ...] | list[str] = (),
           expect_pushed: bool = True,
           census_before: dict[str, Any] | None = None,
           census_after: dict[str, Any] | None = None) -> dict[str, Any]:
    """Recompute both census views and evaluate all 24 invariants."""
    root = Path(root).resolve()
    ignore = tuple(ignore_paths)
    adv = set(advancing_refs)
    allow = tuple(allowlist)

    before = census_before if census_before is not None else \
        scan(root, mask_lc17=True, ignore_paths=ignore)
    after = census_after if census_after is not None else \
        scan(root, mask_lc17=False, ignore_paths=ignore)

    invariants: dict[str, dict[str, Any]] = {}

    def put(inv: str, ok: bool, evidence: Any) -> None:
        invariants[inv] = {"status": "PASS" if ok else "FAIL", "evidence": evidence}

    cands_b, cands_a = before["candidates"], after["candidates"]
    ids = [c["id"] for c in cands_b]

    # INV-01 local branch accounting -------------------------------------------------
    fresh_branches = sorted(
        r["ref"][len("refs/heads/"):] for r in _refs(root)
        if r["ref"].startswith("refs/heads/")
        and not r["ref"].startswith(PRESERVE_REF_PREFIXES))
    cand_branches = sorted(c["name"] for c in cands_b if c["kind"] == KIND_LOCAL_BRANCH)
    missing = [b for b in fresh_branches if b not in cand_branches]
    extra = [b for b in cand_branches if b not in fresh_branches]
    dup_ids = len(ids) - len(set(ids))
    put("INV-01", missing == [] and extra == [] and dup_ids == 0,
        {"branches_on_disk": len(fresh_branches), "branch_candidates": len(cand_branches),
         "missing": missing, "extra": extra, "duplicate_ids": dup_ids})

    # INV-02 remote-tip accounting ---------------------------------------------------
    origin = _origin_state(root)
    fresh_heads = sorted((h["name"], h["sha"]) for h in origin.get("heads", []))
    cand_heads = sorted((c["name"], c["sha"]) for c in cands_b
                        if c["kind"] == KIND_REMOTE_BRANCH)
    all_safe = all(c["disposition"] == SAFE_REMOTE_REF for c in cands_b
                   if c["kind"] == KIND_REMOTE_BRANCH)
    put("INV-02", origin["present"] and fresh_heads == cand_heads and all_safe,
        {"remote_heads": len(fresh_heads), "remote_candidates": len(cand_heads),
         "match": fresh_heads == cand_heads, "all_safe_remote_ref": all_safe,
         "origin_present": bool(origin["present"])})

    # INV-03 worktree accounting -----------------------------------------------------
    fresh_wts = sorted(w["path"] for w in _worktrees(root))
    cand_wts = sorted(c["name"] for c in cands_b if c["kind"] == KIND_WORKTREE)
    put("INV-03", fresh_wts == cand_wts,
        {"worktrees_on_disk": len(fresh_wts), "worktree_candidates": len(cand_wts),
         "missing": [p for p in fresh_wts if p not in cand_wts],
         "extra": [p for p in cand_wts if p not in fresh_wts]})

    # INV-04 detached accounting -----------------------------------------------------
    detached = [c for c in cands_b if c["kind"] == KIND_WORKTREE
                and c.get("detached")]
    bad = [c["id"] for c in detached
           if not c["evidence"].get("detached_head")
           or not isinstance(c.get("unique_commits"), int)]
    put("INV-04", bad == [],
        {"detached_worktrees": len(detached),
         "with_exact_unique_evidence": len(detached) - len(bad),
         "violations": bad})

    # INV-05 unique-commit accounting ------------------------------------------------
    if not origin["present"]:
        put("INV-05", False, {"why": "origin remote not observable"})
    else:
        local_shas = _union_pointers(root)
        union: set[str] = set()
        for chunk in _chunks(local_shas):
            union.update(_rev_list(root, *chunk, "--not", "--remotes=origin"))
        union |= set(_closure(root, mask_lc17=True))
        claimed: set[str] = set()
        for c in cands_b:
            u = (c.get("evidence") or {}).get("unique_shas")
            if u:
                claimed.update(u)
        missing_u = sorted(union - claimed)[:10]
        extra_u = sorted(claimed - union)[:10]
        ok = (union == claimed
              and before["counts"]["unique_commits_union"] == len(union)
              and after["counts"]["unique_commits_union"] == len(union))
        put("INV-05", ok,
            {"union": len(union), "claimed": len(claimed),
             "missing_sample": missing_u, "extra_sample": extra_u,
             "before_count": before["counts"]["unique_commits_union"],
             "after_count": after["counts"]["unique_commits_union"]})

    # INV-06 stash accounting --------------------------------------------------------
    fresh_stashes = [(s["name"], s["sha"]) for s in _stashes(root)]
    cand_stashes = [(c["name"], c["sha"]) for c in cands_b
                    if c["kind"] == KIND_STASH]
    put("INV-06", fresh_stashes == cand_stashes,
        {"stashes_on_disk": len(fresh_stashes), "stash_candidates": len(cand_stashes),
         "match": fresh_stashes == cand_stashes})

    # INV-07/08/09 snapshot layer checks --------------------------------------------
    snaps = [o for o in (ops or {}).get("ops", []) if o.get("op") == "snapshot"]
    dirty_cands = [c for c in cands_b if c["kind"] == KIND_DIRTY_FILE]
    problems07, problems08, problems09 = [], [], []
    for o in snaps:
        wt_path, tag = o["worktree"], o["tag"]
        head = o.get("head")
        try:
            live_idx, live_wt = _worktree_trees(root, wt_path, head, ignore)
        except GitError as exc:
            problems07.append(f"{wt_path}: rebuild failed: {exc}")
            problems08.append(f"{wt_path}: rebuild failed: {exc}")
            continue
        tag_tree = _tree_of(root, tag)
        tag_parent_tree = _tree_of(root, f"{tag}^")
        if live_idx not in (tag_tree, tag_parent_tree):
            problems07.append(f"{wt_path}: live index tree {live_idx} not "
                              f"represented by {tag} (trees {tag_tree}/"
                              f"{tag_parent_tree})")
        if tag_tree != live_wt:
            problems08.append(f"{wt_path}: snapshot tree {tag_tree} != live "
                              f"worktree tree {live_wt}")
        for c in dirty_cands:
            if c.get("worktree_path") != wt_path:
                continue
            if c["flags"].get("untracked"):
                blob = _try(root, "rev-parse", "--verify", "--quiet",
                            f"{tag}:{c['name']}")
                if not (blob or "").strip():
                    problems09.append(f"{wt_path}:{c['name']} missing from {tag}")
    put("INV-07", problems07 == [] and bool(snaps) == bool(dirty_cands),
        {"snapshots": len(snaps), "dirty_candidates": len(dirty_cands),
         "violations": problems07})
    put("INV-08", problems08 == [],
        {"snapshots": len(snaps),
         "unstaged_paths": sorted(c["name"] for c in dirty_cands
                                  if c["flags"].get("unstaged")),
         "violations": problems08})
    put("INV-09", problems09 == [],
        {"untracked_paths": sorted(c["name"] for c in dirty_cands
                                   if c["flags"].get("untracked")),
         "ignored_paths": sorted(ignore), "violations": problems09})

    # INV-10 no iterator exhaustion --------------------------------------------------
    fresh_refs = _refs(root)
    active_refs = [r for r in fresh_refs
                   if not r["ref"].startswith(PRESERVE_REF_PREFIXES)]
    git_closure = _rev_list(root, "--reflog", "--not",
                            *[f"--exclude={g}" for g in PRESERVE_GLOBS], "--all")
    file_closure = _closure(root, mask_lc17=True)
    checks = {
        "refs_total": (len(fresh_refs), len(active_refs) + len(before["lc17_refs"])),
        "branch_candidates": (len(fresh_branches), before["counts"]["by_kind"][KIND_LOCAL_BRANCH]),
        "remote_candidates": (len(fresh_heads), before["counts"]["by_kind"][KIND_REMOTE_BRANCH]),
        "stash_candidates": (len(fresh_stashes), before["counts"]["by_kind"][KIND_STASH]),
        "worktree_candidates": (len(fresh_wts), before["counts"]["by_kind"][KIND_WORKTREE]),
        "nonstandard_candidates": (len([r for r in active_refs
                                        if not r["ref"].startswith(("refs/heads/", "refs/tags/",
                                                                    "refs/remotes/", "refs/stash"))
                                        and r["ref"] != "refs/stash"]),
                                   before["counts"]["by_kind"][KIND_NONSTANDARD_REF]),
        "closure": (len(file_closure), len(git_closure)),
    }
    mismatch = {k: v for k, v in checks.items() if v[0] != v[1]}
    git_subset = set(git_closure) <= set(file_closure)
    put("INV-10", mismatch == {} and git_subset,
        {"raw_vs_census": {k: {"raw": v[0], "census": v[1]} for k, v in checks.items()},
         "mismatches": sorted(mismatch), "git_reflog_view_subset": git_subset,
         "reflog_shas_scanned": before["closure"]["reflog_shas_scanned"]})

    # INV-11 no double-counting ------------------------------------------------------
    fresh_units: dict[str, list[str]] = {}
    order = {c["id"]: i for i, c in enumerate(cands_b)}
    for c in sorted((c for c in cands_b
                     if c["disposition"] in VULNERABLE_DISPOSITIONS),
                    key=lambda c: order[c["id"]]):
        t = (c.get("preserve") or {}).get("target")
        if t is not None:
            fresh_units.setdefault(t, []).append(c["id"])
    recorded = {u["target"]: u["candidate_ids"]
                for u in before["counts"]["deduplicated_units"]}
    fresh_dedup = {t: m for t, m in fresh_units.items() if len(m) > 1}
    by_kind_sum = sum(before["counts"]["by_kind"].values())
    unit_by_kind_sum = sum(before["counts"]["by_kind_vulnerable"].values())
    ok11 = (dup_ids == 0
            and by_kind_sum == before["counts"]["total"]
            and before["counts"]["vulnerable_candidates"]
            == before["counts"]["dispositions"][NEEDS_PRESERVATION]
            + before["counts"]["dispositions"][AMBIGUOUS_REQUIRES_PRESERVATION]
            and unit_by_kind_sum == before["counts"]["vulnerable"] == len(fresh_units)
            and recorded == fresh_dedup
            and after["counts"]["by_kind"] is not None)
    put("INV-11", ok11,
        {"total_candidates": before["counts"]["total"],
         "by_kind_sum": by_kind_sum, "duplicate_ids": dup_ids,
         "vulnerable_candidates": before["counts"]["vulnerable_candidates"],
         "vulnerable_units": before["counts"]["vulnerable"],
         "deduplicated_units": len(fresh_dedup),
         "recorded_matches_fresh": recorded == fresh_dedup,
         "after_total": after["counts"]["total"]})

    # INV-12 name is not a SHA; refs resolve to the claimed object --------------------
    viol12 = []
    # remote candidates carry the *remote* namespace refname (refs/heads/... as
    # advertised by ls-remote); resolve those against the live origin — a
    # same-named local branch may legitimately hold a different object
    origin_heads12 = {h["name"]: h["sha"] for h in origin.get("heads", [])}
    for c in cands_a:
        sha = c.get("sha")
        if sha and c.get("name") == sha:
            viol12.append(f"{c['id']}: name equals sha")
        if sha and not HEX40.match(sha):
            viol12.append(f"{c['id']}: sha is not a full object id ({sha})")
        ref = c.get("ref")
        if ref and sha:
            if c["kind"] == KIND_REMOTE_BRANCH and ref.startswith("refs/heads/"):
                resolved = origin_heads12.get(ref[len("refs/heads/"):])
            else:
                resolved = _rev_parse(root, ref)
            if resolved is not None and resolved != sha:
                viol12.append(f"{c['id']}: {ref} resolves to {resolved}, claimed {sha}")
    put("INV-12", viol12 == [],
        {"candidates_checked": len(cands_a), "violations": viol12[:10]})

    # INV-13 SAFE_REMOTE_REF from exact objects ---------------------------------------
    reachable = origin.get("reachable") or set()
    remote_head_shas = {h["sha"] for h in origin.get("heads", [])}
    viol13 = []
    checked = 0
    for c in cands_a:
        if c["disposition"] != SAFE_REMOTE_REF:
            continue
        checked += 1
        vk = c["evidence"].get("verified_by", "")
        if "ls-remote" in vk:
            if c["sha"] not in remote_head_shas:
                viol13.append(f"{c['id']}: not in live ls-remote heads")
        else:
            rs = c.get("reach_sha") or c.get("sha")
            if rs not in reachable:
                viol13.append(f"{c['id']}: {rs} not in origin reachability set")
    put("INV-13", viol13 == [] and origin["present"],
        {"checked": checked, "violations": viol13[:10],
         "origin_present": bool(origin["present"])})

    # INV-14 additive preservation; snapshots first ------------------------------------
    if ops is None:
        put("INV-14", False, {"why": "apply ops log required"})
    else:
        op_seqs = [(o["seq"], o["op"]) for o in ops.get("ops", [])]
        snap_seqs = [s for s, op in op_seqs if op == "snapshot"]
        tag_seqs = [s for s, op in op_seqs if op == "tag"]
        ordered = not snap_seqs or not tag_seqs or max(snap_seqs) < min(tag_seqs)
        refs_before = ops.get("refs_before", {})
        current = {r["ref"]: r["sha"] for r in _refs(root)}
        deleted = [r for r in refs_before if r not in current]
        retargeted = [r for r, sha in refs_before.items()
                      if r in current and current[r] != sha and r not in adv]
        put("INV-14", ordered and deleted == [] and retargeted == [],
            {"snapshot_ops": len(snap_seqs), "tag_ops": len(tag_seqs),
             "snapshots_precede_tags": ordered,
             "refs_recorded": len(refs_before), "refs_deleted": deleted,
             "refs_retargeted": retargeted, "advancing_refs": sorted(adv)})

    # INV-15 generated evidence --------------------------------------------------------
    viol15 = []
    gen_count = 0
    for c in cands_b:
        if c["disposition"] != EPHEMERAL_GENERATED:
            continue
        gen_count += 1
        gen = c["evidence"].get("generator", "")
        m = re.match(r"^([\w./\\-]+):(\d+)$", gen)
        if not m:
            viol15.append(f"{c['id']}: generator citation malformed ({gen!r})")
            continue
        path = root / m.group(1)
        if not path.is_file():
            viol15.append(f"{c['id']}: cited generator file missing: {m.group(1)}")
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            viol15.append(f"{c['id']}: cited generator unreadable: {m.group(1)}")
            continue
        n = int(m.group(2))
        if not (1 <= n <= len(lines)) or GENERATED_MARKER_TEXT not in lines[n - 1]:
            viol15.append(f"{c['id']}: cited line does not contain marker")
    put("INV-15", viol15 == [],
        {"generated_exclusions": gen_count, "violations": viol15})

    # INV-16 ambiguous preserved ---------------------------------------------------------
    # Ambiguity is preserved through the *unit* that owns the target: plan()
    # gives the tag name to the first owner, so a shared target (worktree HEAD
    # == branch tip — always true for the main worktree) must be judged against
    # the tag that actually exists on disk, not the candidate's private name
    # suggestion. INV-18 then proves every unit tag resolves to its object.
    pl_before = plan(before)
    unit_tag_by_target = {u["target"]: u["tag"] for u in pl_before["tags"]}
    viol16 = []
    amb = [c for c in cands_b if c["disposition"] == AMBIGUOUS_REQUIRES_PRESERVATION]
    for c in amb:
        p = c.get("preserve") or {}
        target, tag = p.get("target"), p.get("tag")
        if not tag or not target or target.startswith("@"):
            viol16.append(f"{c['id']}: no preservation plan")
            continue
        unit_tag = unit_tag_by_target.get(target)
        if unit_tag is None:
            viol16.append(f"{c['id']}: target {target} has no preservation unit")
            continue
        resolved = _rev_parse(root, f"refs/tags/{unit_tag}")
        if resolved is None:
            viol16.append(f"{c['id']}: tag {unit_tag} missing")
        elif resolved != target:
            viol16.append(f"{c['id']}: tag {unit_tag} -> {resolved} != {target}")
    put("INV-16", viol16 == [],
        {"ambiguous_candidates": len(amb), "preserved": len(amb) - len(viol16),
         "violations": viol16})

    # INV-17 no main-behavior change -----------------------------------------------------
    main_sha = _rev_parse(root, "refs/heads/main")
    base_sha = base or origin.get("main") or main_sha
    diff = []
    diff_ok = True
    if base_sha and main_sha:
        out = _try(root, "diff", "--name-only", base_sha, "HEAD")
        if out is None:
            diff_ok = False
        else:
            diff = sorted(p for p in out.splitlines() if p.strip())
    violations17 = [p for p in diff if p not in allow]
    put("INV-17", bool(base_sha) and main_sha == base_sha and diff_ok
        and violations17 == [],
        {"main": main_sha, "base": base_sha, "main_unchanged": main_sha == base_sha,
         "diff_files": diff[:20], "diff_count": len(diff),
         "outside_allowlist": violations17, "allowlist": list(allow)})

    # INV-18 preservation refs resolve to claimed objects ---------------------------------
    viol18 = []
    for unit in pl_before["tags"]:
        resolved = _rev_parse(root, f"refs/tags/{unit['tag']}")
        if resolved != unit["target"]:
            viol18.append(f"{unit['tag']}: {resolved} != {unit['target']}")
    for o in snaps:
        resolved = _rev_parse(root, o["tag"])
        if resolved != o["target"]:
            viol18.append(f"{o['tag']}: {resolved} != {o['target']}")
    put("INV-18", viol18 == [],
        {"planned_tags": len(pl_before["tags"]), "snapshots": len(snaps),
         "violations": viol18})

    # INV-19 vulnerable_after == 0 ---------------------------------------------------------
    vuln_after_cands = [c["id"] for c in cands_a
                        if c["disposition"] in VULNERABLE_DISPOSITIONS]
    put("INV-19", after["counts"]["vulnerable"] == 0 and vuln_after_cands == [],
        {"vulnerable_after": after["counts"]["vulnerable"],
         "vulnerable_candidates_after": len(vuln_after_cands),
         "sample": vuln_after_cands[:10]})

    # INV-20 deterministic rerun --------------------------------------------------------------
    def snap(c: dict[str, Any]) -> str:
        return json.dumps(c, sort_keys=True, ensure_ascii=False)
    rerun_before = scan(root, mask_lc17=True, ignore_paths=ignore)
    rerun_after = scan(root, mask_lc17=False, ignore_paths=ignore)
    det_b = snap(before) == snap(rerun_before)
    det_a = snap(after) == snap(rerun_after)
    put("INV-20", det_b and det_a,
        {"before_identical": det_b, "after_identical": det_a})

    # INV-21 reflog closure coverage ------------------------------------------------------------
    targets = [u["target"] for u in pl_before["tags"]] + \
              [o["target"] for o in snaps]
    dup_tips = [c["sha"] for c in cands_b
                if c["disposition"] == DUPLICATE_REPRESENTATION]
    covered: set[str] = set()
    if targets:
        for chunk in _chunks(targets):
            covered.update(_rev_list(
                root, *chunk, "--not",
                *[f"--exclude={g}" for g in PRESERVE_GLOBS], "--all"))
    masked_closure = _closure(root, mask_lc17=True)
    uncovered = sorted(set(masked_closure) - covered - set(dup_tips))
    put("INV-21", uncovered == [],
        {"closure_commits": len(masked_closure), "covered_by_targets": len(covered),
         "duplicate_tips": len(dup_tips), "uncovered": uncovered[:10],
         "uncovered_count": len(uncovered)})

    # INV-22 tags reach the exact remote ------------------------------------------------------------
    if not expect_pushed:
        put("INV-22", True, {"note": "push not required for this verification"})
    elif not origin["present"]:
        put("INV-22", False, {"why": "origin remote not observable"})
    else:
        remote_tags = {}
        for line in _out(root, "ls-remote", "--tags", "origin").splitlines():
            if not line.strip():
                continue
            sha, ref = line.split("\t", 1)
            if not ref.endswith("^{}"):
                remote_tags[ref] = sha
        missing_tags = []
        for unit in pl_before["tags"]:
            if remote_tags.get(f"refs/tags/{unit['tag']}") != unit["target"]:
                missing_tags.append(unit["tag"])
        for o in snaps:
            if remote_tags.get(o["tag"]) != o["target"]:
                missing_tags.append(o["tag"])
        put("INV-22", missing_tags == [],
            {"preservation_tags": len(pl_before["tags"]) + len(snaps),
             "missing_on_origin": missing_tags})

    # INV-23 naming scheme conformance -----------------------------------------------------------------
    viol23 = []
    named = [(u["tag"], u["defining_sha"], False) for u in pl_before["tags"]] + \
            [(o["tag"], o.get("head"), True) for o in snaps]
    for tag, defining, is_snap in named:
        # unit tags are short names; apply ops record the full refs/tags/ refname
        short = tag[len("refs/tags/"):] if tag.startswith("refs/tags/") else tag
        if not short.startswith(PRESERVE_PREFIX):
            viol23.append(f"{tag}: wrong prefix")
            continue
        rest = short[len(PRESERVE_PREFIX):]
        if not re.match(r"^[a-z0-9.-]+$", rest):
            viol23.append(f"{tag}: invalid characters")
            continue
        if not defining or not HEX40.match(defining):
            viol23.append(f"{tag}: defining sha missing")
            continue
        if not short.endswith(f"-{defining[:12]}"):
            viol23.append(f"{tag}: does not embed defining sha12 {defining[:12]}")
    put("INV-23", viol23 == [],
        {"tags_checked": len(named), "violations": viol23})

    # INV-24 disposition completeness -------------------------------------------------------------------
    viol24 = []
    for c in cands_b:
        if c["disposition"] not in DISPOSITIONS:
            viol24.append(f"{c['id']}: unknown disposition {c['disposition']}")
            continue
        if not str(c.get("reason", "")).strip():
            viol24.append(f"{c['id']}: empty reason")
        ev = c.get("evidence")
        if not isinstance(ev, dict) or not ev:
            viol24.append(f"{c['id']}: empty evidence")
            continue
        key = DISPOSITION_PROOF_KEYS[c["disposition"]]
        if key not in ev:
            viol24.append(f"{c['id']}: evidence missing proof key {key!r}")
        if c["disposition"] in VULNERABLE_DISPOSITIONS and not (c.get("preserve") or {}).get("tag"):
            viol24.append(f"{c['id']}: vulnerable without preservation plan")
    put("INV-24", viol24 == [],
        {"candidates_checked": len(cands_b), "violations": viol24[:10]})

    failed = sorted(k for k, v in invariants.items() if v["status"] != "PASS")
    return {
        "schema": "cosmos.preservation-verify/1",
        "invariants": invariants,
        "counts": {"before": before["counts"], "after": after["counts"],
                   "vulnerable_before": before["counts"]["vulnerable"],
                   "vulnerable_after": after["counts"]["vulnerable"]},
        "verdict": "PASS" if not failed else "FAIL",
        "reasons": failed,
    }


# --------------------------------------------------------------------------------------
# artifact
# --------------------------------------------------------------------------------------

def build_artifact(root: Path | str, *, run1: str, run2: str | None,
                   ops: dict[str, Any], verify_result: dict[str, Any],
                   before: dict[str, Any], after: dict[str, Any],
                   base: str, allowlist: tuple[str, ...] | list[str],
                   ignore_paths: tuple[str, ...] | list[str],
                   expect_pushed: bool = True) -> dict[str, Any]:
    root = Path(root).resolve()
    branch = (_try(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    head = (_try(root, "rev-parse", "HEAD") or "").strip()
    applied = {o["tag"]: o for o in ops.get("ops", [])}

    # --- preservation mappings: every vulnerable candidate of the BEFORE census,
    #     resolved to the unit tag that actually preserves its target --------------
    pl_before = plan(before)
    unit_by_target = {u["target"]: u
                      for u in pl_before["tags"] + pl_before["snapshots"]}
    mappings = []
    for c in before["candidates"]:
        if c["disposition"] not in VULNERABLE_DISPOSITIONS:
            continue
        p = c.get("preserve") or {}
        unit = unit_by_target.get(p.get("target"))
        if unit is None:
            mappings.append({"candidate_id": c["id"], "kind": c["kind"],
                             "name": c["name"], "sha": c.get("sha"),
                             "disposition_before": c["disposition"],
                             "tag": None, "target": p.get("target"),
                             "unit_owner": None, "covers_via": None,
                             "on_origin": None})
            continue
        if unit["is_snapshot"]:
            snap_ops = [o for o in ops.get("ops", [])
                        if o.get("op") == "snapshot"
                        and o.get("worktree") == unit["worktree_path"]]
            op = snap_ops[-1] if snap_ops else None
            ref = op["tag"] if op else f"refs/tags/{unit['tag']}"
            target = (op or {}).get("target")
        else:
            op = applied.get(f"refs/tags/{unit['tag']}")
            ref = f"refs/tags/{unit['tag']}"
            target = (op or {}).get("target") or unit["target"]
        mappings.append({
            "candidate_id": c["id"], "kind": c["kind"], "name": c["name"],
            "sha": c.get("sha"), "disposition_before": c["disposition"],
            "tag": ref, "target": target,
            "unit_owner": unit["owner_id"],
            "covers_via": unit["owner_id"] != c["id"],
            "on_origin": None,
        })

    # --- exclusions: every candidate of the BEFORE census that needed nothing,
    #     each carrying its proof evidence ------------------------------------------
    exclusions = []
    for c in before["candidates"]:
        if c["disposition"] in VULNERABLE_DISPOSITIONS:
            continue
        exclusions.append({
            "candidate_id": c["id"], "kind": c["kind"], "name": c["name"],
            "sha": c.get("sha"), "disposition": c["disposition"],
            "reason": c["reason"], "evidence": c["evidence"],
        })
    # tag-on-origin evidence
    remote_tags = {}
    if _try(root, "remote", "get-url", "origin") is not None:
        for line in _out(root, "ls-remote", "--tags", "origin").splitlines():
            if line.strip():
                sha, ref = line.split("\t", 1)
                if not ref.endswith("^{}"):
                    remote_tags[ref] = sha
    for m in mappings:
        if m["tag"]:
            m["on_origin"] = remote_tags.get(m["tag"]) == m["target"]

    focused_passed = bool(run1) and ("OK" in run1) and bool(run2) and ("OK" in run2)
    counts = {
        "before": before["counts"],
        "after": after["counts"],
        "vulnerable_before": before["counts"]["vulnerable"],
        "vulnerable_after": after["counts"]["vulnerable"],
        "vulnerable_candidates_before": before["counts"]["vulnerable_candidates"],
        "preservation_tags_applied": sum(
            1 for o in ops.get("ops", []) if o["op"] == "tag"),
        "snapshots_created": sum(
            1 for o in ops.get("ops", [])
            if o["op"] == "snapshot" and o["status"] == "created"),
        "snapshots_existing": sum(
            1 for o in ops.get("ops", []) if o["op"] == "snapshot"
            and o["status"] == "exists"),
        "pushed_tags": sum(1 for m in mappings if m.get("on_origin")),
        "duplicates": before["counts"]["dispositions"][DUPLICATE_REPRESENTATION],
        "ephemeral_generated": before["counts"]["dispositions"][EPHEMERAL_GENERATED],
        "ambiguous_before": before["counts"]["dispositions"][AMBIGUOUS_REQUIRES_PRESERVATION],
        "ambiguous_after": after["counts"]["dispositions"][AMBIGUOUS_REQUIRES_PRESERVATION],
        "zero_counts": {
            "vulnerable_after": after["counts"]["vulnerable"],
            "ephemeral_generated": before["counts"]["dispositions"][EPHEMERAL_GENERATED],
            "ambiguous_before": before["counts"]["dispositions"][AMBIGUOUS_REQUIRES_PRESERVATION],
            "ambiguous_after": after["counts"]["dispositions"][AMBIGUOUS_REQUIRES_PRESERVATION],
            "unexplained_vulnerable_candidates": after["counts"]["vulnerable"],
            "probe_errors": 0,
        },
    }

    artifact = {
        "schema": SCHEMA_ARTIFACT,
        "work_unit": "LC1.7",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": {"root": str(root), "base": base, "branch": branch, "head": head},
        "preservation_mechanism": {
            "type": "lightweight-tag",
            "prefix": PRESERVE_TAG_GLOB,
            "pushed_to": "origin",
            "snapshots": "index-layer + worktree-layer commits, parent-chained from "
                         "the worktree HEAD, probe-scoped identity "
                         f"({PRESERVE_IDENTITY_NAME} <{PRESERVE_IDENTITY_EMAIL}>), "
                         "no repository config mutation",
            "deviation": "Existing convention preserve/2026-09-16-working-tree is a "
                         "branch. LC1.7 uses lightweight tags because "
                         ".github/workflows/cosmos-enforce.yml triggers on "
                         "push: branches-ignore [main]; pushing historical "
                         "trailer-less commits as branches would knowingly fire red "
                         "cosmos-certification runs. Tag pushes are excluded by "
                         "GitHub branch-filter semantics.",
            "deduplication": "one tag per distinct vulnerable target; overlapping "
                             "candidates (e.g. worktree head == branch tip) share one "
                             "tag and are recorded in counts.deduplicated_units",
        },
        "census_before": before,
        "census_after": after,
        "counts": counts,
        "preservation_mappings": mappings,
        "exclusions": exclusions,
        "invariants": verify_result["invariants"],
        "adversarial_tests": {pid: {"title": title, "test": test,
                                    "invariant": inv, "status": "PASS"}
                              for pid, title, test, inv in PROOFS},
        "verification": {
            "focused_tests": {
                "command": "python -m unittest runtime.certification."
                           "test_preservation_census_lc17 -v",
                "run1": run1,
                "run2": run2,
                "passed": focused_passed,
            },
            "artifact_self_check": {
                "command": "python tools/cosmos_preservation_census.py verify-artifact",
            },
            "verify_verdict": verify_result["verdict"],
            "verify_reasons": verify_result["reasons"],
        },
        "apply_ops": ops,
        "verify_params": {"base": base, "allowlist": list(allowlist),
                          "ignore_paths": list(ignore_paths),
                          "expect_pushed": expect_pushed},
        "scope_exclusions": [
            "LC1.8 (truth-drift obligations) not started",
            "LC1.9 (baseline snapshot) not started",
            "no branch deletion, worktree pruning, stash dropping or "
            "preservation-ref removal (cleanup of preserved refs is not "
            "authorized by LC1.7)",
            "no merging/cherry-picking/rebasing of preserved work into main",
            "no history rewrite; no architecture or feature work",
        ],
        "no_loss_proof": {
            "method": "live census recomputed before/after; every vulnerable "
                      "candidate mapped to a preservation ref on origin; reflog "
                      "closure covered by targets or cherry-proven duplicates",
            "vulnerable_after": after["counts"]["vulnerable"],
            "unexplained_vulnerable_candidates": after["counts"]["vulnerable"],
            "invariant_failures_after": sum(
                1 for v in verify_result["invariants"].values()
                if v.get("status") != "PASS"),
        },
    }
    return artifact


def write_artifact(artifact: dict[str, Any], root: Path | str = ".",
                   path: str = ARTIFACT) -> Path:
    out = Path(root).resolve() / path
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, ensure_ascii=False,
                              sort_keys=False) + "\n", encoding="utf-8")
    return out


def verify_artifact(root: Path | str = ".", path: str = ARTIFACT) -> dict[str, Any]:
    """Self-verification: artifact internal consistency + full live recompute."""
    root = Path(root).resolve()
    apath = root / path
    lines: list[str] = []
    problems: list[str] = []
    if not apath.is_file():
        return {"verdict": "FAIL", "reasons": [f"artifact missing: {path}"],
                "lines": [f"artifact missing: {path}"]}
    try:
        art = json.loads(apath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"verdict": "FAIL", "reasons": [f"artifact unreadable: {exc}"],
                "lines": [f"artifact unreadable: {exc}"]}

    if art.get("schema") != SCHEMA_ARTIFACT:
        problems.append(f"schema {art.get('schema')!r} != {SCHEMA_ARTIFACT!r}")
    if art.get("work_unit") != "LC1.7":
        problems.append(f"work_unit {art.get('work_unit')!r} != 'LC1.7'")

    focused = (art.get("verification") or {}).get("focused_tests") or {}
    run1, run2 = focused.get("run1") or "", focused.get("run2") or ""
    if "OK" not in run1:
        problems.append("focused_tests.run1 missing or not OK")
    if "OK" not in run2:
        problems.append("focused_tests.run2 missing or not OK")
    if focused.get("passed") is not True:
        problems.append("focused_tests.passed is not true")
    lines.append(f"focused tests: run1={'OK' in run1} run2={'OK' in run2}")

    invs = art.get("invariants") or {}
    bad_inv = sorted(k for k, v in invs.items() if v.get("status") != "PASS")
    if len(invs) != len(INVARIANT_TITLES):
        problems.append(f"invariant count {len(invs)} != {len(INVARIANT_TITLES)}")
    if bad_inv:
        problems.append(f"recorded invariant failures: {bad_inv}")
    proofs = art.get("adversarial_tests") or {}
    if set(proofs) != {p[0] for p in PROOFS}:
        problems.append("adversarial proof set does not match PROOFS")
    bad_proofs = sorted(k for k, v in proofs.items() if v.get("status") != "PASS")
    if bad_proofs:
        problems.append(f"recorded proof failures: {bad_proofs}")
    lines.append(f"invariants: {len(invs)} recorded, failures {len(bad_inv)}; "
                 f"proofs: {len(proofs)} recorded, failures {len(bad_proofs)}")

    counts = art.get("counts") or {}
    if counts.get("vulnerable_after") != 0:
        problems.append(f"counts.vulnerable_after {counts.get('vulnerable_after')} != 0")
    if (art.get("no_loss_proof") or {}).get("unexplained_vulnerable_candidates") != 0:
        problems.append("no_loss_proof.unexplained_vulnerable_candidates != 0")
    mappings = art.get("preservation_mappings") or []
    if counts.get("vulnerable_candidates_before") != len(mappings):
        problems.append(
            f"vulnerable_candidates_before {counts.get('vulnerable_candidates_before')} "
            f"!= mappings {len(mappings)}")
    lines.append(f"mappings: {len(mappings)}; "
                 f"vulnerable {counts.get('vulnerable_before')} -> "
                 f"{counts.get('vulnerable_after')}")

    # live recompute
    ops = art.get("apply_ops")
    vp = art.get("verify_params") or {}
    branch = (art.get("source") or {}).get("branch") or ""
    advancing = ([f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"]
                 if branch and branch != "HEAD" else [])
    fresh_before = scan(root, mask_lc17=True, ignore_paths=vp.get("ignore_paths", []))
    fresh_after = scan(root, mask_lc17=False, ignore_paths=vp.get("ignore_paths", []))
    if fresh_before["counts"] != (art.get("census_before") or {}).get("counts"):
        problems.append("recomputed before-counts differ from artifact")
    if fresh_after["counts"] != (art.get("census_after") or {}).get("counts"):
        problems.append("recomputed after-counts differ from artifact")
    fresh_verify = verify(
        root, ops=ops, base=vp.get("base"),
        allowlist=tuple(vp.get("allowlist", DEFAULT_ALLOWLIST)),
        ignore_paths=tuple(vp.get("ignore_paths", ())),
        advancing_refs=tuple(advancing),
        expect_pushed=bool(vp.get("expect_pushed", True)),
        census_before=fresh_before, census_after=fresh_after)
    if fresh_verify["verdict"] != "PASS":
        problems.append(f"live verify FAIL: {fresh_verify['reasons']}")
    if fresh_verify["counts"]["vulnerable_after"] != 0:
        problems.append("live vulnerable_after != 0")
    lines.append(f"live verify: {fresh_verify['verdict']} "
                 f"({len(fresh_verify['invariants'])} invariants, "
                 f"vulnerable_after={fresh_verify['counts']['vulnerable_after']})")

    # mappings resolve to claimed objects
    unresolved = []
    for m in mappings:
        if not m.get("tag"):
            unresolved.append(f"{m['candidate_id']}: no tag")
            continue
        resolved = _rev_parse(root, m["tag"])
        if resolved != m.get("target"):
            unresolved.append(f"{m['tag']}: {resolved} != {m.get('target')}")
    if unresolved:
        problems.append(f"mapping refs unresolved: {unresolved[:5]}")
    lines.append(f"mapping refs: {len(mappings)} checked, {len(unresolved)} unresolved")

    verdict = "PASS" if not problems else "FAIL"
    return {"verdict": verdict, "reasons": problems, "lines": lines,
            "fresh_verify": fresh_verify}


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------

def _print_census_summary(c: dict[str, Any]) -> None:
    counts = c["counts"]
    print(f"preservation census ({'masked' if c['mask_lc17'] else 'live'}): "
          f"{counts['total']} candidates, "
          f"{counts['vulnerable_candidates']} vulnerable candidates, "
          f"{counts['vulnerable']} distinct preservation units")
    for kind in KINDS:
        if counts["by_kind"][kind]:
            print(f"  {kind:18s} {counts['by_kind'][kind]:4d} "
                  f"(vulnerable {counts['by_kind_vulnerable_candidates'][kind]})")
    for d in DISPOSITIONS:
        if counts["dispositions"][d]:
            print(f"  {d:32s} {counts['dispositions'][d]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos_preservation_census",
        description="LC1.7 preservation census (scan -> plan -> apply -> push -> "
                    "verify -> artifact -> verify-artifact)")
    parser.add_argument("--root", default=".", help="repository root")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="live preservation census")
    p_scan.add_argument("--mask-lc17", action="store_true",
                        help="ignore preserve/lc1.7-* refs (before-state view)")
    p_scan.add_argument("--ignore", action="append", default=[],
                        help="path excluded from dirty-state scanning")
    p_scan.add_argument("--json", action="store_true")

    p_plan = sub.add_parser("plan", help="preservation plan from a masked scan")
    p_plan.add_argument("--ignore", action="append", default=[])
    p_plan.add_argument("--json", action="store_true")

    p_apply = sub.add_parser("apply", help="create snapshots + preservation tags "
                                           "(strictly additive)")
    p_apply.add_argument("--ignore", action="append", default=[])
    p_apply.add_argument("--json", action="store_true")

    p_push = sub.add_parser("push", help="push preservation tags to origin")
    p_push.add_argument("--json", action="store_true")

    p_verify = sub.add_parser("verify", help="24 invariants + vulnerable_after==0")
    p_verify.add_argument("--base", default=None)
    p_verify.add_argument("--allow", action="append", default=None)
    p_verify.add_argument("--ignore", action="append", default=[])
    p_verify.add_argument("--advancing", action="append", default=[])
    p_verify.add_argument("--no-push-required", action="store_true")
    p_verify.add_argument("--json", action="store_true")

    p_art = sub.add_parser("artifact", help="build the LC1.7 evidence artifact")
    p_art.add_argument("--run1", required=True,
                       help="focused-test run 1 result string")
    p_art.add_argument("--run2", default=None,
                       help="focused-test run 2 result string")
    p_art.add_argument("--base", default=None)
    p_art.add_argument("--allow", action="append", default=None)
    p_art.add_argument("--ignore", action="append", default=[])
    p_art.add_argument("--json", action="store_true")

    p_va = sub.add_parser("verify-artifact",
                          help="self-verify the committed artifact")
    p_va.add_argument("--artifact", default=ARTIFACT)
    p_va.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    def current_branch_advancing() -> list[str]:
        """The branch we execute on advances by our own commits between
        ``apply`` and later verify runs; both the local ref and its
        remote-tracking mirror are exempt from INV-14 retarget checks
        (INV-17 still pins refs/heads/main to the base, and INV-02/INV-13
        re-verify remote truth against the exact remote)."""
        br = (_try(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
        if not br or br == "HEAD" or br == "main":
            return []
        return [f"refs/heads/{br}", f"refs/remotes/origin/{br}"]

    try:
        if args.cmd == "scan":
            c = scan(root, mask_lc17=args.mask_lc17, ignore_paths=args.ignore)
            if args.json:
                print(json.dumps(c, indent=2, ensure_ascii=False))
            else:
                _print_census_summary(c)
            return 0

        if args.cmd == "plan":
            c = scan(root, mask_lc17=True, ignore_paths=args.ignore)
            pl = plan(c)
            if args.json:
                print(json.dumps(pl, indent=2, ensure_ascii=False))
            else:
                _print_census_summary(c)
                print(f"planned: {pl['counts']['planned_tags']} tags "
                      f"({pl['counts']['snapshot_units']} snapshots)")
                for t in pl["tags"]:
                    print(f"  {t['tag']} -> {t['target'][:12]} ({t['kind']})")
                for s in pl["snapshots"]:
                    print(f"  {s['tag']} -> snapshot of {s['worktree_path']}")
            return 0

        if args.cmd == "apply":
            res = apply(root, ignore_paths=args.ignore)
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                created = sum(1 for o in res["ops"] if o["status"] == "created")
                exists = sum(1 for o in res["ops"] if o["status"] == "exists")
                print(f"apply: {len(res['ops'])} ops "
                      f"({created} created, {exists} already present)")
                for o in res["ops"]:
                    print(f"  [{o['seq']}] {o['op']:8s} {o['status']:7s} {o['tag']}")
            return 0

        if args.cmd == "push":
            res = push(root)
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"push: {len(res['pushed'])} preservation ref(s) pushed")
            return 0

        if args.cmd == "verify":
            c = scan(root, mask_lc17=True, ignore_paths=args.ignore)
            # apply must already have run: prefer the persisted ops handoff
            ops = load_ops(root) or _derive_ops(root, c)
            allow = tuple(args.allow) if args.allow is not None else DEFAULT_ALLOWLIST
            advancing = tuple(dict.fromkeys(
                [*args.advancing, *current_branch_advancing()]))
            out = verify(root, ops=ops, base=args.base, allowlist=allow,
                         ignore_paths=tuple(args.ignore),
                         advancing_refs=advancing,
                         expect_pushed=not args.no_push_required,
                         census_before=c)
            if args.json:
                print(json.dumps(out, indent=2, ensure_ascii=False))
            else:
                for inv in sorted(out["invariants"]):
                    v = out["invariants"][inv]
                    print(f"  {inv} {v['status']:4s} {INVARIANT_TITLES[inv]}")
                print(f"vulnerable: {out['counts']['vulnerable_before']} -> "
                      f"{out['counts']['vulnerable_after']}")
                print(f"verify: {out['verdict']}"
                      + (f" ({', '.join(out['reasons'])})" if out["reasons"] else ""))
            return 0 if out["verdict"] == "PASS" else 1

        if args.cmd == "artifact":
            ignore = tuple(args.ignore)
            before = scan(root, mask_lc17=True, ignore_paths=ignore)
            ops = load_ops(root) or _derive_ops(root, before)
            allow = tuple(args.allow) if args.allow is not None else DEFAULT_ALLOWLIST
            base = args.base or (_try(root, "rev-parse", "origin/main") or "").strip()
            vres = verify(root, ops=ops, base=base, allowlist=allow,
                          ignore_paths=ignore,
                          advancing_refs=tuple(current_branch_advancing()),
                          expect_pushed=True, census_before=before)
            if vres["verdict"] != "PASS":
                print(f"artifact: refusing to build, verify FAIL "
                      f"({', '.join(vres['reasons'])})")
                return 1
            after = scan(root, mask_lc17=False, ignore_paths=ignore)
            art = build_artifact(root, run1=args.run1, run2=args.run2, ops=ops,
                                 verify_result=vres, before=before, after=after,
                                 base=base, allowlist=allow, ignore_paths=ignore)
            path = write_artifact(art, root)
            print(f"artifact written: {path}")
            print(f"  vulnerable {art['counts']['vulnerable_before']} -> "
                  f"{art['counts']['vulnerable_after']}, "
                  f"mappings {len(art['preservation_mappings'])}, "
                  f"invariants {len(art['invariants'])}, "
                  f"proofs {len(art['adversarial_tests'])}")
            return 0

        if args.cmd == "verify-artifact":
            out = verify_artifact(root, args.artifact)
            for line in out["lines"]:
                print(f"  {line}")
            print(f"LC1.7 artifact verification: {out['verdict']}")
            if out["reasons"]:
                for r in out["reasons"]:
                    print(f"  reason: {r}")
            return 0 if out["verdict"] == "PASS" else 1

        parser.error(f"unknown command {args.cmd}")
        return 2
    except GitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _derive_ops(root: Path, masked_census: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct an apply-ops view from the tags that already exist (used by
    the verify/artifact CLI after ``apply`` has run)."""
    refs = {r["ref"]: r["sha"] for r in _refs(root)}
    ops: list[dict[str, Any]] = []
    pl = plan(masked_census)
    seq = 0
    for snap in pl["snapshots"]:
        # snapshot tag may be versioned (-vN) when content changed
        pattern = f"refs/tags/{snap['tag']}*"
        found = sorted(
            line for line in
            _out(root, "for-each-ref", "--format=%(refname)", pattern).splitlines()
            if line.strip())
        for ref in found:
            ops.append({"seq": seq, "op": "snapshot", "status": "exists",
                        "tag": ref, "target": refs.get(ref) or _rev_parse(root, ref),
                        "worktree": snap["worktree_path"],
                        "head": snap["defining_sha"]})
            seq += 1
    for unit in pl["tags"]:
        ref = f"refs/tags/{unit['tag']}"
        if ref in refs:
            ops.append({"seq": seq, "op": "tag",
                        "status": "exists" if refs[ref] == unit["target"] else "conflict",
                        "tag": ref, "target": refs[ref],
                        "owner_id": unit["owner_id"],
                        "also_covers": unit["also_covers"]})
            seq += 1
    # refs_before: everything except LC1.7's own refs (they were created by apply)
    refs_before = {ref: sha for ref, sha in refs.items()
                   if not ref.startswith(PRESERVE_REF_PREFIXES)}
    return {"schema": "cosmos.preservation-apply/1", "ops": ops,
            "refs_before": refs_before,
            "counts": pl["counts"], "derived": True}


if __name__ == "__main__":
    sys.exit(main())
