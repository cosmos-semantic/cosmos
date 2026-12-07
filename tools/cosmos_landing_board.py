#!/usr/bin/env python3
"""Landing board — an agent-agnostic view of every open PR, computed live from
GitHub each time (never cached, never dependent on any agent's memory or
self-report), split into exactly two buckets:

* **merge candidates** — every required check green (incl. ``cosmos-certification``),
  not draft, no merge conflict, has a ``Work-Unit:`` trailer. A candidate is
  further tagged ``auto_mergeable`` when it also stays within the size cap and
  touches no governed path (``governance/policy/guard-policy.json``'s
  ``protected_globs`` — the same boundary the guard already uses, reused here
  rather than inventing a second definition of "sensitive file").
* **needs attention** — red/failing checks, a conflict, a stuck draft, or a
  build that has been running far longer than normal.

Reconciliation audit finding (2026-09-18): work was going unmerged because
nothing surfaced it reliably across sessions/agents — the tracker is
self-maintained prose, and "is this PR ready" was only ever in one agent's
head. This module answers that question from git/GitHub ground truth alone,
so it is the same for any harness or agent that asks, and for the SessionStart
binding every session already reads (``tools/cosmos_session_start.py``).

``land <PR#>`` is a gate, not a self-certification: it re-verifies the live
state (not a cached view) before merging, so invoking it — whether by a human
one-click or an agent — only ever acts on evidence someone else's CI already
produced, never on the caller's own say-so.

CLI::

    python -m tools.cosmos_landing_board board [--root .] [--json]
    python -m tools.cosmos_landing_board land <PR#> [--root .]
    python -m tools.cosmos_landing_board auto-merge [--root .]   # CI entry point
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
from tools import cosmos_proc as subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

POLICY_RELATIVE = Path("governance") / "policy" / "landing-board.json"
POLICY_SCHEMA = "cosmos.landing-board-policy/1"
API_ROOT = "https://api.github.com"

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "auto_merge": {"enabled": True, "max_changed_files": 20, "max_changed_lines": 500},
    "stale_hours": 48,
    "build_stuck_hours": 2,
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _age_hours(iso: str | None, now: datetime | None = None) -> float | None:
    if not iso:
        return None
    try:
        then = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return ((now or datetime.now(timezone.utc)) - then).total_seconds() / 3600.0


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)


def repo_slug(root: Path) -> str | None:
    """``owner/repo`` parsed from the ``origin`` remote URL. Only GitHub is
    supported today (R5 forge adapters cover generation, not querying yet)."""
    result = _git(root, "remote", "get-url", "origin")
    url = result.stdout.strip()
    match = re.search(r"github\.com[:/]+([^/]+)/([^/.]+?)(?:\.git)?/?$", url)
    return f"{match.group(1)}/{match.group(2)}" if match else None


def load_policy(root: Path) -> dict[str, Any]:
    """Merge the governed policy over defaults; a missing/damaged file never
    disables the size cap or the governed-path exclusion (never weaker)."""
    policy = json.loads(json.dumps(DEFAULT_POLICY))  # deep copy
    path = root / POLICY_RELATIVE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return policy
    if raw.get("schema") != POLICY_SCHEMA:
        return policy
    auto_merge = raw.get("auto_merge")
    if isinstance(auto_merge, dict):
        for key in ("enabled", "max_changed_files", "max_changed_lines"):
            if key in auto_merge:
                policy["auto_merge"][key] = auto_merge[key]
    for key in ("stale_hours", "build_stuck_hours"):
        if isinstance(raw.get(key), (int, float)):
            policy[key] = raw[key]
    return policy


def protected_globs(root: Path) -> list[str]:
    """Reuse the guard's governed-path list rather than defining a second one."""
    from tools import cosmos_guard as guard

    return guard.load_policy(root).protected_globs


def _touches_governed_path(paths: list[str], globs: list[str]) -> str | None:
    for relative in paths:
        for pattern in globs:
            if fnmatch.fnmatch(relative, pattern) or (pattern.endswith("/**") and (relative == pattern[:-3] or relative.startswith(pattern[:-2]))):
                return f"{relative} matches governed path {pattern}"
    return None


# --------------------------------------------------------------------------- GitHub API (thin, isolated for testability)


def _token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")


def _api(path: str, *, token: str | None, method: str = "GET", body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{API_ROOT}{path}", data=data, method=method, headers={
        "Authorization": f"Bearer {token}" if token else "",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "cosmos-landing-board",
        **({"Content-Type": "application/json"} if data is not None else {}),
    })
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read()
        return json.loads(raw.decode("utf-8")) if raw else {}


def _paginate(path: str, *, token: str | None, per_page: int = 100, max_pages: int = 10) -> list[Any]:
    out: list[Any] = []
    for page in range(1, max_pages + 1):
        sep = "&" if "?" in path else "?"
        batch = _api(f"{path}{sep}per_page={per_page}&page={page}", token=token)
        if not isinstance(batch, list) or not batch:
            break
        out.extend(batch)
        if len(batch) < per_page:
            break
    return out


ApiFn = Callable[..., Any]


def fetch_candidates(slug: str, *, token: str | None, api: ApiFn = _api, paginate: ApiFn = _paginate) -> list[dict[str, Any]]:
    """Every open PR with enough detail (files, check-runs, mergeable_state) to classify.

    One PR's data failing to fetch (rate limit, transient API error) must never
    stop this from evaluating the rest — this runs unattended every 15 minutes,
    so a single bad PR silently blocking every other eligible merge would be
    exactly the kind of quiet failure this tool exists to prevent."""
    listed = paginate(f"/repos/{slug}/pulls?state=open", token=token)
    out = []
    errors = []
    for item in listed:
        number = item["number"]
        try:
            detail = api(f"/repos/{slug}/pulls/{number}", token=token)
            files = paginate(f"/repos/{slug}/pulls/{number}/files", token=token)
            checks = api(f"/repos/{slug}/commits/{detail['head']['sha']}/check-runs", token=token)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, KeyError) as exc:
            errors.append(f"#{number}: {type(exc).__name__}: {exc}")
            continue
        out.append({"detail": detail, "files": [f["filename"] for f in files if "filename" in f],
                    "check_runs": (checks or {}).get("check_runs", [])})
    if errors:
        print(f"landing board: {len(errors)} PR(s) could not be fetched, skipped: {'; '.join(errors)}", file=sys.stderr)
    return out


# --------------------------------------------------------------------------- classification (pure, no network)


def classify_one(candidate: dict[str, Any], *, policy: dict[str, Any], globs: list[str], now: datetime | None = None) -> dict[str, Any]:
    detail, files, checks = candidate["detail"], candidate["files"], candidate["check_runs"]
    number, title = detail["number"], detail["title"]
    age = _age_hours(detail.get("updated_at"), now)
    base = {"number": number, "title": title, "url": detail.get("html_url"), "age_hours": age}

    if detail.get("draft"):
        return {**base, "bucket": "needs-attention", "reasons": ["draft — mark ready for review"]}
    if detail.get("mergeable_state") in ("dirty", "conflicting"):
        return {**base, "bucket": "needs-attention", "reasons": ["merge conflict against base"]}

    pending = [c for c in checks if c.get("status") != "completed"]
    failed = [c for c in checks if c.get("status") == "completed" and c.get("conclusion") not in ("success", "neutral", "skipped")]
    if failed:
        names = ", ".join(sorted({c["name"] for c in failed}))
        return {**base, "bucket": "needs-attention", "reasons": [f"failing check(s): {names}"]}
    if pending:
        stuck_hours = policy.get("build_stuck_hours", DEFAULT_POLICY["build_stuck_hours"])
        if age is not None and age > stuck_hours:
            names = ", ".join(sorted({c["name"] for c in pending}))
            return {**base, "bucket": "needs-attention", "reasons": [f"check(s) still running after {age:.0f}h: {names}"]}
        return {**base, "bucket": "in-flight", "reasons": ["CI still running"]}
    if not checks:
        return {**base, "bucket": "needs-attention", "reasons": ["no checks have reported — certification gate did not run"]}

    stale_hours = policy.get("stale_hours", DEFAULT_POLICY["stale_hours"])
    reasons = []
    if age is not None and age > stale_hours:
        reasons.append(f"green for over {stale_hours}h without landing")

    body = str(detail.get("body") or "")
    has_work_unit = bool(re.search(r"^Work-Unit:\s*\S+", body, re.MULTILINE))
    if not has_work_unit:
        reasons.append("no Work-Unit trailer in the PR body")

    governed_hit = _touches_governed_path(files, globs)
    auto_cfg = policy.get("auto_merge", DEFAULT_POLICY["auto_merge"])
    oversized = (detail.get("changed_files", 0) or 0) > auto_cfg["max_changed_files"] or \
        ((detail.get("additions", 0) or 0) + (detail.get("deletions", 0) or 0)) > auto_cfg["max_changed_lines"]

    auto_reasons = []
    if not auto_cfg.get("enabled", True):
        auto_reasons.append("auto-merge disabled by policy")
    if governed_hit:
        auto_reasons.append(governed_hit)
    if oversized:
        auto_reasons.append(f"diff exceeds size cap ({detail.get('changed_files')} files / "
                            f"{(detail.get('additions', 0) or 0) + (detail.get('deletions', 0) or 0)} lines)")
    if not has_work_unit:
        auto_reasons.append("no Work-Unit trailer")

    return {**base, "bucket": "merge-candidate", "reasons": reasons,
            "auto_mergeable": not auto_reasons, "hold_reasons": auto_reasons}


def classify_all(candidates: list[dict[str, Any]], *, policy: dict[str, Any], globs: list[str], now: datetime | None = None) -> dict[str, list[dict[str, Any]]]:
    board: dict[str, list[dict[str, Any]]] = {"merge-candidate": [], "needs-attention": [], "in-flight": []}
    for candidate in candidates:
        result = classify_one(candidate, policy=policy, globs=globs, now=now)
        board[result["bucket"]].append(result)
    return board


# --------------------------------------------------------------------------- rendering


def render_board(board: dict[str, list[dict[str, Any]]]) -> list[str]:
    lines = ["Landing board (live, computed from GitHub — never cached):"]
    candidates = board.get("merge-candidate", [])
    if candidates:
        lines.append(f"  Merge candidates ({len(candidates)}):")
        for item in candidates:
            tag = "auto-mergeable" if item.get("auto_mergeable") else "awaiting one-click (" + "; ".join(item.get("hold_reasons", [])) + ")"
            lines.append(f"    #{item['number']} {item['title']} — {tag}: `python -m tools.cosmos_landing_board land {item['number']}`")
    attention = board.get("needs-attention", [])
    if attention:
        lines.append(f"  Needs attention ({len(attention)}):")
        for item in attention:
            lines.append(f"    #{item['number']} {item['title']} — {'; '.join(item['reasons'])}")
    if not candidates and not attention:
        lines.append("  Nothing open — every branch is merged or still building.")
    return lines


# --------------------------------------------------------------------------- facts (for SessionStart binding)


def landing_board_facts(root: Path) -> dict[str, Any]:
    slug = repo_slug(root)
    if not slug:
        return {"available": False, "reason": "origin remote is not a GitHub URL"}
    token = _token()
    if not token:
        return {"available": False, "reason": "no GITHUB_TOKEN/GH_TOKEN in this environment"}
    try:
        candidates = fetch_candidates(slug, token=token)
        policy = load_policy(root)
        globs = protected_globs(root)
        board = classify_all(candidates, policy=policy, globs=globs)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    return {"available": True, "board": board}


# --------------------------------------------------------------------------- land / auto-merge (mutating)


class LandError(Exception):
    pass


def land(root: Path, number: int, *, token: str | None = None, api: ApiFn = _api, paginate: ApiFn = _paginate,
          require_auto_mergeable: bool = False) -> dict[str, Any]:
    """Re-verify the PR's LIVE state (never a cached view) and merge only if it
    still qualifies. Raises LandError with the specific reason otherwise — this
    is a gate, so a refusal must be loud, never a silent no-op."""
    slug = repo_slug(root)
    if not slug:
        raise LandError("origin remote is not a GitHub URL")
    token = token or _token()
    if not token:
        raise LandError("no GITHUB_TOKEN/GH_TOKEN in this environment")
    detail = api(f"/repos/{slug}/pulls/{number}", token=token)
    files = paginate(f"/repos/{slug}/pulls/{number}/files", token=token)
    checks = api(f"/repos/{slug}/commits/{detail['head']['sha']}/check-runs", token=token)
    candidate = {"detail": detail, "files": [f["filename"] for f in files if "filename" in f],
                "check_runs": (checks or {}).get("check_runs", [])}
    result = classify_one(candidate, policy=load_policy(root), globs=protected_globs(root))
    if result["bucket"] != "merge-candidate":
        raise LandError(f"#{number} is not a merge candidate right now: {'; '.join(result.get('reasons', ['unknown']))}")
    if require_auto_mergeable and not result.get("auto_mergeable"):
        raise LandError(f"#{number} requires a one-click approval, not auto-merge: {'; '.join(result.get('hold_reasons', []))}")
    merged = api(f"/repos/{slug}/pulls/{number}/merge", token=token, method="PUT",
                body={"merge_method": "merge", "commit_title": f"{detail['title']} (#{number})"})
    return {"number": number, "merged": bool(merged.get("merged")), "sha": merged.get("sha"), "result": result}


def auto_merge_all(root: Path, *, token: str | None = None, api: ApiFn = _api, paginate: ApiFn = _paginate) -> list[dict[str, Any]]:
    slug = repo_slug(root)
    if not slug:
        return []
    token = token or _token()
    if not token:
        return []
    policy = load_policy(root)
    if not policy.get("auto_merge", {}).get("enabled", True):
        return []
    candidates = fetch_candidates(slug, token=token, api=api, paginate=paginate)
    globs = protected_globs(root)
    outcomes = []
    for candidate in candidates:
        result = classify_one(candidate, policy=policy, globs=globs)
        if result["bucket"] == "merge-candidate" and result.get("auto_mergeable"):
            try:
                outcomes.append(land(root, result["number"], token=token, api=api, paginate=paginate, require_auto_mergeable=True))
            except LandError as exc:
                outcomes.append({"number": result["number"], "merged": False, "error": str(exc)})
    return outcomes


# --------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos landing board")
    parser.add_argument("--root", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    p_board = sub.add_parser("board")
    p_board.add_argument("--json", action="store_true")
    p_land = sub.add_parser("land")
    p_land.add_argument("number", type=int)
    sub.add_parser("auto-merge")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    if args.command == "board":
        facts = landing_board_facts(root)
        if not facts.get("available"):
            print(f"landing board unavailable: {facts.get('reason')}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(facts["board"], indent=2))
        else:
            print("\n".join(render_board(facts["board"])))
        return 0
    if args.command == "land":
        try:
            outcome = land(root, args.number)
        except LandError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 3
        print(json.dumps(outcome, indent=2))
        return 0 if outcome["merged"] else 2
    if args.command == "auto-merge":
        outcomes = auto_merge_all(root)
        print(json.dumps(outcomes, indent=2))
        return 0 if all(o.get("merged", True) for o in outcomes) else 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
