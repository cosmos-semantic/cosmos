"""Agents wake on events, not timers (F-017 parts C and D, owner decision 2026-10-12).

1. The watchdog's PreToolUse decision: while a Cosmos event is pending for the session's project (an open gate-labelled PR
   on its branch, or a gate round running on this machine), a timer (ScheduleWakeup, CronCreate) or a shell sleep (sleep,
   Start-Sleep, timeout /t, ping -n N) is refused, and the reason names the exact `cosmos wait` command to run in the
   background instead. With nothing pending the call is allowed; every decision is logged.
2. Wake latency: each `cosmos wait` that returns leaves a pending record for its project; the project's next hook call from
   any tool closes it. The time from the event to that call is logged, and a latency over 2 minutes is flagged. It is
   shown in `cosmos scorecard now`.

Honest limits (recorded in docs/enforcement.json): the refusal runs in Claude Code's PreToolUse hook only. A disguised sleep
(for example python -c "import time; time.sleep(...)") is not matched by the sleep patterns; it is caught by wake latency.
The test hook COSMOS_WATCHDOG_PENDING_PR names a pending PR for the demo (unset in the product).
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from tools import cosmos_proc as subprocess

FLAG_LATENCY_S = 120.0
TIMER_TOOLS = ("ScheduleWakeup", "CronCreate")
SHELL_TOOLS = ("Bash", "PowerShell")
SLEEP_PATTERNS = (
    re.compile(r"(?<![\w-])sleep\s+\d"),
    re.compile(r"\bStart-Sleep\b", re.IGNORECASE),
    re.compile(r"\btimeout\s+/t\b", re.IGNORECASE),
    re.compile(r"\bping\s+-n\s+\d", re.IGNORECASE),
)
PENDING_HOOK_ENV = "COSMOS_WATCHDOG_PENDING_PR"  # test hook: a pending PR number for the demo; unset in the product


def _home() -> Path:
    from tools import cosmos_watchdog  # lazy: the watchdog imports this module
    return cosmos_watchdog.watchdog_home()


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _seconds(iso: str) -> float:
    text = str(iso).strip().rstrip("Z")
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    raise ValueError(f"not an ISO UTC time: {iso!r}")


def call_kind(tool: str, tool_input: dict[str, Any]) -> Optional[str]:
    """"timer" or "sleep" for a call the rule refuses while an event is pending; None for every other call."""
    if tool in TIMER_TOOLS:
        return "timer"
    if tool in SHELL_TOOLS:
        command = str((tool_input or {}).get("command") or "")
        if any(pattern.search(command) for pattern in SLEEP_PATTERNS):
            return "sleep"
    return None


def _git_out(folder: str, args: list[str]) -> str:
    done = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, timeout=60)
    return done.stdout.strip() if done.returncode == 0 else ""


def project_root(folder: str) -> Optional[str]:
    return _git_out(folder, ["rev-parse", "--show-toplevel"]) or None


def _gate_repo(root: str) -> Optional[str]:
    url = _git_out(root, ["remote", "get-url", "origin"])
    match = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(\.git)?$", url)
    return match.group(1) if match else None


def _open_gate_pr(root: str, branch: str) -> Optional[dict[str, Any]]:
    """The open gate-labelled PR on this branch, from GitHub. Cached for 60 s, so a hook call stays quick."""
    cache_path = _home() / "pending-cache.json"
    key = f"{root}|{branch}"
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    except (OSError, ValueError):
        cache = {}
    entry = cache.get(key)
    if entry and _now() - entry["at"] < 60:
        return entry["pr"]
    pr: Optional[dict[str, Any]] = None
    repo = _gate_repo(root)
    if repo and branch and branch != "HEAD":
        done = subprocess.run(["gh", "pr", "list", "--repo", repo, "--head", branch, "--state", "open",
                               "--json", "number,labels,baseRefName"], capture_output=True, text=True, timeout=60)
        try:
            rows = json.loads(done.stdout or "[]") if done.returncode == 0 else []
        except ValueError:
            rows = []
        for row in rows:
            base = row.get("baseRefName")
            if base and base != "main":
                continue
            if not any(label.get("name") == "gate-ignore" for label in row.get("labels", [])):  # X-023: every PR into main is judged
                pr = {"pr": row["number"], "what": f"PR #{row['number']} on branch {branch}"}
                break
    cache[key] = {"at": _now(), "pr": pr}
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache), encoding="utf-8")
    except OSError:
        pass
    return pr


def gate_round_running() -> bool:
    """True while a heavy job (a gate round or a self-check) holds the machine's lock (X-012)."""
    from tools import cosmos_gate  # lazy
    path = cosmos_gate.gate_home() / "heavy.lock"
    if not path.is_file():
        return False
    with open(path, "a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return False
        except OSError:
            return True


def pending_source(folder: str, branch: str = "") -> Optional[dict[str, Any]]:
    """The Cosmos event this project is waiting on, or None."""
    forced = os.environ.get(PENDING_HOOK_ENV, "").strip()
    if forced and forced != "0":
        return {"pr": int(forced), "what": f"PR #{forced} (test hook)"}
    root = project_root(folder)
    if not root:
        return None
    branch = branch or _git_out(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    pr = _open_gate_pr(root, branch)
    if pr:
        return pr
    if gate_round_running():
        return {"pr": None, "what": "a gate round is running on this machine"}
    return None


def wait_command(pr: Optional[int]) -> str:
    target = f"--pr {pr} " if pr else ""
    return f"cosmos wait {target}--until merged,refused,needs_approval --timeout 3600"


def pre_tool_decision(payload: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The PreToolUse answer for this call: a deny naming the cosmos wait command when a timer or sleep is refused while
    an event is pending, else None (allowed). Every decision is logged."""
    tool = str(payload.get("tool_name") or "")
    kind = call_kind(tool, payload.get("tool_input") or {})
    if kind is None:
        return None
    folder = str(payload.get("cwd") or os.getcwd())
    source = pending_source(folder)
    _log_decision({"at": _iso(_now()), "tool": tool, "kind": kind, "cwd": folder,
                   "refused": source is not None, "source": source})
    if source is None:
        return None
    reason = (f"Cosmos: {source['what']} is pending, so do not wait with a {kind}. Run `{wait_command(source['pr'])}` "
              "in the background and continue when it exits: it wakes you on the event, not on a timer.")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def _log_decision(row: dict[str, Any]) -> None:
    try:
        home = _home()
        home.mkdir(parents=True, exist_ok=True)
        with open(home / "timers.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except OSError:
        pass


# --- wake latency (all tools that reach the watchdog) -----------------------------------------------------------------
def note_wait_return(folder: str, event_at: str, returned_at: Optional[float] = None) -> None:
    """A `cosmos wait` returned for an event: the project's next hook call closes the pending record."""
    root = project_root(folder) or folder
    path = _home() / "wake-pending.json"
    pending = _read_list(path)
    pending.append({"root": root, "event_at": event_at, "returned_at": returned_at or _now()})
    _write_list(path, pending)


def observe_call(folder: str, now: Optional[float] = None) -> Optional[dict[str, Any]]:
    """A hook call from this project: its pending wake record is closed with the latency. Returns the logged row."""
    path = _home() / "wake-pending.json"
    pending = _read_list(path)
    if not pending:  # the common case: nothing waiting, so no git call
        return None
    root = project_root(folder) or folder
    mine = [row for row in pending if row.get("root") == root]
    if not mine:
        return None
    at = _now() if now is None else now
    first = min(mine, key=lambda row: _seconds(row["event_at"]))
    latency = round(at - _seconds(first["event_at"]), 2)
    _write_list(path, [row for row in pending if row.get("root") != root])
    row = {"at": _iso(at), "root": root, "event_at": first["event_at"], "latency_s": latency,
           "flagged": latency > FLAG_LATENCY_S}
    _append_row(_home() / "wake.jsonl", row)
    return row


def wake_summary() -> dict[str, Any]:
    rows = _read_rows(_home() / "wake.jsonl")
    flagged = [row for row in rows if row.get("flagged")]
    return {"measured": len(rows), "flagged_over_2_min": len(flagged),
            "worst_latency_s": max((row["latency_s"] for row in rows), default=None)}


def _read_list(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_list(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows), encoding="utf-8")


def _append_row(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


def _read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows
