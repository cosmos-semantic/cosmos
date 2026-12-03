"""Cosmos 1.5 capture-bridge filesystem watcher (AC-018).

Implements the contract documented for the continuous-capture trigger:
  - Subscribes to filesystem events under one or more watched paths
  - Debounces bursts per (abs_path) so a save-bombardment collapses to
    one event
  - Emits a schema-compliant event node + event.touches edge into
    <repo>/.cosmos/graph.json, mirroring tools/cosmos_capture_hook.py
  - Idempotent: re-running for the same (path, mtime_ns) does not
    duplicate
  - Refuses to write if the candidate graph would be malformed (refusal-
    on-malformed rule; original file is left untouched)
  - Atomic write via .tmp + os.replace
  - Exit codes 0..6 (see EX_OK..EX_VALIDATION below)

Read scope:  files under --paths (for stat), .cosmos/graph.json
Write scope: .cosmos/graph.json ONLY
              (the watcher's job is to *capture* events, not to mutate
              the project source tree)
             .cosmos/watcher/heartbeat.json ONLY
              (LC1.23: the watcher's own liveness heartbeat, consumed by
              tools/cosmos_daemon_supervisor.py health/status; never
              .cosmos/run-monitor, which belongs to the run monitor)
             .cosmos/watcher/baseline.json + alerts.jsonl ONLY (created/
              maintained through tools/cosmos_daemon_supervisor.py): the
              harness baseline and the durable environment-change alert
              record — the watcher re-checks drift on every heartbeat, so
              root-moved / permissions-lost / harness-change / graph-missing
              surface automatically while it runs (LC1.23 #4).
             .cosmos/watcher/watcher-stop.request is REMOVED at startup and
              polled while running: the supervisor writes it to request a
              graceful stop (final heartbeat + clean observer shutdown).

This module is a sibling of cosmos15_operator.py and cosmos_capture_hook.py.
It does not import from or modify the frozen Cosmos 1.5 core.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

# Sibling imports — same pattern as cosmos_capture_hook.py.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_COSMOS_ROOT = os.path.dirname(_THIS_DIR)
if _COSMOS_ROOT not in sys.path:
    sys.path.insert(0, _COSMOS_ROOT)

from tools.validate_ontology import validate_graph  # noqa: E402
from tools.reference_repository_projection import stable_cosmos_ref  # noqa: E402

try:
    from watchdog.events import FileSystemEventHandler  # noqa: E402
    from watchdog.observers import Observer  # noqa: E402
except ImportError as _exc:  # pragma: no cover - watchdog is a hard dep here
    print(
        f"[cosmos-fs-watcher] watchdog is required: {_exc}\n"
        f"  install with: py -3.12 -m pip install watchdog",
        file=sys.stderr,
    )
    raise


# --- Exit codes (parallel to capture-hook; distinct names) ----------------
EX_OK = 0           # success (or idempotence hit, silent)
EX_BUG = 1          # internal bug / unexpected exception
EX_NO_REPO = 2      # --repo does not exist or is not a directory
EX_NO_GRAPH = 3     # no .cosmos/graph.json in --repo
EX_MALFORMED = 4    # candidate graph failed schema validation
EX_WRITE = 5        # atomic write failed
EX_VALIDATION = 6   # explicit validate-on-disk step refused the result

# --- Heartbeat (LC1.23 process health) ------------------------------------
# The daemon writes <repo>/.cosmos/watcher/heartbeat.json every
# heartbeat_interval seconds while it runs and a final "stopped" record on
# shutdown, so the supervisor's health probe can distinguish a live watcher
# from a dormant one. The heartbeat never touches graph.json.
HEARTBEAT_RELATIVE_PATH = os.path.join(".cosmos", "watcher", "heartbeat.json")
HEARTBEAT_SCHEMA = "cosmos.watcher-heartbeat/1"
DEFAULT_HEARTBEAT_INTERVAL = 5.0
# W3.04: bounded retry window for the atomic heartbeat publish. Measured on the
# operator's host: 167/200 os.replace calls were refused while a concurrent
# reader held the destination, so one attempt is not a real attempt.
#
# The budget must stay far BELOW the health probe's freshness window (15 s),
# because blocking longer than that would make a slow publish look exactly like
# a dead watcher: an earlier 12-attempt/~19.5 s window did precisely that and
# turned a momentary lock into a false "running-degraded". ~0.45 s total is
# enough to clear a momentary holder, and the next tick re-publishes anyway.
_HEARTBEAT_PUBLISH_ATTEMPTS = 4
_HEARTBEAT_PUBLISH_BACKOFF_S = 0.05  # 0.05+0.10+0.15 = ~0.30s between attempts
STOP_FILE_RELATIVE_PATH = os.path.join(".cosmos", "watcher", "watcher-stop.request")


def _stop_file_path(repo_root: str, override: str | None = None) -> str:
    if override:
        return os.path.abspath(override)
    return os.path.join(os.path.abspath(repo_root), STOP_FILE_RELATIVE_PATH)


def _lc123_init(repo_root: str) -> None:
    """Record the harness baseline (if none exists) before watching.

    Imported lazily from the supervisor module (LC1.23): the baseline is what
    the drift detector compares against on every heartbeat. Guarded so a
    supervisor-module problem can never take the watcher down.
    """
    try:
        from tools import cosmos_daemon_supervisor as _sup

        _sup.ensure_baseline(repo_root, source="watcher")
    except Exception as exc:  # noqa: BLE001 - observability, never fatal
        print(f"[cosmos-fs-watcher] baseline init failed: {exc}", file=sys.stderr)


_last_drift_print: set[str] = set()


def _lc123_record(repo_root: str, trigger: str, result: str,
                  detail: dict | None = None,
                  fs_context: dict | None = None) -> None:
    """Append one G3 auto-trigger firing record (best-effort, never raises).

    Writes ``.cosmos/triggers/filesystem-watcher.jsonl`` through the shared
    ``record_trigger`` writer (LC1.33 LP3 handoff to C5b). A record that
    cannot be appended must never disturb the watcher, so every failure —
    including the lazy import itself — is swallowed.

    P0-03 (DEC-2026-1006-01 K.4): this is the filesystem-watcher path, so the
    capture-path git subprocess is durably observed (``observe_git=True``).
    ``fs_context`` (when the firing was triggered by a filesystem event)
    carries the sanitized event identity (action, repo-relative path,
    mtime_ns, correlation_id) that links the git observation to the fs event.
    """
    try:
        from tools.cosmos_session_start import record_trigger

        record_trigger(
            Path(repo_root),
            "filesystem-watcher",
            trigger,
            result,
            source="tools/cosmos_fs_watcher.py run_daemon",
            detail=detail,
            observe_git=True,
            fs_context=fs_context,
        )
    except Exception:  # noqa: BLE001 - firing records are best-effort by contract
        pass


def _lc123_drift_check(repo_root: str) -> None:
    """Run the supervisor health probe: automatic environment-change detection.

    health() opens/resolves durable alerts in .cosmos/watcher/alerts.jsonl
    (deduplicated), so drift observed while only the watcher is running still
    leaves a durable alert record. Guarded: never fatal for the watcher; the
    stderr note prints once per drift-kind change, not once per beat.
    """
    global _last_drift_print
    try:
        from tools import cosmos_daemon_supervisor as _sup

        probe = _sup.health(repo_root)
        kinds = frozenset(probe.get("drift_kinds") or ())
        if kinds != _last_drift_print:
            _last_drift_print = set(kinds)
            if kinds:
                print(
                    f"[cosmos-fs-watcher] drift detected: {sorted(kinds)} "
                    f"(state={probe['state']})",
                    file=sys.stderr,
                    flush=True,
                )
    except Exception as exc:  # noqa: BLE001 - observability, never fatal
        print(f"[cosmos-fs-watcher] drift check failed: {exc}", file=sys.stderr)


# --- Test hook --------------------------------------------------------------
# Lets a smoke driver stop the running observer without raising SIGINT
# (which on Windows under PowerShell terminates the whole process). The
# smoke imports _register_observer_for_test and calls it with the
# observer that run_daemon just started, then calls observer.stop() from
# a separate thread. Daemon's finally block then runs cleanly.
_current_observer = None  # type: ignore[var-annotated]


def _register_observer_for_test(observer) -> None:
    """Capture the live observer so a smoke can stop it without a signal.

    Only used by smoke_ac019_daemon.py. No production code path touches
    _current_observer. The hook is read by a single smoke and is not part
    of the public API.
    """
    global _current_observer
    _current_observer = observer


# --- Action mapping --------------------------------------------------------
# watchdog's event class names → our compact action tokens.
_ACTION_MAP: dict[str, str] = {
    "created": "created",
    "modified": "modified",
    "deleted": "deleted",
    "moved": "moved",
}


# Default ignore set: path parts we never want to capture into Cosmos.
# - .cosmos:        self-referential (the watcher writes to graph.json)
# - .git:           git internals; the git hook is the authoritative bridge
# - node_modules:   vendored dependencies (not project knowledge)
# - dist, .runtime: build outputs
DEFAULT_IGNORED_PARTS: frozenset[str] = frozenset({
    ".cosmos", ".git", "node_modules", "dist", ".runtime",
})


def _is_ignored(abs_path: str) -> bool:
    """True if any path part of abs_path is in the default ignore set."""
    parts = abs_path.replace("\\", "/").split("/")
    return any(p in DEFAULT_IGNORED_PARTS for p in parts)


def _utcnow_iso() -> str:
    """ISO-8601 UTC timestamp with 'Z' suffix (same shape as the hook)."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --- Graph I/O (mirror of capture-hook so the two bridges are swappable) --
def _read_graph(graph_path: str) -> list[dict]:
    with open(graph_path, "r", encoding="utf-8") as fh:
        raw = fh.read()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Defensive: trailing garbage after the closing ] (e.g. from a partial
        # OS temp-file rename leaking into the file). Walk to find the first
        # complete root array and truncate there.
        depth = 0
        in_str = False
        escape = False
        for i, ch in enumerate(raw):
            if escape:
                escape = False
                continue
            if in_str:
                if ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
                continue
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    clean = raw[: i + 1]
                    print(
                        f"[cosmos-fs-watcher] WARNING: graph.json had trailing garbage "
                        f"({len(raw) - i - 1} chars); auto-truncated and re-parsed.",
                        flush=True,
                    )
                    return json.loads(clean)
        raise  # If we still can't parse, re-raise the original error


def _atomic_write_graph(graph_path: str, records: list[dict]) -> None:
    """Atomic write: .tmp + os.replace. Never leaves a .tmp on success."""
    tmp = graph_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(records, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, graph_path)


# --- Heartbeat I/O (LC1.23) -----------------------------------------------
def _heartbeat_path(repo_root: str, override: str | None = None) -> str:
    if override:
        return os.path.abspath(override)
    return os.path.join(os.path.abspath(repo_root), HEARTBEAT_RELATIVE_PATH)


# --- P0-03 durable attribution (DEC-2026-1006-01 K.4) ------------------------
# Burst latch keyed by target path: exactly ONE durable onset row per publish
# failure burst, then silence until a publish succeeds again (and clears the
# latch). A persistently locked file must not flood alerts.jsonl -- the same
# record the health probe reads.
_PUBLISH_FAILURE_ONSET: dict[str, bool] = {}


def _record_observed_failure(
    root: str,
    *,
    kind: str,
    stage: str,
    detail: str,
    evidence: dict,
) -> bool:
    """Append one durable OBSERVED attribution row to the authoritative sink
    (``.cosmos/watcher/alerts.jsonl`` via the supervisor's ``append_observed``).

    Never raises: telemetry failure must not change watcher lifecycle
    behaviour. The row automatically embeds the capture-path git subprocess
    identity as ``git_correlation`` -- ONLY when a git operation is genuinely
    in-flight at the moment of failure (started, no terminal row yet), never a
    previously completed operation -- with ``claim: "correlation-only"``.
    Temporal overlap is correlation, never causation.
    """
    try:
        from tools import cosmos_daemon_supervisor as _sup
        payload = dict(evidence)
        try:
            from tools import cosmos_session_start as _sess
            git = _sess._git_inflight_snapshot()
        except Exception:  # noqa: BLE001 - correlation is best-effort context
            git = None
        if git:
            payload["git_correlation"] = git
            payload["claim"] = "correlation-only"
        _sup.append_observed(
            root, kind=kind, stage=stage, detail=detail,
            source="fs-watcher", evidence=payload,
        )
        return True
    except Exception as exc:  # noqa: BLE001 - telemetry never propagates
        print(f"[cosmos-fs-watcher] attribution write failed: {exc}", file=sys.stderr)
        return False


def _record_heartbeat_failure(
    payload: dict, path: str, stage: str, exc: OSError, *, attempts: int
) -> None:
    """Durable, attributable record for a heartbeat publish failure (onset).

    The burst latch (``_PUBLISH_FAILURE_ONSET``) guarantees exactly one onset
    row per failure burst; a later successful publish clears the latch so an
    independent burst gets a fresh row. Never raises.
    """
    if _PUBLISH_FAILURE_ONSET.get(path):
        return  # already attributed this burst; keep the durable sink bounded
    _PUBLISH_FAILURE_ONSET[path] = True
    try:
        root = payload.get("repo") or os.path.abspath(
            os.path.join(os.path.dirname(path), os.pardir, os.pardir)
        )
        _record_observed_failure(
            root,
            kind="heartbeat-publish-failed",
            stage=stage,
            detail=(f"watcher heartbeat publish failed at {stage}: "
                    f"{type(exc).__name__}: {exc}"),
            evidence={
                "error_class": type(exc).__name__,
                "error": str(exc),
                "attempts": attempts,
                "target": str(path),
                "watcher_pid": payload.get("pid"),
                "heartbeat_state": payload.get("state"),
                "ticks": payload.get("ticks"),
                "events": payload.get("events"),
                "last_event_at": payload.get("last_event_at"),
            },
        )
    except Exception as exc2:  # noqa: BLE001 - `_write_heartbeat` never raises
        print(f"[cosmos-fs-watcher] attribution write failed: {exc2}", file=sys.stderr)


def _record_capture_failure(
    repo_root: str, *, stage: str, path: str, action: str, mtime_ns: int,
    exc: BaseException | None, exit_code: int | None,
) -> None:
    """Durable, attributable record for a watcher capture/publication failure.

    The ``fs_event`` evidence carries the exact idempotence-key preimage that
    becomes the graph ``event_id`` when the capture succeeds, so the filesystem
    activity that triggered the failure is durably identifiable. Never raises.
    """
    if exc is not None:
        message = f"{type(exc).__name__}: {exc}"
    else:
        message = f"capture publish refused with exit code {exit_code}"
    _record_observed_failure(
        repo_root,
        kind="capture-publish-failed",
        stage=stage,
        detail=f"watcher capture publish failed at {stage} for {action} {path}: {message}",
        evidence={
            "error_class": type(exc).__name__ if exc is not None else None,
            "error": message,
            "exit_code": exit_code,
            "fs_event": {
                "action": action,
                "path": str(path),
                "mtime_ns": mtime_ns,
                "idempotence_key": f"{action}:{path}:{mtime_ns}",
            },
        },
    )


def _fs_event_context(repo_root: str, abs_path: str, action: str,
                      mtime_ns: int) -> dict[str, Any]:
    """P0-03: sanitized filesystem-event identity for durable correlation.

    Returns the same identity ``_capture_event`` derives for the graph event
    node: ``event_id = stable_cosmos_ref(f"fs.{action}.{abs_path}.{mtime_ns}")``
    using the ABSOLUTE path. The readable repo-relative ``path`` is separate
    metadata and never replaces the production event_id.
    """
    from tools.reference_repository_projection import stable_cosmos_ref
    event_id = stable_cosmos_ref(f"fs.{action}.{abs_path}.{mtime_ns}")
    try:
        rel_path = os.path.relpath(abs_path, repo_root)
    except (TypeError, ValueError):
        rel_path = abs_path
    return {
        "action": action,
        "path": rel_path,  # readable metadata only
        "abs_path": abs_path,  # the exact path the event_id was derived from
        "mtime_ns": mtime_ns,
        "event_id": event_id,
        # correlation_id is retained as an explicit alias of the production
        # event_id (same value) so existing consumers keep working.
        "correlation_id": event_id,
    }


def _write_heartbeat(path: str, payload: dict) -> bool:
    """Atomic heartbeat write; never raises into the loop.

    W3.04: the same Windows lock the supervisor hit applies here. ``os.replace``
    is refused whenever another handle holds ``heartbeat.json`` without
    ``FILE_SHARE_DELETE``, and a single failed attempt used to leave the
    heartbeat stale until the process was restarted — which the health probe
    then reports as "watcher down or wedged". Now the staging file is unique
    per write, the replace retries across a bounded window, and a tick that
    still cannot publish says so on stderr and returns False. Returns True when
    the heartbeat was published.
    """
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError as exc:
        print(f"[cosmos-fs-watcher] heartbeat dir failed: {exc}", file=sys.stderr)
        _record_heartbeat_failure(payload, path, "heartbeat-dir-create", exc, attempts=1)
        return False
    tmp = f"{path}.{os.getpid()}.tmp"
    where = "heartbeat-tmp-write"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        where = "heartbeat-replace"
        last: OSError | None = None
        for attempt in range(_HEARTBEAT_PUBLISH_ATTEMPTS):
            try:
                os.replace(tmp, path)
                # A publish just succeeded: this burst is over. Clear the
                # attribution latch so the NEXT burst gets a fresh onset row.
                _PUBLISH_FAILURE_ONSET.pop(path, None)
                return True
            except PermissionError as exc:
                last = exc
                if attempt == _HEARTBEAT_PUBLISH_ATTEMPTS - 1:
                    break
                time.sleep(_HEARTBEAT_PUBLISH_BACKOFF_S * (attempt + 1))
        raise last if last is not None else OSError(f"could not publish {path}")
    except OSError as exc:
        print(f"[cosmos-fs-watcher] heartbeat write failed: {exc}", file=sys.stderr)
        _record_heartbeat_failure(
            payload, path, where, exc,
            attempts=_HEARTBEAT_PUBLISH_ATTEMPTS if where == "heartbeat-replace" else 1,
        )
        return False
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _read_json_file(path: str) -> dict | None:
    """Best-effort read of a small JSON object; never raises."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# --- startup liveness (W3.04 Option A) --------------------------------------
class _StartupLiveness:
    """Publish a truthful ``state: "starting"`` heartbeat across startup.

    ``validate_graph`` is the expensive preflight — measured on the operator's
    host at 42-75 s cold / 24.7-28.3 s warm. It used to run BEFORE any
    heartbeat was written, so for that whole window the supervisor saw only a
    stale-or-absent record, passed its 30 s startup grace, reached the action
    threshold and killed a watcher that was healthy and merely busy. Removing
    THAT cascade — not speeding up the graph — is what this class does.

    What it claims, and nothing more:

    * ``state = "starting"``     — this process is alive and starting up;
    * ``phase``                  — where startup is (``preflight`` /
      ``observer-init``);
    * ``preflight``              — ``in-progress`` or ``passed``;
    * ``capture = "not-ready"``  — ALWAYS. Starting never means capture works.

    It never writes ``state: "running"``. Only the daemon's own publisher does,
    and only after preflight AND observer initialization have both succeeded.

    Exactly one publisher writes the file at any instant: every write takes
    :attr:`_lock`, and :meth:`retire` takes that same lock to close the gate
    and join the refresh thread before the daemon publishes its first
    ``running`` beat.
    """

    def __init__(
        self,
        hb_path: str,
        *,
        interval: float,
        repo_root: str,
        watched: list[str] | None = None,
        debounce_ms: int = 0,
    ) -> None:
        self._path = hb_path
        self._interval = float(interval or 0.0)
        self._repo = os.path.abspath(repo_root)
        self._watched = [os.path.abspath(p) for p in (watched or [repo_root])]
        self._debounce_ms = int(debounce_ms)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._retired = False
        self._phase = "preflight"
        self._preflight = "in-progress"
        self._thread: threading.Thread | None = None

    # -- reporting ---------------------------------------------------------
    @property
    def retired(self) -> bool:
        return self._retired

    @property
    def phase(self) -> str:
        return self._phase

    def _payload(self, state: str, *, exit_code: int | None = None) -> dict:
        payload: dict = {
            "schema": HEARTBEAT_SCHEMA,
            "state": state,
            "pid": os.getpid(),
            "repo": self._repo,
            "ts": _utcnow_iso(),
            "phase": self._phase,
            "preflight": self._preflight,
            # `starting` never implies the observer exists; a terminal record
            # from a run that never reached the daemon says the same thing.
            "capture": "not-ready" if state == "starting" else "never-operational",
            "ticks": 0,
            "events": 0,
            "last_event_at": None,
            "debounce_ms": self._debounce_ms,
            "watched": self._watched,
        }
        if exit_code is not None:
            payload["startup_exit_code"] = exit_code
        return payload

    # -- lifecycle ---------------------------------------------------------
    def begin(self, *, phase: str = "preflight") -> bool:
        """Publish the first ``starting`` beat BEFORE preflight, then refresh."""
        with self._lock:
            if self._retired:
                return False
            self._phase = phase
            published = _write_heartbeat(self._path, self._payload("starting"))
        if self._interval > 0 and self._thread is None:
            self._thread = threading.Thread(
                target=self._loop, name="cosmos-watcher-startup", daemon=True
            )
            self._thread.start()
        return published

    def set_phase(self, phase: str, *, preflight: str | None = None) -> bool:
        """Advance the startup phase and publish it immediately."""
        with self._lock:
            if self._retired:
                return False
            self._phase = phase
            if preflight is not None:
                self._preflight = preflight
            return _write_heartbeat(self._path, self._payload("starting"))

    def _loop(self) -> None:
        # Bounded periodic refresh: one beat per heartbeat interval, so the
        # record stays inside FRESH_WINDOW_S for as long as startup takes.
        while not self._stop.wait(max(self._interval, 0.25)):
            with self._lock:
                if self._retired:
                    return
                _write_heartbeat(self._path, self._payload("starting"))

    def retire(self) -> bool:
        """Hand the file over to the daemon's normal publisher.

        Closes the gate under the very lock every startup write takes, then
        joins the refresh thread, so no ``starting`` beat can land after this
        returns: the daemon's first ``running`` write is never raced. Idempotent.
        """
        with self._lock:
            if self._retired:
                return False
            self._retired = True
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        return True

    def finish(self, exit_code: int, reason: str) -> bool:
        """Terminal record for a run that never reached the daemon publisher.

        A failed preflight must leave ``state != "running"`` behind it — never
        a ``starting`` beat ageing in place where it could read as a watcher
        that is still coming up. Idempotent, and it refuses to clobber a record
        another live process has published since :meth:`begin`.
        """
        with self._lock:
            if self._retired:
                return False
            current = _read_json_file(self._path)
            owner = (current or {}).get("pid")
            if owner is not None and str(owner) != str(os.getpid()):
                # Another publisher owns this file now; its record is the
                # truthful one and destroying it would misreport a live daemon.
                self._retired = True
                self._stop.set()
                published = False
            else:
                self._phase = reason
                self._preflight = "failed"
                published = _write_heartbeat(
                    self._path, self._payload("stopped", exit_code=exit_code)
                )
                self._retired = True
                self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        return published


def _find_repo_artifact(records: list[dict]) -> dict:
    """Same lookup the git hook uses: one source-tree artifact node."""
    for r in records:
        if (
            r.get("record_type") == "node"
            and r.get("node_type") == "artifact"
            and r.get("artifact_type") == "software.source_tree"
        ):
            return r
    raise LookupError("no source-tree artifact node in graph.json")


def _find_operator_actor(records: list[dict]) -> str | None:
    """Best-effort lookup of the operator actor for provenance.source."""
    for r in records:
        if r.get("record_type") == "node" and r.get("node_type") == "actor":
            return r.get("id")
    return None


def _has_id(records: list[dict], record_id: str) -> bool:
    return any(r.get("id") == record_id for r in records)


# --- Builders (mirror capture-hook shapes; payload differs) ---------------
def _build_event_node(
    *,
    event_id: str,
    action: str,
    abs_path: str,
    mtime_ns: int,
    repo_artifact_id: str,
) -> dict:
    """Schema-compliant event node for a single filesystem event."""
    node: dict[str, Any] = {
        "id": event_id,
        "schema": "cosmos.event/1",
        "record_type": "node",
        "node_type": "event",
        "event_type": f"file.{action}",
        "summary": f"file.{action} {abs_path}",
        "occurred_at": _utcnow_iso(),
        "subject_refs": [repo_artifact_id],
        "authority": {
            "class": "external",
            "source": {
                "system": "watchdog",
                "uri": "fs://local",
                "external_id": f"{abs_path}@{mtime_ns}",
                "display": f"file.{action}",
            },
        },
        "temporal": {
            "created_at": _utcnow_iso(),
            "observed_at": _utcnow_iso(),
        },
        "provenance": [
            {
                "relation": "observed_from",
                "source": {
                    "system": "watchdog",
                    "uri": "fs://local",
                },
                "observed_at": _utcnow_iso(),
                "note": f"filesystem watcher debounced {action} on {abs_path}",
            }
        ],
        "payload": {
            "abs_path": abs_path,
            "action": action,
            "mtime_ns": mtime_ns,
            "source": "fs.watcher",
        },
    }
    return node


def _build_touches_edge(
    *,
    edge_id: str,
    event_id: str,
    repo_artifact_id: str,
    operator_actor_id: str | None,
    abs_path: str,
    action: str,
) -> dict:
    """Schema-compliant event.touches edge (event -> repo artifact)."""
    edge: dict[str, Any] = {
        "id": edge_id,
        "schema": "cosmos.edge/1",
        "record_type": "edge",
        "relation_type": "event.touches",
        "source": event_id,
        "target": repo_artifact_id,
        "authority": {"class": "cosmos"},
        "temporal": {"created_at": _utcnow_iso()},
        "provenance": [
            {
                "relation": "created_by",
                "source": operator_actor_id or {
                    "system": "cosmos",
                    "uri": "tools/cosmos_fs_watcher.py",
                },
                "observed_at": _utcnow_iso(),
                "note": f"filesystem watcher linked file.{action} to artifact",
            }
        ],
        "qualifiers": {
            "abs_path": abs_path,
            "action": action,
        },
    }
    return edge


# --- Capture primitive (the unit of work; same shape as the hook's) -------
def _capture_event(
    *,
    repo_root: str,
    action: str,
    abs_path: str,
    mtime_ns: int,
) -> int:
    """Append one event node + one event.touches edge to <repo>/.cosmos/graph.json.

    Idempotent: if the event_id already exists, returns EX_OK silently.
    Refusal-on-malformed: candidate is validated before atomic write;
    on failure the original .cosmos/graph.json is left untouched.
    """
    try:
        graph_path = os.path.join(repo_root, ".cosmos", "graph.json")
        if not os.path.isfile(graph_path):
            print(
                f"[cosmos-fs-watcher] no .cosmos/graph.json in {repo_root}",
                file=sys.stderr,
            )
            return EX_NO_GRAPH

        records = _read_graph(graph_path)
        repo_artifact = _find_repo_artifact(records)
        repo_artifact_id = repo_artifact["id"]
        operator_actor_id = _find_operator_actor(records)

        # Idempotence key: same (kind, path, mtime_ns) → same event_id.
        # Re-emitted events with the same mtime collapse to a no-op.
        event_id = stable_cosmos_ref(
            f"fs.{action}.{abs_path}.{mtime_ns}"
        )
        edge_id = stable_cosmos_ref(f"edge.event.touches.{event_id}")

        if _has_id(records, event_id):
            # already captured; do not duplicate
            return EX_OK

        event_node = _build_event_node(
            event_id=event_id,
            action=action,
            abs_path=abs_path,
            mtime_ns=mtime_ns,
            repo_artifact_id=repo_artifact_id,
        )
        edge = _build_touches_edge(
            edge_id=edge_id,
            event_id=event_id,
            repo_artifact_id=repo_artifact_id,
            operator_actor_id=operator_actor_id,
            abs_path=abs_path,
            action=action,
        )

        candidate = records + [event_node, edge]

        # Refusal-on-malformed: validate before atomic write.
        tmp_validate = graph_path + ".validate.tmp"
        with open(tmp_validate, "w", encoding="utf-8") as fh:
            json.dump(candidate, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        try:
                    errors = validate_graph(Path(tmp_validate))
        finally:
            try:
                os.remove(tmp_validate)
            except OSError:
                pass
        if errors:
            print(
                f"[cosmos-fs-watcher] refusing to write malformed graph: "
                f"{len(errors)} error(s); first: {errors[0][:200]}",
                file=sys.stderr,
            )
            return EX_MALFORMED

        try:
            _atomic_write_graph(graph_path, candidate)
        except OSError as exc:
            print(
                f"[cosmos-fs-watcher] atomic write failed: {exc}",
                file=sys.stderr,
            )
            return EX_WRITE

        return EX_OK
    except LookupError as exc:
        print(f"[cosmos-fs-watcher] {exc}", file=sys.stderr)
        return EX_NO_GRAPH
    except Exception as exc:  # noqa: BLE001 - mirror hook's defensive net
        print(f"[cosmos-fs-watcher] unexpected error: {exc!r}", file=sys.stderr)
        return EX_BUG


# --- Debouncer ------------------------------------------------------------
class _Debouncer:
    """Collapse bursts of FS events per (abs_path) into a single flush."""

    def __init__(self, *, debounce_ms: int, sink) -> None:
        self._debounce_s = max(debounce_ms, 0) / 1000.0
        self._sink = sink
        self._lock = threading.Lock()
        self._timers: dict[str, threading.Timer] = {}
        self._pending: dict[str, dict[str, Any]] = {}

    def schedule(self, abs_path: str, action: str, mtime_ns: int) -> None:
        with self._lock:
            # Coalesce: if a flush is already scheduled for this path,
            # remember the *latest* action and mtime. This matches what
            # users expect from "save the file" — a stream of modified
            # events should collapse to one.
            existing = self._pending.get(abs_path)
            if existing is None or mtime_ns >= existing["mtime_ns"]:
                self._pending[abs_path] = {
                    "action": action,
                    "mtime_ns": mtime_ns,
                }
            timer = self._timers.get(abs_path)
            if timer is not None:
                timer.cancel()
            t = threading.Timer(
                self._debounce_s, self._flush, args=(abs_path,)
            )
            t.daemon = True
            self._timers[abs_path] = t
            t.start()

    def _flush(self, abs_path: str) -> None:
        with self._lock:
            entry = self._pending.pop(abs_path, None)
            self._timers.pop(abs_path, None)
        if entry is None:
            return
        try:
            self._sink(
                abs_path=abs_path,
                action=entry["action"],
                mtime_ns=entry["mtime_ns"],
            )
        except Exception as exc:  # noqa: BLE001 - sink is user-supplied
            print(
                f"[cosmos-fs-watcher] sink raised for {abs_path}: {exc!r}",
                file=sys.stderr,
            )

    def cancel_all(self) -> None:
        with self._lock:
            for t in self._timers.values():
                t.cancel()
            self._timers.clear()
            self._pending.clear()


# --- Watchdog handler -----------------------------------------------------
class _Handler(FileSystemEventHandler):  # type: ignore[misc]
    """Translate watchdog events into debounced capture calls."""

    # Directories are usually noisy and not what we want to capture as
    # event nodes. We only emit events for files. We also skip any path
    # whose parts intersect DEFAULT_IGNORED_PARTS so the watcher never
    # records activity under .cosmos/ (its own writes), .git/, etc.
    def _maybe_emit(self, event) -> None:
        if event.is_directory:
            return
        action = _ACTION_MAP.get(event.event_type)
        if action is None:
            return
        abs_path = os.path.abspath(str(event.src_path))
        if _is_ignored(abs_path):
            return
        try:
            mtime_ns = os.stat(abs_path).st_mtime_ns
        except OSError:
            # Deleted events can race; use 0 as a stable mtime token so
            # the idempotence key is still deterministic per (path, run).
            mtime_ns = 0
        self._debouncer.schedule(abs_path, action, mtime_ns)

    def on_created(self, event):  # noqa: D401
        self._maybe_emit(event)

    def on_modified(self, event):  # noqa: D401
        self._maybe_emit(event)

    def on_deleted(self, event):  # noqa: D401
        # For deletes we cannot stat the path; tag with mtime_ns=0 so
        # the idempotence key still derives deterministically.
        if event.is_directory:
            return
        action = "deleted"
        abs_path = os.path.abspath(str(event.src_path))
        if _is_ignored(abs_path):
            return
        self._debouncer.schedule(abs_path, action, 0)

    def on_moved(self, event):  # noqa: D401
        # Treat moves as a single "moved" event on the destination.
        if event.is_directory:
            return
        dest = getattr(event, "dest_path", None)
        if not dest:
            return
        abs_path = os.path.abspath(str(dest))
        if _is_ignored(abs_path):
            return
        try:
            mtime_ns = os.stat(abs_path).st_mtime_ns
        except OSError:
            mtime_ns = 0
        self._debouncer.schedule(abs_path, "moved", mtime_ns)


# --- Daemon / one-tick entry points ---------------------------------------
def _sink_factory(repo_root: str, counters: dict | None = None):
    """Build a sink that calls _capture_event with the right repo.

    ``counters`` (LC1.23) is mutated in place so the heartbeat thread can
    report captured-event liveness.
    """

    def _sink(*, abs_path: str, action: str, mtime_ns: int) -> None:
        try:
            code = _capture_event(
                repo_root=repo_root,
                action=action,
                abs_path=abs_path,
                mtime_ns=mtime_ns,
            )
        except Exception as exc:
            # P0-03: attribute the sink exception durably, then RE-RAISE so
            # `_Debouncer._flush`'s handling and the counters below stay
            # byte-identical to the pre-instrumentation behaviour.
            _record_capture_failure(
                repo_root, stage="capture-exception", path=abs_path,
                action=action, mtime_ns=mtime_ns, exc=exc, exit_code=None,
            )
            raise
        if counters is not None:
            counters["events"] = counters.get("events", 0) + 1
            counters["last_event_at"] = _utcnow_iso()
            counters["last_event_path"] = abs_path
            counters["last_event_kind"] = action
            counters["last_event_mtime_ns"] = mtime_ns
        if code == EX_OK:
            return
        # P0-03: a refused/failed publication is durably attributable (the
        # stderr line below remains unchanged for log readers).
        _record_capture_failure(
            repo_root, stage="capture-publish", path=abs_path,
            action=action, mtime_ns=mtime_ns, exc=None, exit_code=code,
        )
        # Non-OK codes are already printed by _capture_event; we just
        # classify them here for log readability.
        print(
            f"[cosmos-fs-watcher] capture exit={code} action={action} "
            f"path={abs_path}",
            file=sys.stderr,
        )

    return _sink


def run_daemon(
    *,
    repo_root: str,
    paths: list[str],
    debounce_ms: int,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
    heartbeat_file: str | None = None,
    stop_file: str | None = None,
    startup_liveness: _StartupLiveness | None = None,
) -> int:
    """Run the filesystem watcher until interrupted (Ctrl-C / SIGTERM / stop file).

    While running, writes ``.cosmos/watcher/heartbeat.json`` every
    ``heartbeat_interval`` seconds (0 disables it) so
    ``tools/cosmos_daemon_supervisor.py health`` can prove the daemon is
    alive instead of assuming it. Each beat also runs the supervisor's
    environment-drift probe (LC1.23 #4), and a ``watcher-stop.request`` file
    (supervisor-written) requests a graceful stop with a final heartbeat.
    """
    if not os.path.isdir(repo_root):
        print(
            f"[cosmos-fs-watcher] --repo does not exist or is not a dir: "
            f"{repo_root}",
            file=sys.stderr,
        )
        return EX_NO_REPO

    graph_path = os.path.join(repo_root, ".cosmos", "graph.json")
    if not os.path.isfile(graph_path):
        print(
            f"[cosmos-fs-watcher] no .cosmos/graph.json in {repo_root}; "
            f"run cosmos15_operator bootstrap first",
            file=sys.stderr,
        )
        return EX_NO_GRAPH

    counters: dict = {
        "ticks": 0,
        "events": 0,
        "last_event_at": None,
        "last_event_path": None,
        "last_event_kind": None,
        "last_event_mtime_ns": None,
        "_recorded_events": 0,
    }
    sink = _sink_factory(repo_root, counters)
    debouncer = _Debouncer(debounce_ms=debounce_ms, sink=sink)
    handler = _Handler()
    handler._debouncer = debouncer  # type: ignore[attr-defined]

    observer = Observer()
    for p in paths:
        abs_p = os.path.abspath(p)
        if not os.path.isdir(abs_p):
            print(
                f"[cosmos-fs-watcher] watched path is not a dir: {abs_p}",
                file=sys.stderr,
            )
            return EX_NO_REPO
        observer.schedule(handler, abs_p, recursive=True)
        print(f"[cosmos-fs-watcher] watching {abs_p} (recursive)", file=sys.stderr)

    observer.start()
    _register_observer_for_test(observer)
    if startup_liveness is not None:
        # The observer exists now; preflight already passed. Refresh the
        # `starting` record so its timestamp reflects how far startup got
        # rather than when it began.
        startup_liveness.set_phase("observer-init", preflight="passed")

    # --- LC1.23 lifecycle: stop file, graceful signals, drift baseline ---
    stop_path = _stop_file_path(repo_root, stop_file)
    try:
        if os.path.exists(stop_path):
            os.remove(stop_path)
    except OSError:
        pass

    def _graceful_signal(signum: int, frame: Any) -> None:  # pragma: no cover
        # Ctrl-Break (Windows, supervisor-targeted) / SIGTERM behave like
        # Ctrl-C: unwind run_daemon so the finally block runs cleanly.
        raise KeyboardInterrupt

    _signals = (signal.SIGBREAK, signal.SIGTERM) if os.name == "nt" else (signal.SIGTERM,)
    for _sig in _signals:
        try:
            signal.signal(_sig, _graceful_signal)
        except (ValueError, OSError, AttributeError):  # pragma: no cover
            pass

    _lc123_init(repo_root)
    # G3 firing record (LC1.33 LP3 handoff → C5b): one machine-matched line
    # per real watcher start, appended best-effort (never fatal).
    _lc123_record(
        repo_root,
        "daemon:fs-event",
        "watcher-started",
        {
            "repo": os.path.abspath(repo_root),
            "watched": [os.path.abspath(p) for p in paths],
        },
    )

    # --- heartbeat (LC1.23) ---
    hb_path = _heartbeat_path(repo_root, heartbeat_file)
    hb_stop = threading.Event()

    def _hb_payload(state: str) -> dict:
        return {
            "schema": HEARTBEAT_SCHEMA,
            "state": state,
            "pid": os.getpid(),
            "repo": os.path.abspath(repo_root),
            "ts": _utcnow_iso(),
            "ticks": counters["ticks"],
            "events": counters["events"],
            "last_event_at": counters["last_event_at"],
            "debounce_ms": debounce_ms,
            "watched": [os.path.abspath(p) for p in paths],
        }

    def _hb_loop() -> None:
        while not hb_stop.wait(max(float(heartbeat_interval), 0.25)):
            counters["ticks"] += 1
            _write_heartbeat(hb_path, _hb_payload("running"))
            # G3 firing record: one line per heartbeat that observed NEW
            # filesystem events — bounded by real activity, not per-beat spam.
            if counters["events"] != counters["_recorded_events"]:
                counters["_recorded_events"] = counters["events"]
                # P0-03: sanitized fs context for explicit fs->git correlation,
                # using the EXACT production graph event_id (Amendment 2).
                _fs_context = _fs_event_context(
                    repo_root,
                    counters["last_event_path"],
                    counters["last_event_kind"],
                    counters["last_event_mtime_ns"],
                )
                _lc123_record(
                    repo_root,
                    "daemon:fs-event",
                    "event-observed",
                    {
                        "events": counters["events"],
                        "path": counters["last_event_path"],
                        "kind": counters["last_event_kind"],
                    },
                    fs_context=_fs_context,
                )
            # automatic environment-change detection on every beat (LC1.23 #4)
            _lc123_drift_check(repo_root)

    # W3.04 Option A handoff: the startup publisher proved process liveness
    # across the expensive preflight AND through observer initialization, both
    # of which have now succeeded. `retire()` closes the gate under the lock
    # every startup write takes and joins the refresh thread, so the ordering
    # is exact — one publisher stops, then the other starts, never both — and
    # `state: "running"` can only ever be written after this point.
    if startup_liveness is not None:
        startup_liveness.retire()
    _write_heartbeat(hb_path, _hb_payload("running"))
    hb_thread: threading.Thread | None = None
    if heartbeat_interval and heartbeat_interval > 0:
        hb_thread = threading.Thread(target=_hb_loop, name="cosmos-watcher-heartbeat", daemon=True)
        hb_thread.start()
    else:
        # heartbeat disabled: keep drift detection alive on the main loop
        _lc123_drift_check(repo_root)

    print(
        f"[cosmos-fs-watcher] daemon up. repo={repo_root} debounce_ms="
        f"{debounce_ms} graph={graph_path} heartbeat={hb_path}",
        file=sys.stderr,
    )
    loop_ticks = 0
    try:
        while observer.is_alive():
            observer.join(timeout=1.0)
            if os.path.exists(stop_path):
                print(
                    f"[cosmos-fs-watcher] stop file requested ({stop_path}); "
                    "shutting down",
                    file=sys.stderr,
                    flush=True,
                )
                break
            if hb_thread is None:
                loop_ticks += 1
                if loop_ticks % 5 == 0:
                    _lc123_drift_check(repo_root)
    except KeyboardInterrupt:
        print("\n[cosmos-fs-watcher] keyboard interrupt; shutting down",
              file=sys.stderr)
    finally:
        hb_stop.set()
        if hb_thread is not None:
            hb_thread.join(timeout=2.0)
        _write_heartbeat(hb_path, _hb_payload("stopped"))
        debouncer.cancel_all()
        observer.stop()
        observer.join(timeout=5.0)
        try:
            if os.path.exists(stop_path):
                os.remove(stop_path)
        except OSError:
            pass
    return EX_OK


def _main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos-fs-watcher",
        description=(
            "Cosmos 1.5 continuous-capture filesystem watcher (AC-018). "
            "Emits event nodes + event.touches edges into <repo>/.cosmos/"
            "graph.json for filesystem activity under one or more watched "
            "paths."
        ),
    )
    parser.add_argument(
        "--repo",
        required=True,
        help="Absolute path to the project repository (must already have "
             "a .cosmos/graph.json from a prior bootstrap).",
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        default=None,
        help="One or more directories to watch recursively. Defaults to "
             "<repo>.",
    )
    parser.add_argument(
        "--debounce-ms",
        type=int,
        default=1500,
        help="Per-path debounce window in milliseconds (default: 1500).",
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=DEFAULT_HEARTBEAT_INTERVAL,
        help="Seconds between liveness heartbeats written to "
             ".cosmos/watcher/heartbeat.json (0 disables; default: 5).",
    )
    parser.add_argument(
        "--heartbeat-file",
        default=None,
        help="Override the heartbeat file path (default: "
             "<repo>/.cosmos/watcher/heartbeat.json).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help=(
            "Reserved for future single-tick mode. Currently ignored: "
            "the daemon stays up until interrupted. (A snapshot of the "
            "current graph is still validated at startup.)"
        ),
    )

    args = parser.parse_args(argv)
    repo_root = os.path.abspath(args.repo)
    watched = args.paths or [repo_root]
    watched = [os.path.abspath(p) for p in watched]

    # W3.04 Option A: prove process liveness BEFORE the expensive preflight.
    # `validate_graph` is the slow step; publishing `state: "starting"` first
    # is what keeps the supervisor from wedging a watcher that is merely busy.
    # Everything below runs with that publisher live, and a single `finally`
    # below is the one cleanup point for every path that never reaches
    # run_daemon's normal handoff.
    startup = _StartupLiveness(
        _heartbeat_path(repo_root, args.heartbeat_file),
        interval=args.heartbeat_interval,
        repo_root=repo_root,
        watched=watched,
        debounce_ms=args.debounce_ms,
    )
    code = EX_BUG
    try:
        startup.begin(phase="preflight")

        # Pre-flight: validate the on-disk graph before we start watching.
        graph_path = os.path.join(repo_root, ".cosmos", "graph.json")
        if not os.path.isfile(graph_path):
            print(
                f"[cosmos-fs-watcher] no .cosmos/graph.json in {repo_root}",
                file=sys.stderr,
            )
            code = EX_NO_GRAPH
            return code
        try:
            errors = validate_graph(Path(graph_path))
        except Exception as exc:  # noqa: BLE001
            print(
                f"[cosmos-fs-watcher] could not read or validate graph: {exc!r}",
                file=sys.stderr,
            )
            code = EX_VALIDATION
            return code
        if errors:
            print(
                f"[cosmos-fs-watcher] pre-flight validation failed: "
                f"{len(errors)} error(s); first: {errors[0][:200]}",
                file=sys.stderr,
            )
            code = EX_VALIDATION
            return code

        # Preflight passed; observer initialization is what must succeed next.
        startup.set_phase("observer-init", preflight="passed")

        code = run_daemon(
            repo_root=repo_root,
            paths=watched,
            debounce_ms=args.debounce_ms,
            heartbeat_interval=args.heartbeat_interval,
            heartbeat_file=args.heartbeat_file,
            startup_liveness=startup,
        )
        return code
    finally:
        # Reached only when run_daemon never retired the publisher itself: a
        # failed preflight, an observer that would not start, or a crash. Leave
        # a terminal `state != "running"` record — never a `starting` beat
        # ageing in place where downstream readers could take this dead process
        # for a watcher that is still coming up. No-op after a normal handoff.
        startup.finish(code, "startup-failed")


def main(argv: list[str]) -> int:
    """Public CLI entry point — dispatched by ``cosmos watcher`` (LC1.23 H2)."""
    return _main(argv)


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
