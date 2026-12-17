"""Progress watchdog: notices futile agent work within about 30 minutes and acts (owner milestone, 2026-10-10).

The agent's tool events reach this module through a hook (Claude Code PreToolUse / PostToolUse, or the
OpenCode plugin written by ``cosmos setup``). Every event updates a small per-session state file under
``watchdog_home()``. Once the checkpoint interval has elapsed, the next event takes an evidence snapshot of the
project and gives one verdict:

* PROGRESSING - product code changed since the last checkpoint, or a single long verification run is in flight.
* WARNING     - no product progress at this checkpoint, or a verification re-run without a change. The agent gets
                one short message that names the evidence.
* STUCK       - two consecutive checkpoints with no product progress (a silent/hung session with zero tool calls
                counts); the same verification re-run 3 or more times with no product change in between; the same
                failure 3 or more times; or the task's budget is spent with no product progress. The agent is told
                to stop and report in 5 lines. The owner is notified through the recorded alert and ``cosmos status``
                (never a desktop popup), and a handoff note is stored as a Cosmos memory item so that a replacement
                agent binds it. While a session is STUCK, subsequent prohibited
                PreToolUse actions (writes, edits, verification re-runs, subagents) are refused with ``deny`` until
                continued through the supported continuation mechanism (``cosmos watchdog continue`` / ``estimate``).

Rules that define the verdicts (owner decisions, 2026-10-10):

* Checkpoints every ``interval_s`` (15 minutes). Product progress is a change to product code (not test, demo or
  docs files) since the last checkpoint; a commit alone is not progress.
* Re-runs: the first run of a verification command after a product change counts as progress; only re-runs
  without a change count as repeats.
* A first run that takes ``long_run_s`` or more is waiting, not stuck: its window does not add a no-progress
  checkpoint. Its re-runs still count.
* Budget: 2 times the agent's declared estimate (``cosmos_watchdog estimate``), or 90 minutes if none is declared.
  At the budget the agent must stop and report; if product progress is real since the last checkpoint, a new
  budget starts.

Everything is in ``DEFAULT_POLICY``; one optional JSON file (``COSMOS_WATCHDOG_POLICY``) overrides any of them.
A watchdog error is logged to ``errors.log`` and never reaches the agent: the hook always exits 0.

Limits, stated plainly: a silent/hung agent is caught by the background checkpoint observer (X-119), which keeps
observing an active session long enough to record two no-progress checkpoints; the hook records shell commands, so a
change made by a shell command counts only at a checkpoint.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import socket
from contextlib import contextmanager
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import queue
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

SCHEMA_SESSION = "cosmos.watchdog-session/1"
SCHEMA_ALERT = "cosmos.watchdog-alert/1"
HOME_ENV = "COSMOS_WATCHDOG_HOME"
POLICY_ENV = "COSMOS_WATCHDOG_POLICY"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

DEFAULT_POLICY: dict[str, float] = {
    "interval_s": 900,  # checkpoint every 15 minutes of agent session
    "stuck_no_progress_checkpoints": 2,  # consecutive checkpoints with no product progress
    "stuck_repeats": 3,  # re-runs of the same verification with no product change in between
    "stuck_failure_repeats": 3,  # the same failure signature
    "warn_repeats": 2,  # re-runs that earn a WARNING at once
    "long_run_s": 300,  # a first verification run this long is waiting, not stuck
    "budget_default_s": 5400,  # 90 minutes when no estimate is declared
    "budget_multiplier": 2.0,  # budget = multiplier x declared estimate
    "child_growth_warn": 2,  # leftover child processes grown by this much is named as evidence
    "git_timeout_s": 20,
    "push_budget_s": 5.0,  # automatic context push: how long a prompt waits for its binding (then nothing is injected)
    "push_chars": 1500,  # the most characters of Cosmos context pushed for one prompt
    "observe_every_s": 60,  # the observer's pass over active sessions (OpenCode checkpoints)
    "active_window_s": 1800,  # a session with no prompt or tool event for this long is no longer observed
    "windows_notify": 0,  # legacy key: desktop notifications are always suppressed (G-07); the alert is recorded
}

# Product code is everything that is not a test, demo, doc or Cosmos/tool housekeeping file.
NON_PRODUCT_PREFIXES = ("docs/", "scripts/demo/", ".cosmos/", ".claude/", ".githooks/", "build/")
NON_PRODUCT_SEGMENTS = ("tests", "test", "demo", "demos", "__tests__", "node_modules")
NON_PRODUCT_EXTENSIONS = (".md", ".txt", ".rst")
NON_PRODUCT_NAME_PREFIXES = ("test_", "demo_", "demo.")
NON_PRODUCT_NAME_SUFFIXES = ("_test.py", ".test.js", ".test.ts", ".spec.js", ".spec.ts")

SHELL_TOOLS = ("bash", "powershell", "shell")
EDIT_TOOLS = ("edit", "write", "multiedit", "notebookedit", "patch", "apply_patch")
PROHIBITED_WHEN_STUCK_TOOLS = SHELL_TOOLS + EDIT_TOOLS + ("task", "subagenttask", "agent")
VERIFY_RE = re.compile(r"\b(pytest|unittest|tests?|demo|check|verify|build|lint|mypy|tsc|ruff|make|smoke|gate)\b", re.I)
FAILURE_RE = re.compile(r"(Traceback \(most recent call last\)|\bFAILED\b|\bFAIL:|AssertionError|\bERROR:|\bError:)")
AGENT_ENV_VARS = (
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CODEX_SANDBOX",
    "CODEX_MANAGED_BY_NPM",
    "OPENCODE",
    "COSMOS_AGENT_SESSION",
)
_SHELL_META_RE = re.compile(r"[\r\n#;|&><`$()]")


TIME_SCALE_ENV = "COSMOS_WATCHDOG_TIME_SCALE"  # F-015: the demo's fast clock; unset (the product) means real time
_CLOCK_EPOCH = 1577836800.0  # 2020-01-01Z: a fixed origin, so the daemon and every hook process agree on the scaled clock


def _time_scale() -> float:
    try:
        scale = float(os.environ.get(TIME_SCALE_ENV) or 1.0)
    except ValueError:
        return 1.0
    return scale if 1.0 <= scale <= 600.0 else 1.0


def _now() -> float:
    """The watchdog's clock. Real time, unless a demo sets COSMOS_WATCHDOG_TIME_SCALE=N."""
    scale = _time_scale()
    if scale == 1.0:
        return time.time()
    return _CLOCK_EPOCH + (time.time() - _CLOCK_EPOCH) * scale


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def watchdog_home() -> Path:
    raw = os.environ.get(HOME_ENV)
    return Path(raw).expanduser() if raw else Path.home() / ".cosmos" / "watchdog"


def load_policy() -> dict[str, float]:
    """Defaults, overridden by the optional JSON file in COSMOS_WATCHDOG_POLICY. Unknown keys are an error."""
    policy = dict(DEFAULT_POLICY)
    override = os.environ.get(POLICY_ENV)
    if override:
        data = json.loads(Path(override).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("the watchdog policy file must contain a JSON object")
        for key, value in data.items():
            if key not in DEFAULT_POLICY:
                raise ValueError(f"unknown watchdog policy key {key!r}")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"watchdog policy key {key!r} must be a number")
            policy[key] = value
    return policy


def is_product_path(path: str) -> bool:
    p = path.replace("\\", "/").strip("/")
    if not p or p.startswith(NON_PRODUCT_PREFIXES):
        return False
    parts = p.split("/")
    if any(seg in NON_PRODUCT_SEGMENTS for seg in parts[:-1]):
        return False
    name = parts[-1]
    if name.startswith(NON_PRODUCT_NAME_PREFIXES) or name.endswith(NON_PRODUCT_NAME_SUFFIXES):
        return False
    return not name.lower().endswith(NON_PRODUCT_EXTENSIONS)


# --- git & external root evidence ------------------------------------------

class GitError(RuntimeError):
    pass


def _git(root: Path, args: list[str], policy: dict[str, float]) -> str:
    try:
        proc = subprocess.run(["git", "-C", str(root), *args], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=float(policy["git_timeout_s"]), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitError(str(exc)) from exc
    if proc.returncode != 0:
        raise GitError(proc.stderr.decode("utf-8", "replace").strip() or f"git exited {proc.returncode}")
    return proc.stdout.decode("utf-8", "replace")


def git_top(folder: Path, policy: dict[str, float]) -> Optional[Path]:
    try:
        out = _git(folder, ["rev-parse", "--show-toplevel"], policy).strip()
    except GitError:
        return None
    return Path(out).resolve() if out else None


def _resolve_bound_root(payload: dict[str, Any], policy: dict[str, float]) -> tuple[Optional[Path], list[Path]]:
    """Resolve the git project root and any registered external roots for ``payload`` (X-112).

    First tries ``git_top(cwd)``; if ``cwd`` is a non-git folder, checks if the session or ``cwd`` is bound to a
    Cosmos assignment (or registered external root) via ``cosmos_guard.resolve_assignment_context``.
    Unrelated non-git folders with no assignment binding return ``(None, [])``.
    """
    cwd = Path(str(payload.get("cwd") or os.getcwd()))
    top = git_top(cwd, policy)
    try:
        from tools import cosmos_guard
        ctx = cosmos_guard.resolve_assignment_context(payload)
        ext_roots = list(ctx.registered_external_roots)
        if top is not None:
            return top, ext_roots
        if ctx.bound and ctx.project_root is not None:
            bound_top = git_top(ctx.project_root, policy)
            if bound_top is not None:
                return bound_top, ext_roots
    except Exception:
        pass
    return top, []


def head_sha(root: Path, policy: dict[str, float]) -> Optional[str]:
    try:
        return _git(root, ["rev-parse", "HEAD"], policy).strip() or None
    except GitError:
        return None


def worktree_evidence(root: Path, base: Optional[str], policy: dict[str, float],
                      external_roots: Optional[list[Path]] = None) -> dict[str, Any]:
    """Lines changed since ``base`` (working tree included), split into product and other, plus a fingerprint of
    the product changes. The fingerprint is what decides product progress between checkpoints."""
    diff = _git(root, ["diff", "--no-color", "--no-ext-diff", "--no-renames", base or EMPTY_TREE], policy)
    files: dict[str, dict[str, Any]] = {}
    blocks: dict[str, list[str]] = {}
    current: Optional[str] = None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            match = re.match(r"diff --git a/(.*) b/(.*)$", line)
            current = match.group(2) if match else line
            files[current] = {"added": 0, "deleted": 0}
            blocks[current] = [line]
            continue
        if current is None:
            continue
        blocks[current].append(line)
        if line.startswith("+") and not line.startswith("+++"):
            files[current]["added"] += 1
        elif line.startswith("-") and not line.startswith("---"):
            files[current]["deleted"] += 1
    for raw in _git(root, ["ls-files", "--others", "--exclude-standard", "-z"], policy).split("\0"):
        if not raw:
            continue
        target = root / raw
        try:
            data = target.read_bytes() if target.is_file() and target.stat().st_size <= 2 * 1024 * 1024 else b""
        except OSError:
            data = b""
        files[raw] = {"added": data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0), "deleted": 0}
        blocks[raw] = [f"untracked {raw} {hashlib.sha256(data).hexdigest()}"]
    for ext_root in (external_roots or []):
        if not ext_root.is_dir():
            continue
        try:
            for item in sorted(ext_root.rglob("*")):
                if not item.is_file():
                    continue
                rel_ext = item.relative_to(ext_root).as_posix()
                if rel_ext.startswith(("packages/", "runtime/", "upstream/")) or "scratch" in rel_ext.split("/"):
                    continue
                try:
                    data = item.read_bytes() if item.stat().st_size <= 512 * 1024 else b""
                except OSError:
                    data = b""
                key_path = f"external/{ext_root.name}/{rel_ext}"
                files[key_path] = {"added": data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0), "deleted": 0}
                blocks[key_path] = [f"external {key_path} {hashlib.sha256(data).hexdigest()}"]
        except OSError:
            pass
    product_lines = other_lines = 0
    fingerprint_parts: list[str] = []
    product_files: list[dict[str, Any]] = []
    for path in sorted(files):
        info = files[path]
        lines = info["added"] + info["deleted"]
        if is_product_path(path):
            product_lines += lines
            fingerprint_parts.append("\n".join(blocks.get(path, [path])))
            product_files.append({"path": path, "lines": lines})
        else:
            other_lines += lines
    fingerprint = (hashlib.sha256("\x00".join(fingerprint_parts).encode("utf-8", "replace")).hexdigest()[:20]
                   if fingerprint_parts else "none")
    product_files.sort(key=lambda item: -item["lines"])
    touched_files = sorted(p for p in files if not p.startswith("external/"))
    return {"fingerprint": fingerprint, "product_lines": product_lines, "other_lines": other_lines,
            "product_files": product_files[:8], "touched_files": touched_files}


def leftover_children(policy: dict[str, float]) -> dict[str, Any]:
    """Child processes of the agent, read from the OS process table through the run monitor's sampler."""
    try:
        from tools import cosmos_run_monitor as run_monitor
        ok, table, sampler = run_monitor.platform_snapshot()
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    if not ok or not table:
        return {"available": False, "reason": sampler or "no process sampler"}
    chain: list[int] = []
    pid: Any = os.getpid()
    while isinstance(pid, int) and pid in table and pid not in chain and len(chain) < 64:
        chain.append(pid)
        pid = table[pid].get("ppid")
    anchor = None
    for ancestor in chain[1:]:
        if str(table.get(ancestor, {}).get("name", "")).lower().startswith(("claude", "opencode")):
            anchor = ancestor
    if anchor is None:
        anchor = os.getppid()
    kids = [p for p in run_monitor._descendants(table, anchor) if p not in chain]
    by_name: dict[str, int] = {}
    for p in kids:
        name = str(table.get(p, {}).get("name", "?")).lower()
        by_name[name] = by_name.get(name, 0) + 1
    return {"available": True, "anchor": anchor, "count": len(kids), "by_name": by_name}


# --- commands and failures -------------------------------------------------

def normalize_command(command: str) -> str:
    return " ".join(str(command or "").split())[:200].lower()


def is_verification(command: str) -> bool:
    return bool(VERIFY_RE.search(str(command or "")))


def failure_signature(response: Any) -> Optional[str]:
    """The last failing line of a shell result, with digits and hex normalised so that the same failure matches."""
    if isinstance(response, dict):
        code = response.get("exit_code", response.get("exitCode", response.get("returncode")))
        text = "\n".join(str(response.get(k) or "") for k in ("stdout", "stderr", "output", "content"))
    else:
        code = None
        text = str(response or "")
    failing = [line for line in text.splitlines() if FAILURE_RE.search(line)]
    if not failing and not (isinstance(code, int) and code != 0):
        return None
    line = failing[-1] if failing else f"exit code {code}"
    return re.sub(r"0x[0-9a-fA-F]+|\d+", "N", line.strip())[:200]


# --- session state ---------------------------------------------------------

class CorruptWatchdogStateError(RuntimeError):
    """Raised when a watchdog session state file exists on disk but is corrupt or invalid."""


def _in_agent_session() -> bool:
    """True when invoked inside an agent session environment (never an interactive owner terminal)."""
    return any(bool(os.environ.get(k)) for k in AGENT_ENV_VARS)


def _session_path(session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:60] or "default"
    return watchdog_home() / "sessions" / f"{safe}-{_key(session_id)[:8]}.json"


def _load_state(path: Path) -> Optional[dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise CorruptWatchdogStateError(f"corrupt watchdog session state at {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA_SESSION:
        raise CorruptWatchdogStateError(f"invalid watchdog session schema at {path}")
    return data


def _save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _estimate_path(root: Path) -> Path:
    return watchdog_home() / "estimates" / f"{_key(str(root))}.json"


def _continuation_auth_path(session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id)[:60] or "default"
    return watchdog_home() / "continuations" / f"{safe}-{_key(session_id)[:8]}.json"


def _validate_session_id(session_id: Optional[str]) -> str:
    sid = (session_id or "").strip()
    if not sid or sid == "default":
        raise ValueError("session_id is required; continuation must bind to one exact session")
    return sid


def authorize_continuation(root: Path, *, session_id: str, minutes: float, by: str,
                           reason: str = "owner authorized continuation") -> dict[str, Any]:
    """Owner-only pre-authorization for releasing one exact STUCK session with one exact budget (X-113).

    Refuses if called inside an agent session environment, or if ``session_id``, ``minutes``, or ``by`` is missing.
    """
    if _in_agent_session():
        raise PermissionError(
            "refused: continuation must be authorized by the owner from their own terminal, never from an agent session"
        )
    sid = _validate_session_id(session_id)
    if minutes <= 0:
        raise ValueError("minutes must be a positive number")
    owner = (by or "").strip()
    if not owner:
        raise ValueError("by (owner identity) is required to authorize continuation")
    resolved_root = str(root.resolve())
    sess_file = _session_path(sid)
    state = _load_state(sess_file)
    if not state or state.get("not_git") or state.get("session_id") != sid or state.get("project") != resolved_root:
        raise ValueError(f"session {sid!r} is not bound to project {resolved_root}")
    now = _now()
    record: dict[str, Any] = {
        "schema": "cosmos.watchdog-continuation-auth/1",
        "project": resolved_root,
        "session_id": sid,
        "minutes": float(minutes),
        "by": owner,
        "reason": reason,
        "authorized_at": _iso(now),
    }
    auth_path = _continuation_auth_path(sid)
    auth_path.parent.mkdir(parents=True, exist_ok=True)
    auth_path.write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def _has_valid_continuation_auth(root: Path, *, session_id: str, minutes: float) -> Optional[dict[str, Any]]:
    auth_path = _continuation_auth_path(session_id)
    if not auth_path.is_file():
        return None
    try:
        data = json.loads(auth_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != "cosmos.watchdog-continuation-auth/1":
        return None
    if data.get("project") != str(root.resolve()) or data.get("session_id") != session_id:
        return None
    try:
        auth_min = float(data.get("minutes") or 0)
    except (TypeError, ValueError):
        return None
    if abs(auth_min - float(minutes)) > 1e-6:
        return None
    if not str(data.get("by") or "").strip():
        return None
    return data


def _consume_continuation_auth(root: Path, *, session_id: str, minutes: float) -> Optional[dict[str, Any]]:
    data = _has_valid_continuation_auth(root, session_id=session_id, minutes=minutes)
    if data is None:
        return None
    _continuation_auth_path(session_id).unlink(missing_ok=True)
    return data


def declare_estimate(root: Path, minutes: float, *, session_id: Optional[str] = None,
                     reason: Optional[str] = None) -> dict[str, Any]:
    """The agent's own estimate for its next task (consumed when the next budget starts).

    Does NOT clear STUCK: an agent cannot release its own STUCK session by declaring an estimate (X-113).
    """
    if minutes <= 0:
        raise ValueError("the estimate must be a positive number of minutes")
    now = _now()
    record: dict[str, Any] = {"project": str(root), "minutes": minutes, "declared_at": _iso(now)}
    if session_id:
        record["session_id"] = session_id
    if reason:
        record["reason"] = reason
    path = _estimate_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def continue_session(root: Path, *, minutes: float = 45.0, session_id: Optional[str] = None,
                     by: Optional[str] = None, reason: str = "supported continuation") -> dict[str, Any]:
    """Owner-authorized continuation for one exact STUCK session and budget (X-112, X-113).

    Requires an explicit ``session_id`` and positive ``minutes``. Never resets multiple sessions.
    Refuses agent self-release unless a matching one-time owner authorization record for ``(root, session_id, minutes)``
    exists and is consumed, or the owner invokes ``continue_session`` directly with ``by`` outside an agent session.
    """
    sid = _validate_session_id(session_id)
    if minutes is None or float(minutes) <= 0:
        raise ValueError("minutes must be a positive number")
    minutes_f = float(minutes)
    resolved_root = str(root.resolve())

    auth_record = _consume_continuation_auth(root, session_id=sid, minutes=minutes_f)
    if auth_record is not None:
        authorized_by = str(auth_record["by"])
    elif not _in_agent_session() and by and by.strip():
        authorized_by = by.strip()
    else:
        raise PermissionError(
            "refused: continuation requires owner authorization bound to this exact session_id and minutes budget; "
            "an agent cannot authorize its own release"
        )

    sess_file = _session_path(sid)
    policy = load_policy()
    now = _now()
    with _lock_for(sess_file):
        state = _load_state(sess_file)
        if not state or state.get("not_git"):
            raise ValueError(f"session {sid!r} does not exist")
        if state.get("session_id") != sid or state.get("project") != resolved_root:
            raise ValueError(f"session {sid!r} does not match project {resolved_root}")
        budget_s = minutes_f * 60.0 * float(policy["budget_multiplier"])
        continuations = list(state.get("continuations") or [])
        continuations.append({
            "at": _iso(now),
            "session_id": sid,
            "minutes": minutes_f,
            "budget_s": budget_s,
            "by": authorized_by,
            "reason": reason,
        })
        state["continuations"] = continuations[-20:]
        state["verdict"] = "PROGRESSING"
        state["stuck_episode"] = False
        state["no_progress_streak"] = 0
        state["commands"] = {}
        state["failures"] = {}
        state["budget_started_at"] = now
        state["budget_s"] = budget_s
        state["declared_estimate_min"] = minutes_f
        state["last_checkpoint_at"] = now
        _save_state(sess_file, state)
    return {
        "project": resolved_root,
        "continued_session": sid,
        "continued_sessions": [sid],
        "minutes": minutes_f,
        "budget_s": budget_s,
        "authorized_by": authorized_by,
    }


def _is_permitted_stuck_command(command: str, *, session_id: str, project_root: Path) -> bool:
    """Validate that ``command`` is the exact permitted single-command operation while STUCK (X-113).

    Rejects quoted mentions (such as ``echo tools.cosmos_watchdog continue``), comments (``#``), chained/compound
    commands (``;``, ``&&``, ``||``, ``|``, ``&``, newlines), redirections (``>``, ``<``), subshells/expansions,
    and any extra flags or positional arguments. Permits ``continue`` only when a valid owner authorization exists
    for the exact ``(project_root, session_id, minutes)``.
    """
    text = (command or "").strip()
    if not text or _SHELL_META_RE.search(text):
        return False
    try:
        from tools import cosmos_guard
        if len(cosmos_guard.split_shell_segments(text)) != 1 or cosmos_guard.redirect_targets(text):
            return False
    except Exception:
        return False
    try:
        raw_tokens = shlex.split(text, posix=(os.name != "nt"))
    except ValueError:
        return False
    tokens = [
        t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in ("'", '"') else t
        for t in raw_tokens
    ]
    if len(tokens) < 4:
        return False
    exe_name = Path(tokens[0]).name.lower()
    if exe_name.endswith(".exe"):
        exe_name = exe_name[:-4]
    if exe_name not in ("python", "python3", "py"):
        return False
    idx = 1
    if exe_name == "py" and idx < len(tokens) and re.match(r"^-[0-9.]+$", tokens[idx]):
        idx += 1
    if idx + 2 > len(tokens):
        return False
    if tokens[idx] != "-m" or tokens[idx + 1] != "tools.cosmos_watchdog":
        return False
    idx += 2
    if idx >= len(tokens):
        return False
    subcmd = tokens[idx]
    rest = tokens[idx + 1:]

    if subcmd == "status":
        if not rest:
            return True
        if len(rest) == 2 and rest[0] == "--project":
            try:
                return Path(rest[1]).resolve() == project_root.resolve()
            except OSError:
                return False
        return False

    if subcmd == "continue":
        opts: dict[str, str] = {}
        i = 0
        while i < len(rest):
            flag = rest[i]
            if flag not in ("--project", "--session-id", "--minutes", "--reason"):
                return False
            if flag in opts or i + 1 >= len(rest):
                return False
            val = rest[i + 1]
            if val.startswith("-"):
                return False
            opts[flag] = val
            i += 2
        if opts.get("--session-id") != session_id:
            return False
        if "--minutes" not in opts:
            return False
        try:
            minutes_val = float(opts["--minutes"])
        except ValueError:
            return False
        if minutes_val <= 0:
            return False
        if "--project" in opts:
            try:
                if Path(opts["--project"]).resolve() != project_root.resolve():
                    return False
            except OSError:
                return False
        return _has_valid_continuation_auth(project_root, session_id=session_id, minutes=minutes_val) is not None

    return False


def _deny_pre_tool_use(reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def pre_tool_stuck_decision(payload: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Enforce an actual STUCK restriction on PreToolUse before prohibited actions run (X-112, X-113).

    When the session's state is ``STUCK``, writes, edits, verification re-runs, and subagent launches are refused
    with ``permissionDecision: "deny"``, while an exact owner-authorized continuation command or read-only status
    check stays permitted. Corrupt session state fails closed.
    """
    session_id = session_of(payload)
    path = _session_path(session_id)
    try:
        state = _load_state(path)
    except CorruptWatchdogStateError as exc:
        return _deny_pre_tool_use(f"[cosmos watchdog] [G-BIND-01:block] {exc}")
    if not state or state.get("not_git"):
        return None
    if state.get("verdict") != "STUCK" and not state.get("stuck_episode"):
        return None
    tool = str(payload.get("tool_name") or payload.get("tool") or "")
    lowered = tool.lower()
    if lowered not in PROHIBITED_WHEN_STUCK_TOOLS:
        return None
    tool_input = payload.get("tool_input") or payload.get("args") or {}
    project_root = Path(str(state.get("project") or "."))
    if lowered in SHELL_TOOLS and isinstance(tool_input, dict):
        cmd = str(tool_input.get("command") or "")
        if _is_permitted_stuck_command(cmd, session_id=session_id, project_root=project_root):
            return None
    checkpoints = state.get("checkpoints") or []
    last_reasons = checkpoints[-1].get("reasons", ["session is STUCK"]) if checkpoints else ["session is STUCK"]
    reason = (
        f"[cosmos watchdog] [G-WD-01:block] Action refused because session '{session_id}' is STUCK "
        f"({'; '.join(last_reasons)}). Stop prohibited writes/reruns and report in 5 lines, or have the owner "
        "authorize continuation for this exact session and budget (`python -m tools.cosmos_watchdog authorize-continue "
        f"--project <root> --session-id {session_id} --minutes <N> --by <owner>`)."
    )
    return _deny_pre_tool_use(reason)


def _consume_estimate(root: Path) -> Optional[float]:
    path = _estimate_path(root)
    if not path.is_file():
        return None
    try:
        minutes = float(json.loads(path.read_text(encoding="utf-8")).get("minutes") or 0)
    finally:
        path.unlink(missing_ok=True)
    return minutes if minutes > 0 else None


def _budget_s(root: Path, policy: dict[str, float]) -> tuple[float, Optional[float]]:
    minutes = _consume_estimate(root)
    if minutes:
        return minutes * 60 * float(policy["budget_multiplier"]), minutes
    return float(policy["budget_default_s"]), None


def new_state(session_id: str, root: Path, harness: str, transcript: Optional[str], now: float,
              policy: dict[str, float], external_roots: Optional[list[Path]] = None) -> dict[str, Any]:
    head = head_sha(root, policy)
    baseline = worktree_evidence(root, head, policy, external_roots=external_roots)
    budget_s, declared = _budget_s(root, policy)
    return {
        "schema": SCHEMA_SESSION,
        "session_id": session_id,
        "harness": harness,
        "project": str(root),
        "external_roots": [str(p) for p in (external_roots or [])],
        "started_at": now,
        "start_head": head,
        "last_head": head,
        "last_fingerprint": baseline["fingerprint"],
        "last_checkpoint_at": now,
        "budget_started_at": now,
        "budget_s": budget_s,
        "declared_estimate_min": declared,
        "no_progress_streak": 0,
        "waiting_window": False,
        "commands": {},
        "failures": {},
        "tool_calls": 0,
        "tool_calls_since_checkpoint": 0,
        "product_edits": 0,
        "files_touched": [],
        "child_count": None,
        "checkpoints": [],
        "verdict": "PROGRESSING",
        "stuck_episode": False,
        "transcript_path": transcript,
        "pending": None,
    }


def _record_event(state: dict[str, Any], root: Path, tool: str, tool_input: dict[str, Any], response: Any,
                  policy: dict[str, float], now: float, is_pre: bool) -> None:
    lowered = tool.lower()
    if lowered in SHELL_TOOLS:
        command = str(tool_input.get("command") or "")
        if not is_verification(command):
            return
        sig = normalize_command(command)
        if is_pre:
            state["pending"] = {"sig": sig, "started_at": now}
            return
        pending = state.get("pending") or {}
        state["pending"] = None
        entry = state["commands"].setdefault(sig, {"runs": 0, "command": command.strip()[:200]})
        entry["runs"] += 1
        duration = now - float(pending["started_at"]) if pending.get("sig") == sig else None
        if entry["runs"] == 1 and duration is not None and duration >= float(policy["long_run_s"]):
            state["waiting_window"] = True
        failure = failure_signature(response)
        if failure:
            fail = state["failures"].setdefault(failure, {"count": 0, "sample": failure})
            fail["count"] += 1
        return
    if lowered in EDIT_TOOLS and not is_pre:
        raw = str(tool_input.get("file_path") or tool_input.get("filePath") or tool_input.get("path") or "")
        if not raw:
            return
        rel: Optional[str] = None
        resolved_target = Path(raw).resolve() if Path(raw).is_absolute() else (root / raw).resolve()
        try:
            rel = resolved_target.relative_to(root).as_posix()
        except ValueError:
            for ext_str in state.get("external_roots") or []:
                ext_path = Path(ext_str)
                try:
                    rel = f"external/{ext_path.name}/{resolved_target.relative_to(ext_path).as_posix()}"
                    break
                except ValueError:
                    continue
        if rel is None:
            return
        if rel not in state["files_touched"] and len(state["files_touched"]) < 50:
            state["files_touched"].append(rel)
        if is_product_path(rel):
            state["product_edits"] += 1
            state["commands"] = {}  # a product change starts a new run of every verification
            state["failures"] = {}


def _top_rerun(state: dict[str, Any]) -> Optional[tuple[str, int]]:
    best: Optional[tuple[str, int]] = None
    for entry in state.get("commands", {}).values():
        reruns = int(entry.get("runs", 0)) - 1
        if reruns > 0 and (best is None or reruns > best[1]):
            best = (str(entry.get("command", "")), reruns)
    return best


def _top_failure(state: dict[str, Any]) -> Optional[tuple[str, int]]:
    best: Optional[tuple[str, int]] = None
    for entry in state.get("failures", {}).values():
        count = int(entry.get("count", 0))
        if count > 0 and (best is None or count > best[1]):
            best = (str(entry.get("sample", "")), count)
    return best


def judge(*, progress: bool, waiting: bool, streak: int, budget_elapsed_s: float, budget_s: float,
          top_rerun: Optional[tuple[str, int]], top_failure: Optional[tuple[str, int]],
          policy: dict[str, float]) -> dict[str, Any]:
    """The verdict for one checkpoint. Pure: the rules are in the module docstring."""
    if budget_elapsed_s >= budget_s:
        minutes = round(budget_s / 60)
        if progress:
            return {"verdict": "WARNING", "renew_budget": True, "reasons": [
                f"the {minutes} min budget is spent; product progress is real, so a new budget starts. "
                "Stop and report at your next natural break"]}
        return {"verdict": "STUCK", "renew_budget": False, "reasons": [
            f"the {minutes} min budget is spent with no product progress"]}
    stuck: list[str] = []
    if not progress and not waiting and streak >= int(policy["stuck_no_progress_checkpoints"]):
        stuck.append(f"no product progress for {streak} checkpoints in a row")
    if top_rerun and top_rerun[1] >= int(policy["stuck_repeats"]):
        stuck.append(f"the same verification re-run {top_rerun[1]} times with no product change in between: "
                     f"`{top_rerun[0]}`")
    if top_failure and top_failure[1] >= int(policy["stuck_failure_repeats"]):
        stuck.append(f"the same failure {top_failure[1]} times: {top_failure[0]}")
    if stuck:
        return {"verdict": "STUCK", "renew_budget": False, "reasons": stuck}
    if progress:
        return {"verdict": "PROGRESSING", "renew_budget": False, "reasons": []}
    if waiting:
        return {"verdict": "PROGRESSING", "renew_budget": False, "reasons": [
            "waiting on a long verification run (its first run after a change)"]}
    warn = ["no product code changed since the last checkpoint"]
    if top_rerun and top_rerun[1] >= int(policy["warn_repeats"]):
        warn.append(f"the same verification re-run {top_rerun[1]} times: `{top_rerun[0]}`")
    if top_failure and top_failure[1] >= int(policy["warn_repeats"]):
        warn.append(f"the same failure {top_failure[1]} times: {top_failure[0]}")
    return {"verdict": "WARNING", "renew_budget": False, "reasons": warn}


def _is_contract_check_ignored(rel_path: str) -> bool:
    norm = rel_path.strip().replace("\\", "/").strip("/")
    lowered = norm.lower() if os.name == "nt" else norm
    if not lowered:
        return True
    # Cosmos's own state is not product work: contracts and the guard store were already ignored, and the
    # receipt ledger and session stores (X-159/X-161) are written by the guard itself during a checkpoint.
    for prefix in (".cosmos/contracts", ".cosmos/guard", ".cosmos/ledger", ".cosmos/sessions", ".cosmos/triggers"):
        if lowered == prefix or lowered.startswith(prefix + "/"):
            return True
    parts = [part for part in lowered.split("/") if part]
    if "__pycache__" in parts:
        return True
    return lowered.endswith(".pyc")


def _evaluate_checkpoint_contracts(root: Path, evidence: dict[str, Any], policy: dict[str, float]) -> tuple[list[str], list[str]]:
    """Evaluate modified/untracked/committed files against active `.cosmos/contracts/*.json` if present."""
    contracts_dir = root / ".cosmos" / "contracts"
    try:
        if not contracts_dir.is_dir():
            return [], []
        has_json = any(
            not entry.name.startswith(".") and not entry.name.endswith(".tmp") and entry.suffix.lower() == ".json"
            for entry in contracts_dir.iterdir()
        )
    except OSError:
        has_json = contracts_dir.exists()
    if not has_json:
        return [], []

    from tools import cosmos_guard

    contracts, contract_errors = cosmos_guard.load_active_contracts(root)
    if not contracts and not contract_errors:
        return [], []

    candidates: set[str] = {
        rel for rel in (evidence.get("touched_files") or []) if not _is_contract_check_ignored(rel)
    }
    cur_head = head_sha(root, policy)
    for contract in contracts:
        base_sha = contract.get("base_sha") or ""
        if re.fullmatch(r"[0-9a-f]{7,64}", base_sha) and cur_head and base_sha != cur_head:
            try:
                committed = _git(root, ["diff", "--name-only", f"{base_sha}...HEAD"], policy)
            except GitError:
                committed = ""
            for line in committed.splitlines():
                rel = line.strip()
                if rel and not _is_contract_check_ignored(rel):
                    candidates.add(rel)

    out_of_contract: list[str] = []
    for rel in sorted(candidates):
        if cosmos_guard.contract_violation_reason(rel, contracts, contract_errors, via="watchdog"):
            out_of_contract.append(rel)
    return sorted(out_of_contract), contract_errors


def run_checkpoint(state: dict[str, Any], root: Path, policy: dict[str, float], now: float) -> dict[str, Any]:
    ext_roots = [Path(p) for p in (state.get("external_roots") or []) if p]
    evidence = worktree_evidence(root, state.get("start_head"), policy, external_roots=ext_roots)
    out_of_contract, contract_errors = _evaluate_checkpoint_contracts(root, evidence, policy)
    progress = evidence["fingerprint"] != state.get("last_fingerprint")
    waiting = bool(state.get("waiting_window")) and not progress
    previous_streak = int(state.get("no_progress_streak", 0))
    streak = 0 if progress else (previous_streak if waiting else previous_streak + 1)
    budget_elapsed = now - float(state["budget_started_at"])
    budget_s = float(state["budget_s"])
    judged = judge(progress=progress, waiting=waiting, streak=streak, budget_elapsed_s=budget_elapsed,
                   budget_s=budget_s, top_rerun=_top_rerun(state), top_failure=_top_failure(state), policy=policy)
    # X-119: zero tool calls since the last checkpoint means the agent may be hung or silent, not merely idle.
    silent = int(state.get("tool_calls_since_checkpoint", 0)) == 0
    if silent and judged["verdict"] == "STUCK":
        judged["reasons"].insert(0, f"no tool calls across {int(policy['stuck_no_progress_checkpoints'])} "
                                    "checkpoints (silent or hung agent)")
    if judged["renew_budget"]:
        budget_s, _declared = _budget_s(root, policy)
        state["budget_started_at"] = now
        state["budget_s"] = budget_s
    children = leftover_children(policy)
    prev_children = state.get("child_count")
    grown = None
    if children.get("available") and isinstance(prev_children, int):
        grown = children["count"] - prev_children
    if grown is not None and grown >= int(policy["child_growth_warn"]) and judged["verdict"] == "WARNING":
        judged["reasons"].append(f"leftover child processes grew by {grown}")
    rerun = _top_rerun(state)
    record = {
        "at": _iso(now),
        "checkpoint": len(state.get("checkpoints", [])) + 1,
        "minutes_into_session": round((now - float(state["started_at"])) / 60, 1),
        "progress": progress,
        "waiting": waiting,
        "no_progress_streak": streak,
        "product_lines": evidence["product_lines"],
        "other_lines": evidence["other_lines"],
        "product_files": evidence["product_files"],
        "out_of_contract_files": out_of_contract,
        "contract_violations": len(out_of_contract),
        "commits_since_last": _commits_since(root, state.get("last_head"), policy),
        "top_rerun": {"command": rerun[0], "reruns": rerun[1]} if rerun else None,
        "top_failure": {"signature": _top_failure(state)[0], "count": _top_failure(state)[1]} if _top_failure(state) else None,
        "children": {k: v for k, v in children.items() if k != "anchor"},
        "children_grew": grown,
        "verdict": judged["verdict"],
        "reasons": judged["reasons"],
        "tool_calls_since_last": state.get("tool_calls_since_checkpoint", 0),
        "silent": silent,
    }
    if contract_errors:
        record["contract_errors"] = contract_errors
    state["last_fingerprint"] = evidence["fingerprint"]
    state["last_head"] = head_sha(root, policy) or state.get("last_head")
    state["last_checkpoint_at"] = now
    state["no_progress_streak"] = streak
    state["waiting_window"] = False
    state["tool_calls_since_checkpoint"] = 0
    if progress:
        state["commands"] = {}
        state["failures"] = {}
    if children.get("available"):
        state["child_count"] = children["count"]
    state["checkpoints"] = (state.get("checkpoints") or [])[-19:] + [record]
    state["verdict"] = judged["verdict"]
    return record


def _commits_since(root: Path, base: Optional[str], policy: dict[str, float]) -> int:
    if not base:
        return 0
    try:
        return int(_git(root, ["rev-list", "--count", f"{base}..HEAD"], policy).strip() or 0)
    except (GitError, ValueError):
        return 0


# --- actions: messages, handoff, owner notification ------------------------

def _message(record: dict[str, Any], state: dict[str, Any]) -> str:
    verdict = record["verdict"]
    reasons = "; ".join(record["reasons"])
    evidence = (f"Evidence since the session started: {record['product_lines']} product-code lines, "
                f"{record['other_lines']} test/demo/docs lines")
    if record.get("top_rerun"):
        evidence += (f"; repeated verification: `{record['top_rerun']['command']}` re-run "
                     f"{record['top_rerun']['reruns']} time(s) with no product change")
    contract_note = ""
    violations = record.get("out_of_contract_files") or []
    if violations:
        preview = ", ".join(violations[:5])
        extra = f" (+{len(violations) - 5} more)" if len(violations) > 5 else ""
        contract_note = f"Out-of-contract edits ({len(violations)}): {preview}{extra}"
    elif record.get("contract_errors"):
        contract_note = f"TaskContract validation error: {record['contract_errors'][0]}"
    suffix = f"; {contract_note}" if contract_note else ""
    if verdict == "STUCK":
        return (f"[cosmos watchdog] STUCK: {reasons}. {evidence}{suffix}. Stop now and report in 5 lines: the goal, what you "
                "tried, what failed, the evidence, and what you need. A handoff note is saved to project memory "
                "for the next agent.")
    if verdict == "PROGRESSING":
        return (f"[cosmos watchdog] WARNING at checkpoint {record['checkpoint']} "
                f"({record['minutes_into_session']} min in): {contract_note}. {evidence}. "
                "Revert unauthorized edits or request scope expansion before continuing.")
    return (f"[cosmos watchdog] WARNING at checkpoint {record['checkpoint']} "
            f"({record['minutes_into_session']} min in): {reasons}. {evidence}{suffix}. Change the product code or your "
            "approach before re-running the same check.")


def _goal(transcript: Optional[str]) -> str:
    if not transcript or not Path(transcript).is_file():
        return "(not available to the watchdog)"
    try:
        for line in Path(transcript).read_text(encoding="utf-8", errors="replace").splitlines():
            item = json.loads(line)
            if item.get("type") != "user":
                continue
            content = (item.get("message") or {}).get("content")
            if isinstance(content, list):
                content = " ".join(part.get("text", "") for part in content if isinstance(part, dict))
            if isinstance(content, str) and content.strip():
                return " ".join(content.split())[:240]
    except (OSError, json.JSONDecodeError):
        pass
    return "(not available to the watchdog)"


def _alert_path(root: Path) -> Path:
    return watchdog_home() / "alerts" / f"{_key(str(root))}.jsonl"


def _windows_notify(title: str, text: str) -> str:
    """Legacy entry point kept for callers: Cosmos never disturbs the desktop (G-07)."""
    return "disabled: Cosmos must not disturb the screen"


def owner_alert(root: Path, lines: list[str]) -> dict[str, Any]:
    """Record the owner alert (three lines) without interrupting the desktop; a legacy policy cannot re-enable it."""
    notification = "suppressed by no-screen-interruption rule"
    record = {"schema": SCHEMA_ALERT, "at": _iso(_now()), "project": str(root), "lines": lines[:3],
              "windows_notification": notification}
    path = _alert_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    return record


def _on_stuck(state: dict[str, Any], root: Path, record: dict[str, Any], session_id: str) -> dict[str, Any]:
    from tools import cosmos_memory

    top = _top_rerun(state)
    files = state.get("files_touched", [])[:20]
    statement = (f"Watchdog handoff: goal: {_goal(state.get('transcript_path'))}. Stopped with no product progress "
                 f"({'; '.join(record['reasons'])}). Tried: {top[0] if top else 'no repeated verification'}. "
                 f"Changed: {', '.join(files) if files else 'no files'}. Evidence: {record['product_lines']} product "
                 f"and {record['other_lines']} test/demo/docs lines changed.")
    try:
        memory = cosmos_memory.remember(root, statement, kind="lesson", about=files or None,
                                        provenance={"harness": state.get("harness"), "session": session_id})
        handoff = memory.get("status") or memory.get("error") or "unknown"
    except Exception as exc:
        handoff = f"failed: {exc}"
    minutes = round((_now() - float(state["started_at"])) / 60)
    alert = owner_alert(root, [
        f"Cosmos watchdog: STUCK in {root.name} after {minutes} min.",
        f"Why: {record['reasons'][0]}",
        f"Evidence: {record['product_lines']} product and {record['other_lines']} test/demo/docs lines; handoff: {handoff}.",
    ])
    return {"handoff": handoff, "owner_alert": alert["windows_notification"], "alert_lines": alert["lines"]}


# --- the hook --------------------------------------------------------------

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(str(path), threading.Lock())


def handle_event(payload: dict[str, Any], harness: str, now: Optional[float] = None) -> Optional[str]:
    """Process one hook event. Returns the message for the agent, or None. Never raises for an agent-side error."""
    session_id = str(payload.get("session_id") or payload.get("sessionID") or payload.get("sessionId") or "default")
    with _lock_for(_session_path(session_id)):
        return _handle_event(payload, harness, now)


def _handle_event(payload: dict[str, Any], harness: str, now: Optional[float] = None) -> Optional[str]:
    """The event itself (see handle_event)."""
    now = _now() if now is None else now
    policy = load_policy()
    session_id = str(payload.get("session_id") or payload.get("sessionID") or payload.get("sessionId") or "default")
    path = _session_path(session_id)
    state = _load_state(path)
    if state is not None and state.get("not_git"):
        # Re-check whether an assignment binding now covers this session/cwd (X-112); unrelated non-git stays ignored.
        bound_root, ext_roots = _resolve_bound_root(payload, policy)
        if bound_root is None:
            return None
        state = new_state(session_id, bound_root, harness, payload.get("transcript_path"), now, policy,
                          external_roots=ext_roots)
    if state is None:
        root, ext_roots = _resolve_bound_root(payload, policy)
        if root is None:
            _save_state(path, {"schema": SCHEMA_SESSION, "session_id": session_id, "not_git": True})
            return None
        state = new_state(session_id, root, harness, payload.get("transcript_path"), now, policy,
                          external_roots=ext_roots)
    else:
        # Refresh external roots if the assignment registered any after session creation.
        try:
            from tools import cosmos_guard
            ctx = cosmos_guard.resolve_assignment_context(payload)
            if ctx.registered_external_roots:
                existing = set(state.get("external_roots") or [])
                for ext in ctx.registered_external_roots:
                    existing.add(str(ext))
                state["external_roots"] = sorted(existing)
        except Exception:
            pass
    root = Path(state["project"])
    if payload.get("transcript_path"):
        state["transcript_path"] = payload.get("transcript_path")
    tool = str(payload.get("tool_name") or payload.get("tool") or "")
    tool_input = payload.get("tool_input") or payload.get("args") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    event = str(payload.get("hook_event_name") or payload.get("event") or "").lower()
    is_pre = event.startswith("pre")
    is_observe = event == "observe"
    is_prompt = event == "userpromptsubmit"
    if not (is_observe or is_prompt):
        _record_event(state, root, tool, tool_input, payload.get("tool_response", payload.get("output")), policy, now,
                      is_pre)
    if is_pre:
        _save_state(path, state)
        return None
    if not is_observe:
        state["active_at"] = now
    if not (is_observe or is_prompt):
        state["tool_calls"] += 1
        state["tool_calls_since_checkpoint"] += 1
    message = None
    if now - float(state["last_checkpoint_at"]) >= float(policy["interval_s"]):
        record = run_checkpoint(state, root, policy, now)
        if record["verdict"] == "STUCK":
            if not state.get("stuck_episode"):
                record["actions"] = _on_stuck(state, root, record, session_id)
            state["stuck_episode"] = True
        else:
            state["stuck_episode"] = False
        if record["verdict"] in ("WARNING", "STUCK") or record.get("contract_violations") or record.get("contract_errors"):
            message = _message(record, state)
    if is_observe and message:
        state["message_pending"] = message
        _set_pending_flag(True)
        message = None
    _save_state(path, state)
    return message


PENDING_FLAG = "pending.flag"


def _set_pending_flag(on: bool) -> None:
    flag = watchdog_home() / PENDING_FLAG
    if on:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
    else:
        flag.unlink(missing_ok=True)


def take_pending(root: Path) -> list[str]:
    """The pending watchdog messages of this project's sessions. Each is delivered once: taking it clears it."""
    out: list[str] = []
    folder = watchdog_home() / "sessions"
    if not folder.is_dir() or not (watchdog_home() / PENDING_FLAG).exists():
        return out
    project = str(Path(root).resolve())
    for file in sorted(folder.glob("*.json")):
        try:
            head = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if head.get("project") != project or not head.get("message_pending"):
            continue
        with _lock_for(file):
            try:
                state = _load_state(file) or {}
            except CorruptWatchdogStateError:
                continue
            message = state.pop("message_pending", None)
            if message:
                _save_state(file, state)
                out.append(message)
    if not any(_has_pending(file) for file in folder.glob("*.json")):
        _set_pending_flag(False)
    return out


def _has_pending(file: Path) -> bool:
    try:
        return bool(json.loads(file.read_text(encoding="utf-8")).get("message_pending"))
    except (OSError, json.JSONDecodeError):
        return False


def observe_once(now: Optional[float] = None) -> int:
    """One pass of the observer."""
    now = _now() if now is None else now
    policy = load_policy()
    folder = watchdog_home() / "sessions"
    count = 0
    if not folder.is_dir():
        return count
    for file in sorted(folder.glob("*.json")):
        try:
            state = _load_state(file)
        except CorruptWatchdogStateError as exc:
            _log_error(exc)
            continue
        if not state or state.get("not_git") or not state.get("session_id"):
            continue
        # X-119: keep an active session observable long enough for two silent checkpoints, so an agent that
        # stops calling tools is detected instead of silently expiring from the observer's active window.
        silent_window = float(policy["interval_s"]) * (int(policy["stuck_no_progress_checkpoints"]) + 1)
        observe_window = max(float(policy["active_window_s"]), silent_window)
        if now - float(state.get("active_at", 0)) > observe_window:
            continue
        if now - float(state.get("last_checkpoint_at", 0)) < float(policy["interval_s"]):
            continue
        handle_event({"hook_event_name": "Observe", "session_id": state["session_id"], "cwd": state["project"]},
                     state.get("harness") or "claude", now=now)
        count += 1
    return count


def _warm_imports() -> None:
    """Import the binding modules when the daemon starts, so a user's first prompt does not pay for them."""
    try:
        from tools import cosmos_bind, cosmos_developer_world, cosmos_guard, cosmos_push  # noqa: F401
    except Exception as exc:
        _log_error(exc)


def _observe_forever(every_s: float) -> None:
    while True:
        time.sleep(every_s)
        try:
            observe_once()
        except Exception as exc:
            _log_error(exc)


_ROOT_CACHE: dict[str, tuple[float, Optional[Path]]] = {}
ROOT_CACHE_TTL_S = 60.0


def _project_root(cwd: str, policy: dict[str, float]) -> Optional[Path]:
    """The git root of ``cwd``, cached for a minute: a project's root does not move between two prompts."""
    now = time.time()
    hit = _ROOT_CACHE.get(cwd)
    if hit and now - hit[0] < ROOT_CACHE_TTL_S:
        return hit[1]
    root = git_top(Path(cwd), policy)
    _ROOT_CACHE[cwd] = (now, root)
    return root


def _push_answer(payload: dict[str, Any], harness: str) -> dict[str, Any]:
    """The answer to a prompt: the injected context in the shape each tool reads (empty when there is nothing)."""
    from tools import cosmos_push
    policy = load_policy()
    root = _project_root(str(payload.get("cwd") or os.getcwd()), policy)
    if root is None:
        root, _ = _resolve_bound_root(payload, policy)
    text = cosmos_push.injection(payload, harness, root, bundle_enabled=payload.get("mode") != "watchdog")
    if not text:
        return {}
    if harness == "opencode":
        return {"context": text}
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}


# --- the daemon -----------------------------------------------------------

DEFAULT_PORT = 47650
# X-010: tests and demos must import this constant, never name the literal 47650: the owner's
# running daemon uses the default port, so a test that names it can collide with that daemon.


def default_port() -> int:
    """The port this process uses, read now: COSMOS_WATCHDOG_PORT when it is set, else the product's port."""
    return int(os.environ.get("COSMOS_WATCHDOG_PORT", DEFAULT_PORT))
EVENT_PATH = "/cosmos-watchdog/event"
DAEMON_FILE = "daemon.json"
INJECT_DELAY_ENV = "COSMOS_WATCHDOG_INJECT_DELAY_MS"
PENDING_PATH = "/cosmos-watchdog/pending"


def daemon_url(port: int) -> str:
    return f"http://127.0.0.1:{port}{EVENT_PATH}"


def _healthy(port: int, timeout: float = 0.5) -> bool:
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/health")
        return conn.getresponse().status == 200
    except OSError:
        return False
    finally:
        conn.close()


def _single_listener_class():
    """The daemon's server class (X-011): one listener per port."""
    from http.server import ThreadingHTTPServer

    class SingleListener(ThreadingHTTPServer):
        allow_reuse_address = False

        def server_bind(self) -> None:
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
            super().server_bind()

    return SingleListener


@contextmanager
def _start_lock(port: int, wait_s: float = 20.0):
    """One starter per port at a time (X-011)."""
    home = watchdog_home()
    home.mkdir(parents=True, exist_ok=True)
    handle = open(home / f"ensure-{port}.lock", "a+b")
    try:
        deadline = time.time() + wait_s
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() > deadline:
                        raise TimeoutError(f"another ensure held the start lock of port {port} for {wait_s:.0f} s")
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


_WORK: "queue.Queue[tuple[dict[str, Any], str]]" = queue.Queue()
_OUTBOX: dict[str, str] = {}
_OUTBOX_LOCK = threading.Lock()
_WORKER: Optional[threading.Thread] = None


def session_of(payload: dict[str, Any]) -> str:
    return str(payload.get("session_id") or payload.get("sessionID") or payload.get("sessionId") or "default")


def _work_loop() -> None:
    while True:
        payload, harness = _WORK.get()
        try:
            message = handle_event(payload, harness)
            if message:
                with _OUTBOX_LOCK:
                    _OUTBOX[session_of(payload)] = message
        except Exception as exc:
            _log_error(exc)
        finally:
            _WORK.task_done()


def start_worker() -> None:
    """Start the background worker once per process (the daemon calls this when it serves)."""
    global _WORKER
    if _WORKER is None or not _WORKER.is_alive():
        _WORKER = threading.Thread(target=_work_loop, name="cosmos-watchdog-worker", daemon=True)
        _WORKER.start()


def submit(payload: dict[str, Any], harness: str) -> None:
    """Queue one hook event for the worker. Returns at once."""
    _WORK.put((payload, harness))


def take_outbox(session: str) -> Optional[str]:
    """The checkpoint message waiting for this session, taken once (None when there is none)."""
    with _OUTBOX_LOCK:
        return _OUTBOX.pop(session, None)


def drain() -> None:
    """Wait until every queued event is handled. Tests use it; the daemon never waits."""
    _WORK.join()


def _should_fail_closed(payload: Any) -> bool:
    """True when a PreToolUse enforcement exception or corrupt state must deny the governed action (X-113)."""
    if os.environ.get("COSMOS_REQUIRE_ENFORCEMENT") == "1" or os.environ.get("COSMOS_ASSIGNMENT_FILE"):
        return True
    if not isinstance(payload, dict):
        return False
    session_id = session_of(payload)
    if session_id and session_id != "default":
        sess_file = _session_path(session_id)
        if sess_file.is_file():
            try:
                state = _load_state(sess_file)
                if state and not state.get("not_git"):
                    return True
            except CorruptWatchdogStateError:
                return True
    try:
        from tools import cosmos_guard
        ctx = cosmos_guard.resolve_assignment_context(payload)
        if ctx.bound or ctx.cosmos_project or ctx.binding_error:
            return True
    except Exception:
        return True
    return False


def _evaluate_pre_tool_use(payload: dict[str, Any]) -> dict[str, Any]:
    """Run synchronous PreToolUse checks: wake-timer check, watchdog STUCK restriction, and Cosmos guard (X-112, X-113)."""
    try:
        from tools import cosmos_guard, cosmos_wake
        decision = cosmos_wake.pre_tool_decision(payload)
        if decision:
            return decision
        decision = pre_tool_stuck_decision(payload)
        if decision:
            return decision
        decision = cosmos_guard.pre_tool_decision(payload)
        if decision:
            return decision
        return {}
    except Exception as exc:
        _log_error(exc)
        if _should_fail_closed(payload):
            return _deny_pre_tool_use(
                f"[cosmos watchdog] [G-BIND-01:block] PreToolUse enforcement failed closed due to internal error: "
                f"{type(exc).__name__}: {exc}"
            )
        return {}


def serve(port: int) -> int:
    from http.server import BaseHTTPRequestHandler
    start_worker()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if url.path == "/health":
                self._send(200, {"ok": True, "schema": SCHEMA_SESSION, "port": port})
            elif url.path == PENDING_PATH:
                answer: dict[str, Any] = {}
                try:
                    project = parse_qs(url.query).get("project", [""])[0]
                    root = git_top(Path(project), load_policy()) if project else None
                    pending = take_pending(root) if root else []
                    if pending:
                        answer = {"context": "\n\n".join(pending)}
                except Exception as exc:
                    _log_error(exc)
                self._send(200, answer)
            else:
                self._send(404, {})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != EVENT_PATH:
                self._send(404, {})
                return
            injected_ms = float(os.environ.get(INJECT_DELAY_ENV) or 0)
            if injected_ms:
                time.sleep(injected_ms / 1000)
            answer: dict[str, Any] = {}
            payload: Any = {}
            event = "PostToolUse"
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) or b"{}"
                payload = json.loads(raw_body)
                if isinstance(payload, dict):
                    event = str(payload.get("hook_event_name") or payload.get("event") or "PostToolUse")
                    try:
                        from tools import cosmos_wake
                        cosmos_wake.observe_call(str(payload.get("cwd") or "")) if payload.get("cwd") else None
                    except Exception as wake_exc:
                        _log_error(wake_exc)
                    if event.lower() == "pretooluse":
                        answer = _evaluate_pre_tool_use(payload)
                        try:
                            handle_event(payload, "claude")
                        except Exception as he_exc:
                            _log_error(he_exc)
                            if not answer and _should_fail_closed(payload):
                                answer = _deny_pre_tool_use(
                                    f"[cosmos watchdog] [G-BIND-01:block] PreToolUse session state error (fail-closed): "
                                    f"{type(he_exc).__name__}: {he_exc}"
                                )
                    elif event.lower() == "userpromptsubmit":
                        harness = "opencode" if payload.get("harness") == "opencode" else "claude"
                        answer = _push_answer(payload, harness)
                    else:
                        submit(payload, "claude")
                        if not event.lower().startswith("pre"):
                            message = take_outbox(session_of(payload))
                            if message:
                                answer = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}}
                elif _should_fail_closed(payload):
                    answer = _deny_pre_tool_use(
                        "[cosmos watchdog] [G-BIND-01:block] PreToolUse payload is not a JSON object while enforcement is required"
                    )
            except Exception as exc:
                _log_error(exc)
                if (event.lower() == "pretooluse" or _should_fail_closed(payload)) and not answer:
                    if _should_fail_closed(payload):
                        answer = _deny_pre_tool_use(
                            f"[cosmos watchdog] [G-BIND-01:block] HTTP PreToolUse dispatch failed closed: "
                            f"{type(exc).__name__}: {exc}"
                        )
            self._send(200, answer)

        def log_message(self, format: str, *args: Any) -> None:
            return

    try:
        server = _single_listener_class()(("127.0.0.1", port), Handler)
    except OSError as exc:
        print(json.dumps({"status": "failed", "port": port, "error": f"{type(exc).__name__}: {exc}"}))
        return 1
    home = watchdog_home()
    home.mkdir(parents=True, exist_ok=True)
    (home / DAEMON_FILE).write_text(json.dumps({"pid": os.getpid(), "port": port, "started_at": _iso(_now())}),
                                    encoding="utf-8")
    threading.Thread(target=_observe_forever, args=(float(load_policy()["observe_every_s"]),), daemon=True).start()
    threading.Thread(target=_warm_imports, daemon=True).start()
    server.serve_forever()
    return 0


def ensure(port: int) -> dict[str, Any]:
    """Start the daemon unless it is already answering on ``port``."""
    if _healthy(port):
        return {"status": "running", "port": port}
    try:
        with _start_lock(port):
            if _healthy(port):
                return {"status": "running", "port": port}
            home = watchdog_home()
            home.mkdir(parents=True, exist_ok=True)
            flags = 0
            code_root = str(Path(__file__).resolve().parents[1])
            daemon_env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [code_root, os.environ.get("PYTHONPATH", "")])))
            subprocess.Popen([sys.executable, "-m", "tools.cosmos_watchdog", "serve", "--port", str(port)],
                             cwd=str(home), env=daemon_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
            deadline = time.time() + 10
            while time.time() < deadline:
                if _healthy(port, 0.3):
                    return {"status": "started", "port": port}
                time.sleep(0.1)
    except TimeoutError as exc:
        return {"status": "failed", "port": port, "error": str(exc)}
    return {"status": "failed", "port": port, "error": "the daemon did not answer within 10 s"}


def stop() -> dict[str, Any]:
    """Stop the daemon this module started (the PID in its own daemon file)."""
    path = watchdog_home() / DAEMON_FILE
    if not path.is_file():
        return {"status": "not running"}
    record = json.loads(path.read_text(encoding="utf-8"))
    pid = int(record.get("pid") or 0)
    if pid and os.name == "nt":
        subprocess.kill_tree(pid)
    elif pid:
        os.kill(pid, 15)
    path.unlink(missing_ok=True)
    return {"status": "stopped", "pid": pid, "port": record.get("port")}


def _log_error(exc: BaseException) -> None:
    try:
        home = watchdog_home()
        home.mkdir(parents=True, exist_ok=True)
        with (home / "errors.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{_iso(_now())} {type(exc).__name__}: {exc}\n")
    except OSError:
        pass


def _format(message: str, harness: str) -> dict[str, Any]:
    if harness == "claude":
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}
    return {"message": message}


def project_status(root: Path) -> dict[str, Any]:
    root = root.resolve()
    now = _now()
    policy = load_policy()
    silent_window = float(policy["interval_s"]) * (int(policy["stuck_no_progress_checkpoints"]) + 1)
    active_window = max(float(policy["active_window_s"]), silent_window)
    alerts_file = _alert_path(root)
    alerts = alerts_file.read_text(encoding="utf-8").splitlines() if alerts_file.is_file() else []
    sessions: list[dict[str, Any]] = []
    folder = watchdog_home() / "sessions"
    if folder.is_dir():
        for file in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
            try:
                state = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if state.get("project") != str(root):
                continue
            last_activity = state.get("active_at", state.get("last_checkpoint_at", 0))
            if now - float(last_activity) > active_window:
                # Expire the status row only: a returning session keeps its enforcement state and the alert remains.
                continue
            sessions.append({"session_id": state.get("session_id"), "verdict": state.get("verdict"),
                             "checkpoints": len(state.get("checkpoints") or []),
                             "minutes": round((now - float(state.get("started_at", now))) / 60)})
            if len(sessions) == 3:
                break
    return {"home": str(watchdog_home()),
            "last_alert": json.loads(alerts[-1]) if alerts else None,
            "sessions": sessions}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos_watchdog", description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    hook = sub.add_parser("hook", help="read one hook event on stdin (called by the tool, not by hand)")
    hook.add_argument("--harness", choices=("claude", "opencode"), default="claude")
    sub.add_parser("policy", help="print the effective thresholds")
    serve_ = sub.add_parser("serve", help="run the event daemon on 127.0.0.1 (started by ensure)")
    serve_.add_argument("--port", type=int, default=default_port())
    ensure_ = sub.add_parser("ensure", help="start the event daemon unless it is answering (SessionStart)")
    ensure_.add_argument("--port", type=int, default=default_port())
    sub.add_parser("stop", help="stop the event daemon this module started")
    status = sub.add_parser("status", help="the latest owner alert and recent sessions for a project")
    status.add_argument("--project", default=".")
    estimate = sub.add_parser("estimate", help="declare the estimate for the next task (budget = 2 x estimate)")
    estimate.add_argument("--minutes", type=float, required=True)
    estimate.add_argument("--project", default=".")
    estimate.add_argument("--session-id", default=None)
    cont = sub.add_parser("continue", help="owner-authorized continuation for one exact STUCK session and budget")
    cont.add_argument("--minutes", type=float, required=True)
    cont.add_argument("--project", default=".")
    cont.add_argument("--session-id", required=True)
    cont.add_argument("--by", default=None, help="owner identity when run directly from an owner terminal")
    cont.add_argument("--reason", default="supported continuation")
    auth_cont = sub.add_parser("authorize-continue", help="owner-only pre-authorization for one exact STUCK session and budget")
    auth_cont.add_argument("--minutes", type=float, required=True)
    auth_cont.add_argument("--project", default=".")
    auth_cont.add_argument("--session-id", required=True)
    auth_cont.add_argument("--by", required=True)
    auth_cont.add_argument("--reason", default="owner authorized continuation")
    args = parser.parse_args(argv)
    if args.command == "hook":
        payload: Any = {}
        event_name = ""
        try:
            payload = json.loads(sys.stdin.read() or "{}")
            if not isinstance(payload, dict):
                if _should_fail_closed(payload):
                    sys.stdout.write(json.dumps(_deny_pre_tool_use(
                        "[cosmos watchdog] [G-BIND-01:block] CLI hook payload is not a JSON object while enforcement is required"
                    )) + "\n")
                    return 2
                return 0
            event_name = str(payload.get("hook_event_name") or payload.get("event") or "").lower()
            if event_name == "pretooluse":
                decision = _evaluate_pre_tool_use(payload)
                try:
                    handle_event(payload, args.harness)
                except Exception as he_exc:
                    _log_error(he_exc)
                    if not decision and _should_fail_closed(payload):
                        decision = _deny_pre_tool_use(
                            f"[cosmos watchdog] [G-BIND-01:block] PreToolUse session state error (fail-closed): "
                            f"{type(he_exc).__name__}: {he_exc}"
                        )
                if decision:
                    sys.stdout.write(json.dumps(decision) + "\n")
                    return 2
                return 0
            message = handle_event(payload, args.harness)
            if message:
                sys.stdout.write(json.dumps(_format(message, args.harness)) + "\n")
        except Exception as exc:
            _log_error(exc)
            if (event_name == "pretooluse" or _should_fail_closed(payload)) and _should_fail_closed(payload):
                sys.stdout.write(json.dumps(_deny_pre_tool_use(
                    f"[cosmos watchdog] [G-BIND-01:block] CLI PreToolUse dispatch failed closed: "
                    f"{type(exc).__name__}: {exc}"
                )) + "\n")
                return 2
        return 0
    if args.command == "serve":
        return serve(args.port)
    if args.command == "ensure":
        print(json.dumps(ensure(args.port)))
        return 0
    if args.command == "stop":
        print(json.dumps(stop(), indent=2))
        return 0
    if args.command == "policy":
        print(json.dumps(load_policy(), indent=2))
        return 0
    root, _ = _resolve_bound_root({"cwd": str(Path(args.project).resolve())}, load_policy())
    if root is None:
        print(json.dumps({"error": "not a git folder: run `git init` in the folder first"}))
        return 1
    if args.command == "status":
        print(json.dumps(project_status(root), indent=2))
        return 0
    if args.command == "authorize-continue":
        try:
            record = authorize_continuation(root, session_id=args.session_id, minutes=args.minutes, by=args.by,
                                            reason=args.reason)
            print(json.dumps(record, indent=2))
            return 0
        except (PermissionError, ValueError, CorruptWatchdogStateError) as exc:
            sys.stderr.write(f"cosmos watchdog authorize-continue: {exc}\n")
            return 2
    if args.command == "continue":
        try:
            record = continue_session(root, minutes=args.minutes, session_id=args.session_id, by=args.by,
                                      reason=args.reason)
            print(json.dumps(record, indent=2))
            return 0
        except (PermissionError, ValueError, CorruptWatchdogStateError) as exc:
            sys.stderr.write(f"cosmos watchdog continue: {exc}\n")
            return 2
    record = declare_estimate(root, args.minutes, session_id=args.session_id)
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
