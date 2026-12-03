"""Local read-only Cosmos Control Center.

This web-first projection reads durable sources; it neither executes effects nor
proves end-to-end coverage or log authenticity. Do not expose it remotely: the
local-owner disclosure profile is not tenant authentication.
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import socket
import sqlite3
import socketserver
import sys
import threading
import time
import urllib.parse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools.cosmos_observation_projection import project_runtime_observations
from tools.cosmos_delta import build_delta_report, derive_sessions, query_events
from tools.cosmos_narrative import describe_actor, describe_event, index_by_effect
from tools.cosmos_visibility_policy import (
    disclosure_metadata, safe_text, sanitize_event, sanitize_graph_record,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSET_ROOT = Path(__file__).resolve().parent / "control_center"
DEFAULT_PORT = 8790
STREAM_POLL_SECONDS = 0.5
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/assets/control-center/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/assets/control-center/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _enrich_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Minimize before constructing any narrative, index, grouping or search."""
    safe = []
    for ordinal, event in enumerate(events):
        record = sanitize_event(event)
        digest = hashlib.sha256(json.dumps(event, sort_keys=True,
                                          ensure_ascii=False).encode("utf-8")).hexdigest()
        # Lifecycle events can share effect_id. This projection identity cannot.
        record["event_id"] = f"event-{ordinal}-{digest[:24]}"
        safe.append(record)
    context = index_by_effect(safe)
    return [{**event, "narrative": describe_event(event, context),
             "actor_display": describe_actor(event.get("actor"))} for event in safe]


class ControlCenterServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def server_close(self) -> None:
        if hasattr(self, "control_center_running"):
            self.control_center_running.clear()
        super().server_close()

    def snapshot(self, source: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Cache sanitized snapshots by source revision, never source payloads.

        Incomplete final JSONL writes keep preceding complete records available.
        Malformed complete records fail closed and report error, never empty/ready.
        Full revision re-parsing is intentional for this bounded local milestone;
        large-history indexing and load/SLO acceptance remain outstanding.
        """
        path = self.control_center_sources[source]
        label = "Durable activity log" if source == "effect_log" else "World graph"
        state = {"id": source, "label": label, "status": "missing",
                 "record_count": None, "last_modified": None,
                 "detail": "Source file is not present."}
        try:
            stat = path.stat()
            revision = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            with self.snapshot_lock:
                cached = self.snapshot_cache.get(source)
                if cached and cached[0] == revision:
                    return cached[1], dict(cached[2])
                text = path.read_text(encoding="utf-8-sig")
                partial = False
                if source == "effect_log":
                    raw = []
                    lines = text.splitlines()
                    for index, line in enumerate(lines):
                        if not line.strip():
                            continue
                        try:
                            value = json.loads(line)
                        except json.JSONDecodeError:
                            if index == len(lines) - 1 and not text.endswith(("\n", "\r")):
                                partial = True
                                break
                            raise
                        if not isinstance(value, dict):
                            raise ValueError("Invalid event record")
                        raw.append(value)
                    records = _enrich_events(raw)
                else:
                    graph = json.loads(text)
                    raw = graph.get("nodes") if isinstance(graph, dict) else graph
                    if not isinstance(raw, list) or any(not isinstance(r, dict) for r in raw):
                        raise ValueError("Invalid graph record collection")
                    records = [sanitize_graph_record(r) for r in raw]
                state.update(
                    status="partial" if partial else ("ready" if records else "empty"),
                    record_count=len(records),
                    last_modified=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                    detail=("Final activity record is still being written; complete preceding records shown."
                            if partial else "Readable local snapshot; this is not an integrity attestation."),
                )
                self.snapshot_cache[source] = (revision, records, dict(state))
                return records, state
        except FileNotFoundError:
            return [], state
        except (OSError, ValueError, UnicodeError):
            state.update(status="error", detail="Source could not be read or parsed. No records projected.")
            return [], state

    def status(self) -> dict[str, Any]:
        sources = [self.snapshot(key)[1] for key in ("effect_log", "graph")]
        # T3.1: the runtime source is ready when a runtime store exists.
        runtime_db = self.control_center_sources.get("runtime_db")
        if runtime_db and Path(runtime_db).exists():
            try:
                conn = sqlite3.connect(
                    f"file:{Path(runtime_db).resolve()}?mode=ro", uri=True)
                task_count = conn.execute(
                    "SELECT COUNT(*) FROM runtime_tasks").fetchone()[0]
                episode_count = conn.execute(
                    "SELECT COUNT(*) FROM runtime_episodes").fetchone()[0]
                event_count = conn.execute(
                    "SELECT COUNT(*) FROM runtime_events").fetchone()[0]
                conn.close()
                sources.append({
                    "id": "runtime",
                    "label": "Runtime / harness telemetry",
                    "status": "ready",
                    "record_count": task_count + episode_count + event_count,
                    "last_modified": None,
                    "detail": (f"Runtime store: {task_count} tasks, "
                               f"{episode_count} episodes, "
                               f"{event_count} events."),
                })
            except (sqlite3.Error, OSError):
                sources.append({
                    "id": "runtime", "label": "Runtime / harness telemetry",
                    "status": "error", "record_count": None,
                    "last_modified": None,
                    "detail": "Runtime store exists but could not be read.",
                })
        else:
            sources.append({
                "id": "runtime", "label": "Runtime / harness telemetry",
                "status": "not_connected", "record_count": None,
                "last_modified": None,
                "detail": ("No runtime store found. Runtime observation is "
                           "not yet connected."),
            })
        return {
            "schema": "cosmos.control-center-status/1",
            "product": {"name": "Cosmos", "version": "1.6",
                        "release": "Developer Preview", "surface": "Control Center"},
            "world": self.control_center_world,
            "mode": self.control_center_mode,
            "read_only": True,
            "sources": sources,
            "coverage": {"complete": False,
                         "detail": "Local World graph and selected activity log only. Missing telemetry is not zero activity."},
            "integrity": {"status": "not_verified",
                          "detail": "Streaming shows arrival, not authenticity. Chain verification is not connected here."},
            "disclosure": disclosure_metadata(),
            "observed_at": _now(),
        }


class ControlCenterHandler(http.server.BaseHTTPRequestHandler):
    """No mutation methods. Local host/origin checks add defense in depth."""

    def _headers(self, status: int, content_type: str, length: int | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def _send_json(self, status: int, payload: Any) -> None:
        data = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(data))
        self.wfile.write(data)

    def _local_request(self) -> bool:
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host", "").lower() not in hosts:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin.lower() in {f"http://{host}" for host in hosts}

    def parse_request(self) -> bool:
        """Consume any request body before the handler dispatches it.

        This handler intentionally defines NO do_POST: the capability probe
        proves the read-only contract structurally (no mutating verb exists),
        and BaseHTTPRequestHandler's fallback then answers the exact stdlib
        501. But that fallback responds while the POST body is still unread,
        so the close races the client's read and Windows can drop the queued
        rejection (ConnectionAbortedError — reproduced 2-in-2000 unfixed,
        surfacing as an ERROR in test_no_mutation_endpoints_exist during the
        LC0.3 ratchet). Draining after a successful parse and before
        dispatch keeps the response byte-identical (stdlib-generated) while
        guaranteeing its delivery. Bodies are discarded, never interpreted:
        read-only surface.
        """
        if not super().parse_request():
            return False
        try:
            content_len = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            content_len = 0
        if content_len > 0:
            self.rfile.read(content_len)
        return True

    def do_GET(self) -> None:
        if not self._local_request():
            self._send_json(403, {"error": "Local same-origin access only."})
            return
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        params = {key: values[0] for key, values in
                  urllib.parse.parse_qs(parsed.query, keep_blank_values=False).items()}
        for alias, key in (("from", "since"), ("to", "until")):
            if alias in params:
                if key in params and params[key] != params[alias]:
                    self._send_json(400, {"error": "Conflicting date filters."})
                    return
                params[key] = params[alias]
        try:
            if route in ASSETS:
                filename, mime = ASSETS[route]
                data = (ASSET_ROOT / filename).read_bytes()
                self._headers(200, mime, len(data))
                self.wfile.write(data)
            elif route == "/api/status":
                self._send_json(200, self.server.status())
            elif route == "/api/stream":
                self._stream_events()
            elif route in ("/api/events", "/api/effect-log"):
                events, state = self.server.snapshot("effect_log")
                filters = self._filters(params)
                limit, offset = self._page(params)
                report = query_events(events, **filters, group_by=params.get("group_by"),
                                      limit=limit, offset=offset, order=params.get("order", "desc"))
                report["source"] = state
                self._send_json(200, report)
            elif route == "/api/delta":
                events, state = self.server.snapshot("effect_log")
                graph, graph_state = self.server.snapshot("graph")
                report = build_delta_report(
                    effect_log=events,
                    knowledge=[r for r in graph if r.get("schema") == "cosmos.knowledge/1"],
                    subject=self.server.control_center_sources["subject"],
                    filters=self._filters(params),
                )
                report["sources"] = [state, graph_state]
                report["coverage"] = self.server.status()["coverage"]
                report["disclosure"] = disclosure_metadata()
                self._send_json(200, report)
            elif route == "/api/sessions":
                events, state = self.server.snapshot("effect_log")
                self._send_json(200, {"sessions": derive_sessions(events), "source": state})
            elif route in ("/api/graph/records", "/api/graph/knowledge", "/api/graph/audit"):
                records, state = self.server.snapshot("graph")
                if route.endswith("/audit"):
                    self._send_json(200, self._graph_audit(records, state))
                elif route.endswith("/knowledge"):
                    self._send_json(200, {"records": [r for r in records if
                        r.get("schema") == "cosmos.knowledge/1"], "source": state})
                else:
                    limit, offset = self._page(params, default=1000)
                    self._send_json(200, {"records": records[offset:offset + limit],
                        "total": len(records), "offset": offset, "limit": limit,
                        "next_offset": offset + limit if offset + limit < len(records) else None,
                        "source": state})
            elif route == "/api/hypothesis/briefing":
                from tools.cosmos_hypothesis import cold_start_briefing
                task_filter = params.get("task_ref")
                log_path = self.server.control_center_sources.get("effect_log")
                briefing = cold_start_briefing(log_path, task_ref=task_filter)
                self._send_json(200, {
                    "task_ref": task_filter,
                    "briefing": briefing,
                    "disclosure": disclosure_metadata(),
                })
            elif route == "/api/runtime/observations":
                runtime_db = self.server.control_center_sources.get("runtime_db")
                if runtime_db and Path(runtime_db).exists():
                    task_filter = params.get("task_ref")
                    self._send_json(200, project_runtime_observations(
                        runtime_db, task_ref=task_filter))
                else:
                    self._send_json(200, {
                        "schema": "cosmos.observation-projection/1",
                        "source_status": "not_connected",
                        "tasks": [], "episodes": [], "bindings": [],
                        "events": [],
                        "detail": "No runtime store found.",
                    })
            elif route == "/api/hygiene/status":
                from tools.cosmos_hygiene import CosmosHygieneRunner
                proj_root = Path(self.server.control_center_sources.get("project_root") or REPO_ROOT)
                runner = CosmosHygieneRunner(repo_root=proj_root)
                report = runner.run_hygiene(mode="incremental")
                active_certs = [c.to_dict() for c in runner.ledger.get_active_certificates().values()]
                self._send_json(200, {
                    "report": asdict(report),
                    "active_certificates": active_certs,
                    "disclosure": disclosure_metadata(),
                })
            else:
                self._send_json(404, {"error": "Unknown path."})
        except ValueError:
            self._send_json(400, {"error": "Invalid filter or pagination parameters."})
        except OSError:
            self._send_json(503, {"error": "Local presentation resource is unavailable."})

    @staticmethod
    def _filters(params: dict[str, str]) -> dict[str, str]:
        return {key: params[key] for key in
                ("actor", "action", "task_ref", "session_id", "model", "project_ref",
                 "world_ref", "since", "until", "q") if key in params}

    @staticmethod
    def _page(params: dict[str, str], default: int = 100) -> tuple[int, int]:
        limit, offset = int(params.get("limit", default)), int(params.get("offset", 0))
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("Pagination out of range")
        return limit, offset

    @staticmethod
    def _graph_audit(records: list[dict[str, Any]], state: dict[str, Any]) -> dict[str, Any]:
        by_schema = Counter(r.get("schema") or "unknown" for r in records)
        artifacts = [{"display_name": r.get("display_name"),
                      "artifact_type": r.get("artifact_type"),
                      "created_at": (r.get("temporal") or {}).get("created_at")}
                     for r in records if r.get("schema") == "cosmos.artifact/1"][:100]
        actors = [{"display_name": r.get("display_name"), "node_type": r.get("node_type"),
                   "authority": (r.get("authority") or {}).get("class")}
                  for r in records if r.get("schema") == "cosmos.node/1"
                  and r.get("node_type") in ("entity", "actor")][:100]
        return {"total": len(records), "by_schema": dict(sorted(by_schema.items())),
                "artifacts": artifacts, "actors": actors, "source": state}

    def _stream_events(self) -> None:
        self._headers(200, "text/event-stream; charset=utf-8")
        self.wfile.write(b": connected to cosmos effect-log stream\n\n")
        self.wfile.flush()
        cursor = self.headers.get("Last-Event-ID")
        last_ids: tuple[str, ...] | None = None
        last_state = None
        heartbeat = time.monotonic()
        try:
            while self.server.control_center_running.is_set():
                events, state = self.server.snapshot("effect_log")
                ids = tuple(event["event_id"] for event in events)
                state_key = (state["status"], state["record_count"])
                if state_key != last_state:
                    self._sse("source-status", state)
                    last_state = state_key
                if ids != last_ids:
                    start = ids.index(cursor) + 1 if cursor in ids else 0
                    if cursor and cursor not in ids and state["status"] not in ("missing", "error"):
                        self._sse("reset", {"reason": "Source changed or cursor is no longer available."})
                    for event in events[start:]:
                        self._sse(None, event, event["event_id"])
                        cursor = event["event_id"]
                    last_ids = ids
                if time.monotonic() - heartbeat >= 15:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                    heartbeat = time.monotonic()
                time.sleep(STREAM_POLL_SECONDS)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            pass

    def _sse(self, name: str | None, data: dict[str, Any], event_id: str | None = None) -> None:
        prefix = (f"event: {name}\n" if name else "") + (f"id: {event_id}\n" if event_id else "")
        payload = json.dumps(data, ensure_ascii=False, sort_keys=True)
        self.wfile.write(f"{prefix}data: {payload}\n\n".encode("utf-8"))
        self.wfile.flush()

    def log_message(self, format: str, *args: Any) -> None:
        pass


def run_control_center(
    port: int = DEFAULT_PORT, *, project_root: Path | str | None = None,
    effect_log_path: Path | str | None = None, graph_path: Path | str | None = None,
    subject: dict[str, Any] | None = None, demo: bool = False,
) -> ControlCenterServer:
    root = (Path(project_root) if project_root else REPO_ROOT).resolve()
    log_path = Path(effect_log_path or os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
                    or root / ".cosmos" / "studio" / "effect-log.jsonl").resolve()
    graph = (Path(graph_path) if graph_path else root / ".cosmos" / "graph.json").resolve()
    world = {"id": None, "name": root.name, "kind": "local"}
    try:
        manifest = json.loads((root / "cosmos.environment.json").read_text(encoding="utf-8-sig"))
        world.update(id=safe_text(manifest.get("id"), limit=512),
                     kind=safe_text(manifest.get("kind"), limit=240) or "local")
    except (OSError, ValueError, AttributeError):
        pass
    server = ControlCenterServer(("127.0.0.1", port), ControlCenterHandler)
    server.control_center_sources = {
        "effect_log": log_path, "graph": graph,
        "runtime_db": root / ".cosmos" / "runtime.sqlite3",
        "subject": subject or {"project_name": safe_text(root.name)},
    }
    server.control_center_world = world
    server.control_center_mode = "demo" if demo or ".cosmos-demo" in log_path.parts or ".cosmos-demo" in graph.parts else "local"
    server.snapshot_lock = threading.Lock()
    server.snapshot_cache = {}
    server.control_center_running = threading.Event()
    server.control_center_running.set()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description="Cosmos web-first local read-only Control Center")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--project-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--effect-log", type=Path)
    parser.add_argument("--graph", type=Path)
    parser.add_argument("--demo", action="store_true", help="Label this surface as seeded/demo data")
    args = parser.parse_args()
    server = run_control_center(args.port, project_root=args.project_root,
                                effect_log_path=args.effect_log, graph_path=args.graph, demo=args.demo)
    print(f"[*] Cosmos Control Center ({server.control_center_mode}, read-only) "
          f"http://127.0.0.1:{server.server_address[1]}/", flush=True)
    try:
        while True:
            threading.Event().wait(1)
    except KeyboardInterrupt:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
