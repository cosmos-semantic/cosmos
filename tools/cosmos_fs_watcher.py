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

This module is a sibling of cosmos15_operator.py and cosmos_capture_hook.py.
It does not import from or modify the frozen Cosmos 1.5 core.
"""

from __future__ import annotations

import argparse
import json
import os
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
def _sink_factory(repo_root: str):
    """Build a sink that calls _capture_event with the right repo."""

    def _sink(*, abs_path: str, action: str, mtime_ns: int) -> None:
        code = _capture_event(
            repo_root=repo_root,
            action=action,
            abs_path=abs_path,
            mtime_ns=mtime_ns,
        )
        if code == EX_OK:
            return
        # Non-OK codes are already printed by _capture_event; we just
        # classify them here for log readability.
        print(
            f"[cosmos-fs-watcher] capture exit={code} action={action} "
            f"path={abs_path}",
            file=sys.stderr,
        )

    return _sink


def run_daemon(*, repo_root: str, paths: list[str], debounce_ms: int) -> int:
    """Run the filesystem watcher until interrupted (Ctrl-C / SIGTERM)."""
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

    sink = _sink_factory(repo_root)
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
    print(
        f"[cosmos-fs-watcher] daemon up. repo={repo_root} debounce_ms="
        f"{debounce_ms} graph={graph_path}",
        file=sys.stderr,
    )
    try:
        while observer.is_alive():
            observer.join(timeout=1.0)
    except KeyboardInterrupt:
        print("\n[cosmos-fs-watcher] keyboard interrupt; shutting down",
              file=sys.stderr)
    finally:
        debouncer.cancel_all()
        observer.stop()
        observer.join(timeout=5.0)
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

    # Pre-flight: validate the on-disk graph before we start watching.
    graph_path = os.path.join(repo_root, ".cosmos", "graph.json")
    if not os.path.isfile(graph_path):
        print(
            f"[cosmos-fs-watcher] no .cosmos/graph.json in {repo_root}",
            file=sys.stderr,
        )
        return EX_NO_GRAPH
    try:
            errors = validate_graph(Path(graph_path))
    except Exception as exc:  # noqa: BLE001
        print(
            f"[cosmos-fs-watcher] could not read or validate graph: {exc!r}",
            file=sys.stderr,
        )
        return EX_VALIDATION
    if errors:
        print(
            f"[cosmos-fs-watcher] pre-flight validation failed: "
            f"{len(errors)} error(s); first: {errors[0][:200]}",
            file=sys.stderr,
        )
        return EX_VALIDATION

    return run_daemon(
        repo_root=repo_root,
        paths=watched,
        debounce_ms=args.debounce_ms,
    )


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
