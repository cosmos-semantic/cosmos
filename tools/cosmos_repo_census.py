#!/usr/bin/env python3
"""LC1.1 — Repository state census (truth reconciliation, read-only).

Records the *observable* repository state across five distinct truth planes and
never collapses them into a single asserted state:

* **canonical remote truth**  — origin/main + observable remote branches
* **local checkout truth**    — HEAD, local branches, working-tree state, local-only commits
* **linked-worktree truth**   — ``git worktree list`` (path / branch-or-detached / HEAD)
* **forge/PR truth**         — open PRs with exact head/base SHAs
* **serving-copy truth**      — the serving plane's path/identity/HEAD and freshness vs canonical main

Every fact carries its ``source`` (the command/authority it came from), and any
fact that cannot be observed is explicitly classified ``UNAVAILABLE`` (depends on
an absent external system) or ``NOT_OBSERVABLE`` (depends on absent local state)
rather than guessed as "clean".

Reused machinery (no competing engine):
* ``tools.cosmos_branch_audit`` owns remote-branch audit semantics
  (``default_branch``/``branch_status`` -> ahead/behind/merged measurements).
* ``tools.cosmos_serving.load_state`` owns serving-plane identity.
* Native git plumbing for HEAD, worktrees, working-tree state, reachability and
  local-only commits; ``gh`` (forge API) for open-PR reality.

Read-only: the census never fetches, prunes, cleans, resets, merges, stashes or
mutates the serving copy. It only *observes*.

CLI::

    python tools/cosmos_repo_census.py --root . [--json] [--output <path>]
"""
from __future__ import annotations

import argparse
import json
from tools import cosmos_proc as subprocess
import sys
from pathlib import Path
from typing import Any, Callable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import cosmos_branch_audit as branch_audit
from tools import cosmos_serving as cosmos_serving

SCHEMA = "cosmos.repository-census/1"
UNAVAILABLE = "UNAVAILABLE"
NOT_OBSERVABLE = "NOT_OBSERVABLE"

# Injectable probes (tests substitute deterministic fakes; production defaults
# below read the real forge / serving plane / network).
PrLister = Callable[[], tuple[list[dict[str, Any]] | None, str | None]]
ServingLoader = Callable[[], dict[str, Any]]
OriginProbe = Callable[[Path], tuple[bool, str | None]]


def _unavailable(reason: str) -> dict[str, str]:
    return {"status": UNAVAILABLE, "reason": reason}


def _not_observable(reason: str) -> dict[str, str]:
    return {"status": NOT_OBSERVABLE, "reason": reason}


def _is_absent(value: Any) -> bool:
    return isinstance(value, dict) and "status" in value


def _git(root: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess | None:
    """Read-only git. Never raises; ``None`` means the command could not run."""
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _out(root: Path, *args: str) -> str | None:
    result = _git(root, *args)
    if result is None or result.returncode != 0:
        return None
    return result.stdout.strip()


# --------------------------------------------------------------------------- probes (defaults)


def _default_pr_lister() -> tuple[list[dict[str, Any]] | None, str | None]:
    """Forge truth: open PRs with exact head/base SHAs. ``None`` when the forge
    CLI or network is unavailable (reported as UNAVAILABLE, never 'clean')."""
    try:
        result = subprocess.run(
            ["gh", "pr", "list", "--state", "open", "--limit", "100",
             "--json", "number,title,headRefName,headRefOid,baseRefName,baseRefOid,createdAt"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"gh unavailable: {exc}"
    if result.returncode != 0:
        return None, f"gh pr list failed: {(result.stderr or result.stdout).strip()[:300]}"
    try:
        return json.loads(result.stdout or "[]"), None
    except json.JSONDecodeError as exc:
        return None, f"gh pr list returned unparseable JSON: {exc}"


def _default_serving_loader() -> dict[str, Any]:
    try:
        return cosmos_serving.load_state()
    except Exception as exc:  # noqa: BLE001 - a broken serving state must not crash the census
        return {"__error__": str(exc)}


def _default_origin_probe(root: Path) -> tuple[bool, str | None]:
    """Reachability only (read-only, does not move any local ref)."""
    result = _git(root, "ls-remote", "--heads", "origin", timeout=30)
    if result is None or result.returncode != 0:
        detail = (result.stderr if result else "git ls-remote did not run").strip()[:200]
        return False, detail
    return True, None


# --------------------------------------------------------------------------- derivations


def _classify(ahead: int | None, behind: int | None) -> str:
    """merged | unmerged | divergent, relative to canonical main."""
    if ahead is None or behind is None:
        return NOT_OBSERVABLE
    if ahead == 0:
        return "merged"
    if behind > 0:
        return "divergent"
    return "unmerged"


def _counts(root: Path, left: str, right: str) -> tuple[int | None, int | None]:
    """(ahead, behind) of ``right`` relative to ``left`` — via one rev-list call."""
    result = _git(root, "rev-list", "--left-right", "--count", f"{left}...{right}")
    if result is None or result.returncode != 0:
        return None, None
    parts = result.stdout.split()
    if len(parts) != 2:
        return None, None
    try:
        return int(parts[1]), int(parts[0])  # right-only = ahead, left-only = behind
    except ValueError:
        return None, None


def _revs(root: Path, *args: str, limit: int = 200) -> list[str]:
    result = _git(root, "rev-list", *args)
    if result is None or result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()][:limit]


def _collect_head(root: Path) -> dict[str, Any]:
    sha = _out(root, "rev-parse", "--verify", "HEAD")
    branch_ref = _out(root, "symbolic-ref", "--quiet", "HEAD")
    branch = branch_ref.rsplit("/", 1)[-1] if branch_ref else None
    return {
        "head_sha": sha if sha else _unavailable("HEAD is not resolvable"),
        "head_branch": branch if branch else "DETACHED",
        "detached": branch is None,
        "source": ["git rev-parse --verify HEAD", "git symbolic-ref --quiet HEAD"],
    }


def _collect_local_branches(root: Path, origin_main: str | None) -> dict[str, Any]:
    if origin_main is None:
        return {
            "branches": [],
            "classification": _not_observable("no canonical origin/main ref to classify against"),
            "source": ["git for-each-ref refs/heads", "git rev-list --left-right --count origin/main..."],
        }
    result = _git(root, "for-each-ref", "refs/heads", "--format=%(refname:short)%09%(objectname)")
    branches: list[dict[str, Any]] = []
    if result is not None and result.returncode == 0:
        for line in result.stdout.splitlines():
            name, _, sha = line.partition("\t")
            if not name:
                continue
            ahead, behind = _counts(root, origin_main, f"refs/heads/{name}")
            branches.append({
                "name": name,
                "head": sha,
                "ahead_of_canonical_main": ahead,
                "behind_canonical_main": behind,
                "classification": _classify(ahead, behind),
            })
    branches.sort(key=lambda b: b["name"])
    return {
        "branches": branches,
        "source": [
            "git for-each-ref refs/heads --format=%(refname:short)%09%(objectname)",
            "git rev-list --left-right --count origin/main...refs/heads/<name>",
        ],
    }


def _collect_remote_branches(root: Path, origin_main: str | None) -> dict[str, Any]:
    """Reuses cosmos_branch_audit.branch_status (the owning audit's semantics)."""
    if origin_main is None:
        return {
            "branches": [],
            "classification": _unavailable("no canonical origin/main ref to classify against"),
            "source": ["tools.cosmos_branch_audit.branch_status"],
        }
    default = branch_audit.default_branch(root)
    listed = branch_audit.list_remote_branches(root, default=default)
    branches: list[dict[str, Any]] = []
    for name in listed:
        status = branch_audit.branch_status(root, name, default=default)
        ahead = status.get("ahead_of_default")
        behind = status.get("behind_default")
        branches.append({
            "name": name,
            "ahead_of_canonical_main": ahead,
            "behind_canonical_main": behind,
            "merged_into_canonical_main": status.get("merged"),
            "classification": _classify(ahead, behind),
            "last_commit_subject": status.get("last_commit_subject"),
            "age_days": status.get("age_days"),
        })
    branches.sort(key=lambda b: b["name"])
    return {
        "branches": branches,
        "source": [
            "tools.cosmos_branch_audit.list_remote_branches",
            "tools.cosmos_branch_audit.branch_status (ahead/behind/merged vs origin/main)",
        ],
    }


def _collect_canonical_remote(root: Path, origin_main: str | None, probe: OriginProbe) -> dict[str, Any]:
    origin_url = _out(root, "remote", "get-url", "origin")
    if origin_url is None:
        return {
            "origin_configured": False,
            "origin_main_sha": _unavailable("no 'origin' remote configured"),
            "remote_reachability": "absent",
            "source": ["git remote get-url origin"],
        }
    reachable, detail = probe(root)
    remote = _out(root, "for-each-ref", "refs/remotes/origin/HEAD", "--format=%(refname)")
    branches = _git(root, "branch", "-r", "--format=%(refname:short)")
    remote_names: list[str] = []
    if branches is not None and branches.returncode == 0:
        remote_names = sorted(
            line.strip()[len("origin/"):]
            for line in branches.stdout.splitlines()
            if line.strip().startswith("origin/") and line.strip() != "origin/HEAD"
        )
    return {
        "origin_configured": True,
        "origin_url": origin_url,
        "origin_main_sha": origin_main if origin_main else _unavailable("origin/main ref is not present locally"),
        "remote_branches": remote_names if origin_main else _unavailable("no remote-tracking refs present locally"),
        "remote_reachability": "reachable" if reachable else "unreachable",
        "remote_probe_detail": None if reachable else (detail or "unreachable"),
        "source": [
            "git remote get-url origin",
            "git rev-parse origin/main (local remote-tracking ref; census does not fetch/prune)",
            "git branch -r --format=%(refname:short)",
            "git ls-remote --heads origin (read-only reachability probe)",
        ],
    }


def _collect_working_tree(root: Path) -> dict[str, Any]:
    staged = _git(root, "diff", "--cached", "--name-only")
    unstaged = _git(root, "diff", "--name-only")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard")

    def _lines(result: subprocess.CompletedProcess | None) -> list[str] | dict[str, str]:
        if result is None or result.returncode != 0:
            return _not_observable("git status command could not run")
        return sorted(line for line in result.stdout.splitlines() if line.strip())

    return {
        "staged_files": _lines(staged),
        "unstaged_files": _lines(unstaged),
        "untracked_files": _lines(untracked),
        "source": [
            "git diff --cached --name-only (index vs HEAD -> STAGED)",
            "git diff --name-only (worktree vs index -> UNSTAGED)",
            "git ls-files --others --exclude-standard (UNTRACKED)",
        ],
    }


def _collect_worktrees(root: Path) -> dict[str, Any]:
    result = _git(root, "worktree", "list", "--porcelain")
    if result is None or result.returncode != 0:
        return {"worktrees": [], "source": ["git worktree list --porcelain"],
                "status": _not_observable("git worktree list could not run")}
    worktrees: list[dict[str, Any]] = []
    entry: dict[str, Any] = {}
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            if entry:
                worktrees.append(entry)
            entry = {"path": value.strip()}
        elif key == "HEAD":
            entry["head"] = value.strip()
        elif key == "branch":
            # A detached worktree emits NO "branch" line — never report it as a branch.
            entry["branch"] = value.strip().removeprefix("refs/heads/")
            entry["detached"] = False
        elif key in ("bare", "detached"):
            entry["bare"] = key == "bare"
    if entry:
        worktrees.append(entry)
    main_path = str(root).replace("\\", "/").rstrip("/")
    for wt in worktrees:
        wt.setdefault("branch", None)
        wt["detached"] = wt["branch"] is None
        wt_path = str(wt.get("path", "")).replace("\\", "/").rstrip("/")
        # The main checkout is the worktree AT the repository root (git reports
        # paths with '/' separators; compare normalized). Never infer it from
        # HEAD equality — a detached worktree may share the main checkout's HEAD.
        wt["is_main_checkout"] = wt_path == main_path and not wt.get("bare", False)
    return {
        "worktrees": worktrees,
        "source": ["git worktree list --porcelain", "git rev-parse --verify HEAD (main checkout marker)"],
    }


def _collect_local_only_commits(root: Path, origin_present: bool, worktrees: list[dict[str, Any]]) -> dict[str, Any]:
    """Commits reachable from local refs but not from any origin ref."""
    tips: list[str] = []
    branches = _git(root, "for-each-ref", "refs/heads", "--format=%(refname)")
    if branches is not None and branches.returncode == 0:
        tips.extend(line.strip() for line in branches.stdout.splitlines() if line.strip())
    for wt in worktrees:
        head = wt.get("head")
        if head:
            tips.append(head)
    tips = sorted(set(tips))
    if not origin_present:
        commits = _revs(root, *tips) if tips else []
        return {
            "commits": commits,
            "count": len(commits),
            "note": "no 'origin' remote: every local commit is local-only by definition (list capped at 200)",
            "source": ["git rev-list <local tips>"],
        }
    if not tips:
        return {"commits": [], "count": 0, "source": ["git rev-list <local tips> --not --remotes=origin"]}
    commits = _revs(root, *tips, "--not", "--remotes=origin")
    return {
        "commits": commits,
        "count": len(commits),
        "source": ["git rev-list <local branch+worktree tips> --not --remotes=origin"],
    }


def _collect_remote_only_commits(root: Path, origin_present: bool, local_names: list[str]) -> dict[str, Any]:
    if not origin_present:
        return {"by_ref": {}, "count": 0,
                "source": ["git rev-list <local>..<origin/ref>"],
                "note": "no 'origin' remote: there is no remote side to compare against"}
    branches = _git(root, "branch", "-r", "--format=%(refname:short)")
    remote_names: list[str] = []
    if branches is not None and branches.returncode == 0:
        remote_names = sorted(
            line.strip() for line in branches.stdout.splitlines()
            if line.strip().startswith("origin/") and line.strip() != "origin/HEAD"
        )
    by_ref: dict[str, list[str]] = {}
    for remote in remote_names:
        short = remote[len("origin/"):]
        if short not in local_names:
            continue  # no corresponding local ref -> nothing to be "remote-only relative to"
        commits = _revs(root, f"{short}..{remote}")
        if commits:
            by_ref[remote] = commits
    return {
        "by_ref": by_ref,
        "count": sum(len(v) for v in by_ref.values()),
        "source": ["git rev-list <local-branch>..<origin/branch> (relative to the corresponding local ref)"],
    }


def _collect_open_prs(pr_lister: PrLister) -> dict[str, Any]:
    prs, error = pr_lister()
    if prs is None:
        return {"open_prs": [], "status": _unavailable(error or "forge could not be queried"), "count": 0,
                "source": ["gh pr list --state open --json number,title,headRefName,headRefOid,baseRefName,baseRefOid"]}
    open_prs = sorted(
        [
            {
                "number": pr.get("number"),
                "title": pr.get("title"),
                "head_ref": pr.get("headRefName"),
                "head_sha": pr.get("headRefOid"),
                "base_ref": pr.get("baseRefName"),
                "base_sha": pr.get("baseRefOid"),
            }
            for pr in prs
        ],
        key=lambda p: p["number"] or 0,
    )
    return {"open_prs": open_prs, "count": len(open_prs),
            "source": ["gh pr list --state open --json number,title,headRefName,headRefOid,baseRefName,baseRefOid"]}


def _collect_serving_copy(loader: ServingLoader, origin_main: str | None) -> dict[str, Any]:
    state = loader()
    if not state or state.get("__error__") or not state.get("worktree"):
        reason = state.get("__error__") if state.get("__error__") else "no serving state (serving copy not installed)"
        return {"path": _unavailable(str(reason)), "identity": _unavailable(str(reason)),
                "head": _unavailable(str(reason)), "freshness": _unavailable(str(reason)),
                "source": ["tools.cosmos_serving.load_state"]}
    worktree = Path(state["worktree"])
    identity = {
        "state_commit": state.get("commit"),
        "state_ref": state.get("ref"),
        "project": state.get("project"),
        "installed_at": state.get("installed_at") or state.get("updated_at"),
    }
    head = _out(worktree, "rev-parse", "--verify", "HEAD")
    if head is None:
        head_value: Any = _not_observable(f"serving worktree missing or not a git checkout: {worktree}")
        freshness: Any = _not_observable("serving worktree HEAD not observable")
    else:
        head_value = head
        serving = state.get("commit") or head
        if origin_main is None:
            freshness = _not_observable("no canonical origin/main ref to compare against")
        elif serving == origin_main:
            freshness = "current"
        else:
            behind = _git(worktree, "merge-base", "--is-ancestor", serving, origin_main)
            ahead = _git(worktree, "merge-base", "--is-ancestor", origin_main, serving)
            if behind is None or ahead is None:
                freshness = _not_observable("serving freshness could not be measured")
            elif behind.returncode == 0:
                freshness = "stale"          # serving is an ancestor of canonical main
            elif ahead.returncode == 0:
                freshness = "ahead"          # serving contains commits canonical main lacks
            else:
                freshness = "divergent"      # histories split
    return {
        "path": str(worktree),
        "identity": identity,
        "head": head_value,
        "freshness": freshness,
        "source": [
            "tools.cosmos_serving.load_state (state.json)",
            "git -C <serving worktree> rev-parse --verify HEAD",
            "git merge-base --is-ancestor <serving> <origin/main> (freshness vs canonical main)",
        ],
    }


# --------------------------------------------------------------------------- collect / render


def collect(
    root: Path | str,
    *,
    pr_lister: PrLister | None = None,
    serving_loader: ServingLoader | None = None,
    origin_probe: OriginProbe | None = None,
) -> dict[str, Any]:
    """Derive the five-plane repository census. Pure observation — never mutates state.

    Deterministic for unchanged repository state (no timestamps, no iteration
    over unordered data): two runs over the same state yield materially
    identical census facts.
    """
    root = Path(root)
    origin_main = _out(root, "rev-parse", "--verify", "refs/remotes/origin/main")
    origin_present = origin_main is not None

    head = _collect_head(root)
    canonical_remote = _collect_canonical_remote(root, origin_main, origin_probe or _default_origin_probe)
    local_branches = _collect_local_branches(root, origin_main)
    remote_branches = _collect_remote_branches(root, origin_main)
    worktrees = _collect_worktrees(root)
    local_names = [b["name"] for b in local_branches["branches"]] if isinstance(local_branches.get("branches"), list) else []

    local_main = _out(root, "rev-parse", "--verify", "refs/heads/main")
    if local_main is None:
        local_main_state: Any = _not_observable("no local 'main' branch exists")
        vs_origin: Any = _not_observable("no local 'main' branch to compare")
    elif origin_main is None:
        local_main_state = local_main
        vs_origin = _not_observable("no canonical origin/main ref to compare against")
    else:
        local_main_state = local_main
        ahead, behind = _counts(root, origin_main, "refs/heads/main")
        if ahead is None and behind is None:
            vs_origin = _not_observable("local main vs origin/main could not be measured")
        elif ahead == 0 and behind == 0:
            vs_origin = "equal"
        elif ahead and ahead > 0 and behind and behind > 0:
            vs_origin = "divergent"
        elif ahead and ahead > 0:
            vs_origin = "ahead"
        else:
            vs_origin = "behind"

    local_checkout = {
        "head": head,
        "local_main_sha": local_main_state,
        "local_main_vs_origin_main": vs_origin,
        "local_branches": local_branches,
        "working_tree": _collect_working_tree(root),
        "source": [
            "git rev-parse --verify refs/heads/main",
            "git rev-list --left-right --count origin/main...refs/heads/main",
        ],
    }

    census: dict[str, Any] = {
        "schema": SCHEMA,
        "canonical_remote": canonical_remote,
        "local_checkout": local_checkout,
        "linked_worktrees": worktrees,
        "local_only_commits": _collect_local_only_commits(root, origin_present, worktrees.get("worktrees", [])),
        "remote_only_commits": _collect_remote_only_commits(root, origin_present, local_names),
        "forge_pr": _collect_open_prs(pr_lister or _default_pr_lister),
        "serving_copy": _collect_serving_copy(serving_loader or _default_serving_loader, origin_main),
    }

    # Counts derived from the planes above (never asserted independently).
    all_branches = (
        [(b["name"], b["classification"]) for b in local_branches.get("branches", [])]
        + [(b["name"], b["classification"]) for b in remote_branches.get("branches", [])]
        if isinstance(remote_branches.get("branches"), list) else
        [(b["name"], b["classification"]) for b in local_branches.get("branches", [])]
    )
    class_counts = {"merged": 0, "unmerged": 0, "divergent": 0, NOT_OBSERVABLE: 0}
    for _, classification in all_branches:
        class_counts[classification] = class_counts.get(classification, 0) + 1

    working = local_checkout["working_tree"]
    _n = lambda v: len(v) if isinstance(v, list) else 0  # noqa: E731
    census["counts"] = {
        "local_branches": _n(local_branches.get("branches", [])),
        "remote_branches": _n(remote_branches.get("branches", [])) if isinstance(remote_branches.get("branches"), list) else 0,
        "branches_merged": class_counts.get("merged", 0),
        "branches_unmerged": class_counts.get("unmerged", 0),
        "branches_divergent": class_counts.get("divergent", 0),
        "linked_worktrees": _n(worktrees.get("worktrees", [])),
        "local_only_commits": census["local_only_commits"].get("count", 0),
        "remote_only_commits": census["remote_only_commits"].get("count", 0),
        "open_prs": census["forge_pr"].get("count", 0),
        "staged_files": _n(working.get("staged_files", [])),
        "unstaged_files": _n(working.get("unstaged_files", [])),
        "untracked_files": _n(working.get("untracked_files", [])),
    }

    census["branch_classification"] = remote_branches
    census["unobservable"] = _collect_unobservable(census)
    return census


def _collect_unobservable(census: dict[str, Any]) -> list[dict[str, str]]:
    """Flatten every UNAVAILABLE/NOT_OBSERVABLE leaf so absence is explicit."""
    found: list[dict[str, str]] = []

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            if "status" in node and node.get("status") in (UNAVAILABLE, NOT_OBSERVABLE):
                found.append({"item": path, "status": node["status"], "reason": str(node.get("reason", ""))})
                return
            for key, value in node.items():
                if key in ("source", "notes", "note"):
                    continue
                _walk(value, f"{path}.{key}" if path else str(key))
        elif isinstance(node, list):
            for index, value in enumerate(node):
                _walk(value, f"{path}[{index}]")

    for plane, value in census.items():
        if plane in ("schema", "counts", "unobservable", "branch_classification"):
            continue
        _walk(value, plane)
    return found


def render_summary(census: dict[str, Any]) -> str:
    """Concise human summary of the census facts (embedded in the artifact)."""
    counts = census.get("counts", {})
    local = census.get("local_checkout", {})
    head = local.get("head", {})
    canonical = census.get("canonical_remote", {})
    serving = census.get("serving_copy", {})
    lines = [
        f"HEAD {str(head.get('head_sha'))[:12]} on {head.get('head_branch')}",
        f"origin/main {str(canonical.get('origin_main_sha'))[:12] if canonical.get('origin_configured') else 'UNAVAILABLE'}"
        f" ({canonical.get('remote_reachability', '?')})",
        f"local main vs origin/main: {local.get('local_main_vs_origin_main')}",
        f"branches: {counts.get('local_branches', 0)} local / {counts.get('remote_branches', 0)} remote"
        f" (merged {counts.get('branches_merged', 0)}, unmerged {counts.get('branches_unmerged', 0)},"
        f" divergent {counts.get('branches_divergent', 0)})",
        f"linked worktrees: {counts.get('linked_worktrees', 0)}",
        f"local-only commits: {counts.get('local_only_commits', 0)};"
        f" remote-only commits: {counts.get('remote_only_commits', 0)}",
        f"open PRs: {counts.get('open_prs', 0)}",
        f"staged/unstaged/untracked: {counts.get('staged_files', 0)}/"
        f"{counts.get('unstaged_files', 0)}/{counts.get('untracked_files', 0)}",
        f"serving copy: head {str(serving.get('head'))[:12]} freshness={serving.get('freshness')}",
        f"unobservable facts: {len(census.get('unobservable', []))}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos-repo-census", description="LC1.1 repository state census (read-only)")
    parser.add_argument("--root", default=".", help="project root (default: cwd)")
    parser.add_argument("--json", action="store_true", help="emit the full census as JSON")
    parser.add_argument("--output", help="write the census JSON to this path")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    census = collect(root)
    if args.output:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(census, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        sys.stdout.write(json.dumps(census, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(render_summary(census) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
