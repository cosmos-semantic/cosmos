"""Cosmos live run monitor - LC1.16 (S2), DEC-2026-0927-01 "Live Means Live".

Sole owner: worker S2. Reads the streaming progress file written by the check
runner (``.cosmos/run-monitor/<run-id>.progress.json``, schema
``cosmos.run-progress/1``) and provides:

* ``history``  - historical duration distribution (p50/p95) computed from the
  durable check receipts in ``.cosmos/receipts/checks/*.json``.
* ``status``   - one evaluation cycle: expected-vs-actual comparison,
  policy-driven stall budget (ok -> soft -> hard), OS-level process
  diagnosis, automatic alerting, evidence preservation, recommended action.
* ``watch``    - the same cycle on an interval; detection and recommendation
  are automatic, the operator never has to poll.

Design rules (LC1.16):
* Historical thresholds are used wherever receipt data exists; a universal
  fixed timeout is only the *fallback* when there is no history.
* Liveness comes from real OS sampling (PowerShell/wmic/tasklist on Windows,
  /proc or ps on POSIX).  No psutil dependency; if no sampler is available the
  diagnosis fails **closed** (``health="unknown"``, never "healthy").
* The monitor never certifies anything: it detects, surfaces
  (``.cosmos/run-monitor/alerts.jsonl``), preserves evidence
  (``.cosmos/run-monitor/incidents/<run-id>/``) and recommends the next action
  per policy.  Quarantine/replace itself is a policy hook owned elsewhere.

Exit codes: ``status``/``history`` 0 (including honest "no run"), ``watch`` 0
while ok/soft, 1 when a hard stall is active at exit, 2 on internal error.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import shutil
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

SCHEMA_RUN_PROGRESS = "cosmos.run-progress/1"
SCHEMA_ALERT = "cosmos.run-monitor-alert/1"
SCHEMA_INCIDENT = "cosmos.run-monitor-incident/1"
SCHEMA_STATE = "cosmos.run-monitor-state/1"
SCHEMA_POLICY = "cosmos.run-monitor-policy/1"

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MONITOR_DIR = REPO_ROOT / ".cosmos" / "run-monitor"
DEFAULT_RECEIPTS_DIR = REPO_ROOT / ".cosmos" / "receipts" / "checks"
DEFAULT_POLICY_OVERRIDE = Path(__file__).with_name("cosmos_run_monitor.policy.json")

#: Progress phases after which a run no longer needs watching (tolerant set:
#: the runner owns the schema, the monitor must not crash on unknown values).
TERMINAL_PHASES = frozenset(
    {"completed", "complete", "done", "finished", "failed", "aborted", "cancelled", "canceled"}
)

STALL_ORDER = ("ok", "soft", "hard")

# --- policy ---------------------------------------------------------------
# Module-level defaults; a JSON override (same keys) may be loaded from
# tools/cosmos_run_monitor.policy.json (auto) or --policy <path> (explicit).
# No file is registered under governance/ by this module.
POLICY: dict[str, Any] = {
    "schema": SCHEMA_POLICY,
    "soft_no_progress_s": 300.0,          # default soft budget: ~5 minutes
    "historical_p95_soft_factor": 1.05,   # elapsed > factor*p95 => immediate soft
    "hard_no_progress_s": 900.0,          # bounded hard stall: no progress 15 min
    "hard_elapsed_p95_factor": 1.5,       # elapsed > 1.5*p95 => hard even with progress
    "hard_absolute_s": 5400.0,            # absolute bound when no history exists
    "historical_min_samples": 5,          # receipts needed to trust a threshold
    # Fallbacks used ONLY when receipts are absent/insufficient. Derived from the
    # 73-receipt baseline 2026-09-22..2026-09-27 (p50 1182 s, p95 3154 s):
    "fallback_expected_p50_s": 1200.0,
    "fallback_expected_p95_s": 3600.0,
    "cpu_sample_s": 2.0,                  # OS CPU delta sampling window
    "cpu_active_threshold_s": 0.05,       # CPU seconds in window that counts as active
    "poll_interval_s": 5.0,
    "alert_repeat_s": 600.0,              # re-alert at most this often while unchanged
    "bounded_retry_count": 1,             # bounded retry budget before quarantine hook
    "max_transition_history": 50,
    "quarantine_hook": (
        "governance quarantine/replace path (DEC-2026-0927-01 stop-the-line, "
        "LC1.16 policy hook - referenced, not implemented by this monitor)"
    ),
    "replan_hook": "alternative verification route (LC1.16 re-plan)",
}

ACTION_CONTINUE_MONITORING = "continue-monitoring"
ACTION_CONTINUE_INDEPENDENT = "continue-independent-work"
ACTION_REPLAN_ROUTE = "re-plan-route"
ACTION_BOUNDED_RETRY = "bounded-retry"
ACTION_QUARANTINE_REPLACE = "quarantine-replace-trigger"


# --- small utilities ------------------------------------------------------

def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def parse_ts(value: Any) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp (naive values are assumed UTC)."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def percentile(values: Iterable[float], p: float) -> Optional[float]:
    """Linear-interpolation percentile (p in 0..100) over a list of numbers."""
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    k = (len(vals) - 1) * (p / 100.0)
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return vals[int(k)]
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def _stats(values: list[float]) -> Optional[dict[str, Any]]:
    vals = [v for v in values if isinstance(v, (int, float)) and v >= 0]
    if not vals:
        return None
    return {
        "n": len(vals),
        "min_s": round(min(vals), 3),
        "max_s": round(max(vals), 3),
        "p50_s": round(percentile(vals, 50) or 0.0, 3),
        "p95_s": round(percentile(vals, 95) or 0.0, 3),
    }


def load_policy(path: Optional[str | Path] = None) -> dict[str, Any]:
    """Return POLICY merged with an optional JSON override (auto + explicit)."""
    policy = dict(POLICY)
    override: Optional[Path] = Path(path) if path else (
        DEFAULT_POLICY_OVERRIDE if DEFAULT_POLICY_OVERRIDE.is_file() else None
    )
    if override is not None:
        try:
            data = json.loads(override.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"cosmos_run_monitor: unreadable policy override {override}: {exc}")
        if not isinstance(data, dict):
            raise SystemExit(f"cosmos_run_monitor: policy override {override} is not an object")
        policy.update({k: v for k, v in data.items() if not k.startswith("_")})
    return policy


def policy_digest(policy: dict[str, Any]) -> str:
    blob = json.dumps(policy, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()


# --- progress / state I/O -------------------------------------------------

def progress_path(monitor_dir: Path, run_id: str) -> Path:
    return Path(monitor_dir) / f"{run_id}.progress.json"


def load_progress(monitor_dir: Path, run_id: str) -> Optional[dict[str, Any]]:
    """Load a run's progress file; missing/unreadable/wrong-schema => None."""
    path = progress_path(monitor_dir, run_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") not in (None, SCHEMA_RUN_PROGRESS):
        return None
    return data


def list_run_ids(monitor_dir: Path) -> list[str]:
    monitor_dir = Path(monitor_dir)
    if not monitor_dir.is_dir():
        return []
    out = []
    for p in sorted(monitor_dir.glob("*.progress.json")):
        out.append(p.name[: -len(".progress.json")])
    return out


def state_path(monitor_dir: Path, run_id: str) -> Path:
    return Path(monitor_dir) / f"{run_id}.monitor-state.json"


def load_state(monitor_dir: Path, run_id: str) -> dict[str, Any]:
    path = state_path(monitor_dir, run_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("run_id") == run_id:
            return data
    except (OSError, ValueError):
        pass
    return {
        "schema": SCHEMA_STATE,
        "run_id": run_id,
        "stall": {"state": "ok", "since": None},
        "transitions": [],
        "alert_level": None,
        "last_alert_at": None,
        "hard_alert_count": 0,
        "recovery_count": 0,
        "incidents": [],
    }


def save_state(monitor_dir: Path, run_id: str, state: dict[str, Any]) -> Path:
    monitor_dir = Path(monitor_dir)
    monitor_dir.mkdir(parents=True, exist_ok=True)
    path = state_path(monitor_dir, run_id)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


# --- historical duration distribution ------------------------------------

def receipt_duration(receipt: dict[str, Any]) -> Optional[float]:
    """Wall duration of a receipt; falls back to summed per-check durations."""
    started = parse_ts(receipt.get("started_at"))
    completed = parse_ts(receipt.get("completed_at"))
    if started and completed and completed >= started:
        return (completed - started).total_seconds()
    total = 0.0
    saw = False
    for check in receipt.get("checks") or []:
        dur = check.get("duration_seconds")
        if isinstance(dur, (int, float)):
            total += float(dur)
            saw = True
    return total if saw else None


def historical_distributions(receipts_dir: Path) -> dict[str, Any]:
    """Compute p50/p95 per profile and per check id from durable receipts.

    Corrupt receipts (e.g. the known ``chk-9ab5565c...`` shell-redirect damage)
    and foreign schemas are skipped and reported, never trusted.
    """
    receipts_dir = Path(receipts_dir)
    by_profile: dict[str, list[float]] = {}
    by_check: dict[str, list[float]] = {}
    all_values: list[float] = []
    seen = skipped = 0
    skipped_files: list[str] = []
    if receipts_dir.is_dir():
        for path in sorted(receipts_dir.glob("*.json")):
            seen += 1
            try:
                receipt = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                skipped += 1
                skipped_files.append(path.name)
                continue
            if not isinstance(receipt, dict) or receipt.get("schema") != "cosmos.check-receipt/1":
                skipped += 1
                skipped_files.append(path.name)
                continue
            dur = receipt_duration(receipt)
            if dur is None:
                skipped += 1
                skipped_files.append(path.name)
                continue
            profile = ((receipt.get("policy") or {}).get("profile")) or "unknown"
            by_profile.setdefault(str(profile), []).append(dur)
            all_values.append(dur)
            for check in receipt.get("checks") or []:
                cdur = check.get("duration_seconds")
                cid = check.get("id")
                if cid and isinstance(cdur, (int, float)):
                    by_check.setdefault(str(cid), []).append(float(cdur))
    return {
        "receipts_dir": str(receipts_dir),
        "receipts_seen": seen,
        "receipts_used": len(all_values),
        "receipts_skipped": skipped,
        "skipped_files": skipped_files,
        "all": _stats(all_values),
        "profiles": {k: _stats(v) for k, v in sorted(by_profile.items()) if _stats(v)},
        "checks": {k: _stats(v) for k, v in sorted(by_check.items()) if _stats(v)},
    }


def expected_thresholds(
    progress: dict[str, Any],
    history: dict[str, Any],
    policy: dict[str, Any],
) -> dict[str, Any]:
    """Expected p50/p95 for a run, best source first.

    precedence: runner-provided > profile history > check history > all
    receipts > policy fallback.
    """
    min_samples = int(policy.get("historical_min_samples", 5))

    def from_stats(stats: Optional[dict[str, Any]], source: str) -> Optional[dict[str, Any]]:
        if stats and int(stats.get("n", 0)) >= min_samples:
            return {
                "p50_s": stats["p50_s"],
                "p95_s": stats["p95_s"],
                "source": source,
                "samples": stats["n"],
            }
        return None

    runner_p95 = progress.get("expected_p95_s")
    if isinstance(runner_p95, (int, float)) and runner_p95 > 0:
        runner_p50 = progress.get("expected_p50_s")
        return {
            "p50_s": float(runner_p50) if isinstance(runner_p50, (int, float)) else None,
            "p95_s": float(runner_p95),
            "source": "runner",
            "samples": None,
        }

    profile = str(progress.get("profile") or "")
    if profile:
        hit = from_stats(history.get("profiles", {}).get(profile), f"receipts:profile:{profile}")
        if hit:
            return hit

    check = str(progress.get("check") or "")
    if check:
        hit = from_stats(history.get("checks", {}).get(check), f"receipts:check:{check}")
        if hit:
            return hit

    hit = from_stats(history.get("all"), "receipts:all")
    if hit:
        return hit

    return {
        "p50_s": float(policy.get("fallback_expected_p50_s")),
        "p95_s": float(policy.get("fallback_expected_p95_s")),
        "source": "policy-fallback",
        "samples": 0,
    }


# --- stall evaluation -----------------------------------------------------

def evaluate(
    progress: dict[str, Any],
    expected: dict[str, Any],
    policy: dict[str, Any],
    state: dict[str, Any],
    now: Optional[datetime] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Evaluate stall state for one run. Returns (evaluation, new_state).

    The stall ladder is ok -> soft -> hard with persistent ``since``
    timestamps; it de-escalates to ok only when the driving conditions have
    actually cleared (progress resumed and elapsed back inside budget).
    """
    now = now or _utc_now()
    started = parse_ts(progress.get("started_at"))
    last_progress = parse_ts(progress.get("last_progress_at")) or started
    elapsed = (now - started).total_seconds() if started else None
    if elapsed is None and isinstance(progress.get("elapsed_s"), (int, float)):
        elapsed = float(progress["elapsed_s"])
    no_progress = (now - last_progress).total_seconds() if last_progress else None

    p95 = expected.get("p95_s")
    soft_factor = float(policy.get("historical_p95_soft_factor", 1.05))
    overdue = (
        isinstance(p95, (int, float))
        and elapsed is not None
        and elapsed > float(p95) * soft_factor
    )

    soft_reasons: list[str] = []
    hard_reasons: list[str] = []
    if no_progress is not None and no_progress >= float(policy["hard_no_progress_s"]):
        hard_reasons.append("no-progress-hard")
    if (
        isinstance(p95, (int, float))
        and elapsed is not None
        and elapsed > float(p95) * float(policy["hard_elapsed_p95_factor"])
    ):
        hard_reasons.append("elapsed-hard-bound")
    if elapsed is not None and elapsed >= float(policy["hard_absolute_s"]):
        hard_reasons.append("absolute-hard-bound")
    if no_progress is not None and no_progress >= float(policy["soft_no_progress_s"]):
        soft_reasons.append("no-progress")
    if overdue:
        soft_reasons.append("historical-p95-overrun")

    terminal = str(progress.get("phase") or "").lower() in TERMINAL_PHASES
    if terminal:
        # A finished run is not a stalled run: budgets only apply to live work.
        level = "ok"
        reasons = ["run-terminal"]
    elif hard_reasons:
        level = "hard"
        reasons = hard_reasons + soft_reasons
    elif soft_reasons:
        level = "soft"
        reasons = soft_reasons
    else:
        level = "ok"
        reasons = []

    stall_prev = state.get("stall") or {"state": "ok", "since": None}
    prev_level = stall_prev.get("state") if stall_prev.get("state") in STALL_ORDER else "ok"
    transitions = list(state.get("transitions") or [])

    if level != prev_level:
        entry = {
            "from": prev_level,
            "to": level,
            "at": _iso(now),
            "reasons": list(reasons),
        }
        transitions.append(entry)
        transitions = transitions[-int(policy.get("max_transition_history", 50)):]
        if level == "ok":
            since = None
            state_since = None
        else:
            # ``since`` tracks the stall *episode* (first departure from ok and
            # it survives the soft -> hard escalation); ``state_since`` tracks
            # when the current ladder step began.
            previous_onset = stall_prev.get("since") if prev_level != "ok" else None
            since = previous_onset or _iso(now)
            state_since = _iso(now)
        stall_new = {"state": level, "since": since, "state_since": state_since}
    else:
        stall_new = {
            "state": level,
            "since": stall_prev.get("since") if level != "ok" else None,
            "state_since": stall_prev.get("state_since") if level != "ok" else None,
        }

    evaluation = {
        "schema": "cosmos.run-monitor-evaluation/1",
        "run_id": progress.get("run_id"),
        "observed_at": _iso(now),
        "objective": progress.get("objective"),
        "work_unit": progress.get("work_unit"),
        "phase": progress.get("phase"),
        "shard": progress.get("shard"),
        "check": progress.get("check"),
        "worktree": progress.get("worktree"),
        "pid": progress.get("pid"),
        "elapsed_s": round(elapsed, 3) if elapsed is not None else None,
        "no_progress_s": round(no_progress, 3) if no_progress is not None else None,
        "expected": expected,
        "over_p95": bool(overdue),
        "over_p95_by_s": (
            round(elapsed - float(p95), 3)
            if overdue and elapsed is not None and isinstance(p95, (int, float))
            else None
        ),
        "tests_discovered": progress.get("tests_discovered"),
        "tests_completed": progress.get("tests_completed"),
        "current_test": progress.get("current_test"),
        "failures_so_far": progress.get("failures_so_far"),
        "runner_stall": progress.get("stall"),
        "runner_next_action": progress.get("next_action"),
        "stall": dict(stall_new),
        "reasons": reasons,
        "terminal": terminal,
    }

    new_state = dict(state)
    new_state["schema"] = SCHEMA_STATE
    new_state["run_id"] = progress.get("run_id") or state.get("run_id")
    new_state["stall"] = stall_new
    new_state["transitions"] = transitions
    new_state["last_evaluation"] = evaluation
    if level == "ok" and prev_level != "ok":
        new_state["recovery_count"] = int(state.get("recovery_count") or 0) + 1
    return evaluation, new_state


# --- OS-level process diagnosis (read-only, Windows-first, stdlib only) ---

def _run(argv: list[str], timeout: float) -> Optional[str]:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def _snapshot_windows() -> tuple[bool, dict[int, dict[str, Any]], str]:
    """pid -> {ppid, name, cpu_s}. Falls PowerShell -> wmic -> tasklist."""
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if ps:
        script = (
            "Get-CimInstance Win32_Process | ForEach-Object { "
            "[pscustomobject]@{pid=[int]$_.ProcessId; ppid=[int]$_.ParentProcessId; "
            "name=[string]$_.Name; cpu_s=([double]$_.KernelModeTime+[double]$_.UserModeTime)/10000000} "
            "} | ConvertTo-Json -Compress"
        )
        out = _run([ps, "-NoProfile", "-NonInteractive", "-Command", script], timeout=30)
        if out and out.strip():
            try:
                data = json.loads(out)
            except ValueError:
                data = None
            if isinstance(data, dict):
                data = [data]
            if isinstance(data, list):
                table: dict[int, dict[str, Any]] = {}
                for row in data:
                    try:
                        table[int(row["pid"])] = {
                            "ppid": int(row.get("ppid") or 0),
                            "name": row.get("name") or "",
                            "cpu_s": float(row.get("cpu_s") or 0.0),
                        }
                    except (KeyError, TypeError, ValueError):
                        continue
                if table:
                    return True, table, "powershell"
    wmic = shutil.which("wmic")
    if wmic:
        out = _run([wmic, "process", "get", "ProcessId,ParentProcessId,Name", "/format:csv"], timeout=30)
        if out:
            table = {}
            try:
                for row in csv.DictReader(io.StringIO(out)):
                    try:
                        table[int(row.get("ProcessId"))] = {
                            "ppid": int(row.get("ParentProcessId") or 0),
                            "name": (row.get("Name") or "").strip(),
                            "cpu_s": None,
                        }
                    except (KeyError, TypeError, ValueError):
                        continue
            except (csv.Error, ValueError):
                table = {}
            if table:
                return True, table, "wmic"
    # In-process Toolhelp snapshot (tools/cosmos_proc): no tasklist process, so sampling never opens a console.
    rows = subprocess.process_table()
    if rows:
        table = {row["pid"]: {"ppid": row["ppid"], "name": row["name"], "cpu_s": None} for row in rows}
        return True, table, "toolhelp"
    return False, {}, "no-windows-sampler"


def _snapshot_posix() -> tuple[bool, dict[int, dict[str, Any]], str]:
    proc = Path("/proc")
    if proc.is_dir():
        table: dict[int, dict[str, Any]] = {}
        try:
            ticks = float(os.sysconf("SC_CLK_TCK"))
        except (ValueError, OSError, AttributeError):
            ticks = 100.0
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            try:
                rest = text[text.rindex(")") + 1:].split()
                pid = int(entry.name)
                ppid = int(rest[1])
                utime = float(rest[11])
                stime = float(rest[12])
            except (ValueError, IndexError):
                continue
            table[pid] = {"ppid": ppid, "name": text[text.index("(") + 1:text.rindex(")")], "cpu_s": (utime + stime) / ticks}
        if table:
            return True, table, "/proc"
    ps = shutil.which("ps")
    if ps:
        out = _run([ps, "-eo", "pid=,ppid=,time=,comm="], timeout=30)
        if out:
            table = {}
            for line in out.splitlines():
                parts = line.split(None, 3)
                if len(parts) < 4:
                    continue
                try:
                    pid, ppid = int(parts[0]), int(parts[1])
                except ValueError:
                    continue
                cpu = None
                try:
                    chunks = parts[2].split(":")
                    cpu = 0.0
                    for chunk in chunks:
                        cpu = cpu * 60 + float(chunk)
                except ValueError:
                    cpu = None
                table[pid] = {"ppid": ppid, "name": parts[3].strip(), "cpu_s": cpu}
            if table:
                return True, table, "ps"
    return False, {}, "no-posix-sampler"


def platform_snapshot() -> tuple[bool, dict[int, dict[str, Any]], str]:
    """One read-only OS process table sample. Never mutates any process."""
    if os.name == "nt":
        return _snapshot_windows()
    return _snapshot_posix()


def _descendants(table: dict[int, dict[str, Any]], pid: int) -> list[int]:
    children: dict[int, list[int]] = {}
    for child, info in table.items():
        ppid = info.get("ppid")
        if isinstance(ppid, int):
            children.setdefault(ppid, []).append(child)
    out: list[int] = []
    frontier = [pid]
    seen = {pid}
    while frontier:
        current = frontier.pop()
        for child in children.get(current, []):
            if child not in seen:
                seen.add(child)
                out.append(child)
                frontier.append(child)
    return out


def _cpu_sum(table: dict[int, dict[str, Any]], pids: Iterable[int]) -> Optional[float]:
    total = 0.0
    saw = False
    for pid in pids:
        cpu = table.get(pid, {}).get("cpu_s")
        if isinstance(cpu, (int, float)):
            total += float(cpu)
            saw = True
    return total if saw else None


def diagnose(
    pid: Any,
    policy: dict[str, Any],
    sample_s: Optional[float] = None,
    sleeper: Callable[[float], None] = time.sleep,
    snapshot: Callable[[], tuple[bool, dict[int, dict[str, Any]], str]] = platform_snapshot,
) -> dict[str, Any]:
    """Read-only process-tree diagnosis with a real CPU-delta sample.

    Fail-closed: when no sampler is available (or the sample is skipped) the
    health is ``unknown`` - never ``active``/``idle`` guessed from nothing.
    """
    window = float(policy.get("cpu_sample_s", 2.0)) if sample_s is None else float(sample_s)
    result: dict[str, Any] = {
        "schema": "cosmos.run-monitor-diagnosis/1",
        "collected_at": _iso(_utc_now()),
        "pid": pid,
        "sample_s": window,
        "available": False,
        "sampler": None,
        "reason": None,
        "alive": None,
        "name": None,
        "cpu_s": None,
        "cpu_delta_s": None,
        "cpu_percent": None,
        "cpu_active": None,
        "children": [],
        "descendant_cpu_delta_s": None,
        "health": "unknown",
    }
    try:
        pid_int: Optional[int] = int(pid) if pid is not None else None
    except (TypeError, ValueError):
        pid_int = None
    if pid_int is None or pid_int <= 0:
        result["reason"] = "no-valid-pid"
        return result

    try:
        ok, table1, sampler = snapshot()
    except Exception as exc:  # pragma: no cover - defensive fail-closed
        ok, table1, sampler = False, {}, f"snapshot-error:{type(exc).__name__}"
    if not ok or not table1:
        result["reason"] = sampler if not ok else "empty-process-table"
        result["sampler"] = sampler
        return result

    result["available"] = True
    result["sampler"] = sampler
    target1 = table1.get(pid_int)
    if target1 is None:
        result["alive"] = False
        result["health"] = "dead"
        result["reason"] = "pid-not-in-process-table"
        return result

    result["alive"] = True
    result["name"] = target1.get("name")
    result["cpu_s"] = target1.get("cpu_s")
    tree1 = [pid_int] + _descendants(table1, pid_int)
    children1 = [
        {"pid": p, "name": table1.get(p, {}).get("name"), "cpu_s": table1.get(p, {}).get("cpu_s")}
        for p in _descendants(table1, pid_int)
    ]
    result["children"] = children1
    cpu_before = _cpu_sum(table1, tree1)

    if window > 0:
        sleeper(window)
        try:
            ok2, table2, sampler2 = snapshot()
        except Exception as exc:  # pragma: no cover - defensive fail-closed
            ok2, table2, sampler2 = False, {}, f"snapshot-error:{type(exc).__name__}"
        if ok2 and table2 and pid_int in table2:
            cpu_after = _cpu_sum(table2, tree1)
            if cpu_before is not None and cpu_after is not None:
                delta = max(0.0, cpu_after - cpu_before)
                result["cpu_delta_s"] = round(delta, 4)
                if window > 0:
                    result["cpu_percent"] = round(100.0 * delta / window, 2)
                result["cpu_active"] = delta >= float(policy.get("cpu_active_threshold_s", 0.05))
                result["health"] = "active" if result["cpu_active"] else "idle"
                child_ids = [p for p in tree1 if p != pid_int]
                before_children = _cpu_sum(table1, child_ids)
                after_children = _cpu_sum(table2, child_ids)
                if before_children is not None and after_children is not None:
                    result["descendant_cpu_delta_s"] = round(max(0.0, after_children - before_children), 4)
            else:
                result["reason"] = "cpu-unavailable"
        elif ok2 and pid_int not in table2:
            result["alive"] = False
            result["health"] = "dead"
            result["reason"] = "pid-exited-during-sample"
    else:
        result["reason"] = "sample-skipped"
    return result


# --- surface + preserve ---------------------------------------------------

def append_alert(monitor_dir: Path, record: dict[str, Any]) -> Path:
    monitor_dir = Path(monitor_dir)
    monitor_dir.mkdir(parents=True, exist_ok=True)
    path = monitor_dir / "alerts.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    return path


def preserve_incident(
    monitor_dir: Path,
    run_id: str,
    payload: dict[str, Any],
    when: Optional[datetime] = None,
) -> Path:
    when = when or _utc_now()
    directory = Path(monitor_dir) / "incidents" / run_id
    directory.mkdir(parents=True, exist_ok=True)
    stamp = when.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    level = (payload.get("stall") or {}).get("state") or "event"
    path = directory / f"{stamp}-{level}.json"
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


# --- recommendation -------------------------------------------------------

def recommend(
    evaluation: dict[str, Any],
    diagnosis: Optional[dict[str, Any]],
    policy: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    """Map (stall state, reasons, OS diagnosis) to the policy next action."""
    level = (evaluation.get("stall") or {}).get("state", "ok")
    reasons = set(evaluation.get("reasons") or [])
    health = (diagnosis or {}).get("health") or "unknown"
    retry_budget = int(policy.get("bounded_retry_count", 1))
    hard_alert_count = int(state.get("hard_alert_count") or 0)

    action = ACTION_CONTINUE_MONITORING
    alternates: list[str] = []
    rationale = "inside every progress budget"

    if level == "soft":
        if "historical-p95-overrun" in reasons:
            action = ACTION_REPLAN_ROUTE
            alternates = [ACTION_CONTINUE_INDEPENDENT, ACTION_QUARANTINE_REPLACE]
            rationale = "elapsed materially exceeds the historical p95 for this profile"
        elif health == "dead":
            action = ACTION_BOUNDED_RETRY
            alternates = [ACTION_REPLAN_ROUTE]
            rationale = "progress stalled and the run process is gone - retry within budget"
        elif health == "active":
            action = ACTION_CONTINUE_INDEPENDENT
            alternates = [ACTION_REPLAN_ROUTE]
            rationale = "process alive and burning CPU; monitor keeps watching while work continues"
        else:  # idle or unknown => fail closed toward alternative verification
            action = ACTION_REPLAN_ROUTE
            alternates = [ACTION_CONTINUE_INDEPENDENT]
            rationale = (
                "process alive but not progressing"
                if health == "idle"
                else "diagnosis unavailable - fail-closed toward alternative verification"
            )
    elif level == "hard":
        if health == "dead":
            if hard_alert_count > retry_budget:
                action = ACTION_QUARANTINE_REPLACE
                alternates = [ACTION_BOUNDED_RETRY]
                rationale = "hard stall with a dead process and the bounded retry budget exhausted"
            else:
                action = ACTION_BOUNDED_RETRY
                alternates = [ACTION_QUARANTINE_REPLACE]
                rationale = "hard stall with a dead process - one bounded retry then the quarantine hook"
        elif health == "active":
            action = ACTION_REPLAN_ROUTE
            alternates = [ACTION_BOUNDED_RETRY, ACTION_QUARANTINE_REPLACE]
            rationale = "over the bounded hard duration despite a live, working process"
        elif health == "idle":
            action = ACTION_REPLAN_ROUTE
            alternates = [ACTION_QUARANTINE_REPLACE]
            rationale = "hard stall: process alive, CPU idle, no progress - the opaque-run pattern"
        else:
            action = ACTION_REPLAN_ROUTE
            alternates = [ACTION_BOUNDED_RETRY, ACTION_QUARANTINE_REPLACE]
            rationale = "hard stall with diagnosis unavailable - fail-closed"

    hooks: dict[str, Any] = {}
    if ACTION_QUARANTINE_REPLACE in [action, *alternates]:
        hooks["quarantine_replace"] = policy.get("quarantine_hook")
    if ACTION_REPLAN_ROUTE in [action, *alternates]:
        hooks["replan"] = policy.get("replan_hook")
    return {
        "action": action,
        "rationale": rationale,
        "alternates": alternates,
        "retry_budget": retry_budget,
        "policy_hooks": hooks,
    }


# --- one full monitor cycle ----------------------------------------------

def monitor_cycle(
    run_id: str,
    monitor_dir: Path,
    history: dict[str, Any],
    policy: dict[str, Any],
    now: Optional[datetime] = None,
    sample_s: Optional[float] = None,
    record: bool = True,
    diagnosis_factory: Optional[Callable[..., dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Detect -> diagnose -> surface -> preserve -> recommend, automatically."""
    now = now or _utc_now()
    monitor_dir = Path(monitor_dir)
    progress = load_progress(monitor_dir, run_id)
    if progress is None:
        return {
            "schema": "cosmos.run-monitor-status/1",
            "run_id": run_id,
            "status": "no-run",
            "observed_at": _iso(now),
            "progress_path": str(progress_path(monitor_dir, run_id)),
            "message": "no run: progress file absent",
        }

    state = load_state(monitor_dir, run_id)
    expected = expected_thresholds(progress, history, policy)
    evaluation, new_state = evaluate(progress, expected, policy, state, now=now)
    level = evaluation["stall"]["state"]

    diagnosis: Optional[dict[str, Any]] = None
    if level in ("soft", "hard"):
        factory = diagnosis_factory or diagnose
        diagnosis = factory(progress.get("pid"), policy, sample_s=sample_s)

    result: dict[str, Any] = {
        "schema": "cosmos.run-monitor-status/1",
        "run_id": run_id,
        "status": (
            str(progress.get("phase") or "terminal").lower()
            if evaluation.get("terminal")
            else ("ok" if level == "ok" else ("no-run" if level == "no-run" else level))
        ),
        "observed_at": _iso(now),
        "progress_path": str(progress_path(monitor_dir, run_id)),
        "evaluation": evaluation,
        "diagnosis": diagnosis,
        "history_used": {
            "receipts_dir": history.get("receipts_dir"),
            "receipts_used": history.get("receipts_used"),
            "receipts_skipped": history.get("receipts_skipped"),
        },
        "policy_digest": policy_digest(policy),
    }

    prev_level = (state.get("stall") or {}).get("state", "ok")
    transitioned = level != prev_level
    should_alert = False
    if level in ("soft", "hard") and record:
        last_alert = parse_ts(state.get("last_alert_at"))
        repeat = float(policy.get("alert_repeat_s", 600.0))
        if transitioned or state.get("alert_level") != level:
            should_alert = True
        elif last_alert is None or (now - last_alert).total_seconds() >= repeat:
            should_alert = True

    if should_alert:
        incident_path = preserve_incident(
            monitor_dir,
            run_id,
            {
                "schema": SCHEMA_INCIDENT,
                "run_id": run_id,
                "preserved_at": _iso(now),
                "policy_digest": policy_digest(policy),
                "stall": evaluation["stall"],
                "progress": progress,
                "evaluation": evaluation,
                "diagnosis": diagnosis,
                "history_used": result["history_used"],
            },
            when=now,
        )
        recommended = recommend(evaluation, diagnosis, policy, new_state)
        alert_record = {
            "schema": SCHEMA_ALERT,
            "alerted_at": _iso(now),
            "run_id": run_id,
            "level": level,
            "transitioned": transitioned,
            "stall": evaluation["stall"],
            "reasons": evaluation["reasons"],
            "elapsed_s": evaluation["elapsed_s"],
            "no_progress_s": evaluation["no_progress_s"],
            "expected": evaluation["expected"],
            "diagnosis": diagnosis,
            "recommended": recommended,
            "incident_path": str(incident_path),
        }
        append_alert(monitor_dir, alert_record)
        new_state["alert_level"] = level
        new_state["last_alert_at"] = _iso(now)
        if level == "hard":
            new_state["hard_alert_count"] = int(new_state.get("hard_alert_count") or 0) + 1
        new_state["incidents"] = (list(new_state.get("incidents") or []) + [str(incident_path)])[-20:]
        result["alert_path"] = str(monitor_dir / "alerts.jsonl")
        result["incident_path"] = str(incident_path)
    elif level in ("soft", "hard"):
        # still recommend, without re-alerting
        pass

    if level in ("soft", "hard"):
        result["recommended"] = recommend(evaluation, diagnosis, policy, new_state)
    else:
        result["recommended"] = recommend(evaluation, diagnosis, policy, new_state)

    save_state(monitor_dir, run_id, new_state)
    result["stall"] = new_state["stall"]
    return result


# --- rendering ------------------------------------------------------------

def render_human(result: dict[str, Any]) -> str:
    if result.get("status") == "no-run":
        return (
            f"NO-RUN {result.get('run_id')} | {result.get('message')} | "
            f"path={result.get('progress_path')} | observed={result.get('observed_at')}"
        )
    ev = result.get("evaluation") or {}
    stall = ev.get("stall") or {}
    expected = ev.get("expected") or {}
    lines = [
        (
            f"RUN {result.get('run_id')} | status={result.get('status')} | "
            f"phase={ev.get('phase')} shard={ev.get('shard')} check={ev.get('check')}"
        ),
        (
            f"  time elapsed={ev.get('elapsed_s')}s no_progress={ev.get('no_progress_s')}s | "
            f"expected p50={expected.get('p50_s')}s p95={expected.get('p95_s')}s "
            f"source={expected.get('source')} samples={expected.get('samples')} | "
            f"over_p95={ev.get('over_p95')}"
        ),
        (
            f"  progress tests={ev.get('tests_completed')}/{ev.get('tests_discovered')} "
            f"current={ev.get('current_test')} failures={ev.get('failures_so_far')} "
            f"worktree={ev.get('worktree')} pid={ev.get('pid')}"
        ),
        f"  stall state={stall.get('state')} since={stall.get('since')} "
        f"state_since={stall.get('state_since')} reasons={','.join(ev.get('reasons') or []) or '-'}",
    ]
    diag = result.get("diagnosis")
    if diag:
        lines.append(
            f"  diagnosis sampler={diag.get('sampler')} alive={diag.get('alive')} "
            f"health={diag.get('health')} cpu_delta={diag.get('cpu_delta_s')}s "
            f"cpu_percent={diag.get('cpu_percent')} children={len(diag.get('children') or [])} "
            f"reason={diag.get('reason')}"
        )
    else:
        lines.append("  diagnosis not-required (stall ok)")
    rec = result.get("recommended") or {}
    lines.append(
        f"  action={rec.get('action')} | {rec.get('rationale')} | "
        f"alternates={','.join(rec.get('alternates') or []) or '-'}"
    )
    if result.get("incident_path"):
        lines.append(f"  evidence incident={result.get('incident_path')}")
    if result.get("alert_path"):
        lines.append(f"  evidence alerts={result.get('alert_path')}")
    return "\n".join(lines)


def render_history(history: dict[str, Any]) -> str:
    lines = [
        f"RECEIPTS dir={history.get('receipts_dir')} seen={history.get('receipts_seen')} "
        f"used={history.get('receipts_used')} skipped={history.get('receipts_skipped')}"
    ]
    if history.get("skipped_files"):
        lines.append("  skipped: " + ", ".join(history["skipped_files"]))
    all_stats = history.get("all")
    if all_stats:
        lines.append(
            f"  ALL   n={all_stats['n']} min={all_stats['min_s']}s p50={all_stats['p50_s']}s "
            f"p95={all_stats['p95_s']}s max={all_stats['max_s']}s"
        )
    for profile, stats in (history.get("profiles") or {}).items():
        lines.append(
            f"  {profile:<10} n={stats['n']} min={stats['min_s']}s p50={stats['p50_s']}s "
            f"p95={stats['p95_s']}s max={stats['max_s']}s"
        )
    for check, stats in (history.get("checks") or {}).items():
        lines.append(
            f"  check:{check} n={stats['n']} p50={stats['p50_s']}s p95={stats['p95_s']}s"
        )
    return "\n".join(lines)


# --- CLI ------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cosmos_run_monitor",
        description="Live run monitor: expected-vs-actual duration, progress budgets, "
        "automatic stall diagnosis/surfacing/evidence (LC1.16).",
    )
    parser.add_argument("--monitor-dir", default=str(DEFAULT_MONITOR_DIR))
    parser.add_argument("--receipts-dir", default=str(DEFAULT_RECEIPTS_DIR))
    parser.add_argument("--policy", default=None, help="JSON policy override")
    parser.add_argument("--json", action="store_true", help="structured JSON output")
    sub = parser.add_subparsers(dest="command", required=True)

    p_watch = sub.add_parser("watch", help="watch a run and respond automatically")
    p_watch.add_argument("run_id")
    p_watch.add_argument("--interval", type=float, default=None)
    p_watch.add_argument("--count", type=int, default=0, help="0 = until terminal/interrupt")
    p_watch.add_argument("--sample", type=float, default=None, help="CPU sample seconds (0 = skip)")

    p_status = sub.add_parser("status", help="one evaluation cycle (all runs if no id)")
    p_status.add_argument("run_id", nargs="?", default=None)
    p_status.add_argument("--sample", type=float, default=None, help="CPU sample seconds (0 = skip)")

    sub.add_parser("history", help="historical duration distribution from receipts")
    return parser


def cmd_history(args: argparse.Namespace) -> int:
    history = historical_distributions(Path(args.receipts_dir))
    if args.json:
        print(json.dumps(history, indent=2, sort_keys=True))
    else:
        print(render_history(history))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    monitor_dir = Path(args.monitor_dir)
    policy = load_policy(args.policy)
    history = historical_distributions(Path(args.receipts_dir))
    run_ids = [args.run_id] if args.run_id else list_run_ids(monitor_dir)
    if not run_ids:
        payload = {
            "schema": "cosmos.run-monitor-status/1",
            "status": "no-run",
            "observed_at": _iso(_utc_now()),
            "monitor_dir": str(monitor_dir),
            "message": "no run: no progress files found",
        }
        print(json.dumps(payload, indent=2, sort_keys=True) if args.json else render_human(payload))
        return 0
    results = [
        monitor_cycle(
            run_id,
            monitor_dir,
            history,
            policy,
            sample_s=args.sample,
            record=True,
        )
        for run_id in run_ids
    ]
    if args.json:
        print(json.dumps(results if len(results) > 1 else results[0], indent=2, sort_keys=True))
    else:
        print("\n".join(render_human(r) for r in results))
    if any((r.get("evaluation") or {}).get("stall", {}).get("state") == "hard" for r in results):
        return 1
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    monitor_dir = Path(args.monitor_dir)
    policy = load_policy(args.policy)
    history = historical_distributions(Path(args.receipts_dir))
    interval = float(args.interval if args.interval is not None else policy.get("poll_interval_s", 5.0))
    iterations = 0
    last: dict[str, Any] = {}
    try:
        while True:
            last = monitor_cycle(
                args.run_id,
                monitor_dir,
                history,
                policy,
                sample_s=args.sample,
                record=True,
            )
            print(json.dumps(last, sort_keys=True) if args.json else render_human(last), flush=True)
            iterations += 1
            ev = last.get("evaluation") or {}
            if ev.get("terminal"):
                break
            if args.count and iterations >= args.count:
                break
            if interval > 0:
                time.sleep(interval)
    except KeyboardInterrupt:
        pass
    if last.get("status") == "no-run":
        return 0
    if (last.get("evaluation") or {}).get("stall", {}).get("state") == "hard":
        return 1
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "history":
            return cmd_history(args)
        if args.command == "status":
            return cmd_status(args)
        if args.command == "watch":
            return cmd_watch(args)
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover - fail loudly, code 2
        print(f"cosmos_run_monitor: internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
