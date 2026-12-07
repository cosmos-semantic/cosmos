#!/usr/bin/env python3
"""Cosmos branch audit (Wave 1) -- enumerate remote branches and report which
are unmerged/stale against the default branch, so dangling work is visible to
every session automatically instead of depending on any agent remembering to
check (the "200 unmerged branches" risk this whole program exists to close).

Read-only: this tool never pushes, deletes, or otherwise mutates a branch. It
answers one question -- "what is on the remote that main does not have, and
how old is it?" -- using only local git plumbing (``git fetch --prune`` +
``rev-list``/``log`` against remote-tracking refs), so it needs no GitHub
token and degrades gracefully (never raises into a SessionStart hook) when
there is no remote or the network is unavailable.

CLI::

    python tools/cosmos_branch_audit.py report [--root .] [--json] [--stale-days 14]
"""
from __future__ import annotations

import json
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_STALE_DAYS = 14


def _git(root: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout
    )


def _parse_git_iso_date(raw: str) -> datetime | None:
    """Parse a git ``%aI`` (strict ISO 8601) date string.

    git represents a UTC offset as a trailing "Z" on some versions and as
    "+00:00" on others (observed directly: git 2.43 emits "+00:00", git
    2.55 emits "Z" for the same commit) -- both are valid ISO 8601. Python's
    ``datetime.fromisoformat`` only gained "Z" support in 3.11, so this
    normalizes it explicitly rather than trusting stdlib parsing to accept
    every git version's own output identically. Returns ``None`` (never
    raises) on anything unparseable, so a caller can degrade gracefully.
    """
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def default_branch(root: Path) -> str:
    """Best-effort default branch name: origin/HEAD symref, else 'main' if it
    exists as a remote branch, else the current local branch."""
    result = _git(root, "symbolic-ref", "refs/remotes/origin/HEAD")
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip().rsplit("/", 1)[-1]
    branches = _git(root, "branch", "-r", "--format=%(refname:short)")
    if branches.returncode == 0 and "origin/main" in branches.stdout.split():
        return "main"
    current = _git(root, "branch", "--show-current")
    return current.stdout.strip() or "main"


def fetch_remote(root: Path, *, timeout: int = 30) -> bool:
    """Best-effort ``git fetch --prune origin``. Returns whether it succeeded;
    a failure (offline, no remote) is never fatal -- the audit falls back to
    whatever remote-tracking refs are already known locally."""
    try:
        result = _git(root, "fetch", "--prune", "origin", timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0


def list_remote_branches(root: Path, *, default: str) -> list[str]:
    result = _git(root, "branch", "-r", "--format=%(refname:short)")
    if result.returncode != 0:
        return []
    names = []
    for line in result.stdout.splitlines():
        name = line.strip()
        if not name or name in ("origin/HEAD", f"origin/{default}"):
            continue
        if name.startswith("origin/"):
            names.append(name[len("origin/"):])
    return sorted(names)


# A ref name, author date, author and subject are requested in ONE
# ``for-each-ref`` pass instead of two processes per branch. ``\x1f`` is the
# field separator: ``for-each-ref`` does not interpret ``%x1f`` escapes, so a
# literal separator is used and stripped below.
_FIELD_SEP = "\x1f"
_BULK_FORMAT = _FIELD_SEP.join((
    "%(refname:short)",
    "%(ahead-behind:__BASE__)",
    "%(authordate:iso-strict)",
    "%(authorname)",
    "%(subject)",
))


def _parse_iso(raw: str) -> datetime | None:
    """Same normalization as ``_parse_git_iso_date`` (see its docstring)."""
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def branch_status_bulk(root: Path, *, default: str, now: datetime | None = None,
                       branches: list[str] | None = None) -> list[dict[str, Any]]:
    """Bulk equivalent of ``[branch_status(...) for ...]``.

    One ``git for-each-ref`` replaces the 2-per-branch ``rev-list`` + ``log``
    fan-out (562 processes at 281 branches, ~90s of pure process-spawn cost).
    The information is identical -- ``%(ahead-behind:<base>)`` reports
    ``ahead behind``, which is exactly ``rev-list --left-right --count``'s
    ``behind ahead`` pair read in the opposite order -- and no field is
    dropped to gain speed.

    Any git that cannot expand the ``%(ahead-behind:)`` atom (pre-2.41) falls
    back to the per-branch path, so behavior degrades to the previous cost
    rather than to a wrong answer.
    """
    now = now or _utc_now()
    if branches is None:
        branches = list_remote_branches(root, default=default)

    result = _git(root, "for-each-ref",
                  f"--format={_BULK_FORMAT.replace('__BASE__', f'origin/{default}')}",
                  "refs/remotes/origin")
    if result.returncode == 0:
        rows: dict[str, dict[str, Any]] = {}
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split(_FIELD_SEP)
            if len(parts) != 5:
                continue
            name, ab, committed_at, author, subject = parts
            if not name.startswith("origin/"):
                continue
            bare = name[len("origin/"):]
            if not bare or bare in ("HEAD", default):
                continue
            try:
                ahead_s, behind_s = ab.split()
                ahead, behind = int(ahead_s), int(behind_s)
            except (ValueError, AttributeError):
                continue
            commit_dt = _parse_iso(committed_at)
            rows[bare] = {
                "branch": bare,
                "ahead_of_default": ahead,
                "behind_default": behind,
                "merged": ahead == 0,
                "last_commit_at": committed_at or None,
                "last_commit_author": author,
                "last_commit_subject": subject,
                "age_days": (round((now - commit_dt).total_seconds() / 86400.0, 1)
                             if commit_dt is not None else None),
            }
        if rows:
            return [rows[b] for b in branches if b in rows]

    # Unsupported atom or unusable output: degrade to the per-branch truth.
    return [branch_status(root, name, default=default, now=now) for name in branches]


def branch_status(root: Path, branch: str, *, default: str, now: datetime | None = None) -> dict[str, Any]:
    now = now or _utc_now()
    ref = f"origin/{branch}"
    base_ref = f"origin/{default}"

    counts = _git(root, "rev-list", "--left-right", "--count", f"{base_ref}...{ref}")
    ahead = behind = None
    if counts.returncode == 0:
        parts = counts.stdout.split()
        if len(parts) == 2:
            behind, ahead = int(parts[0]), int(parts[1])

    last_commit = _git(root, "log", "-1", "--format=%aI%x1f%an%x1f%s", ref)
    committed_at: str | None = None
    author: str | None = None
    subject: str | None = None
    age_days: float | None = None
    if last_commit.returncode == 0 and last_commit.stdout.strip():
        fields = last_commit.stdout.strip().split("\x1f", 2)
        if len(fields) == 3:
            committed_at, author, subject = fields
            commit_dt = _parse_git_iso_date(committed_at)
            if commit_dt is not None:
                age_days = (now - commit_dt).total_seconds() / 86400.0

    merged = ahead == 0 if ahead is not None else None

    return {
        "branch": branch,
        "ahead_of_default": ahead,
        "behind_default": behind,
        "merged": merged,
        "last_commit_at": committed_at,
        "last_commit_author": author,
        "last_commit_subject": subject,
        "age_days": round(age_days, 1) if age_days is not None else None,
    }


def classify(status: dict[str, Any], *, stale_days: int) -> str:
    """merged_stale: safe-to-delete (fully merged, nothing unique).
    unmerged_stale: has unique commits main doesn't, and hasn't moved in
    stale_days -- the actual "dangling work" risk.
    active: recent, still in flight, not actionable."""
    if status["merged"] is True:
        return "merged_stale"
    age = status["age_days"]
    if age is not None and age >= stale_days:
        return "unmerged_stale"
    return "active"


def branch_audit_report(root: Path | str, *, stale_days: int = DEFAULT_STALE_DAYS,
                         do_fetch: bool = True, fetch_timeout: int = 30) -> dict[str, Any]:
    root = Path(root)
    if not (root / ".git").exists():
        return {"available": False, "reason": "not a git repository"}
    remote = _git(root, "remote", "get-url", "origin")
    if remote.returncode != 0:
        return {"available": False, "reason": "no 'origin' remote configured"}

    fetched = fetch_remote(root, timeout=fetch_timeout) if do_fetch else None
    default = default_branch(root)
    branches = list_remote_branches(root, default=default)

    now = _utc_now()
    statuses = branch_status_bulk(root, default=default, now=now, branches=branches)
    buckets: dict[str, list[dict[str, Any]]] = {"merged_stale": [], "unmerged_stale": [], "active": []}
    for status in statuses:
        buckets[classify(status, stale_days=stale_days)].append(status)

    for bucket in buckets.values():
        bucket.sort(key=lambda s: (s["age_days"] is None, -(s["age_days"] or 0)))

    return {
        "available": True,
        "default_branch": default,
        "fetched": fetched,
        "stale_days_threshold": stale_days,
        "total_remote_branches": len(branches),
        "merged_stale": buckets["merged_stale"],
        "unmerged_stale": buckets["unmerged_stale"],
        "active": buckets["active"],
    }


def render_summary(report: dict[str, Any]) -> str:
    if not report.get("available"):
        return f"Branch audit: unavailable ({report.get('reason', 'unknown')})"
    merged_n = len(report["merged_stale"])
    unmerged_n = len(report["unmerged_stale"])
    active_n = len(report["active"])
    total = report["total_remote_branches"]
    if merged_n == 0 and unmerged_n == 0:
        return f"Branch audit: {total} remote branch(es) besides {report['default_branch']}, all active/recent"
    parts = [f"{total} remote branch(es) besides {report['default_branch']}"]
    if merged_n:
        parts.append(f"{merged_n} fully merged (safe to delete)")
    if unmerged_n:
        oldest = report["unmerged_stale"][0]
        age = oldest["age_days"]
        parts.append(
            f"{unmerged_n} unmerged and stale (>{report['stale_days_threshold']}d) -- "
            f"oldest '{oldest['branch']}' {age}d since last commit"
        )
    if active_n:
        parts.append(f"{active_n} active")
    return "Branch audit: " + "; ".join(parts)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="cosmos-branch-audit")
    sub = parser.add_subparsers(dest="command", required=True)
    report_cmd = sub.add_parser("report", help="enumerate remote branches vs the default branch")
    report_cmd.add_argument("--root", type=Path, default=Path("."))
    report_cmd.add_argument("--stale-days", type=int, default=DEFAULT_STALE_DAYS)
    report_cmd.add_argument("--no-fetch", action="store_true", help="skip git fetch; use local remote-tracking refs as-is")
    report_cmd.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "report":
        report = branch_audit_report(args.root, stale_days=args.stale_days, do_fetch=not args.no_fetch)
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            print(render_summary(report))
        return 0
    return 2  # pragma: no cover - argparse enforces a valid command


if __name__ == "__main__":
    raise SystemExit(main())
