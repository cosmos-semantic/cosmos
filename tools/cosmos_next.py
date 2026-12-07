"""F-013: `cosmos next` — Cosmos dispatches the next task itself, one agent per task.

An agent that opens a project asks Cosmos what to build. Cosmos reads the project's docs/backlog.json, picks the next
open item, hands it to that agent as a claim, and prints the brief: the item, what becomes possible, the proof, the
duties it takes over (docs/handover.json) and the rules its pull request follows. No one writes a brief or relays a
message, and two agents never get the same item.

Order: open features first, then open failures, each in backlog order. Peripherals (kind "peripheral") are offered only
when no feature or failure is open (AGENTS.md: they are refused while one is). An item claimed by another session is
skipped. A claim ends when the session releases it, when it expires (default 6 hours), or when the item is no longer
open in the backlog (the gate marked it done).

Claims live in one SQLite database (standard library, WAL, one ``BEGIN IMMEDIATE`` transaction per claim), under
``COSMOS_NEXT_HOME`` (default ``~/.cosmos/next``). SQLite serialises concurrent writers across processes, so a claim is
atomic: agents that ask at the same moment get different items. A session is named with ``--session``; without it the
session is the working folder, which is one folder per agent in Cosmos (each agent has its own worktree).

    cosmos next                  claim the next item and print its brief
    cosmos next --peek           show what the next item would be, claim nothing
    cosmos next --release [ID]   give a claim back (this session's, or the named item's)
    cosmos next --claims         list the live claims on this project
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Optional

from tools import cosmos_proc as proc

CODE_ROOT = Path(__file__).resolve().parents[1]
HOME_ENV = "COSMOS_NEXT_HOME"
DEFAULT_TTL_HOURS = 6.0
WORK_KINDS = ("feature", "failure")  # offered in this order; the rest only when none of them is open

RULES = (
    "Record any new failure you find as an X- item in docs/backlog.json (status open) before the code that fixes it.",
    "Open a pull request with a Backlog / Now possible / Proof block per item, declare every changed file by category, "
    "and claim a duty only as `Hands over: H-xx (replacement: <required check>)`.",
    "The Proof must name a required check that is registered on main and passes for the PR's SHA.",
    "Never mark an item done or a duty handed over: only the merge gate does, after the merge.",
    "Never weaken, skip or narrow a check. A failed check is fixed at its cause.",
)


# -- the backlog and the handover ledger ------------------------------------------------------------------------------

def project_root(project: Optional[str] = None) -> Path:
    """The project whose backlog is read: the named folder, else the working folder, else the Cosmos checkout this
    code runs from (so `cosmos next` works from anywhere on the machine that built Cosmos)."""
    for candidate in ([Path(project)] if project else [Path.cwd(), CODE_ROOT]):
        folder = candidate.resolve()
        for parent in [folder, *folder.parents]:
            if (parent / "docs" / "backlog.json").is_file():
                return parent
        if project:
            break
    return Path(project).resolve() if project else CODE_ROOT


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def backlog_items(root: Path) -> list[dict[str, Any]]:
    path = root / "docs" / "backlog.json"
    if not path.is_file():
        return []
    return [item for item in _load_json(path).get("items", []) if isinstance(item, dict)]


def backlog_order(root: Path) -> list[str]:
    """The top-level `order` of docs/backlog.json: the item ids the owner puts first, in that order (empty when absent)."""
    path = root / "docs" / "backlog.json"
    if not path.is_file():
        return []
    order = _load_json(path).get("order")
    return [str(item_id) for item_id in order] if isinstance(order, list) else []


def open_candidates(items: list[dict[str, Any]], order: list[str] | tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Open items in dispatch order. A parked item is never offered. Items listed in `order` come first, in that order, and
    ids that are done, parked or missing are skipped. The rest keep the default order: features, then failures, then
    peripherals only when no feature or failure is open. A parked feature or failure still counts as open for that rule,
    as it does for the merge gate's peripheral rule."""
    open_all = [i for i in items if i.get("status") == "open"]
    open_items = [i for i in open_all if not i.get("parked")]
    if any(i.get("kind") in WORK_KINDS for i in open_all):
        eligible = [i for kind in WORK_KINDS for i in open_items if i.get("kind") == kind]
    else:
        eligible = [i for i in open_items if i.get("kind") == "peripheral"]
    pending = {str(i.get("id")): i for i in eligible}
    first: list[dict[str, Any]] = []
    for item_id in order:
        item = pending.pop(str(item_id), None)
        if item is not None:
            first.append(item)
    return first + [i for i in eligible if str(i.get("id")) in pending]


def first_open_item(root: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """The item `cosmos next --peek` would offer, ignoring claims."""
    root = root or project_root()
    candidates = open_candidates(backlog_items(root), backlog_order(root))
    return candidates[0] if candidates else None


def handover_for(item_id: str, root: Optional[Path] = None) -> list[dict[str, Any]]:
    """The duties this backlog item builds the replacement for (docs/handover.json), still held."""
    path = (root or project_root()) / "docs" / "handover.json"
    if not path.is_file():
        return []
    return [d for d in _load_json(path).get("duties", []) if d.get("backlog") == item_id]


def pointer(root: Path, session: Optional[str] = None) -> Optional[str]:
    """One line for a bind: what `cosmos next` would offer this session, or None when the project has no backlog. Read only."""
    if not (root / "docs" / "backlog.json").is_file():
        return None
    try:
        answer = claim_next(root, session or default_session(), peek=True)
    except RuntimeError as exc:
        return f"Next task unavailable: {exc}. No task was allocated."
    item = answer["item"]
    if item is None:
        return None
    return (f"Next task: {item['id']} - {item['title']}. Run `cosmos next` for the brief and to claim it"
            + (" (already claimed by you)." if answer.get("yours") else "."))


def entry_brief(root: Path, session: Optional[str] = None) -> Optional[str]:
    """The full brief for an agent opening the project through the entry path. Read only."""
    if not (root / "docs" / "backlog.json").is_file():
        return None
    try:
        answer = claim_next(root, session or default_session(), peek=True)
    except RuntimeError as exc:
        return f"Next task unavailable: {exc}."
    item = answer.get("item")
    if item is None:
        return None
    lines = [
        f"Next task: {item['id']} - {item['title']}. Run `cosmos next` to claim it"
        + (" (already claimed by you)." if answer.get("yours") else "."),
        brief(item, root),
    ]
    return "\n".join(lines)


def brief(item: dict[str, Any], root: Optional[Path] = None) -> str:
    """The next-task brief: id, title, now_possible, proof, the duties it takes over, and the rules."""
    lines = [
        f"Cosmos next: {item['id']} - {item['title']}",
        f"Status: {item['status']} ({item['kind']})",
        f"Now possible: {item.get('now_possible', '(not stated)')}",
        f"Proof: {item.get('proof', '(not stated)')}",
    ]
    duties = [d for d in handover_for(item.get("id", ""), root) if d.get("status") != "handed_over"]
    if duties:
        lines.append("Duties this item can take over (claim each only when its replacement check passes):")
        for duty in duties:
            lines.append(f"  - {duty['id']} ({duty.get('status', 'held')}): {duty['duty']}")
            lines.append(f"    taken over by: {duty['taken_over_by']}")
    else:
        lines.append("Duties: none are listed for this item in docs/handover.json.")
    lines.append("Rules:")
    lines += [f"  - {rule}" for rule in RULES]
    return "\n".join(lines)


def _backlog_counts(items: list[dict[str, Any]], handover_path: Path) -> dict[str, int]:
    features = [i for i in items if i.get("kind") == "feature"]
    failures = [i for i in items if i.get("kind") == "failure"]
    peripherals = [i for i in items if i.get("kind") == "peripheral"]
    duties: list[dict[str, Any]] = []
    if handover_path.is_file():
        duties = list(json.loads(handover_path.read_text(encoding="utf-8")).get("duties") or [])
    held = sum(1 for d in duties if str(d.get("status") or "").lower() != "handed_over")
    return {
        "features_done": sum(1 for i in features if i.get("status") == "done"),
        "features_open": sum(1 for i in features if i.get("status") != "done"),
        "failures_done": sum(1 for i in failures if i.get("status") == "done"),
        "failures_open": sum(1 for i in failures if i.get("status") != "done"),
        "peripherals_open": sum(1 for i in peripherals if i.get("status") != "done"),
        "duties_held": held,
        "duties_total": len(duties),
    }


def generated_current_task(root: Path, session: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Derive current task and progress from docs/backlog.json and docs/handover.json (X-122, F-013).

    Returns None when docs/backlog.json is absent so non-backlog projects continue
    using markdown declarations cleanly. Never mutates claims.
    """
    project = Path(root)
    if not (project / "docs" / "backlog.json").is_file():
        return None
    items = backlog_items(project)
    counts = _backlog_counts(items, project / "docs" / "handover.json")
    summary = (
        f"Features {counts['features_done']} done/{counts['features_open']} open; "
        f"Failures {counts['failures_done']} fixed/{counts['failures_open']} open; "
        f"Duties {counts['duties_held']}/{counts['duties_total']} agent-held"
    )
    active_session = session or default_session()
    try:
        picked = claim_next(project, active_session, peek=True)
    except RuntimeError:
        candidates = open_candidates(items, backlog_order(project))
        item = candidates[0] if candidates else None
        claims: list[dict[str, Any]] = []
        status = "next" if item is not None else "empty"
    else:
        status = str(picked["status"])
        item = picked.get("item")
        claims = list(picked.get("claims") or [])

    if item is not None:
        title = " ".join(str(item.get("title") or "").split())
        head = f"{item['id']} — {title}" if title else str(item["id"])
        return {
            "generated": True,
            "declared": True,
            "completed": False,
            "item_id": item["id"],
            "next_item": item,
            "objective": f"{head} ({summary})",
            "brief": brief(item, root=project),
            "counts": counts,
            "source": "docs/backlog.json",
            "conflicts": [],
            "status": status,
        }
    if status == "all-claimed":
        holders = ", ".join(f"{c['item']} ({c['session']})" for c in claims) or "active sessions"
        return {
            "generated": True,
            "declared": True,
            "completed": False,
            "item_id": None,
            "next_item": None,
            "objective": f"All open backlog items are currently claimed: {holders} ({summary})",
            "brief": None,
            "counts": counts,
            "source": "docs/backlog.json",
            "conflicts": [],
            "status": status,
        }
    return {
        "generated": True,
        "declared": False,
        "completed": True,
        "item_id": None,
        "next_item": None,
        "objective": f"All backlog items are complete ({summary})",
        "brief": None,
        "counts": counts,
        "source": "docs/backlog.json",
        "conflicts": [],
        "status": "empty",
    }


# -- claims: one SQLite file, one transaction per change --------------------------------------------------------------

def claims_db() -> Path:
    raw = os.environ.get(HOME_ENV)
    return (Path(raw) if raw else Path.home() / ".cosmos" / "next") / "claims.sqlite3"


def _connect() -> sqlite3.Connection:
    path = claims_db()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)  # explicit BEGIN IMMEDIATE below
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("CREATE TABLE IF NOT EXISTS claims (project TEXT NOT NULL, item_id TEXT NOT NULL, session TEXT NOT NULL,"
                 " claimed_at REAL NOT NULL, expires_at REAL NOT NULL, PRIMARY KEY (project, item_id))")
    conn.execute("CREATE TABLE IF NOT EXISTS claim_conflicts (project TEXT NOT NULL, item_id TEXT NOT NULL,"
                 " session TEXT NOT NULL, owner TEXT NOT NULL, PRIMARY KEY (project,item_id,session))")
    return conn


def default_session() -> str:
    return os.environ.get("COSMOS_SESSION_ID") or str(Path.cwd().resolve())


def _project_keys(root: Path) -> tuple[str, list[str]]:
    """One claim namespace for every linked worktree; retain old folder keys for upgrades."""
    folder = root.resolve()
    fallback = str(folder)
    if not any((parent / ".git").exists() for parent in (folder, *folder.parents)):
        return fallback, [fallback]
    try:
        common = proc.run(["git", "-C", str(folder), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                          capture_output=True, text=True, timeout=5, check=True).stdout.strip()
        if not common:
            raise RuntimeError("Git returned no repository identity; retry before claiming a task")
        key = os.path.normcase(str(Path(common).resolve()))
    except (OSError, proc.SubprocessError) as exc:
        raise RuntimeError("cannot resolve this Git repository's claim identity; retry before claiming a task") from exc
    try:
        listing = proc.run(["git", "-C", str(folder), "worktree", "list", "--porcelain"],
                           capture_output=True, text=True, timeout=5, check=True).stdout
        aliases = [str(Path(line.removeprefix("worktree ")).resolve())
                   for line in listing.splitlines() if line.startswith("worktree ")]
        if not aliases:
            raise RuntimeError(f"cannot enumerate worktrees for {key}; retry before claiming a task")
        return key, list(dict.fromkeys([key, fallback, *aliases]))
    except (OSError, proc.SubprocessError) as exc:
        raise RuntimeError(f"cannot enumerate worktrees for {key}; existing claims are preserved, retry before claiming") from exc


def _migrate_claims(conn: sqlite3.Connection, project: str, aliases: list[str], now: float) -> None:
    # Existing releases stored folder keys. Merge those rows atomically, retaining the first claim if an older release
    # already double-dispatched an item. A read-only peek reads the same aliases without migrating anything.
    placeholders = ",".join("?" for _ in aliases)
    rows = conn.execute(f"SELECT item_id, session, claimed_at, expires_at FROM claims WHERE project IN ({placeholders}) "
                        "ORDER BY claimed_at", aliases).fetchall()
    if not rows:
        return
    conn.execute(f"DELETE FROM claims WHERE project IN ({placeholders})", aliases)
    owners = {}
    for row in rows:
        if row[3] <= now:
            continue
        if row[0] in owners and owners[row[0]] != row[1]:
            conn.execute("INSERT OR REPLACE INTO claim_conflicts (project,item_id,session,owner) VALUES (?,?,?,?)",
                         (project, row[0], row[1], owners[row[0]]))
        owners.setdefault(row[0], row[1])
        conn.execute("INSERT OR IGNORE INTO claims (project,item_id,session,claimed_at,expires_at) VALUES (?,?,?,?,?)",
                         (project, *row))


def _completed_ids(root: Path, aliases: list[str]) -> set[str]:
    """Only committed canonical completion may release another worktree's claim. Never fetch or trust a dirty ledger."""
    if len(aliases) == 1:  # no Git authority could be established
        return set()
    try:
        refs = proc.run(["git", "-C", str(root), "for-each-ref", "--format=%(refname) %(symref)",
                         "refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/heads/main"],
                        capture_output=True, text=True, check=True, timeout=5).stdout.splitlines()
        available = {line.split()[0]: line.split()[1:] for line in refs if line.split()}
        default = available.get("refs/remotes/origin/HEAD", [])
        canonical = default[0] if default else next((ref for ref in ("refs/remotes/origin/main", "refs/heads/main")
                                                    if ref in available), None)
        if canonical is None:
            # A standalone, no-remote fixture can represent the gate's commit as HEAD. Multiple worktrees without a
            # canonical ref have no authority to release each other's claims.
            remotes = proc.run(["git", "-C", str(root), "remote"], capture_output=True, text=True,
                               check=True, timeout=5).stdout.strip()
            if len(aliases) != 2 or remotes:
                return set()
            canonical = "HEAD"
        ledger = proc.run(["git", "-C", str(root), "show", f"{canonical}:docs/backlog.json"], capture_output=True,
                          text=True, check=True, timeout=5).stdout
        return {item["id"] for item in json.loads(ledger).get("items", []) if item.get("status") == "done"}
    except (OSError, proc.SubprocessError, ValueError, KeyError, TypeError):
        return set()  # unknown completion authority preserves the claim; it never credits a feature as done


def _find_git_common(root: Path) -> tuple[Optional[Path], Path]:
    folder = root.resolve()
    curr = folder
    dotgit = None
    for parent in [curr, *curr.parents]:
        p = parent / ".git"
        if p.exists():
            dotgit = p
            break
    if dotgit is None:
        return None, folder

    if dotgit.is_file():
        try:
            text = dotgit.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None, folder
        if text.startswith("gitdir:"):
            raw_gitdir = text[7:].strip()
            gitdir = (dotgit.parent / raw_gitdir).resolve() if not os.path.isabs(raw_gitdir) else Path(raw_gitdir).resolve()
            commondir_file = gitdir / "commondir"
            if commondir_file.is_file():
                try:
                    raw_common = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
                    common = (gitdir / raw_common).resolve() if not os.path.isabs(raw_common) else Path(raw_common).resolve()
                except OSError:
                    common = gitdir
            else:
                common = gitdir
        else:
            return None, folder
    else:
        common = dotgit.resolve()
    return common, folder


def _project_keys_fast(root: Path) -> tuple[str, list[str]]:
    """Read-only resolution of project identity and worktree aliases without spawning subprocesses."""
    common, folder = _find_git_common(root)
    fallback = str(folder)
    if common is None:
        return fallback, [fallback]

    key = os.path.normcase(str(common))
    aliases = [fallback, str(common.parent.resolve())]
    wt_dir = os.path.join(str(common), "worktrees")
    if os.path.isdir(wt_dir):
        try:
            with os.scandir(wt_dir) as it:
                for entry in it:
                    if entry.is_dir():
                        gd_path = os.path.join(entry.path, "gitdir")
                        try:
                            with open(gd_path, "r", encoding="utf-8", errors="replace") as f:
                                target = f.read().strip()
                            wt_path = Path(target).parent.resolve() if os.path.isabs(target) else (Path(entry.path) / target).parent.resolve()
                            aliases.append(str(wt_path))
                        except OSError:
                            pass
        except OSError:
            pass
    return key, list(dict.fromkeys([key, fallback, *aliases]))


def _find_canonical_ref(root: Path, aliases: list[str]) -> Optional[str]:
    if len(aliases) == 1:
        return None
    common, _ = _find_git_common(root)
    if common is None:
        return None

    # 1. Check loose refs
    if (common / "refs" / "remotes" / "origin" / "HEAD").is_file():
        try:
            content = (common / "refs" / "remotes" / "origin" / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
            if content.startswith("ref:"):
                return content.split(":", 1)[1].strip()
        except OSError:
            pass
        return "refs/remotes/origin/HEAD"
    if (common / "refs" / "remotes" / "origin" / "main").is_file():
        return "refs/remotes/origin/main"
    if (common / "refs" / "heads" / "main").is_file():
        return "refs/heads/main"

    # 2. Check packed-refs
    packed = common / "packed-refs"
    if packed.is_file():
        try:
            content = packed.read_text(encoding="utf-8", errors="replace")
            for target in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/heads/main"):
                if target in content:
                    return target
        except OSError:
            pass

    # 3. No canonical remote ref: check remotes
    config = common / "config"
    has_remotes = False
    if config.is_file():
        try:
            has_remotes = "[remote " in config.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    if len(aliases) == 2 and not has_remotes:
        return "HEAD"
    return None


def _completed_ids_fast(root: Path, aliases: list[str]) -> set[str]:
    """Read-only completed item lookup using at most one git subprocess."""
    canonical = _find_canonical_ref(root, aliases)
    if canonical is None:
        return set()
    try:
        ledger = proc.run(["git", "-C", str(root), "show", f"{canonical}:docs/backlog.json"],
                          capture_output=True, text=True, check=True, timeout=5).stdout
        return {item["id"] for item in json.loads(ledger).get("items", []) if item.get("status") == "done"}
    except (OSError, proc.SubprocessError, ValueError, KeyError, TypeError):
        return set()


def _live(conn: sqlite3.Connection, project: str, closed_ids: set[str], now: float) -> list[tuple[str, str, float, float]]:
    """Drops claims that expired or whose item is no longer open, and returns the rest. Runs inside a transaction."""
    conn.execute("DELETE FROM claims WHERE project=? AND expires_at<=?", (project, now))
    rows = conn.execute("SELECT item_id, session, claimed_at, expires_at FROM claims WHERE project=?", (project,)).fetchall()
    for item_id, *_ in rows:
        if item_id in closed_ids:
            conn.execute("DELETE FROM claims WHERE project=? AND item_id=?", (project, item_id))
    return [row for row in rows if row[0] not in closed_ids]


def claim_next(root: Path, session: str, ttl_hours: float = DEFAULT_TTL_HOURS, peek: bool = False,
               now: Optional[float] = None) -> dict[str, Any]:
    """The next item for this session. {"status": "claimed" | "already-yours" | "peek" | "none" | "all-claimed", "item": ...}.
    A claim is atomic: concurrent callers (other processes) never receive the same item."""
    now = time.time() if now is None else now
    if peek:
        project, aliases = _project_keys_fast(root)
        completed = _completed_ids_fast(root, aliases)
    else:
        project, aliases = _project_keys(root)
        completed = _completed_ids(root, aliases)
    items = backlog_items(root)
    order = backlog_order(root)
    candidates = [i for i in open_candidates(items, order) if i["id"] not in completed]
    open_ids = {i["id"] for i in items if i.get("status") == "open" and not i.get("parked") and i["id"] not in completed}
    if not candidates:
        return {"status": "none", "item": None}
    if peek:  # read only: no database is created, nothing is cleaned up or claimed
        taken = {c["item"]: c["session"] for c in live_claims(root, now, aliases=aliases, completed=completed)}
        mine = next((i for i in candidates if taken.get(i["id"]) == session), None)
        free = next((i for i in candidates if i["id"] not in taken), None)
        item = mine or free
        if item is None:
            return {"status": "all-claimed", "item": None, "claims": [{"item": k, "session": v} for k, v in taken.items()]}
        return {"status": "peek", "item": item, "yours": mine is not None}
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")  # the one writer at a time; others wait here (busy_timeout)
        _migrate_claims(conn, project, aliases, now)
        conflicts = [{"item": row[0], "owner": row[1]} for row in conn.execute(
            "SELECT n.item_id,n.owner FROM claim_conflicts n JOIN claims c ON n.project=c.project AND n.item_id=c.item_id "
            "AND n.owner=c.session WHERE n.project=? AND n.session=? AND c.expires_at>?", (project, session, now)).fetchall()]
        live = _live(conn, project, completed, now)
        mine = next((row for row in live if row[1] == session and row[0] in open_ids), None)
        if mine is not None:
            item = next(i for i in items if i["id"] == mine[0])
            conn.execute("COMMIT")
            return {"status": "already-yours", "item": item, "expires_at": mine[3], "conflicts": conflicts}
        taken = {row[0] for row in live}
        free = [i for i in candidates if i["id"] not in taken]
        if not free:
            conn.execute("COMMIT")
            return {"status": "all-claimed", "item": None, "claims": [{"item": r[0], "session": r[1]} for r in live],
                    "conflicts": conflicts}
        item = free[0]
        expires = now + ttl_hours * 3600
        conn.execute("INSERT INTO claims (project, item_id, session, claimed_at, expires_at) VALUES (?,?,?,?,?)",
                     (project, item["id"], session, now, expires))
        conn.execute("COMMIT")
        return {"status": "claimed", "item": item, "expires_at": expires, "conflicts": conflicts}
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def release(root: Path, session: str, item_id: Optional[str] = None) -> list[str]:
    """Gives back this session's claim, or the named item's claim. Returns the items freed."""
    project, aliases = _project_keys(root)
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _migrate_claims(conn, project, aliases, time.time())
        if item_id:
            rows = conn.execute("SELECT item_id FROM claims WHERE project=? AND item_id=?", (project, item_id)).fetchall()
            conn.execute("DELETE FROM claims WHERE project=? AND item_id=?", (project, item_id))
        else:
            rows = conn.execute("SELECT item_id FROM claims WHERE project=? AND session=?", (project, session)).fetchall()
            conn.execute("DELETE FROM claims WHERE project=? AND session=?", (project, session))
        conn.execute("COMMIT")
        return [r[0] for r in rows]
    finally:
        conn.close()


def live_claims(root: Path, now: Optional[float] = None, *, aliases: Optional[list[str]] = None,
                completed: Optional[set[str]] = None) -> list[dict[str, Any]]:
    """The live claims on this project (read only; nothing is cleaned up)."""
    now = time.time() if now is None else now
    open_ids = {i["id"] for i in backlog_items(root) if i.get("status") == "open"}
    if not claims_db().is_file():
        return []
    if aliases is None:
        _, aliases = _project_keys_fast(root)
    if completed is None:
        completed = _completed_ids_fast(root, aliases)
    open_ids -= completed
    placeholders = ",".join("?" for _ in aliases)
    conn = sqlite3.connect(f"file:{claims_db().as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        rows = conn.execute(f"SELECT item_id, session, claimed_at, expires_at FROM claims WHERE project IN ({placeholders}) "
                            "ORDER BY claimed_at", aliases).fetchall()
    finally:
        conn.close()
    live = {}
    for row in rows:
        if row[3] > now and row[0] in open_ids:
            live.setdefault(row[0], {"item": row[0], "session": row[1], "claimed_at": row[2], "expires_at": row[3]})
    return list(live.values())


# -- the command ------------------------------------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos next", description="Cosmos tells you what to build next (F-013).")
    parser.add_argument("--project", help="the project folder (default: the working folder, else this Cosmos checkout)")
    parser.add_argument("--session", help="who is asking (default: the working folder; COSMOS_SESSION_ID overrides)")
    parser.add_argument("--peek", action="store_true", help="show the next item without claiming it")
    parser.add_argument("--release", nargs="?", const="", metavar="ITEM", help="give back this session's claim (or ITEM's)")
    parser.add_argument("--claims", action="store_true", help="list the live claims on this project")
    parser.add_argument("--ttl-hours", type=float, default=DEFAULT_TTL_HOURS, help="how long a claim lasts (default 6)")
    parser.add_argument("--json", action="store_true", help="print the answer as JSON")
    args = parser.parse_args(argv)
    root = project_root(args.project)
    session = args.session or default_session()
    if args.release is not None:
        freed = release(root, session, args.release or None)
        print(json.dumps({"released": freed}) if args.json else ("released " + ", ".join(freed) if freed else "nothing to release"))
        return 0
    if args.claims:
        rows = live_claims(root)
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print("\n".join(f"{r['item']}: {r['session']}" for r in rows) or "no live claims")
        return 0
    if not (root / "docs" / "backlog.json").is_file():
        print(f"Cosmos next: {root} has no docs/backlog.json, so there is no backlog to dispatch from.", file=sys.stderr)
        return 1
    try:
        answer = claim_next(root, session, args.ttl_hours, args.peek)
    except RuntimeError as exc:
        print(f"Cosmos next: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({**answer, "brief": brief(answer["item"], root) if answer["item"] else None}, indent=2))
        return 0
    for conflict in answer.get("conflicts", []):
        print(f"Previous duplicate claim: {conflict['item']} belongs to {conflict['owner']}; stop work on that item.")
    if answer["item"] is None:
        if answer["status"] == "all-claimed":
            print("Every open item is claimed by another session: " +
                  ", ".join(f"{c['item']} ({c['session']})" for c in answer["claims"]) +
                  ". Wait for a release, or ask the owner.")
        else:
            print("No open feature or failure item in docs/backlog.json.")
        return 0
    note = {"claimed": "Claimed for this session.", "already-yours": "Already yours (claimed earlier by this session).",
            "peek": "Not claimed (--peek)."}[answer["status"]]
    print(brief(answer["item"], root))
    print(note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
