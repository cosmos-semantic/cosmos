"""Cosmos filesystem-watcher daemon supervisor (LC1.23, DEC-2026-0927-01).

The AC-019 watcher (``tools/cosmos_fs_watcher.py run_daemon()``) existed only
as an opt-in process nobody installed or supervised — dormant, and therefore
not "completed automatic functionality". This module makes it an installed,
supervised service with honest lifecycle state and proactive health.

Install contract (Windows-first, user level — no admin rights):

    install   preflight (repo + graph + watchdog) → render the OS plan →
              write ``<root>/.cosmos/watcher/install.json`` → execute the plan
              through an injectable *runner* (default: subprocess.run).
              Windows plan = a user-level ``schtasks`` ONLOGON task named
              ``CosmosWatcher-<repo>-<hash8>`` whose action is a DIRECT
              ``pythonw.exe cosmos_daemon_supervisor.py supervise --root <root>``
              invocation (W3.04: never a ``.cmd`` wrapper — that produced a
              cmd.exe console at every logon; ``pythonw.exe`` is the
              GUI-subsystem build of the same interpreter and has no console).
              ``--dry-run`` renders and records the plan without executing it
              (``os_install: planned-not-executed``).
    supervise internal restart loop: spawns the watcher, heartbeats
              ``supervisor.json`` every tick, restarts a dead watcher with
              bounded exponential backoff, honours ``stop.request``, and
              stops the child GRACEFULLY (watcher stop file first, then
              terminate/kill only as a last resort).
    start     spawn a detached ``supervise`` process (no schtasks needed).
    stop      write ``stop.request``, wait for the supervisor to exit, then
              force-terminate only if it refuses.
    restart   stop + start.
    status    honest state machine (below), never "completed" while dormant.
    health    the proactive probe S2's run-monitor (or CI) can poll; also
              runs environment-drift detection and alert sync (LC1.23 #4).
    alerts    read the durable environment-change alert record.

State files, all under ``<root>/.cosmos/watcher/`` (the watcher's own health
namespace; ``.cosmos/run-monitor`` belongs to the run-monitor and is never
written here):

    install.json      install contract: paths, task name, plan, os_install
                      mode, harness fingerprint recorded at install time
    supervisor.json   supervisor heartbeat: pid, child pid, ts, restarts
    heartbeat.json    watcher heartbeat: pid, ts, ticks (written by the watcher)
    baseline.json     harness-environment baseline the drift detector
                      compares against (rewritten on each fresh supervise
                      start; the watcher writes one for unsupervised runs)
    alerts.jsonl      DURABLE environment-change alert record (append-only,
                      OPENED/RESOLVED pairs for each drift kind + the
                      restart-budget-exhausted state)
    crash-loop.json   marker: the supervisor exhausted its restart budget
                      (absent = no crash loop); removed automatically once a
                      fresh watcher heartbeat proves recovery
    stop.request      stop signal file (supervisor)
    watcher-stop.request  stop signal file (watcher, supervisor-written)
    supervisor.log    supervised process output (append)

Honest lifecycle states (``status``/``health`` → ``report["state"]``, the
only four values the health probe ever reports; the granular pre-overlay
value is preserved in ``report["substate"]``):

    running       0  watcher heartbeat fresh — automatic capture is live
                    (substates: running-healthy, running-unsupervised)
    degraded      1  something is wrong while the service is engaged:
                    supervisor alive but watcher heartbeat stale/absent
                    (running-degraded), environment drift detected while
                    installed/running, or the restart budget was exhausted
    stopped       1  installed (real OS install), nothing running —
                    automatic capture is INACTIVE (never "completed");
                    substate: installed-not-running
    not-installed 2  no install contract (or a dry-run-only plan) — the
                    watcher is opt-in and dormant; a fully supported honest
                    state that reports so and prints the install command;
                    substate: not-installed | installed-dry-run-not-active

Environment-change detection (LC1.23 #4): ``detect_drift()`` reports
``root-moved`` (install contract root/watched paths no longer exist),
``graph-missing``, ``permissions-lost`` (cannot write the watcher state dir
or append-open graph.json) and ``harness-change`` (a harness-facing config
file — AGENTS.md, CLAUDE.md, cosmos.environment.json, .claude/settings.json —
changed, appeared or vanished relative to the baseline). While the service
is engaged (installed or running) any drift transitions health to
``degraded`` and opens a durable alert in ``alerts.jsonl``; the alert
RESOLVES when the condition clears. The watcher re-checks on every heartbeat
and the supervisor re-checks every few ticks, so drift is detected
automatically, not only on demand. Env-var drift (CLAUDECODE/TERM_PROGRAM)
is recorded in the baseline and reported informationally in
``report["harness"]["env_match"]`` but never triggers degraded on its own —
the probe can legitimately run in a different terminal/session than the
logon-started task, and false "degraded forever" alarms are worse than
silence; harness *configuration* files are the durable harness signal.

A dry-run install, a written plan, or an existing config file is never
reported as an active service.
"""
from __future__ import annotations

import argparse
import calendar
import ctypes
import hashlib
import json
import os
import shlex
import shutil
import signal
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import cosmos_background as bg  # noqa: E402
from tools import cosmos_proc as subprocess  # noqa: E402 - after the path bootstrap

SCHEMA_INSTALL = "cosmos.watcher-install/1"
SCHEMA_SUPERVISOR = "cosmos.watcher-supervisor/1"
SCHEMA_HEARTBEAT = "cosmos.watcher-heartbeat/1"
SCHEMA_HEALTH = "cosmos.watcher-health/1"
SCHEMA_ALERT = "cosmos.watcher-alert/1"
SCHEMA_BASELINE = "cosmos.watcher-baseline/1"
SCHEMA_CRASH_LOOP = "cosmos.watcher-crash-loop/1"

WATCHER_DIR = Path(".cosmos") / "watcher"
INSTALL_FILE = "install.json"
SUPERVISOR_FILE = "supervisor.json"
HEARTBEAT_FILE = "heartbeat.json"
STOP_FILE = "stop.request"
WATCHER_STOP_FILE = "watcher-stop.request"
LOG_FILE = "supervisor.log"
ALERTS_FILE = "alerts.jsonl"
BASELINE_FILE = "baseline.json"
CRASH_LOOP_FILE = "crash-loop.json"

DEFAULT_DEBOUNCE_MS = 1500
DEFAULT_HEARTBEAT_INTERVAL = 5.0
SUPERVISOR_TICK_S = 1.0
FRESH_WINDOW_S = 15.0
MAX_RESTARTS = 20
RESTART_BACKOFF_S = 2.0
# W3.04: bounded retry window for the atomic heartbeat publish. Measured on the
# operator's host: 167/200 os.replace calls were refused while a concurrent
# reader held the destination, so a single attempt is not a real attempt.
#
# Bounded well under the 15 s freshness window for the same reason as the
# watcher: blocking past it turns a slow publish into a false "degraded". The
# supervisor tick is 1 s and `_write_json_or_skip` already defers a locked tick
# to the next one, so a short window loses nothing.
_PUBLISH_ATTEMPTS = 4
_PUBLISH_BACKOFF_S = 0.05  # ~0.30s between attempts
RESTART_BACKOFF_MAX_S = 10.0
DRIFT_CHECK_PERIOD_S = 5.0

# The four (and only four) health-probe states (LC1.23 required outcome #3).
STATE_RUNNING = "running"
STATE_STOPPED = "stopped"
STATE_NOT_INSTALLED = "not-installed"
STATE_DEGRADED = "degraded"
STATE_VALUES = (STATE_RUNNING, STATE_STOPPED, STATE_NOT_INSTALLED, STATE_DEGRADED)

# Granular substate -> honest state.
_STATE_OF_SUBSTATE: dict[str, str] = {
    "running-healthy": STATE_RUNNING,
    "running-unsupervised": STATE_RUNNING,
    # W3.04 Option A: a watcher that is publishing `state: "starting"` is alive
    # but NOT running — preflight/observer initialization is still in flight,
    # so capture is not operational. It must never map to STATE_RUNNING.
    "running-starting": STATE_DEGRADED,
    "running-degraded": STATE_DEGRADED,
    "installed-not-running": STATE_STOPPED,
    "installed-dry-run-not-active": STATE_NOT_INSTALLED,
    "not-installed": STATE_NOT_INSTALLED,
}
# Drift kinds and their durable alert records (alerts.jsonl).
DRIFT_ROOT_MOVED = "root-moved"
DRIFT_GRAPH_MISSING = "graph-missing"
DRIFT_PERMISSIONS = "permissions-lost"
DRIFT_HARNESS = "harness-change"
DRIFT_KINDS = (DRIFT_ROOT_MOVED, DRIFT_GRAPH_MISSING, DRIFT_PERMISSIONS, DRIFT_HARNESS)
ALERT_RESTART_BUDGET = "restart-budget-exhausted"
# W3.04: an ALIVE-but-wedged watcher is a distinct condition from a crash loop
# (the process never exits, so the restart-budget alert never fires). It needs
# its own kind or the durable record is silently refused by append_alert's
# ALERT_KINDS gate.
ALERT_WATCHER_WEDGED = "watcher-wedged"
# P0-03 (DEC-2026-1006-01 K.4): durable ATTRIBUTION kinds for heartbeat publish
# failures, capture/publication failures, capture-path git subprocess correlation
# and child spawn/exit identity. These kinds are written ONLY with
# event="OBSERVED" (see append_observed) -- never OPENED/RESOLVED -- so
# open_alert_kinds() and everything derived from it (state, substate,
# alerts_open, the drift RESOLVED loop, the uninstall close-loop) is
# byte-identical with or without these rows present. They make a failure
# attributable (timestamp, PID, stage, error, fs/git correlation); they never
# classify it and never claim a cause.
ALERT_HEARTBEAT_PUBLISH_FAILED = "heartbeat-publish-failed"
ALERT_SUPERVISOR_PUBLISH_FAILED = "supervisor-publish-failed"
ALERT_CAPTURE_PUBLISH_FAILED = "capture-publish-failed"
ALERT_GIT_SUBPROCESS = "git-subprocess"
ALERT_CHILD_LIFECYCLE = "child-lifecycle"
ALERT_KINDS = (*DRIFT_KINDS, ALERT_RESTART_BUDGET, ALERT_WATCHER_WEDGED,
               ALERT_HEARTBEAT_PUBLISH_FAILED, ALERT_SUPERVISOR_PUBLISH_FAILED,
               ALERT_CAPTURE_PUBLISH_FAILED, ALERT_GIT_SUBPROCESS,
               ALERT_CHILD_LIFECYCLE)

# Harness-facing configuration files whose change constitutes a harness change.
HARNESS_FILE_CANDIDATES = (
    "AGENTS.md",
    "CLAUDE.md",
    "cosmos.environment.json",
    ".claude/settings.json",
)
# Env vars recorded in the baseline for transparency (never a drift trigger).
HARNESS_ENV_KEYS = ("CLAUDECODE", "TERM_PROGRAM")

Runner = Callable[..., Any]

EX_HEALTHY = 0
EX_NOT_RUNNING = 1
EX_NOT_INSTALLED = 2
EX_ERROR = 3

# Honest state -> probe exit code. running=0; anything not healthy=1;
# not-installed is its own supported outcome, not a failure disguised as one.
_EXIT_OF_STATE: dict[str, int] = {
    STATE_RUNNING: EX_HEALTHY,
    STATE_DEGRADED: EX_NOT_RUNNING,
    STATE_STOPPED: EX_NOT_RUNNING,
    STATE_NOT_INSTALLED: EX_NOT_INSTALLED,
}

_THIS_FILE = Path(__file__).resolve()
_TOOLS_DIR = _THIS_FILE.parent
_WATCHER_SCRIPT = _TOOLS_DIR / "cosmos_fs_watcher.py"


# ---------------------------------------------------------------------------
# paths / io helpers
# ---------------------------------------------------------------------------
def watcher_dir(root: str | os.PathLike[str] | None) -> Path:
    return Path(_resolve_root(root)) / WATCHER_DIR


def _resolve_root(root: str | os.PathLike[str] | None) -> Path:
    if root is None:
        root = os.environ.get("COSMOS_ROOT") or os.getcwd()
    path = Path(root).resolve()
    # accept a subdirectory of the repo, like the retrieval index does
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return candidate
    return path


# Windows ``os.replace`` is atomic for the *writer*, but not for a concurrent
# *reader*: MoveFileEx may delete the destination before renaming over it, so
# the path is momentarily absent (or locked) even while the writer publishes
# continuously. Measured on this host with one writer and four readers over
# 36896 reads: 19 returned None -- 15 FileNotFoundError, 1 PermissionError and
# 3 transient parse failures, i.e. 0.05% of reads of a file that never stopped
# existing for any practical purpose.
#
# A single-shot read therefore cannot distinguish "there is no record" from "I
# looked during the swap", and :func:`health` turns that guess into a claim:
# "supervisor is alive but the watcher heartbeat is missing -- the watcher
# process is down or wedged". That is a false accusation of a healthy daemon,
# made worse by load (the collision window widens when four CI shards compete),
# and it is exactly the fail-wrong the honest state machine exists to prevent.
#
# Confirm absence across a short window before reporting it. A record that is
# really absent still reads as None -- no threshold, grace or freshness value
# changes; only a swap in flight is absorbed.
_READ_CONFIRM_WINDOW_S = 0.05
_READ_CONFIRM_BACKOFF_S = 0.005


def _read_json(path: Path) -> dict[str, Any] | None:
    """Read a small JSON record, never reporting a mid-swap read as absence."""
    deadline = time.monotonic() + _READ_CONFIRM_WINDOW_S
    while True:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            data = None
            transient = True
        else:
            transient = False
        if isinstance(data, dict):
            return data
        if not transient or time.monotonic() >= deadline:
            # A parsed non-object is a real, durable answer: never retried.
            return None
        time.sleep(_READ_CONFIRM_BACKOFF_S)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Publish ``payload`` to ``path`` atomically, tolerating a Windows lock.

    ``os.replace`` is the right primitive, but on Windows it fails with
    ``PermissionError`` whenever ANY other handle holds the destination without
    ``FILE_SHARE_DELETE`` — an indexer, a virus scanner, or any concurrent
    reader of ``supervisor.json``. Measured on this host: under a reader that
    merely opens and closes the file in a loop, 167 of 200 replaces were
    refused. That collision used to kill the whole supervisor loop, and a stale
    heartbeat is indistinguishable from a dead watcher.

    Three changes, together:

    * the staging file is unique per write, so two writers can never fight over
      the same ``.tmp``;
    * the replace is retried across a bounded window (~3 s), which clears a
      momentary holder;
    * :func:`_write_json_or_skip` is what the heartbeat loops use: a persistent
      holder defers the write to the next tick instead of killing the daemon.
      The write stays atomic whenever it succeeds — a partial heartbeat is
      worse than a late one.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    last: OSError | None = None
    try:
        for attempt in range(_PUBLISH_ATTEMPTS):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:
                last = exc
                if attempt == _PUBLISH_ATTEMPTS - 1:
                    break
                time.sleep(_PUBLISH_BACKOFF_S * (attempt + 1))
        raise last if last is not None else OSError(f"could not publish {path}")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _write_json_or_skip(path: Path, payload: dict[str, Any],
                        on_error: Callable[[OSError], None] | None = None) -> bool:
    """Best-effort publish for a heartbeat loop. Never raises.

    Returns True when the file was published. A False return means the payload
    was dropped, not that the daemon is broken: the caller keeps running and the
    next tick re-publishes. Used by the supervisor/watchers so an unattended
    daemon cannot be killed by a file lock it does not own.

    P0-03: ``on_error``, when provided, receives the caught OSError before
    False is returned, so a caller can make the dropped tick durably
    attributable with the genuine error class and message. The callback's own
    failure is swallowed and can never affect publication behaviour; callers
    that pass nothing get the exact pre-P0-03 contract.
    """
    try:
        _write_json(path, payload)
        return True
    except OSError as exc:
        if on_error is not None:
            try:
                on_error(exc)
            except Exception:  # noqa: BLE001 - callback cannot affect publish
                pass
        return False


def _utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _age_seconds(stamp: str | None) -> float | None:
    if not stamp:
        return None
    try:
        then = calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, OverflowError):
        return None
    return max(0.0, time.time() - then)


def pid_alive(pid: Any) -> bool:
    """Cross-platform liveness. Never uses os.kill(pid, 0) on Windows
    (there it unconditionally terminates the process)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def task_name_for(root: Path) -> str:
    digest = hashlib.sha1(str(root).encode("utf-8")).hexdigest()[:8]
    safe = "".join(ch for ch in root.name if ch.isalnum() or ch in "-_") or "repo"
    return f"CosmosWatcher-{safe}-{digest}"


# ---------------------------------------------------------------------------
# harness baseline + environment-drift detection (LC1.23 required #4)
# ---------------------------------------------------------------------------
def harness_files_fingerprint(root: str | os.PathLike[str]) -> dict[str, str | None]:
    """Content hash (or None when absent) for each harness-facing config file."""
    base = Path(root)
    out: dict[str, str | None] = {}
    for rel in HARNESS_FILE_CANDIDATES:
        path = base / rel
        try:
            if path.is_file():
                out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
            else:
                out[rel] = None
        except OSError:
            out[rel] = None
    return out


def harness_env_snapshot() -> dict[str, str | None]:
    """Env-var snapshot for transparency only (never a drift trigger)."""
    return {key: os.environ.get(key) for key in HARNESS_ENV_KEYS}


def _record_firing(
    root_path: Path,
    *,
    result: str,
    source: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """Append one G3 auto-trigger firing record (best-effort, never raises).

    Writes ``.cosmos/triggers/continuous-daemon.jsonl`` through the shared
    ``record_trigger`` writer (LC1.33 LP3 handoff to C5b). Best-effort by
    contract: a record that cannot be appended must never break the caller,
    so every failure — including the lazy import — is swallowed.
    """
    try:
        from tools.cosmos_session_start import record_trigger

        record_trigger(
            Path(root_path),
            "continuous-daemon",
            "daemon:supervisor-heartbeat",
            result,
            source=source,
            detail=detail,
        )
    except Exception:  # noqa: BLE001 - firing records are best-effort by contract
        pass


def write_baseline(root: str | os.PathLike[str], *, source: str) -> dict[str, Any]:
    """(Re)record the harness baseline. Called at install and at every fresh
    supervise start — a deliberate restart is the documented remediation that
    re-baselines the environment."""
    root_path = _resolve_root(root)
    payload: dict[str, Any] = {
        "schema": SCHEMA_BASELINE,
        "root": str(root_path),
        "source": source,
        "recorded_at": _utcnow(),
        "files": harness_files_fingerprint(root_path),
        "env": harness_env_snapshot(),
    }
    _write_json(watcher_dir(root_path) / BASELINE_FILE, payload)
    # G3 firing record (LC1.33 LP3 handoff → C5b): one machine-matched line
    # per real baseline write — i.e. per install / supervise start.
    _record_firing(
        root_path,
        result="daemon-running",
        source="tools/cosmos_daemon_supervisor.py write_baseline",
        detail={"pid": os.getpid(), "baseline_source": source},
    )
    return payload


def ensure_baseline(root: str | os.PathLike[str], *, source: str) -> dict[str, Any]:
    """Write a baseline only if none exists (never masks live drift)."""
    root_path = _resolve_root(root)
    existing = _read_json(watcher_dir(root_path) / BASELINE_FILE)
    if existing and isinstance(existing.get("files"), dict):
        return existing
    return write_baseline(root_path, source=source)


def effective_baseline(
    root_path: Path, config: dict[str, Any] | None
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
    """Baseline in force: baseline.json (fresh) else install-time fingerprint."""
    baseline = _read_json(watcher_dir(root_path) / BASELINE_FILE)
    if baseline and isinstance(baseline.get("files"), dict):
        return "baseline", baseline.get("files"), baseline.get("env")
    fp = (config or {}).get("harness_fingerprint")
    if isinstance(fp, dict) and isinstance(fp.get("files"), dict):
        return "install", fp.get("files"), fp.get("env")
    return "none", None, None


def _read_alerts(root: str | os.PathLike[str], *, limit: int = 2000) -> list[dict[str, Any]]:
    path = watcher_dir(root) / ALERTS_FILE
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except (OSError, UnicodeDecodeError):
        return []
    records: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def open_alert_kinds(root: str | os.PathLike[str]) -> set[str]:
    """Kinds with an OPENED record and no later RESOLVED record."""
    opened: set[str] = set()
    for rec in _read_alerts(root):
        kind = rec.get("kind")
        if not kind:
            continue
        if rec.get("event") == "OPENED":
            opened.add(kind)
        elif rec.get("event") == "RESOLVED":
            opened.discard(kind)
    return opened


def append_alert(
    root: str | os.PathLike[str],
    *,
    event: str,
    kind: str,
    detail: str,
    source: str,
    state_from: str | None = None,
    state_to: str | None = None,
    evidence: Any = None,
) -> dict[str, Any] | None:
    """Append one durable alert record to <root>/.cosmos/watcher/alerts.jsonl.

    Append-only JSONL: the record IS the durable evidence of the health
    transition (state_from/state_to), so it survives state-file rewrites.
    """
    if kind not in ALERT_KINDS:
        return None
    root_path = _resolve_root(root)
    wdir = watcher_dir(root_path)
    rec: dict[str, Any] = {
        "schema": SCHEMA_ALERT,
        "event": event,
        "kind": kind,
        "ts": _utcnow(),
        "root": str(root_path),
        "source": source,
        "state_from": state_from,
        "state_to": state_to,
        "detail": detail,
    }
    if evidence is not None:
        rec["evidence"] = evidence
    try:
        wdir.mkdir(parents=True, exist_ok=True)
        with open(wdir / ALERTS_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n")
    except OSError as exc:  # never crash the probe/loop over alert I/O
        print(f"[cosmos-supervisor] alert write failed: {exc}", file=sys.stderr)
        return None
    return rec


def append_observed(
    root: str | os.PathLike[str],
    *,
    kind: str,
    stage: str,
    detail: str,
    source: str,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Append one durable P0-03 OBSERVED attribution record (K.4).

    Attribution, not speculation: the record carries the contract fields --
    UTC timestamp (via append_alert), producer PID, stage, concrete error
    class and message, and the relevant fs/git correlation data where it is
    cheaply available -- and nothing causal. Temporal adjacency is reported
    as correlation (``claim: "correlation-only"``), never as cause.

    ``event="OBSERVED"`` is deliberate and load-bearing:
    :func:`open_alert_kinds` counts only OPENED/RESOLVED, so an OBSERVED row
    can never open, close or perturb a health classification -- the P0-03
    behavioural non-interference requirement holds by construction.

    Telemetry must never break the producer: any failure here is printed to
    stderr and returns ``None``; nothing raises.
    """
    try:
        payload: dict[str, Any] = {
            # Durable correlation/event ID linking related rows: producer pid
            # + wall-clock nanoseconds is unique per row on this host.
            "event_uid": f"{os.getpid()}-{time.time_ns()}",
            "producer_pid": os.getpid(),
            "stage": str(stage),
        }
        if evidence:
            payload.update(evidence)
        return append_alert(
            root,
            event="OBSERVED",
            kind=kind,
            detail=detail,
            source=source,
            evidence=payload,
        )
    except Exception as exc:  # noqa: BLE001 - telemetry never propagates
        print(f"[cosmos-supervisor] observed record write failed: {exc}", file=sys.stderr)
        return None


# Git outcomes that terminate an observed operation (a row with outcome=in-flight
# is the START row; any row whose outcome is one of these is its terminal).
_GIT_TERMINAL_OUTCOMES = ("ok", "nonzero-exit", "timeout", "spawn-failed", "error")


def wedge_git_correlation(
    root: str | os.PathLike[str],
    child_pid: Any,
) -> dict[str, Any] | None:
    """P0-03 (K.4): durable, read-only git correlation for WEDGE evidence.

    The supervisor is a DIFFERENT process from the watcher, so it cannot see
    the watcher's in-memory operation registry.  It can only read the durable
    observations in ``.cosmos/watcher/alerts.jsonl`` through the existing
    ``_read_alerts`` path.

    Selection rule (honest overlap only):
      * consider only event == "OBSERVED", kind == git-subprocess rows;
      * rows must carry a valid ``operation_id`` in evidence;
      * ``evidence.producer_pid`` must match the current ``child_pid``;
      * an operation is *unmatched* when a START row (stage=git-start,
        outcome=in-flight) exists for its operation_id but NO terminal row
        (outcome in _GIT_TERMINAL_OUTCOMES) exists for the same id;
      * if more than one unmatched operation matches the current child, the
        one with the most recent durable START row wins (deterministic, by the
        row's file order which is append-only).

    Returns sanitized correlation evidence -- never raw argv, tokens, env, or
    file contents.  ``claim`` is always "correlation-only": temporal overlap
    between a watcher-visible in-flight git operation and the wedge is
    recorded as correlation, never as cause.  Returns ``None`` when no
    unmatched current-child operation exists.
    """
    try:
        starts: dict[str, dict[str, Any]] = {}
        terminals: set[str] = set()
        for rec in _read_alerts(root):
            if rec.get("event") != "OBSERVED":
                continue
            if rec.get("kind") != ALERT_GIT_SUBPROCESS:
                continue
            ev = rec.get("evidence") or {}
            op_id = ev.get("operation_id")
            if not op_id:
                continue
            if str(ev.get("producer_pid")) != str(child_pid):
                continue
            outcome = ev.get("outcome")
            if outcome == "in-flight" or ev.get("stage") == "git-start":
                starts[op_id] = ev  # later rows overwrite: keeps the most recent
            elif outcome in _GIT_TERMINAL_OUTCOMES:
                terminals.add(op_id)
        # Unmatched: has a START row and no terminal row.
        unmatched = [ev for op_id, ev in starts.items() if op_id not in terminals]
        if not unmatched:
            return None
        # Deterministic: the LAST start row in durable file order wins.
        ev = unmatched[-1]
        return {
            "operation_id": ev.get("operation_id"),
            "command_class": ev.get("command_class"),
            "purpose": ev.get("purpose"),
            "started_at": ev.get("started_at"),
            "status": "in-flight",
            "producer_pid": ev.get("producer_pid"),
            "fs_context": ev.get("fs_context"),
            "correlation_id": ev.get("correlation_id"),
            "claim": "correlation-only",
        }
    except Exception:  # noqa: BLE001 - correlation is best-effort by design
        return None


def _state_write_probe(directory: Path) -> str | None:
    """Try to create+remove a probe file; return the error text or None."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".perm-probe-{os.getpid()}-{time.time_ns()}"
        probe.write_text("probe\n", encoding="utf-8")
        probe.unlink()
        return None
    except OSError as exc:
        return f"{type(exc).__name__}: {exc}"


def _graph_write_probe(graph: Path) -> str | None:
    """Append-open the graph (writes zero bytes) to prove write permission."""
    try:
        with open(graph, "a", encoding="utf-8"):
            pass
        return None
    except OSError as exc:
        return f"{type(exc).__name__}: {exc}"


def _same_path(a: str, b: str) -> bool:
    try:
        na = os.path.normcase(os.path.realpath(str(a)))
        nb = os.path.normcase(os.path.realpath(str(b)))
    except OSError:  # pragma: no cover - realpath on broken paths
        return str(a) == str(b)
    return na == nb


def detect_drift(
    root: str | os.PathLike[str] | None = None,
    *,
    config: dict[str, Any] | None = None,
    baseline_files: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Detect configuration/environment drift. Pure observation: no writes,
    no state changes — every finding is {kind, detail, evidence}.

    Kinds: root-moved, graph-missing, permissions-lost, harness-change.
    """
    root_path = _resolve_root(root)
    wdir = watcher_dir(root_path)
    findings: list[dict[str, Any]] = []
    graph = root_path / ".cosmos" / "graph.json"

    if not graph.is_file():
        findings.append(
            {
                "kind": DRIFT_GRAPH_MISSING,
                "detail": f".cosmos/graph.json is missing under {root_path}",
                "evidence": {"graph": str(graph)},
            }
        )
    else:
        err = _graph_write_probe(graph)
        if err:
            findings.append(
                {
                    "kind": DRIFT_PERMISSIONS,
                    "detail": f"cannot write graph.json: {err}",
                    "evidence": {"path": str(graph), "error": err},
                }
            )

    if wdir.is_dir():
        err = _state_write_probe(wdir)
        if err:
            findings.append(
                {
                    "kind": DRIFT_PERMISSIONS,
                    "detail": f"cannot write watcher state dir {wdir}: {err}",
                    "evidence": {"path": str(wdir), "error": err},
                }
            )
    elif (root_path / ".cosmos").exists() and not (root_path / ".cosmos").is_dir():
        findings.append(
            {
                "kind": DRIFT_PERMISSIONS,
                "detail": f".cosmos exists but is not a directory under {root_path}",
                "evidence": {"path": str(root_path / ".cosmos")},
            }
        )

    if config:
        recorded_root = config.get("root")
        if recorded_root and not _same_path(str(recorded_root), str(root_path)):
            findings.append(
                {
                    "kind": DRIFT_ROOT_MOVED,
                    "detail": (
                        f"install contract root {recorded_root} != current root "
                        f"{root_path} (repository moved or re-pointed)"
                    ),
                    "evidence": {"contract_root": str(recorded_root), "current_root": str(root_path)},
                }
            )
        missing_paths = [
            str(p) for p in (config.get("paths") or []) if not Path(str(p)).is_dir()
        ]
        if missing_paths:
            findings.append(
                {
                    "kind": DRIFT_ROOT_MOVED,
                    "detail": "watched path(s) no longer exist: " + ", ".join(missing_paths),
                    "evidence": {"missing_paths": missing_paths},
                }
            )

    if baseline_files is not None:
        current = harness_files_fingerprint(root_path)
        changed = {
            rel: {"baseline": baseline_files.get(rel), "current": current.get(rel)}
            for rel in HARNESS_FILE_CANDIDATES
            if baseline_files.get(rel) != current.get(rel)
        }
        if changed:
            findings.append(
                {
                    "kind": DRIFT_HARNESS,
                    "detail": "harness configuration changed: " + ", ".join(sorted(changed)),
                    "evidence": {"changed": changed},
                }
            )
    return findings


def read_crash_loop(root: str | os.PathLike[str]) -> dict[str, Any] | None:
    return _read_json(watcher_dir(root) / CRASH_LOOP_FILE)


def note_supervisor_gave_up(
    root: str | os.PathLike[str],
    *,
    restarts: int,
    last_exit: int | None,
    state_from: str,
) -> dict[str, Any]:
    """Durable evidence that the restart budget was exhausted (LC1.23 #2).

    Writes ``crash-loop.json`` and opens the matching alert, so a supervisor
    that gives up surfaces as ``degraded`` instead of silently looking
    ``stopped``.
    """
    root_path = _resolve_root(root)
    marker: dict[str, Any] = {
        "schema": SCHEMA_CRASH_LOOP,
        "root": str(root_path),
        "restarts": restarts,
        "last_exit_code": last_exit,
        "ts": _utcnow(),
    }
    already = read_crash_loop(root_path)
    _write_json(watcher_dir(root_path) / CRASH_LOOP_FILE, marker)
    if not already:
        append_alert(
            root_path,
            event="OPENED",
            kind=ALERT_RESTART_BUDGET,
            detail=(
                f"supervisor gave up after {restarts} restarts (last exit={last_exit}); "
                f"automatic capture is degraded until a healthy run resumes"
            ),
            source="supervise",
            state_from=state_from,
            state_to=STATE_DEGRADED,
            evidence=marker,
        )
    return marker


# ---------------------------------------------------------------------------
# preflight
# ---------------------------------------------------------------------------
def preflight(root: Path) -> dict[str, Any]:
    checks: dict[str, Any] = {"root_exists": root.is_dir()}
    graph = root / ".cosmos" / "graph.json"
    checks["graph_exists"] = graph.is_file()
    try:
        import watchdog  # noqa: F401

        checks["watchdog"] = True
        checks["watchdog_reason"] = "installed"
    except ImportError as exc:  # pragma: no cover - depends on host
        checks["watchdog"] = False
        checks["watchdog_reason"] = f"watchdog not importable: {exc}"
    checks["watcher_script"] = str(_WATCHER_SCRIPT)
    checks["watcher_script_exists"] = _WATCHER_SCRIPT.is_file()
    ok = (
        checks["root_exists"]
        and checks["graph_exists"]
        and checks["watchdog"]
        and checks["watcher_script_exists"]
    )
    checks["ok"] = ok
    if not ok:
        missing = [
            name
            for name in ("root_exists", "graph_exists", "watchdog", "watcher_script_exists")
            if not checks[name]
        ]
        checks["reason"] = "preflight failed: " + ", ".join(missing)
    return checks


# ---------------------------------------------------------------------------
# plan rendering (what install would execute — visible before execution)
# ---------------------------------------------------------------------------
def render_plan(
    root: Path,
    *,
    paths: Sequence[str],
    debounce_ms: int,
    heartbeat_interval: float,
    python_exe: str | None = None,
    platform: str | None = None,
    systemctl_path: str | None = None,
) -> list[dict[str, Any]]:
    """Return the ordered OS commands for installing the supervised service.

    Each entry: {id, platform, argv, description, execute: bool}.
    Only entries for the active platform with execute=True are run.
    """
    platform = platform or ("windows" if os.name == "nt" else "posix")
    python_exe = python_exe or sys.executable
    wdir = watcher_dir(root)
    supervisor_argv = [
        python_exe,
        str(_THIS_FILE),
        "supervise",
        "--root",
        str(root),
        "--debounce-ms",
        str(debounce_ms),
        "--heartbeat-interval",
        str(heartbeat_interval),
    ]
    if paths:
        supervisor_argv += ["--paths", *[str(p) for p in paths]]
    plan: list[dict[str, Any]] = []
    if platform == "windows":
        # W3.04: the scheduled action points DIRECTLY at a GUI-subsystem
        # pythonw.exe invocation. The previous design wrote and scheduled
        # start-supervisor.cmd, which meant every logon flashed a cmd.exe
        # console — the exact user-disruption this policy forbids. The
        # provenance text file is still rendered (readable record of what the
        # task runs); it is not what gets executed.
        silent_launcher = windows_silent_launcher(python_exe)
        task_argv = ([silent_launcher, *supervisor_argv[1:]] if silent_launcher
                     else supervisor_argv)
        provenance = wdir / "start-supervisor.txt"
        provenance_body = "Cosmos filesystem watcher supervisor (scheduled task action)\r\n" + \
            " ".join(_win_quote(a) for a in task_argv) + "\r\n"
        plan.append(
            {
                "id": "write-launcher",
                "platform": "windows",
                "argv": None,
                "render_file": str(provenance),
                "render_content": provenance_body,
                "description": "provenance record of the scheduled task action (never executed)",
                "execute": True,
            }
        )
        if silent_launcher:
            task_command = " ".join(_win_quote(a) for a in task_argv)
            plan.append(
                {
                    "id": "schtasks-create",
                    "platform": "windows",
                    "argv": [
                        "schtasks",
                        "/Create",
                        "/F",
                        "/TN",
                        task_name_for(root),
                        "/TR",
                        f'"{task_command}"',
                        "/SC",
                        "ONLOGON",
                        "/RL",
                        "LIMITED",
                    ],
                    "description": (
                        "user-level ONLOGON scheduled task (no admin rights) launching "
                        "pythonw.exe directly — no .cmd wrapper, no console window"
                    ),
                    "execute": True,
                }
            )
        else:
            plan.append(
                {
                    "id": "schtasks-create",
                    "platform": "windows",
                    "argv": None,
                    "description": (
                        "REFUSED: no pythonw.exe beside "
                        f"{python_exe!r}. A scheduled task cannot be installed with a "
                        "console-producing launcher, so none is created — a silent "
                        "watcher is preferable to a flashing one."
                    ),
                    "execute": False,
                    "skipped": "no-silent-launcher",
                }
            )
    else:
        wrapper = wdir / "start-supervisor.sh"
        plan.append(
            {
                "id": "write-launcher",
                "platform": "posix",
                "argv": None,
                "render_file": str(wrapper),
                "render_content": "#!/bin/sh\nexec " + " ".join(shlex.quote(a) for a in supervisor_argv) + "\n",
                "description": "launcher script",
                "execute": True,
            }
        )
        systemctl = systemctl_path if systemctl_path is not None else shutil.which("systemctl")
        if systemctl:
            unit = wdir / "cosmos-fs-watcher.service"
            unit_body = (
                "[Unit]\nDescription=Cosmos filesystem watcher supervisor\n\n"
                "[Service]\nType=simple\nExecStart="
                + " ".join(shlex.quote(a) for a in supervisor_argv)
                + "\nRestart=always\nRestartSec=5\n\n[Install]\nWantedBy=default.target\n"
            )
            plan.append(
                {
                    "id": "write-unit",
                    "platform": "posix",
                    "argv": None,
                    "render_file": str(unit),
                    "render_content": unit_body,
                    "description": "systemd user unit",
                    "execute": True,
                }
            )
            plan.append(
                {
                    "id": "systemd-enable",
                    "platform": "posix",
                    "argv": [systemctl, "--user", "daemon-reload"],
                    "description": "reload user units",
                    "execute": True,
                }
            )
            plan.append(
                {
                    "id": "systemd-enable",
                    "platform": "posix",
                    "argv": [systemctl, "--user", "enable", "--now", str(unit)],
                    "description": "enable + start the supervised service",
                    "execute": True,
                }
            )
        else:
            plan.append(
                {
                    "id": "systemd-missing",
                    "platform": "posix",
                    "argv": None,
                    "description": "no systemctl found: automatic OS-level install is NOT available here; "
                    "run `start` manually or install systemd",
                    "execute": False,
                }
            )
    return plan


def _win_quote(arg: str) -> str:
    if not arg or any(ch in arg for ch in ' \t"'):
        return '"' + arg.replace('"', '\\"') + '"'
    return arg


def windows_silent_launcher(python_exe: str) -> str | None:
    """The windowless sibling interpreter for ``python_exe``, or ``None``.

    W3.04: a scheduled task must never launch a ``.cmd`` wrapper. ``cmd.exe``
    is a console-subsystem process, so the task created a real console window
    at every logon. ``pythonw.exe`` is the GUI-subsystem build of the same
    interpreter: it runs the identical module with no console at all. Falls
    back to ``None`` when the host has no ``pythonw.exe`` beside the
    interpreter, which callers must treat as "cannot install silently".
    """
    candidate = Path(python_exe).with_name("pythonw.exe")
    return str(candidate) if candidate.is_file() else None


def _default_runner(argv: Sequence[str], **kwargs: Any) -> Any:
    # W3.04: every plan step (schtasks, systemctl) is autonomous background
    # work — windowless, and marked so anything it launches inherits the policy.
    return subprocess.run(list(argv), capture_output=True, text=True, timeout=120,
                          **bg.spawn_kwargs(background=True),
                          **{k: v for k, v in kwargs.items()
                             if k not in ("creationflags", "startupinfo", "env")})


def _execute_plan(
    plan: list[dict[str, Any]], *, runner: Runner, active_platform: str, dry_run: bool
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for entry in plan:
        record: dict[str, Any] = {
            "id": entry["id"],
            "description": entry.get("description"),
            "argv": entry.get("argv"),
            "executed": False,
        }
        if entry.get("render_file") is not None:
            path = Path(entry["render_file"])
            record["render_file"] = str(path)
            if dry_run:
                record["skipped"] = "dry-run"
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(entry["render_content"], encoding="utf-8", newline="\n")
                if entry["id"] == "write-launcher" and os.name != "nt":
                    path.chmod(0o755)
                record["executed"] = True
                record["detail"] = f"wrote {path}"
            results.append(record)
            continue
        argv = entry.get("argv")
        if not argv or not entry.get("execute") or entry.get("platform") != active_platform:
            record["skipped"] = "not active platform or not executable"
            results.append(record)
            continue
        if dry_run:
            record["skipped"] = "dry-run"
            results.append(record)
            continue
        try:
            proc = runner(list(argv))
            record["executed"] = True
            record["returncode"] = getattr(proc, "returncode", None)
            stdout = getattr(proc, "stdout", "") or ""
            stderr = getattr(proc, "stderr", "") or ""
            record["stdout_tail"] = stdout[-400:]
            record["stderr_tail"] = stderr[-400:]
            record["ok"] = record["returncode"] == 0
        except Exception as exc:  # noqa: BLE001 - install reports, never crashes
            record["executed"] = True
            record["ok"] = False
            record["error"] = f"{type(exc).__name__}: {exc}"
        results.append(record)
    return results


# ---------------------------------------------------------------------------
# install / uninstall
# ---------------------------------------------------------------------------
def install(
    root: str | os.PathLike[str] | None = None,
    *,
    paths: Sequence[str] | None = None,
    debounce_ms: int = DEFAULT_DEBOUNCE_MS,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
    dry_run: bool = False,
    runner: Runner | None = None,
    platform: str | None = None,
    python_exe: str | None = None,
    systemctl_path: str | None = None,
) -> dict[str, Any]:
    """Install the supervised watcher service (see module docstring)."""
    root_path = _resolve_root(root)
    platform = platform or ("windows" if os.name == "nt" else "posix")
    runner = runner or _default_runner
    report: dict[str, Any] = {
        "schema": SCHEMA_INSTALL,
        "root": str(root_path),
        "platform": platform,
        "dry_run": dry_run,
        "state": "not-installed",
        "preflight": preflight(root_path),
        "plan": [],
        "results": [],
        "os_install": "planned-not-executed",
        "reason": "",
        "hint": f"python { _THIS_FILE } status --root {root_path}",
    }
    if not report["preflight"]["ok"]:
        report["state"] = "cannot-install"
        report["reason"] = report["preflight"]["reason"]
        return report

    watched = [str(Path(p)) for p in (paths or [str(root_path)])]
    plan = render_plan(
        root_path,
        paths=watched,
        debounce_ms=debounce_ms,
        heartbeat_interval=heartbeat_interval,
        python_exe=python_exe,
        platform=platform,
        systemctl_path=systemctl_path,
    )
    report["plan"] = plan
    results = _execute_plan(plan, runner=runner, active_platform=platform, dry_run=dry_run)
    report["results"] = results

    executable_ids = [r["id"] for r in results if r.get("argv")]
    failed = [r for r in results if r.get("argv") and r.get("executed") and r.get("ok") is False]
    if dry_run:
        report["os_install"] = "planned-not-executed"
        report["reason"] = (
            "dry run: the plan was rendered and recorded, but NO OS task was created — "
            "automatic start is NOT active"
        )
    elif failed:
        report["os_install"] = "failed"
        report["reason"] = "OS install command(s) failed: " + "; ".join(
            f"{r['id']} rc={r.get('returncode')} {r.get('stderr_tail') or r.get('error') or ''}".strip()
            for r in failed
        )
        if not executable_ids:
            report["reason"] = "no executable install command for this platform"
    else:
        ran = [r for r in results if r.get("argv") and r.get("executed")]
        if ran:
            report["os_install"] = "executed"
            report["reason"] = (
                f"OS-level install executed ({len(ran)} command(s)); "
                f"task starts the supervisor at user logon"
            )
        else:
            report["os_install"] = "planned-not-executed"
            report["reason"] = (
                "no OS command executed on this platform — the plan is recorded but "
                "automatic start is NOT active; run `start` to run it now"
            )

    config = {
        "schema": SCHEMA_INSTALL,
        "root": str(root_path),
        "paths": watched,
        "debounce_ms": int(debounce_ms),
        "heartbeat_interval": float(heartbeat_interval),
        "task_name": task_name_for(root_path),
        "platform": platform,
        "os_install": report["os_install"],
        "installed_at": _utcnow(),
        "dry_run": dry_run,
        "python": python_exe or sys.executable,
        "supervisor_script": str(_THIS_FILE),
        "watcher_script": str(_WATCHER_SCRIPT),
        "harness_fingerprint": {
            "files": harness_files_fingerprint(root_path),
            "env": harness_env_snapshot(),
            "recorded_at": _utcnow(),
        },
        "plan": [
            {"id": e["id"], "argv": e.get("argv"), "description": e.get("description"), "execute": e.get("execute")}
            for e in plan
        ],
        "results": results,
    }
    _write_json(watcher_dir(root_path) / INSTALL_FILE, config)
    # Install (re)baselines the environment: reinstalling is an explicit
    # operator action and therefore a legitimate drift remediation.
    write_baseline(root_path, source="install")
    report["state"] = "installed" if report["os_install"] in ("executed", "planned-not-executed", "failed") else "not-installed"
    report["install"] = config
    return report


def uninstall(
    root: str | os.PathLike[str] | None = None,
    *,
    dry_run: bool = False,
    runner: Runner | None = None,
) -> dict[str, Any]:
    """Remove the OS registration and the install contract (never the graph)."""
    root_path = _resolve_root(root)
    runner = runner or _default_runner
    wdir = watcher_dir(root_path)
    config = _read_json(wdir / INSTALL_FILE)
    report: dict[str, Any] = {
        "schema": SCHEMA_INSTALL,
        "root": str(root_path),
        "state": "not-installed",
        "dry_run": dry_run,
        "results": [],
        "removed": [],
        "reason": "",
    }
    if config is None:
        report["reason"] = "nothing to uninstall: no install.json (service was never installed)"
        return report
    # stop first so we never deregister a live service
    if not dry_run:
        stop_report = stop(root_path, runner=runner)
        report["stop"] = stop_report.get("state")
    if config.get("platform") == "windows":
        argv = ["schtasks", "/Delete", "/TN", config.get("task_name", task_name_for(root_path)), "/F"]
        if config.get("os_install") != "executed":
            report["results"].append(
                {
                    "id": "schtasks-delete",
                    "argv": argv,
                    "executed": False,
                    "skipped": f"os_install={config.get('os_install')}: no OS task was created, so none is deleted",
                }
            )
        elif dry_run:
            report["results"].append({"id": "schtasks-delete", "argv": argv, "executed": False, "skipped": "dry-run"})
        else:
            proc = runner(list(argv))
            report["results"].append(
                {
                    "id": "schtasks-delete",
                    "argv": argv,
                    "executed": True,
                    "returncode": getattr(proc, "returncode", None),
                    "ok": getattr(proc, "returncode", 0) == 0,
                    "stdout_tail": (getattr(proc, "stdout", "") or "")[-400:],
                    "stderr_tail": (getattr(proc, "stderr", "") or "")[-400:],
                }
            )
    elif config.get("platform") == "posix":
        systemctl = shutil.which("systemctl")
        if systemctl and not dry_run:
            proc = runner([systemctl, "--user", "disable", "--now", "cosmos-fs-watcher.service"])
            report["results"].append(
                {"id": "systemd-disable", "executed": True, "returncode": getattr(proc, "returncode", None)}
            )
    if not dry_run:
        for name in (
            INSTALL_FILE,
            SUPERVISOR_FILE,
            STOP_FILE,
            WATCHER_STOP_FILE,
            BASELINE_FILE,
            CRASH_LOOP_FILE,
            "start-supervisor.txt",  # W3.04: provenance record, never executed
            "start-supervisor.cmd",  # legacy pre-W3.04 console-producing launcher
            "start-supervisor.sh",
            "cosmos-fs-watcher.service",
        ):
            path = wdir / name
            if path.is_file():
                path.unlink()
                report["removed"].append(name)
        # Clean uninstall also closes any open alert: nothing engaged remains
        # to be degraded, and alerts.jsonl keeps the historical OPENED/RESOLVED
        # pair as durable evidence.
        for kind in sorted(open_alert_kinds(root_path)):
            append_alert(
                root_path,
                event="RESOLVED",
                kind=kind,
                detail="service uninstalled; alert closed by uninstall",
                source="uninstall",
                state_from=STATE_DEGRADED,
                state_to=STATE_NOT_INSTALLED,
            )
        report["state"] = "not-installed"
        report["reason"] = "service deregistered and install contract removed"
    else:
        report["state"] = "installed"
        report["reason"] = "dry run: nothing removed"
    return report


# ---------------------------------------------------------------------------
# H3b installation trigger (SessionStart refresh path; call site C3-owned)
# ---------------------------------------------------------------------------
def _in_test_process() -> bool:
    """True inside this repo's test suites — never in a real session/hook.

    A test must NEVER create a real OS scheduled task/service on the
    operator's machine (LC1.23 brief), so the install trigger self-guards
    here in the file that owns the guard, whatever the caller is.

    W3.04: the guard previously recognised only the ``runtime.tests.*`` module
    prefix. ``python -m unittest discover -s runtime/tests`` — how CI and the
    check runner actually invoke the suite — imports those same files as
    top-level ``test_*`` modules, so the guard returned False and a discovered
    test run could have driven a real install/activation. Detection is now by
    where the executing test modules actually live, not by one import name.
    """
    if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    if "runtime.tests" in sys.modules:
        return True
    for module in list(sys.modules.values()):
        origin = getattr(module, "__file__", None)
        if not origin:
            continue
        try:
            resolved = Path(origin).resolve()
        except (OSError, ValueError):
            continue
        parts = {part.lower() for part in resolved.parts}
        # Any module loaded from this repository's runtime/tests tree.
        if "runtime" in parts and "tests" in parts:
            tests_dir = _THIS_FILE.resolve().parent.parent / "runtime" / "tests"
            try:
                resolved.relative_to(tests_dir)
                return True
            except (ValueError, OSError):
                continue
    return False


def _registration_missing(root_path: Path, config: dict[str, Any], *, runner: Runner | None = None) -> bool:
    """True when the install contract exists but the OS registration is gone.

    Best-effort: if the query itself cannot run, assume the registration is
    intact (never destructively re-create on an unverifiable host).
    """
    runner = runner or _default_runner
    if config.get("platform") == "windows":
        try:
            proc = runner(
                ["schtasks", "/Query", "/TN", str(config.get("task_name") or task_name_for(root_path))]
            )
            return getattr(proc, "returncode", 1) != 0
        except Exception:  # noqa: BLE001
            return False
    wdir = watcher_dir(root_path)
    return not ((wdir / "start-supervisor.sh").is_file() or (wdir / "cosmos-fs-watcher.service").is_file())


def registration_disposition(root_path: Path) -> dict[str, Any]:
    """The truthful OS-registration posture, derived only from install state.

    Never mutates anything. Separates the two questions that were previously
    conflated: whether the operator's logon lane is registered (a persistence
    property) and whether the background supervisor is running now (a liveness
    property). A refused registration must never be laundered into "installed",
    and it must never be allowed to prevent session-scoped operation either.
    """
    config = _read_json(watcher_dir(root_path) / INSTALL_FILE)
    os_install = str((config or {}).get("os_install") or "absent")
    if os_install == "executed":
        persistence, reason = "CONNECTED", "scheduled task registered"
    elif os_install in ("failed", "planned-not-executed"):
        persistence = "NOT_CONNECTED"
        reason = ("scheduled task registration did not complete "
                  f"(os_install={os_install}); automatic-logon persistence is unavailable")
    else:
        persistence, reason = "NOT_INSTALLED", "no install contract"
    return {
        "automatic_logon_persistence": persistence,
        "session_scoped_activation": "available",
        "os_install": os_install,
        "reason": reason,
        "task_name": (config or {}).get("task_name"),
        "last_attempt_ts": (config or {}).get("installed_at"),
        "explicit_install_required_to_retry": True,
    }


def ensure_installed_on_session_start(
    root: str | os.PathLike[str] | None = None,
    *,
    runner: Runner | None = None,
    allow_in_test_process: bool = False,
    start_fallback: bool = True,
) -> dict[str, Any]:
    """Installation + activation trigger for the SessionStart path (LC1.23 H3b).

    Idempotent at every step. Self-guarded: never raises, never fires from a
    test process (unless the caller explicitly passes ``allow_in_test_process``),
    and never fires when ``COSMOS_DAEMON_NO_INSTALL`` is set.

    The decision ladder, in order:

    1. already installed AND OS-registered -> no-op, nothing spawned;
    2. no install contract, or the OS registration was lost -> attempt install
       (an *explicit* attempt, not a retry of one already known to be refused);
    3. registration refused or unavailable -> do NOT retry it on every session.
       Record the truthful NOT_CONNECTED persistence state and fall back to
       session-scoped activation: start the SAME supervisor through the same
       :func:`start` path, windowless and detached, for this user session.

    Step 3 is the point. Automatic-logon persistence being NOT_CONNECTED must
    not mean "Cosmos has no background lifecycle" -- an operator who starts a
    Cosmos session must silently get a healthy supervisor without being asked
    to run anything. Nothing here registers a Run key, a Startup entry, or
    mutates PATH/environment: SessionStart is an activation boundary Cosmos
    already owns, not a persistence workaround.

    The call site belongs to C3's ``tools/cosmos_session_start.py``; the
    integration contract is::

        try:
            from tools.cosmos_daemon_supervisor import ensure_installed_on_session_start
            ensure_installed_on_session_start(root)
        except Exception:
            pass
    """
    try:
        if os.environ.get("COSMOS_DAEMON_NO_INSTALL"):
            return {"state": "skipped", "reason": "COSMOS_DAEMON_NO_INSTALL set"}
        if not allow_in_test_process and _in_test_process():
            return {
                "state": "skipped",
                "reason": "test process: never create a real OS task from tests",
            }
        root_path = _resolve_root(root)
        config = _read_json(watcher_dir(root_path) / INSTALL_FILE)
        if (
            config
            and config.get("os_install") == "executed"
            and not _registration_missing(root_path, config, runner=runner)
        ):
            return {
                "state": "installed",
                "reason": "already installed and OS-registered (idempotent)",
                "task_name": config.get("task_name"),
                "registration": registration_disposition(root_path),
                "session_activation": "not-needed",
            }
        disposition = registration_disposition(root_path)
        if disposition["automatic_logon_persistence"] == "NOT_CONNECTED":
            # A registration already known to be refused is not retried here:
            # hammering a denied OS call on every session start is pointless and
            # hides the real state. An explicit `install`/recheck retries it.
            if not start_fallback:
                return {
                    "state": "not-connected",
                    "reason": disposition["reason"],
                    "registration": disposition,
                    "session_activation": "skipped",
                }
            live = _ensure_session_supervisor(root_path)
            return {
                "state": "session-activated" if live.get("started") else "session-active",
                "reason": (
                    "automatic-logon persistence is NOT_CONNECTED ("
                    f"{disposition['reason']}); activated the supervisor for this "
                    "user session instead"
                ),
                "registration": disposition,
                "session_activation": live.get("state"),
                "supervisor_pid": live.get("supervisor_pid"),
                "watcher_pid": live.get("watcher_pid"),
                "substate": live.get("substate"),
            }
        report = install(root_path, runner=runner)
        if report.get("os_install") == "executed":
            return {
                "state": "installed",
                "reason": report.get("reason"),
                "task_name": (report.get("install") or {}).get("task_name"),
                "registration": registration_disposition(root_path),
                "session_activation": "not-needed",
            }
        if report.get("state") == "cannot-install":
            # Preflight refused the install outright (not a directory, no graph,
            # no watchdog). There is nothing to activate and nothing to fall
            # back to: this verdict must stay distinct from a refused OS
            # registration, which is exactly what the fallback below handles.
            return {
                "state": "cannot-install",
                "reason": report.get("reason"),
                "registration": registration_disposition(root_path),
                "session_activation": "not-applicable",
            }
        # Install was attempted and the OS refused it. Same fallback as step 3,
        # now with a fresh truthful disposition.
        disposition = registration_disposition(root_path)
        live = _ensure_session_supervisor(root_path) if start_fallback else {"state": "skipped"}
        return {
            "state": "session-activated" if live.get("started") else "session-active",
            "reason": (
                "scheduled-task registration refused; activated the supervisor for "
                f"this user session instead ({disposition['reason']})"
            ),
            "registration": disposition,
            "session_activation": live.get("state"),
            "supervisor_pid": live.get("supervisor_pid"),
            "watcher_pid": live.get("watcher_pid"),
            "install_reason": report.get("reason"),
        }
    except Exception as exc:  # noqa: BLE001 - a session hook must never break
        return {"state": "error", "reason": f"{type(exc).__name__}: {exc}"}


def _ensure_session_supervisor(root_path: Path) -> dict[str, Any]:
    """Session-scoped activation through the EXISTING lifecycle (:func:`start`).

    Claims exactly what is implemented, nothing more:

    * a healthy supervisor + healthy watcher is a no-op — ``start()`` reports
      "already running and healthy" without spawning anything;
    * a fresh supervisor whose watcher is missing or wedged is ALSO a no-op —
      ``start()`` reports that the supervisor's own recovery owns the child, so
      a second supervisor is never created;
    * no supervisor, or a dead one — ``start()`` spawns exactly one supervisor,
      which then owns its own watcher (and its own wedge recovery).

    Recovery of a wedged child is the SUPERVISOR's job inside ``supervise()``,
    not this function's: this only ever decides whether a supervisor is needed.
    """
    report = start(root_path)
    supervisor = report.get("health", {}).get("supervisor") or {}
    watcher = report.get("health", {}).get("watcher") or {}
    return {
        "state": report.get("substate") or report.get("state"),
        "reason": report.get("reason"),
        "started": "supervisor started" in str(report.get("reason") or ""),
        "supervisor_pid": supervisor.get("pid"),
        "watcher_pid": watcher.get("pid"),
        "idempotent_noop": "idempotent start" in str(report.get("reason") or ""),
    }


# ---------------------------------------------------------------------------
# start / stop / restart
# ---------------------------------------------------------------------------
# Keep spawned supervisor handles referenced so their Popen.__del__ never
# warns while the detached child is still running.
_SPAWNED: list[Any] = []


def _spawn_detached(argv: Sequence[str], log_path: Path) -> int:
    # W3.04: contain this process's subtree (supervisor -> watcher -> anything
    # either spawns) before it starts.
    bg.enforce_containment()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(log_path, "a", encoding="utf-8", errors="replace")  # noqa: SIM115 - long-lived handle
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": log_fh,
        "stderr": log_fh,
        "close_fds": True,
    }
    if os.name == "nt":
        # W3.04: detached supervisor root — no console, and it marks its own
        # environment so its watcher child and every git/python/node descendant
        # stays headless.
        kwargs.update(bg.spawn_kwargs(background=True, detached=True))
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(list(argv), **kwargs)
    finally:
        log_fh.close()
    _SPAWNED.append(proc)
    return proc.pid


def start(
    root: str | os.PathLike[str] | None = None,
    *,
    timeout: float = 20.0,
    child_argv: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Start the detached supervisor loop (does not create any OS task)."""
    root_path = _resolve_root(root)
    wdir = watcher_dir(root_path)
    config = _read_json(wdir / INSTALL_FILE)
    report: dict[str, Any] = {
        "schema": SCHEMA_INSTALL,
        "root": str(root_path),
        "state": "not-installed",
        "reason": "",
    }
    if config is None:
        report["reason"] = (
            "not installed: run "
            f"`python {_THIS_FILE} install --root {root_path}` first"
        )
        return report
    before = health(root_path)
    sup_fresh = bool(before["supervisor"].get("fresh"))
    if before["substate"] == "running-healthy" and sup_fresh:
        report["state"] = before["state"]
        report["substate"] = before["substate"]
        report["reason"] = (
            "already running and healthy (idempotent start)"
            + (
                "; environment drift open — run `restart` to re-baseline"
                if before["state"] != STATE_RUNNING
                else ""
            )
        )
        report["health"] = before
        return report
    if sup_fresh:
        # W3.04: the supervisor is alive and publishing, but its watcher is not
        # (substate running-degraded). That is exactly the state supervise() now
        # recovers on its own, inside its bounded restart budget. Spawning a
        # SECOND supervisor here would be the duplicate that SessionStart
        # fallback activation explicitly promises never to create, and it would
        # abandon the child already being recovered. So: report, do not spawn.
        report["state"] = before["state"]
        report["substate"] = before["substate"]
        report["reason"] = (
            "supervisor already running and fresh; its watcher is being recovered by "
            "the supervisor's own wedge recovery — no second supervisor spawned"
        )
        report["health"] = before
        return report
    if before["watcher"].get("fresh") and not sup_fresh:
        # A watcher is running but unsupervised: stop it gracefully first so
        # the new supervisor does not duplicate it.
        stop(root_path)

    argv = [sys.executable, str(_THIS_FILE), "supervise", "--root", str(root_path)]
    if child_argv:
        argv += ["--child-json", json.dumps(list(child_argv))]
    pid = _spawn_detached(argv, wdir / LOG_FILE)
    deadline = time.monotonic() + timeout
    seen: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        time.sleep(0.25)
        seen = _read_json(wdir / SUPERVISOR_FILE)
        if seen and pid_alive(seen.get("pid")):
            hb = _read_json(wdir / HEARTBEAT_FILE)
            # Only a `running` beat proves the watcher finished starting:
            # `starting` is live but the observer is not initialised yet, so
            # returning here would report a half-started daemon as up.
            if (
                hb
                and str(hb.get("state", "running")) == "running"
                and (_age_seconds(hb.get("ts")) or 999) <= FRESH_WINDOW_S
            ):
                break
    after = health(root_path)
    report["state"] = after["state"]
    report["substate"] = after["substate"]
    report["health"] = after
    if after["state"] in (STATE_RUNNING, STATE_DEGRADED):
        report["reason"] = f"supervisor started (pid {pid}); {after['substate']}"
    else:
        report["reason"] = (
            f"supervisor spawn pid {pid} did not become healthy within {timeout}s — "
            f"see {wdir / LOG_FILE}"
        )
    return report


def stop(root: str | os.PathLike[str] | None = None, *, timeout: float = 15.0, runner: Runner | None = None) -> dict[str, Any]:
    """Graceful stop: stop.request first, force only as a last resort."""
    root_path = _resolve_root(root)
    wdir = watcher_dir(root_path)
    runner = runner or _default_runner
    report: dict[str, Any] = {
        "schema": SCHEMA_INSTALL,
        "root": str(root_path),
        "state": "not-installed",
        "forced": False,
        "reason": "",
    }
    config = _read_json(wdir / INSTALL_FILE)
    supervisor = _read_json(wdir / SUPERVISOR_FILE)
    heartbeat = _read_json(wdir / HEARTBEAT_FILE)
    if config is None and supervisor is None and heartbeat is None:
        report["reason"] = "not installed and nothing running — nothing to stop"
        return report

    supervisor_pid = (supervisor or {}).get("pid")
    child_pid = (supervisor or {}).get("child_pid") or (heartbeat or {}).get("pid")
    if supervisor_pid and pid_alive(supervisor_pid):
        _write_json(wdir / STOP_FILE, {"schema": SCHEMA_INSTALL, "requested_at": _utcnow()})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and pid_alive(supervisor_pid):
            time.sleep(0.25)
        if pid_alive(supervisor_pid):
            _terminate_pid(supervisor_pid, runner=runner)
            report["forced"] = True
        if child_pid and pid_alive(child_pid):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and pid_alive(child_pid):
                time.sleep(0.2)
            if pid_alive(child_pid):
                _terminate_pid(child_pid, runner=runner)
                report["forced"] = True
        report["reason"] = "supervisor stopped" + (" (forced)" if report["forced"] else " (graceful)")
    elif child_pid and pid_alive(child_pid):
        # Orphaned watcher (no supervisor): give it the same graceful stop
        # signal the supervisor would use, then force only if it refuses.
        try:
            (wdir / WATCHER_STOP_FILE).write_text(
                json.dumps({"schema": SCHEMA_INSTALL, "requested_at": _utcnow()}) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and pid_alive(child_pid):
            time.sleep(0.2)
        if pid_alive(child_pid):
            _terminate_pid(child_pid, runner=runner)
            report["forced"] = True
        report["reason"] = (
            "orphaned watcher stopped"
            + (" (forced)" if report["forced"] else " (graceful)")
        )
    else:
        report["reason"] = "installed but nothing running"
    for path in (wdir / STOP_FILE, wdir / WATCHER_STOP_FILE, wdir / SUPERVISOR_FILE):
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass
    report["state"] = "installed-stopped"
    return report


def _terminate_pid(pid: Any, *, runner: Runner) -> None:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return
    if os.name == "nt":
        try:
            subprocess.kill_tree(pid)  # in-process Win32 (tools/cosmos_proc), no taskkill process
        except Exception:  # noqa: BLE001
            pass
    else:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except OSError:
                return
            time.sleep(1.0)
            if not pid_alive(pid):
                return


def restart(root: str | os.PathLike[str] | None = None, **kwargs: Any) -> dict[str, Any]:
    root_path = _resolve_root(root)
    stop_report = stop(root_path)
    start_kwargs = {k: v for k, v in kwargs.items() if k in ("timeout", "child_argv")}
    start_report = start(root_path, **start_kwargs)
    return {
        "schema": SCHEMA_INSTALL,
        "root": str(root_path),
        "stop": stop_report,
        "start": start_report,
        "state": start_report["state"],
        "substate": start_report.get("substate"),
        "reason": start_report["reason"],
    }


# ---------------------------------------------------------------------------
# health / status (the honest state machine)
# ---------------------------------------------------------------------------
def health(
    root: str | os.PathLike[str] | None = None, *, sync_alerts: bool = True
) -> dict[str, Any]:
    """Proactive process/heartbeat/environment probe (LC1.23 #3 + #4).

    Reports the honest four-state ``state`` — one of running | stopped |
    not-installed | degraded — plus the granular ``substate`` describing the
    process/install view underneath it. With ``sync_alerts`` (default) the
    probe also maintains the durable alert record: environment drift opens
    (and later resolves) an ``alerts.jsonl`` entry carrying the health
    transition, and a crash-loop marker closes once a fresh heartbeat proves
    recovery.
    """
    root_path = _resolve_root(root)
    wdir = watcher_dir(root_path)
    config = _read_json(wdir / INSTALL_FILE)
    supervisor = _read_json(wdir / SUPERVISOR_FILE)
    heartbeat = _read_json(wdir / HEARTBEAT_FILE)
    crash_loop = _read_json(wdir / CRASH_LOOP_FILE)

    hb_age = _age_seconds((heartbeat or {}).get("ts"))
    sup_age = _age_seconds((supervisor or {}).get("ts"))
    hb_pid = (heartbeat or {}).get("pid")
    sup_pid = (supervisor or {}).get("pid")
    hb_state = (heartbeat or {}).get("state", "running")
    hb_running = hb_state == "running"
    sup_alive = bool(supervisor) and pid_alive(sup_pid)
    # Current-child identity (W3.04 Option A): a live supervisor names the child
    # that IS current. A heartbeat carrying any other pid — the previous
    # watcher, which stays fresh for a whole freshness window after it dies, or
    # a stray — must not prove health for a child that has published nothing
    # yet, and must not be mistaken for liveness.
    sup_child_pid = (supervisor or {}).get("child_pid")
    hb_is_current_child = not (sup_alive and sup_child_pid) or (
        hb_pid is not None and str(hb_pid) == str(sup_child_pid)
    )
    hb_alive = (
        bool(heartbeat) and hb_running and pid_alive(hb_pid) and hb_is_current_child
    )
    fresh_window = FRESH_WINDOW_S
    hb_fresh = hb_alive and hb_age is not None and hb_age <= max(3.0 * DEFAULT_HEARTBEAT_INTERVAL, fresh_window)
    if config:
        try:
            fresh_window = max(3.0 * float(config.get("heartbeat_interval", DEFAULT_HEARTBEAT_INTERVAL)), FRESH_WINDOW_S)
        except (TypeError, ValueError):
            pass
        hb_fresh = hb_alive and hb_age is not None and hb_age <= fresh_window
    sup_fresh = sup_alive and sup_age is not None and sup_age <= fresh_window
    # W3.04 Option A: `starting` is live liveness, never health. It is believed
    # only while it belongs to the current child, that child is alive, and the
    # record is still fresh — and even then it reports a NON-ready condition.
    hb_starting = (
        bool(heartbeat)
        and hb_state == "starting"
        and pid_alive(hb_pid)
        and hb_is_current_child
        and hb_age is not None
        and hb_age <= fresh_window
    )

    # A crash-loop marker is honest only while the watcher is actually down.
    # A fresh heartbeat proves recovery: drop the marker (the alert sync
    # below then appends the matching RESOLVED record).
    if crash_loop is not None and hb_fresh:
        try:
            (wdir / CRASH_LOOP_FILE).unlink()
        except OSError:
            pass
        crash_loop = None

    report: dict[str, Any] = {
        "schema": SCHEMA_HEALTH,
        "root": str(root_path),
        "checked_at": _utcnow(),
        "installed": config is not None,
        "os_install": (config or {}).get("os_install"),
        "task_name": (config or {}).get("task_name"),
        "automatic_capture": "inactive",
        "state": STATE_NOT_INSTALLED,
        "state_values": list(STATE_VALUES),
        "substate": "not-installed",
        "process_state": STATE_NOT_INSTALLED,
        "engaged": False,
        "reasons": [],
        "drift": [],
        "drift_kinds": [],
        "crash_loop": crash_loop is not None,
        "alerts_open": [],
        "harness": {
            "baseline_source": "none",
            "files_match": None,
            "env_match": None,
        },
        "supervisor": {
            "pid": sup_pid,
            "alive": sup_alive,
            "fresh": sup_fresh,
            "age_seconds": sup_age,
            "restarts": (supervisor or {}).get("restarts"),
            "child_pid": (supervisor or {}).get("child_pid"),
        },
        "watcher": {
            "pid": hb_pid,
            "alive": hb_alive,
            "fresh": hb_fresh,
            "starting": hb_starting,
            "state": hb_state,
            "matches_current_child": hb_is_current_child,
            "age_seconds": hb_age,
            "ticks": (heartbeat or {}).get("ticks"),
            "last_event_at": (heartbeat or {}).get("last_event_at"),
        },
        "exit_code": EX_NOT_INSTALLED,
    }

    # --- process/install verdict -> substate --------------------------------
    substate = "not-installed"
    if hb_starting:
        # W3.04 Option A: the watcher process is alive and publishing, but
        # preflight/observer initialization has not finished, so capture is NOT
        # operational. This branch comes FIRST so a `starting` heartbeat can
        # never fall through to `running-healthy` (capture ready) or be
        # reported as "down or wedged" — both would be lies about the same
        # process.
        substate = "running-starting"
        report["reasons"].append(
            f"watcher STARTING (pid {hb_pid}, {hb_age:.1f}s old): phase "
            f"{(heartbeat or {}).get('phase', 'startup')} — startup liveness "
            f"only; the observer is not initialised yet, so capture is NOT "
            f"operational"
        )
        report["hint"] = (
            f"python {_THIS_FILE} health --root {root_path}  # starting is "
            f"transient; re-check once it reports running"
        )
    elif config is None:
        if sup_fresh or hb_fresh:
            substate = "running-unsupervised"
            report["automatic_capture"] = "active-unsupervised"
            report["reasons"].append(
                "watcher process is alive but the service is NOT installed — it will not "
                "survive logoff/reboot; install to make it supervised"
            )
        else:
            report["reasons"].append(
                "watcher not installed: the continuous daemon is opt-in and currently "
                "INACTIVE (not an automatic capability)"
            )
            report["hint"] = f"python {_THIS_FILE} install --root {root_path}"
    elif (config or {}).get("os_install") == "planned-not-executed" and not (sup_fresh or hb_fresh):
        substate = "installed-dry-run-not-active"
        report["reasons"].append(
            "install was a dry run: no OS task exists, so the watcher will NOT start "
            "automatically (recorded honestly, never as completed)"
        )
        report["hint"] = f"python {_THIS_FILE} install --root {root_path}   # without --dry-run"
    elif hb_fresh and (sup_fresh or not sup_alive):
        substate = "running-healthy"
        report["automatic_capture"] = "active"
        report["reasons"].append(
            f"watcher heartbeat fresh ({hb_age:.1f}s old, pid {hb_pid})"
            + (f"; supervisor fresh ({sup_age:.1f}s old, pid {sup_pid})" if sup_fresh else "; unsupervised run")
        )
    elif sup_fresh and not hb_fresh:
        substate = "running-degraded"
        report["reasons"].append(
            "supervisor is alive but the watcher heartbeat is "
            + (f"stale ({hb_age:.1f}s old)" if hb_age is not None else "missing")
            + " — the watcher process is down or wedged"
        )
        report["hint"] = f"python {_THIS_FILE} restart --root {root_path}"
    elif (config or {}).get("os_install") == "planned-not-executed":
        substate = "installed-dry-run-not-active"
        report["reasons"].append("dry-run install and nothing is running")
    else:
        substate = "installed-not-running"
        report["reasons"].append(
            "installed, but no live supervisor or watcher heartbeat — automatic capture is "
            "INACTIVE until started"
        )
        report["hint"] = f"python {_THIS_FILE} start --root {root_path}"

    process_state = _STATE_OF_SUBSTATE[substate]
    engaged = process_state != STATE_NOT_INSTALLED

    # --- environment drift (LC1.23 #4) --------------------------------------
    baseline_source, baseline_files, baseline_env = effective_baseline(root_path, config)
    drift = detect_drift(root_path, config=config, baseline_files=baseline_files)
    report["drift"] = drift
    report["drift_kinds"] = [d["kind"] for d in drift]
    current_files = harness_files_fingerprint(root_path) if baseline_files is not None else None
    harness_info: dict[str, Any] = {
        "baseline_source": baseline_source,
        "files_match": (
            None
            if baseline_files is None or current_files is None
            else baseline_files == current_files
        ),
        "baseline_env": baseline_env,
        "current_env": harness_env_snapshot() if baseline_env is not None else None,
        "env_match": (
            None
            if baseline_env is None
            else {k: baseline_env.get(k) for k in HARNESS_ENV_KEYS} == harness_env_snapshot()
        ),
    }
    report["harness"] = harness_info
    for finding in drift:
        report["reasons"].append(f"drift[{finding['kind']}]: {finding['detail']}")

    final_state = process_state
    if drift and engaged:
        final_state = STATE_DEGRADED
        report["hint"] = report.get("hint") or f"python {_THIS_FILE} restart --root {root_path}"

    if crash_loop is not None:
        if engaged:
            final_state = STATE_DEGRADED
            report["reasons"].append(
                "restart budget exhausted: the supervisor gave up after "
                f"{crash_loop.get('restarts')} restarts (last exit="
                f"{crash_loop.get('last_exit_code')}) — automatic capture is DEGRADED"
            )
            report["hint"] = report.get("hint") or f"python {_THIS_FILE} restart --root {root_path}"
        else:
            # stale marker (service no longer installed): close it.
            try:
                (wdir / CRASH_LOOP_FILE).unlink()
            except OSError:
                pass
            report["crash_loop"] = False

    report["process_state"] = process_state
    report["engaged"] = engaged
    report["substate"] = substate
    report["state"] = final_state
    report["exit_code"] = _EXIT_OF_STATE[final_state]
    if final_state == STATE_RUNNING:
        report["automatic_capture"] = (
            "active-unsupervised" if substate == "running-unsupervised" else "active"
        )
    elif final_state in (STATE_STOPPED, STATE_NOT_INSTALLED):
        report["automatic_capture"] = "inactive"
    elif substate == "running-starting":
        # Starting is NOT capture: the observer has not been initialised yet,
        # so there is nothing to report as even partially active.
        report["automatic_capture"] = "inactive"
    else:
        report["automatic_capture"] = "degraded"

    # --- durable alert record (OPENED/RESOLVED) ------------------------------
    want: set[str] = set(report["drift_kinds"]) if engaged else set()
    if report["crash_loop"] and engaged:
        want.add(ALERT_RESTART_BUDGET)
    if sync_alerts:
        existing = open_alert_kinds(root_path)
        if engaged:
            for kind in sorted(want - existing):
                finding = next(
                    (d for d in drift if d["kind"] == kind),
                    {"detail": "restart budget exhausted", "evidence": None},
                )
                append_alert(
                    root_path,
                    event="OPENED",
                    kind=kind,
                    detail=finding["detail"],
                    source="health",
                    state_from=process_state,
                    state_to=final_state,
                    evidence=finding.get("evidence"),
                )
            for kind in sorted(existing - want):
                if engaged and kind == ALERT_WATCHER_WEDGED:
                    # W3.04: do NOT close a wedge alert from the drift re-check.
                    # "no drift" says nothing about whether the replacement
                    # watcher has published a fresh heartbeat, and this path
                    # used to emit RESOLVED ~4 s after OPENED -- before the
                    # replacement had even started. While a supervisor is
                    # engaged it owns wedge resolution (see supervise(), which
                    # closes the alert only once the replacement heartbeat is
                    # genuinely fresh). The not-engaged branch below still
                    # closes it when there is no supervisor left to recover it.
                    continue
                append_alert(
                    root_path,
                    event="RESOLVED",
                    kind=kind,
                    detail="condition cleared (live re-check found no drift)",
                    source="health",
                    state_from=STATE_DEGRADED,
                    state_to=final_state,
                )
        else:
            for kind in sorted(existing):
                append_alert(
                    root_path,
                    event="RESOLVED",
                    kind=kind,
                    detail="nothing engaged remains; alert closed",
                    source="health",
                    state_from=STATE_DEGRADED,
                    state_to=final_state,
                )
    report["alerts_open"] = sorted(want) if engaged else []
    return report


def status(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Health plus the install contract (what was installed, and how)."""
    report = health(root)
    config = _read_json(watcher_dir(_resolve_root(root)) / INSTALL_FILE)
    report["install"] = config
    if config:
        report["paths"] = config.get("paths")
        report["debounce_ms"] = config.get("debounce_ms")
        report["installed_at"] = config.get("installed_at")
    return report


# ---------------------------------------------------------------------------
# supervise loop (internal)
# ---------------------------------------------------------------------------
def _stop_child_graceful(child: subprocess.Popen[bytes], stop_file: Path, *, timeout: float = 8.0) -> str:
    """Stop the watcher child gracefully, escalate only if it refuses.

    Belt and braces (works for a detached/console-less supervisor too):
    write the watcher stop file AND send a console interrupt. The watcher
    honours both. Escalate terminate -> kill only past the bounded timeout.
    Returns the level reached: graceful | terminated | killed.
    """
    if child.poll() is not None:
        return "already-exited"
    try:
        stop_file.write_text(
            json.dumps({"schema": SCHEMA_INSTALL, "requested_at": _utcnow()}) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass
    try:
        if os.name == "nt":
            child.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            child.send_signal(signal.SIGINT)
    except (OSError, ValueError):
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and child.poll() is None:
        time.sleep(0.2)
    if child.poll() is not None:
        return "graceful"
    try:
        child.terminate()
        child.wait(timeout=5.0)
        return "terminated"
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        child.kill()
        child.wait(timeout=5.0)
    except (OSError, subprocess.TimeoutExpired):  # pragma: no cover
        pass
    return "killed"


def _child_spawn_kwargs(platform: str | None = None) -> dict[str, Any]:
    """Spawn kwargs so the child gets its own group/session: the supervisor
    can then target it with CTRL_BREAK/SIGINT without hitting anything else.

    W3.04: on Windows the child is *also* windowless. Group separation alone
    left the watcher with a real console when the supervisor had none — the
    popup this policy exists to stop."""
    kwargs: dict[str, Any] = {}
    if (platform or ("windows" if os.name == "nt" else "posix")) == "windows":
        # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP: the pairing takes effect
        # (CREATE_NO_WINDOW is only ignored alongside DETACHED_PROCESS or
        # CREATE_NEW_CONSOLE), so the child stays signal-targetable *and*
        # console-free.
        policy = bg.spawn_kwargs(background=True)
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | int(policy.get("creationflags", 0))
        )
        kwargs.update({k: v for k, v in policy.items() if k != "creationflags"})
    else:
        kwargs["start_new_session"] = True
    return kwargs


#: W3.04 wedge detection. A watcher that is ALIVE but stops advancing its
#: heartbeat is indistinguishable, from health(), from a dead one — yet
#: ``supervise()`` only ever restarted a child that EXITED. These constants
#: make the wedge test deterministic and immune to the three benign causes of a
#: late heartbeat:
#:
#:   * startup grace        -- a fresh child has not published yet at all;
#:   * publish retry        -- the atomic write retries ~0.30 s under a Windows
#:                             file lock, so a lock delays one tick, not many;
#:   * transient scheduling -- a busy host can stretch one tick.
#:
#: THE ACTION CONTRACT, stated exactly as implemented (conservative by design):
#:
#:   A single stale observation is NEVER a wedge. ``wedge_verdict`` is called
#:   with the ALREADY-ACCUMULATED count and only reports ``"wedged"`` once that
#:   count reaches ``WEDGE_STALE_OBSERVATIONS``; the count is incremented
#:   afterwards. The count therefore starts at 0, so:
#:
#:     obs #1 -> count 1 -> "stale"      obs #3 -> count 3 -> "stale"
#:     obs #2 -> count 2 -> "stale"      obs #4 -> count 4 was >= 3 -> "wedged"
#:
#:   **Action is taken on the 4th observed stale tick, after 3 previously
#:   accumulated stale observations.** It is NOT taken "at x3".
#:
#:   Observations are one SUPERVISOR_TICK_S (1.0 s) apart, NOT 15 s apart, so
#:   the delay is NOT ``15 x 3 = 45 s``. The first stale observation can only
#:   occur once the heartbeat age first exceeds ``FRESH_WINDOW_S`` (15 s), and
#:   the three further tick intervals follow at 1 s each. The honest floor is
#:   therefore ``FRESH_WINDOW_S + WEDGE_STALE_OBSERVATIONS * SUPERVISOR_TICK_S``
#:   = 15 + 3 x 1 = **~18 s of continuous silence** (see
#:   :func:`wedge_min_silence_s`). Still far above the ~0.30 s publish-retry
#:   budget, so a momentary lock can never trigger it.
#:
#:   Elapsed time from SPAWN is a different number because startup grace is a
#:   third, independent dimension: :func:`wedge_min_action_age_s` =
#:   ``WEDGE_STARTUP_GRACE_S + WEDGE_STALE_OBSERVATIONS * SUPERVISOR_TICK_S``
#:   = 30 + 3 x 1 = **33.0 s**. 15 s of freshness sits INSIDE the 30 s grace, so
#:   freshness can never be the binding term in production; grace is.
WEDGE_STARTUP_GRACE_S = 30.0
#: Stale observations that must ALREADY be accumulated before action; the
#: action itself lands on the following (4th) observation. Kept deliberately
#: conservative: acting on a false wedge costs a restart, missing a real wedge
#: costs automatic capture.
WEDGE_STALE_OBSERVATIONS = 3


def wedge_min_silence_s(
    *,
    freshness_window_s: float = FRESH_WINDOW_S,
    observations: int = WEDGE_STALE_OBSERVATIONS,
    tick_s: float = SUPERVISOR_TICK_S,
) -> float:
    """Minimum continuous heartbeat silence before a wedge is acted on.

    Truthful arithmetic for the conservative contract documented above: the
    heartbeat must first age past ``freshness_window_s`` (that is observation
    #1), and then ``observations`` further supervisor ticks elapse before the
    verdict reports ``"wedged"``.

    NOTE: this is deliberately NOT ``freshness_window_s * observations``.
    Supervisor ticks are 1 s apart, so multiplying the freshness window by the
    observation count would overstate the delay by ~2.5x.
    """
    return freshness_window_s + observations * tick_s


def wedge_min_action_age_s(
    *,
    startup_grace_s: float = WEDGE_STARTUP_GRACE_S,
    freshness_window_s: float = FRESH_WINDOW_S,
    observations: int = WEDGE_STALE_OBSERVATIONS,
    tick_s: float = SUPERVISOR_TICK_S,
) -> float:
    """Earliest elapsed time from child spawn at which a wedge is acted on.

    Three independent dimensions, stated exactly as implemented:

    * the child is untouchable for ``startup_grace_s`` (30.0 s);
    * a published heartbeat is fresh for ``freshness_window_s`` (15.0 s);
    * ``observations`` (3) stale observations must ACCUMULATE, and action
      lands on observation ``observations + 1`` — the 4th — one ``tick_s``
      (1.0 s) after each prior one.

    The first stale observation comes from one of two places: a heartbeat that
    never arrived (judged the instant grace expires) or one that aged past
    freshness (never earlier than ``max(grace, freshness)``). The earliest of
    the two wins, so the floor is ``startup_grace_s + observations * tick_s``
    = 30 + 3 x 1 = **33.0 s**.

    That is why freshness is NOT the binding term here: 15 s of freshness sits
    inside the 30 s grace, so both readings collapse to the same 33.0 s in
    production. Compare :func:`wedge_min_silence_s` (18.0 s), which measures
    *continuous silence* rather than time since spawn.
    """
    never_published = startup_grace_s + observations * tick_s
    published_then_frozen = (
        max(startup_grace_s, freshness_window_s) + observations * tick_s
    )
    return min(never_published, published_then_frozen)


def wedge_verdict(
    *,
    heartbeat_age_s: float | None,
    child_alive: bool,
    uptime_s: float,
    consecutive_stale: int,
    required: int = WEDGE_STALE_OBSERVATIONS,
    startup_grace_s: float = WEDGE_STARTUP_GRACE_S,
    freshness_window_s: float = FRESH_WINDOW_S,
) -> str:
    """Classify one supervision tick. Pure function, so it is directly testable.

    Returns ``"healthy"``, ``"grace"`` (too early to judge), ``"stale"`` (still
    accumulating consecutive observations) or ``"wedged"`` (act now).

    ``consecutive_stale`` is the count ALREADY accumulated BEFORE this tick.
    It is compared, not incremented, here -- so ``"wedged"`` is returned on the
    tick where the pre-existing count first reaches ``required``, i.e. action
    lands on observed stale tick ``required + 1``. See the module constants for
    the full statement of that contract and of :func:`wedge_min_silence_s`.
    """
    if not child_alive:
        return "healthy"          # a dead child is the crash path's business
    if uptime_s < startup_grace_s:
        return "grace"
    if heartbeat_age_s is None:
        # Never published for the CURRENT child. The grace band has already
        # elapsed above, so this IS a qualifying stale observation -- but it is
        # still only ONE observation, and the x3/x4 contract applies to a
        # missing heartbeat exactly as it does to an aged one. Without this the
        # accumulation rule was silently skipped and a child that never
        # published could never be recovered at all.
        return "wedged" if consecutive_stale >= required else "stale"
    if heartbeat_age_s <= freshness_window_s:
        return "healthy"
    return "wedged" if consecutive_stale >= required else "stale"


def supervise(
    root: str | os.PathLike[str] | None = None,
    *,
    paths: Sequence[str] | None = None,
    debounce_ms: int | None = None,
    heartbeat_interval: float | None = None,
    child_argv: Sequence[str] | None = None,
    max_restarts: int = MAX_RESTARTS,
    backoff_base_s: float = RESTART_BACKOFF_S,
    backoff_max_s: float = RESTART_BACKOFF_MAX_S,
    tick_s: float = SUPERVISOR_TICK_S,
    wedge_startup_grace_s: float = WEDGE_STARTUP_GRACE_S,
    wedge_stale_observations: int = WEDGE_STALE_OBSERVATIONS,
    wedge_freshness_window_s: float = FRESH_WINDOW_S,
) -> int:
    # W3.04: an autonomous supervisor must contain its whole subtree (itself ->
    # watcher -> anything either spawns), not just the one watcher call site.
    bg.enforce_containment()
    root_path = _resolve_root(root)
    wdir = watcher_dir(root_path)
    wdir.mkdir(parents=True, exist_ok=True)
    config = _read_json(wdir / INSTALL_FILE) or {}
    if debounce_ms is None:
        debounce_ms = int(config.get("debounce_ms", DEFAULT_DEBOUNCE_MS))
    if heartbeat_interval is None:
        heartbeat_interval = float(config.get("heartbeat_interval", DEFAULT_HEARTBEAT_INTERVAL))
    if paths is None:
        paths = config.get("paths") or [str(root_path)]

    stop_marker = wdir / STOP_FILE
    child_stop_marker = wdir / WATCHER_STOP_FILE
    for marker in (stop_marker, child_stop_marker):
        try:
            marker.unlink()
        except OSError:
            pass

    # A fresh supervisor start is a deliberate run: re-baseline the harness
    # environment (documented remediation for an open harness-change drift).
    write_baseline(root_path, source="supervise")

    if child_argv is None:
        check = preflight(root_path)
        if not check["ok"]:
            print(f"[cosmos-supervisor] refusing to supervise: {check['reason']}", file=sys.stderr)
            return EX_ERROR
        child_argv = [
            config.get("python") or sys.executable,
            str(config.get("watcher_script") or _WATCHER_SCRIPT),
            "--repo",
            str(root_path),
            "--paths",
            *[str(p) for p in paths],
            "--debounce-ms",
            str(debounce_ms),
            "--heartbeat-interval",
            str(heartbeat_interval),
        ]

    my_pid = os.getpid()
    restarts = 0
    last_exit: int | None = None
    first_seen_at = _utcnow()
    child: subprocess.Popen[bytes] | None = None
    stopping = {"flag": False}
    drift_every_n = max(1, int(round(DRIFT_CHECK_PERIOD_S / max(tick_s, 0.01))))
    loops = 0
    # W3.04 wedge recovery state.
    #   stale_streak       consecutive stale observations this child has served;
    #                      drives the deterministic wedge threshold.
    #   wedged_recoveries  CUMULATIVE, never reset: truthful lifetime accounting
    #                      of how many wedge recoveries this supervisor has paid
    #                      for out of the shared restart budget.
    #   recovery_pending   TRANSIENT, one bit: set when a wedge is acted on,
    #                      cleared the moment its replacement publishes a fresh
    #                      heartbeat. It -- not the cumulative counter -- gates
    #                      RESOLVED and the success log, so a wedge yields
    #                      exactly one OPENED, one RESOLVED and one log line,
    #                      and every subsequent healthy tick is silent.
    stale_streak = 0
    wedged_recoveries = 0
    recovery_pending = False
    child_started = time.monotonic()
    # P0-03 attribution state (observability only -- no lifecycle effect):
    #   child_generation   increments at every SUCCESSFUL child spawn, so a
    #                      durable row can never be confused with the
    #                      replacement that inherits the pid slot later;
    #   sup_publish_onset  burst latch for supervisor-heartbeat publish
    #                      failures: one durable onset row, then silence
    #                      until a publish succeeds again, so a persistently
    #                      locked file cannot flood the durable sink.
    child_generation = 0
    sup_publish_onset = False

    def _note_sup_publish_error(exc: OSError) -> None:
        """P0-03: make a dropped supervisor heartbeat tick durably attributable.

        Burst latch: the FIRST failed publish of a burst emits one onset row
        carrying the genuine OSError class and message; subsequent failures
        are suppressed until a successful publish resets the latch, so a
        persistently locked file cannot flood the durable sink. The callback's
        own failure is swallowed by ``_write_json_or_skip`` and can never
        affect publication behaviour.
        """
        nonlocal sup_publish_onset
        if sup_publish_onset:
            return
        sup_publish_onset = True
        append_observed(
            root_path,
            kind=ALERT_SUPERVISOR_PUBLISH_FAILED,
            stage="supervisor-heartbeat-publish",
            detail=("supervisor heartbeat publish failed (onset of a failure "
                    "burst; later failures are suppressed until a publish "
                    "succeeds again)"),
            source="supervise",
            evidence={"supervisor_pid": my_pid,
                      "child_pid": child.pid if child is not None else None,
                      "generation": child_generation,
                      "target": str(wdir / SUPERVISOR_FILE),
                      "error_class": type(exc).__name__,
                      "error": str(exc)},
        )

    def _reset_child_state() -> None:
        """Every child creation starts from a clean child-relative baseline.

        W3.04 Option A / current-child identity: startup, stale-observation and
        recovery bookkeeping all describe THE CHILD, so none of it may leak
        from a dead watcher into the one that replaces it. The crash path used
        to reset only ``stale_streak``, so an ordinary crash-restart inherited
        its predecessor's ``child_started`` — the30 s startup grace had already
        expired before the replacement ever ran — and its ``recovery_pending``
        bit.

        ``recovery_pending`` is re-derived rather than blanked: a wedge recovery
        is pending exactly while THIS supervisor has acted on a wedge
        (``wedged_recoveries > 0``) and the durable alert is still open. That
        keeps the bit transient, keeps it child-relative, and makes the RESOLVED
        append and its one success log structurally impossible to separate —
        while still refusing to claim a recovery for a fresh supervisor that
        never performed one.
        """
        nonlocal child_started, stale_streak, recovery_pending
        child_started = time.monotonic()
        stale_streak = 0
        recovery_pending = (
            wedged_recoveries > 0
            and ALERT_WATCHER_WEDGED in open_alert_kinds(root_path)
        )

    def _handle(signum: int, frame: Any) -> None:  # pragma: no cover - signal path
        stopping["flag"] = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle)
        except (ValueError, OSError):  # pragma: no cover
            pass

    print(f"[cosmos-supervisor] supervise up pid={my_pid} root={root_path}", file=sys.stderr, flush=True)
    exit_code = EX_HEALTHY
    gave_up = False
    try:
        while not stopping["flag"] and not stop_marker.is_file():
            if child is None or child.poll() is not None:
                if child is not None:
                    last_exit = child.returncode
                    prior_child_pid = child.pid
                    restarts += 1
                    # P0-03: durable attribution for an ordinary child exit --
                    # previously stderr-only, surviving only inside
                    # supervisor.json which `finally` deletes at exit.
                    append_observed(
                        root_path,
                        kind=ALERT_CHILD_LIFECYCLE,
                        stage="child-exit",
                        detail=(f"watcher pid {prior_child_pid} exited rc={last_exit}; "
                                f"restart {restarts} of {max_restarts} follows "
                                f"(attribution record, not a classification)"),
                        source="supervise",
                        evidence={"supervisor_pid": my_pid,
                                  "child_pid": prior_child_pid,
                                  "generation": child_generation,
                                  "exit_code": last_exit,
                                  "restarts": restarts,
                                  "max_restarts": max_restarts},
                    )
                    if restarts > max_restarts:
                        print(
                            f"[cosmos-supervisor] watcher exited {restarts} times "
                            f"(last rc={last_exit}); giving up honestly",
                            file=sys.stderr,
                            flush=True,
                        )
                        exit_code = EX_NOT_RUNNING
                        gave_up = True
                        break
                    # bounded exponential backoff: base * 2^(n-1), capped
                    delay = min(backoff_base_s * (2 ** min(restarts - 1, 16)), backoff_max_s)
                    time.sleep(delay)
                    if stop_marker.is_file() or stopping["flag"]:
                        break
                try:
                    child = subprocess.Popen(list(child_argv), **_child_spawn_kwargs())
                except OSError as exc:
                    print(f"[cosmos-supervisor] cannot spawn watcher: {exc}", file=sys.stderr, flush=True)
                    last_exit = -1
                    restarts += 1
                    # P0-03: a spawn failure is durable and attributable
                    # (timestamp/PID/stage/error), not just a stderr line.
                    append_observed(
                        root_path,
                        kind=ALERT_CHILD_LIFECYCLE,
                        stage="spawn-failed",
                        detail=(f"watcher spawn failed: {type(exc).__name__}: {exc} "
                                f"(attempted generation {child_generation + 1})"),
                        source="supervise",
                        evidence={"supervisor_pid": my_pid,
                                  "attempted_generation": child_generation + 1,
                                  "error_class": type(exc).__name__,
                                  "error": str(exc),
                                  "prior_exit_code": last_exit,
                                  "restarts": restarts},
                    )
                    time.sleep(min(backoff_base_s, backoff_max_s))
                    continue
                child_generation += 1
                append_observed(
                    root_path,
                    kind=ALERT_CHILD_LIFECYCLE,
                    stage="spawn",
                    detail=(f"watcher spawned pid {child.pid} as generation "
                            f"{child_generation} "
                            + ("(initial)" if restarts == 0
                               else f"(after {restarts} restart(s))")),
                    source="supervise",
                    evidence={"supervisor_pid": my_pid,
                              "child_pid": child.pid,
                              "generation": child_generation,
                              "restarts": restarts,
                              "prior_exit_code": last_exit},
                )
                # Ordinary crash-restart: the PREVIOUS child's startup grace,
                # stale streak and recovery bit must not survive into this one.
                _reset_child_state()
            # ---- W3.04: alive-but-wedged child recovery --------------------
            # The child is running but its heartbeat stopped advancing. Health
            # already reports this truthfully ("running-degraded / watcher down
            # or wedged"); before this, nothing acted on it, so the daemon stayed
            # lost until a human noticed. Recover INSIDE the existing loop, so a
            # wedge never requires a second supervisor.
            elif child is not None:
                hb = _read_json(wdir / HEARTBEAT_FILE)
                # Current-child identity: only the CURRENT child's heartbeat is
                # evidence about the current child. A previous child's record
                # stays fresh for a whole freshness window after it dies and,
                # unfiltered, would keep this one "healthy", reset its stale
                # streak and defer a legitimate recovery indefinitely.
                if hb is not None and str(hb.get("pid")) != str(child.pid):
                    hb = None
                child_alive = child.poll() is None
                hb_age = _age_seconds((hb or {}).get("ts"))
                verdict = wedge_verdict(
                    heartbeat_age_s=hb_age,
                    child_alive=child_alive,
                    uptime_s=time.monotonic() - child_started,
                    consecutive_stale=stale_streak,
                    # Passed explicitly (not left to wedge_verdict's defaults)
                    # so the wedge contract is a single injectable set of
                    # parameters: production uses the module constants, while a
                    # regression test can drive a whole wedge -> recover ->
                    # stay-healthy cycle in seconds without weakening the
                    # thresholds the CLI actually runs with.
                    required=wedge_stale_observations,
                    startup_grace_s=wedge_startup_grace_s,
                    freshness_window_s=wedge_freshness_window_s,
                )
                if verdict in ("stale", "wedged"):
                    stale_streak += 1
                else:
                    if verdict == "healthy":
                        # The replacement has published a FRESH heartbeat, so the
                        # wedge condition is genuinely over. The open-alert set
                        # is the latch: it holds this kind until this very append,
                        # so one wedge yields exactly one RESOLVED and every later
                        # healthy tick is a no-op. (Gating on recovery_pending
                        # alone would strand the alert if the supervisor itself
                        # were ever restarted mid-recovery.)
                        recovered_pid = child.pid if child is not None else None
                        if ALERT_WATCHER_WEDGED in open_alert_kinds(root_path):
                            append_alert(
                                root_path, event="RESOLVED", kind=ALERT_WATCHER_WEDGED,
                                detail=(f"watcher pid {recovered_pid} heartbeat advancing "
                                        f"again after wedge recovery "
                                        f"#{wedged_recoveries} (cumulative)"),
                                source="supervise", state_from=STATE_DEGRADED, state_to=STATE_RUNNING,
                                evidence={"child_pid": recovered_pid,
                                          "recoveries_cumulative": wedged_recoveries},
                            )
                        if recovery_pending:
                            # One log line per recovery, never one per tick.
                            recovery_pending = False
                            print(f"[cosmos-supervisor] watcher healthy again after wedge "
                                  f"recovery #{wedged_recoveries} pid={recovered_pid}",
                                  file=sys.stderr, flush=True)
                    stale_streak = 0
                if verdict == "wedged":
                    recovery_pending = True
                    wedged_recoveries += 1
                    restarts += 1
                    # `stale_streak` was just incremented for THIS tick, so it
                    # now names the observation that crossed the threshold: the
                    # (required + 1)th — the 4th, after 3 already accumulated.
                    stale_txt = (
                        f"heartbeat stale {hb_age:.1f}s"
                        if hb_age is not None
                        else "no heartbeat published by the current child"
                    )
                    stale_origin = (
                        (f"({wedge_stale_observations} prior observations "
                         f"already accumulated, each > "
                         f"{wedge_freshness_window_s}s old)")
                        if hb_age is not None else
                        (f"({wedge_stale_observations} prior observations "
                         f"already accumulated with no heartbeat at all from "
                         f"the current child)")
                    )
                    append_alert(
                        root_path, event="OPENED", kind=ALERT_WATCHER_WEDGED,
                        detail=(f"watcher pid {child.pid} alive but {stale_txt}; "
                                f"observed at stale tick #{stale_streak} "
                                f"{stale_origin}"),
                        source="supervise", state_from=STATE_RUNNING, state_to=STATE_DEGRADED,
                        evidence={"child_pid": child.pid, "heartbeat_age_s": hb_age,
                                  "observed_at_stale_tick": stale_streak,
                                  "threshold_prior_observations": wedge_stale_observations,
                                  "action_lands_on_observed_stale_tick": (
                                      wedge_stale_observations + 1),
                                  "freshness_window_s": wedge_freshness_window_s,
                                  "startup_grace_s": wedge_startup_grace_s,
                                  "tick_s": tick_s,
                                  "min_silence_before_action_s": (
                                      wedge_min_silence_s(
                                          freshness_window_s=wedge_freshness_window_s,
                                          observations=wedge_stale_observations,
                                          tick_s=tick_s,
                                      )
                                  ),
                                  "min_action_age_from_spawn_s": (
                                      wedge_min_action_age_s(
                                          startup_grace_s=wedge_startup_grace_s,
                                          freshness_window_s=(
                                              wedge_freshness_window_s),
                                          observations=wedge_stale_observations,
                                          tick_s=tick_s,
                                      )
                                  ),
                                  # P0-03: honest durable git correlation -- an
                                  # unmatched in-flight git subprocess started by
                                  # THIS child is observable overlap evidence;
                                  # never a causal claim. Read-only enrichment.
                                  **({"git_correlation": _wg_corr}
                                     if (_wg_corr := wedge_git_correlation(
                                         root_path, child.pid)) is not None
                                     else {})},
                    )
                    print(f"[cosmos-supervisor] WATCHER_WEDGED pid={child.pid} "
                          f"{stale_txt}; observed at stale tick "
                          f"#{stale_streak} -> bounded stop",
                          file=sys.stderr, flush=True)
                    # The existing bounded stop path (graceful -> terminate ->
                    # kill), then the SAME restart budget as a crashed child.
                    level = _stop_child_graceful(child, child_stop_marker)
                    prior_wedge_pid = child.pid
                    child = None
                    if restarts > max_restarts:
                        print(f"[cosmos-supervisor] restart budget exhausted after "
                              f"{restarts} restarts (last rc={last_exit}); giving up honestly",
                              file=sys.stderr, flush=True)
                        exit_code = EX_NOT_RUNNING
                        gave_up = True
                        break
                    delay = min(backoff_base_s * (2 ** min(restarts - 1, 16)), backoff_max_s)
                    print(f"[cosmos-supervisor] wedge replacement: child stop={level}, "
                          f"backoff {delay:.1f}s", file=sys.stderr, flush=True)
                    time.sleep(delay)
                    if stop_marker.is_file() or stopping["flag"]:
                        break
                    try:
                        child = subprocess.Popen(list(child_argv), **_child_spawn_kwargs())
                    except OSError as exc:
                        print(f"[cosmos-supervisor] cannot spawn replacement watcher: {exc}",
                              file=sys.stderr, flush=True)
                        last_exit = -1
                        # P0-03: spawn-failure attribution for the wedge path.
                        append_observed(
                            root_path,
                            kind=ALERT_CHILD_LIFECYCLE,
                            stage="spawn-failed",
                            detail=(f"watcher spawn failed during wedge replacement: "
                                    f"{type(exc).__name__}: {exc} "
                                    f"(attempted generation {child_generation + 1})"),
                            source="supervise",
                            evidence={"supervisor_pid": my_pid,
                                      "attempted_generation": child_generation + 1,
                                      "prior_child_pid": prior_wedge_pid,
                                      "reason": "wedge-replacement",
                                      "error_class": type(exc).__name__,
                                      "error": str(exc),
                                      "restarts": restarts},
                        )
                        continue
                    child_generation += 1
                    # P0-03: the replacement's identity is durable: old pid ->
                    # new pid -> generation, so an old-PID failure row can
                    # never be attributed to this replacement.
                    append_observed(
                        root_path,
                        kind=ALERT_CHILD_LIFECYCLE,
                        stage="wedge-replacement",
                        detail=(f"watcher replaced after wedge: pid {prior_wedge_pid} "
                                f"-> pid {child.pid} (generation {child_generation}, "
                                f"stop level {level})"),
                        source="supervise",
                        evidence={"supervisor_pid": my_pid,
                                  "child_pid": child.pid,
                                  "prior_child_pid": prior_wedge_pid,
                                  "generation": child_generation,
                                  "restarts": restarts,
                                  "stop_level": level},
                    )
                    # Wedge replacement: full child-relative reset — fresh
                    # startup grace, cleared stale counter, recovery bit
                    # re-derived. The OPENED alert above is still open, so the
                    # bit comes back True: this replacement exists precisely to
                    # finish that recovery, and it is what pairs the single
                    # RESOLVED with the single success log.
                    _reset_child_state()
            loops += 1
            if loops % drift_every_n == 0:
                # automatic environment-change detection (LC1.23 #4): the
                # health probe maintains the durable alert record too.
                try:
                    probe = health(root_path)
                    if probe["drift_kinds"] or probe["crash_loop"]:
                        print(
                            f"[cosmos-supervisor] drift/health: {probe['state']} "
                            f"{probe['drift_kinds']}",
                            file=sys.stderr,
                            flush=True,
                        )
                except Exception as exc:  # noqa: BLE001 - never die over a probe
                    print(f"[cosmos-supervisor] health probe failed: {exc}", file=sys.stderr, flush=True)
            # W3.04: an unattended daemon must not die because its own heartbeat
            # file was momentarily locked by a reader. A dropped tick is
            # re-published on the next one; the alternative — dying — looks
            # identical to a dead watcher.
            # P0-03: the drop is now DURABLY attributable (onset row per
            # failure burst) through the on_error callback, while the publish
            # semantics stay exactly the `_write_json_or_skip` contract.
            if _write_json_or_skip(
                wdir / SUPERVISOR_FILE,
                {
                    "schema": SCHEMA_SUPERVISOR,
                    "pid": my_pid,
                    "child_pid": child.pid,
                    "child_alive": child.poll() is None,
                    "ts": _utcnow(),
                    "started_at": first_seen_at,
                    "restarts": restarts,
                    "last_exit_code": last_exit,
                    "state": "running",
                    "root": str(root_path),
                    "watcher_script": str(child_argv[1]) if len(child_argv) > 1 else None,
                },
                on_error=_note_sup_publish_error,
            ):
                sup_publish_onset = False
            # poll cadence: responsive to stop.request, cheap enough for 24/7
            for _ in range(max(1, int(tick_s / 0.25))):
                if stop_marker.is_file() or stopping["flag"]:
                    break
                time.sleep(min(0.25, tick_s))
    finally:
        if child is not None and child.poll() is None:
            level = _stop_child_graceful(child, child_stop_marker)
            print(f"[cosmos-supervisor] child stop: {level}", file=sys.stderr, flush=True)
        if gave_up:
            # Durable degraded evidence: a supervisor that exhausts its
            # restart budget must not look like a clean `stopped` service.
            try:
                prior_state = health(root_path, sync_alerts=False)["process_state"]
            except Exception:  # noqa: BLE001 - reporting must never block evidence
                prior_state = STATE_STOPPED
            note_supervisor_gave_up(
                root_path, restarts=restarts, last_exit=last_exit, state_from=prior_state
            )
        sup = _read_json(wdir / SUPERVISOR_FILE)
        if sup and sup.get("pid") == my_pid:
            try:
                (wdir / SUPERVISOR_FILE).unlink()
            except OSError:
                pass
        for marker in (stop_marker, child_stop_marker):
            try:
                marker.unlink()
            except OSError:
                pass
        print("[cosmos-supervisor] stopped", file=sys.stderr, flush=True)
    return exit_code


# ---------------------------------------------------------------------------
# rendering / CLI
# ---------------------------------------------------------------------------
def render_health(report: dict[str, Any]) -> str:
    lines = [
        f"watcher: {report['state']} (substate: {report.get('substate')})  "
        f"(automatic capture: {report['automatic_capture']})"
    ]
    if report.get("installed"):
        lines.append(
            f"  install:   os_install={report.get('os_install')} task={report.get('task_name')} "
            f"at={report.get('installed_at') or (report.get('install') or {}).get('installed_at')}"
        )
    else:
        lines.append("  install:   absent (opt-in service never installed)")
    sup = report.get("supervisor") or {}
    wch = report.get("watcher") or {}
    lines.append(
        f"  supervisor: pid={sup.get('pid')} alive={sup.get('alive')} fresh={sup.get('fresh')} "
        f"age={sup.get('age_seconds')} restarts={sup.get('restarts')}"
    )
    lines.append(
        f"  watcher:    pid={wch.get('pid')} alive={wch.get('alive')} fresh={wch.get('fresh')} "
        f"age={wch.get('age_seconds')} ticks={wch.get('ticks')}"
    )
    if report.get("drift_kinds"):
        lines.append(f"  drift:    {', '.join(report['drift_kinds'])}")
    if report.get("alerts_open"):
        lines.append(f"  alerts:   open={', '.join(report['alerts_open'])}")
    if report.get("crash_loop"):
        lines.append("  crash-loop marker present (restart budget exhausted)")
    for reason in report.get("reasons", []):
        lines.append(f"  reason:  {reason}")
    if report.get("hint"):
        lines.append(f"  hint:    {report['hint']}")
    return "\n".join(lines)


def _exit_for_state(state: str) -> int:
    """CLI exit code for an action report carrying an honest state."""
    return int(_EXIT_OF_STATE.get(state, EX_ERROR))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cosmos-daemon-supervisor",
        description="Install, supervise and health-check the Cosmos filesystem watcher (LC1.23).",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--root", type=Path, default=None, help="project (git) root; default: cwd")
        p.add_argument("--json", action="store_true")

    ins = sub.add_parser("install", help="install the supervised service (user-level scheduled task)")
    common(ins)
    ins.add_argument("--paths", nargs="+", default=None)
    ins.add_argument("--debounce-ms", type=int, default=DEFAULT_DEBOUNCE_MS)
    ins.add_argument("--heartbeat-interval", type=float, default=DEFAULT_HEARTBEAT_INTERVAL)
    ins.add_argument("--dry-run", action="store_true", help="render the plan without executing it")

    un = sub.add_parser("uninstall", help="stop, deregister and remove the install contract")
    common(un)
    un.add_argument("--dry-run", action="store_true")

    st = sub.add_parser("start", help="start the detached supervisor (no OS task change)")
    common(st)

    sp = sub.add_parser("stop", help="graceful stop (stop.request, then force if needed)")
    common(sp)

    rs = sub.add_parser("restart", help="stop then start")
    common(rs)

    common(sub.add_parser("status", help="honest lifecycle state + install contract"))
    common(sub.add_parser("health", help="health probe for process/heartbeat/drift monitoring"))
    common(sub.add_parser("alerts", help="durable environment-change alert record (alerts.jsonl)"))

    sv = sub.add_parser("supervise", help="internal: supervised restart loop for the watcher")
    common(sv)
    sv.add_argument("--paths", nargs="+", default=None)
    sv.add_argument("--debounce-ms", type=int, default=None)
    sv.add_argument("--heartbeat-interval", type=float, default=None)
    sv.add_argument("--child-json", default=None, help="JSON array: alternate child command (tests)")
    sv.add_argument("--max-restarts", type=int, default=MAX_RESTARTS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    root = args.root
    if args.action == "install":
        report = install(
            root,
            paths=args.paths,
            debounce_ms=args.debounce_ms,
            heartbeat_interval=args.heartbeat_interval,
            dry_run=args.dry_run,
        )
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else _render_install(report))
        if report["state"] == "cannot-install":
            return EX_ERROR
        return EX_HEALTHY if report["os_install"] == "executed" else EX_NOT_RUNNING
    if args.action == "uninstall":
        report = uninstall(root, dry_run=args.dry_run)
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else _render_install(report))
        return EX_HEALTHY
    if args.action == "start":
        report = start(root)
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else _render_install(report))
        return _exit_for_state(report["state"])
    if args.action == "stop":
        report = stop(root)
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else _render_install(report))
        return EX_HEALTHY
    if args.action == "restart":
        report = restart(root)
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else _render_install(report))
        return _exit_for_state(report["state"])
    if args.action in ("status", "health"):
        report = status(root) if args.action == "status" else health(root)
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else render_health(report))
        return int(report["exit_code"])
    if args.action == "alerts":
        records = _read_alerts(root)
        if args.json:
            print(json.dumps(records, indent=2, sort_keys=True))
        elif not records:
            print("alerts: none recorded")
        else:
            for rec in records:
                print(
                    f"{rec.get('ts')} {rec.get('event')} {rec.get('kind')} "
                    f"{rec.get('state_from')}->{rec.get('state_to')} {rec.get('detail')}"
                )
        return EX_HEALTHY
    if args.action == "supervise":
        child = json.loads(args.child_json) if args.child_json else None
        return supervise(
            root,
            paths=args.paths,
            debounce_ms=args.debounce_ms,
            heartbeat_interval=args.heartbeat_interval,
            child_argv=child,
            max_restarts=args.max_restarts,
        )
    return EX_ERROR


def _render_install(report: dict[str, Any]) -> str:
    lines = [f"install: {report.get('state')} — {report.get('reason', '')}"]
    for result in report.get("results", []):
        argv = result.get("argv")
        if argv:
            status = "executed" if result.get("executed") else result.get("skipped", "skipped")
            lines.append(f"  [{result['id']}] {status}: {' '.join(str(a) for a in argv)}")
            if result.get("stderr_tail") and result.get("ok") is False:
                lines.append(f"      stderr: {result['stderr_tail'][:200]}")
    if report.get("plan") and not report.get("results"):
        for entry in report["plan"]:
            lines.append(f"  plan [{entry['id']}]: {entry.get('description')}")
    if report.get("hint"):
        lines.append(f"  hint: {report['hint']}")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
