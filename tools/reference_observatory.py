from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import sqlite3
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from tools.reference_environment_harness import load_environment_pack
from tools.reference_repository_projection import project_repository
from tools.reference_self_hosting import repository_root


WORLD_FILES = {
    "personal": "fixtures/personal/phase8-proof-graph.json",
    "developer": "fixtures/developer/phase8-proof-graph.json",
    "company": "fixtures/company/phase8-proof-graph.json",
}
WORLD_LABELS = {
    "self_hosting": "Cosmos Prime",
    "personal": "Personal Cosmos",
    "developer": "Developer Cosmos",
    "company": "Company Cosmos",
}
WORLD_CENTERS = {
    "self_hosting": (0.0, 0.0, 0.0),
    "personal": (-2.2, 0.7, -0.2),
    "developer": (2.1, 0.9, 0.0),
    "company": (0.2, -2.0, 0.2),
}


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


_WORLD_RECORDS_CACHE: dict[str, tuple[float, tuple[list[dict[str, Any]], dict[str, Any]]]] = {}
_WORLD_RECORDS_TTL = 10.0


def _world_records(world: str, root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    now = time.monotonic()
    if world in _WORLD_RECORDS_CACHE:
        cache_time, cached = _WORLD_RECORDS_CACHE[world]
        if now - cache_time < _WORLD_RECORDS_TTL:
            return cached
    if world == "self_hosting":
        projection = project_repository(root)
        result = list(projection.graph), {
            "repository_revision": projection.repository_revision,
            "semantic_digest": projection.digest,
            "current_phase": projection.current_phase,
            "current_next_task": projection.current_next_task,
        }
    elif world in WORLD_FILES:
        path = root / WORLD_FILES[world]
        result = _load_json(path), {"source_path": str(path.relative_to(root))}
    else:
        raise KeyError(world)
    _WORLD_RECORDS_CACHE[world] = (now, result)
    return result


def _position(world: str, ref: str) -> tuple[float, float, float]:
    digest = hashlib.sha256((world + "|" + ref).encode("utf-8")).digest()
    unit = [byte / 255.0 for byte in digest[:3]]
    # A compact deterministic constellation around each world's center.
    cx, cy, cz = WORLD_CENTERS[world]
    spread = 1.25 if world != "self_hosting" else 1.55
    return (
        cx + (unit[0] * 2.0 - 1.0) * spread,
        cy + (unit[1] * 2.0 - 1.0) * spread,
        cz + (unit[2] * 2.0 - 1.0) * spread,
    )


def _node_summary(world: str, record: dict[str, Any]) -> dict[str, Any]:
    ref = record["id"]
    x, y, z = _position(world, ref)
    authority = record.get("authority") or {}
    return {
        "id": f"{world}|{ref}",
        "ref": ref,
        "world": world,
        "world_label": WORLD_LABELS[world],
        "label": record.get("display_name") or record.get("objective") or ref,
        "node_type": record.get("node_type", "node"),
        "subtype": (
            record.get("knowledge_class")
            or record.get("entity_type")
            or record.get("artifact_type")
            or record.get("event_type")
            or record.get("actor_type")
            or record.get("task_state")
            or ""
        ),
        "lifecycle_state": record.get("lifecycle_state"),
        "authority_class": authority.get("class"),
        "statement": record.get("statement"),
        "description": record.get("description") or record.get("objective"),
        "task_state": record.get("task_state"),
        "x": x,
        "y": y,
        "z": z,
    }


_PROJECTS_CACHE: dict[str, Any] = {"time": 0.0, "data": []}
_PROJECTS_CACHE_TTL = 5.0


def discover_developer_projects(root: Path, force_refresh: bool = False) -> list[dict[str, Any]]:
    """Discover all attached or registered developer projects on disk."""
    now = time.monotonic()
    if not force_refresh and (now - _PROJECTS_CACHE["time"] < _PROJECTS_CACHE_TTL) and _PROJECTS_CACHE["data"]:
        return _PROJECTS_CACHE["data"]

    projects: list[dict[str, Any]] = []
    seen = set()

    def add(p: Path, is_primary: bool = False) -> None:
        p = p.resolve()
        p_str = str(p).lower()
        if (
            p_str in seen
            or p.name.startswith(("_", ".", "temp-", "smoke-", "tmp"))
            or "smoke-" in p.name.lower()
            or "watcher-smoke" in p.name.lower()
            or "pre-pr" in p.name.lower()
        ):
            return
        manifest = p / "cosmos.environment.json"
        graph_file = p / ".cosmos" / "graph.json"
        if not (manifest.is_file() or graph_file.is_file()):
            return
        seen.add(p_str)

        nc = ec = 0
        has_events = False
        has_live_runtime = (p / ".cosmos" / "runtime.sqlite3").is_file()
        if graph_file.is_file():
            try:
                d = json.loads(graph_file.read_text(encoding="utf-8"))
                nc = sum(1 for r in d if r.get("record_type") == "node")
                ec = sum(1 for r in d if r.get("record_type") == "edge")
                has_events = any(r.get("node_type") == "event" for r in d)
            except Exception:
                pass

        name = p.name
        display_name = name.replace("-", " ").replace("_", " ").title()
        if name.lower() == "cosmos":
            display_name = "Cosmos Platform"
        elif "dentalvoice" in name.lower() or "amie" in name.lower():
            display_name = "Dental Voice Amie"

        is_live = has_live_runtime or has_events or is_primary

        projects.append({
            "id": p.name.lower(),
            "name": display_name,
            "raw_name": p.name,
            "path": str(p),
            "node_count": nc,
            "edge_count": ec,
            "is_primary": is_primary,
            "is_live": is_live,
        })

    add(root, is_primary=True)

    # 1. Check registry
    reg_path = Path.home() / ".cosmos" / "registry.json"
    if reg_path.is_file():
        try:
            reg = json.loads(reg_path.read_text(encoding="utf-8"))
            for loc in reg.values():
                add(Path(loc))
        except Exception:
            pass

    # 2. Check workspaces dir
    workspaces_dir = Path.home() / ".cosmos" / "workspaces"
    if workspaces_dir.is_dir():
        try:
            for child in workspaces_dir.iterdir():
                if child.is_dir():
                    add(child)
        except Exception:
            pass

    # 3. Check home directory
    home = Path.home()
    try:
        for child in home.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                add(child)
    except Exception:
        pass

    # 4. Check developer roots (Desktop, Documents, Projects)
    for sub in [home / "Desktop", home / "Documents", home / "Projects"]:
        if sub.is_dir():
            try:
                for child in sub.iterdir():
                    if child.is_dir() and not child.name.startswith("."):
                        add(child)
            except Exception:
                pass

    # 5. Check Claude Code known projects from ~/.claude.json
    claude_cfg = home / ".claude.json"
    if claude_cfg.is_file():
        try:
            cdata = json.loads(claude_cfg.read_text(encoding="utf-8"))
            for cproj in cdata.get("projects", {}).keys():
                cp = Path(cproj)
                if cp.is_dir():
                    add(cp)
        except Exception:
            pass

    # 6. Check active agent temp workspaces (e.g. Claude Desktop local agent sessions in %TEMP%)
    agent_temp = home / "AppData" / "Local" / "Temp"
    if agent_temp.is_dir():
        try:
            for child in agent_temp.iterdir():
                if child.is_dir() and not child.name.startswith("."):
                    if (child / ".cosmos" / "graph.json").is_file() or (child / "cosmos.environment.json").is_file():
                        add(child)
        except Exception:
            pass

    _PROJECTS_CACHE["time"] = time.monotonic()
    _PROJECTS_CACHE["data"] = projects
    return projects


def _attached_developer_world(
    project_manifest: Path | str,
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    manifest_path = Path(project_manifest).resolve()
    pack = load_environment_pack(manifest_path)
    project = next(
        (
            record
            for record in pack.graph
            if record.get("record_type") == "node"
            and record.get("entity_type") == "core.project"
        ),
        None,
    )
    label = (
        str(project.get("display_name"))
        if project and project.get("display_name")
        else pack.environment_id
    )
    return list(pack.graph), {
        "source_path": str(manifest_path),
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "attached_project": True,
    }, label


_WORLD_CACHE: dict[tuple[str, str | None, str | None], tuple[float, dict[str, Any]]] = {}
_WORLD_CACHE_TTL = 8.0


def build_world_payload(
    world: str = "all",
    root: Path | None = None,
    project_manifest: Path | str | None = None,
    project: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    now = time.monotonic()
    cache_key = (world, project, str(project_manifest) if project_manifest else None)
    if not force_refresh and cache_key in _WORLD_CACHE:
        cache_time, cached = _WORLD_CACHE[cache_key]
        if now - cache_time < _WORLD_CACHE_TTL:
            return cached

    root = (root or repository_root()).resolve()
    dev_projects = discover_developer_projects(root)
    worlds = (
        ["self_hosting", "personal", "developer", "company"]
        if world == "all"
        else [world]
    )
    labels = dict(WORLD_LABELS)
    attached_developer = None
    if project_manifest is not None:
        attached_developer = _attached_developer_world(project_manifest)
        labels["developer"] = attached_developer[2]

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {}

    for item in worlds:
        if item == "developer" and attached_developer is not None:
            # An explicit project manifest was attached — it governs this developer world.
            records, meta, _ = attached_developer
        elif item == "developer" and (project is None or project == "all"):
            # No manifest override — aggregate ALL discovered developer projects.
            records = []
            for dp in dev_projects:
                g_file = Path(dp["path"]) / ".cosmos" / "graph.json"
                if g_file.is_file():
                    try:
                        records.extend(json.loads(g_file.read_text(encoding="utf-8")))
                    except Exception:
                        pass
            if not records:
                records, _ = _world_records("developer", root)
            meta = {
                "project": "All Projects",
                "project_count": len(dev_projects),
                "projects": [dp["name"] for dp in dev_projects],
            }
        elif item == "developer" and project and project != "all":
            matched = [
                p for p in dev_projects
                if p["id"] == project.lower() or p["raw_name"].lower() == project.lower()
            ]
            if matched:
                proj_path = Path(matched[0]["path"])
                g_file = proj_path / ".cosmos" / "graph.json"
                records = []
                if g_file.is_file():
                    try:
                        records = json.loads(g_file.read_text(encoding="utf-8"))
                    except Exception:
                        pass
                if not records:
                    records, _ = _world_records("developer", root)
                meta = {"project": matched[0]["name"], "path": matched[0]["path"]}
            else:
                records, meta = _world_records("developer", root)
        else:
            records, meta = _world_records(item, root)


        metadata[item] = meta
        refs = {
            record["id"]
            for record in records
            if record.get("record_type") == "node"
        }
        nodes.extend(
            _node_summary(item, record)
            for record in records
            if record.get("record_type") == "node"
        )
        for record in records:
            if record.get("record_type") != "edge":
                continue
            source = record.get("source")
            target = record.get("target")
            if source not in refs or target not in refs:
                continue
            edges.append({
                "id": f"{item}|{record['id']}",
                "world": item,
                "relation": record.get("relation_type", "related"),
                "source": f"{item}|{source}",
                "target": f"{item}|{target}",
                "source_ref": source,
                "target_ref": target,
            })

    payload = {
        "product": "Cosmos 1.5",
        "observatory_mode": "read_only",
        "world": world,
        "project": project or "all",
        "projects": dev_projects,
        "worlds": [
            {"id": key, "label": labels[key]}
            for key in ["self_hosting", "personal", "developer", "company"]
        ],
        "nodes": nodes,
        "edges": edges,
        "metadata": metadata,
        "counts": {"nodes": len(nodes), "edges": len(edges)},
    }
    _WORLD_CACHE[cache_key] = (now, payload)
    return payload


def _event_summary(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {"event_type": event_type}
    if event_type == "runtime.authorization.decision":
        attempted = payload.get("attempted_effect") or {}
        decision = payload.get("decision") or {}
        summary.update({
            "action": attempted.get("action"),
            "resource_ref": attempted.get("resource_ref"),
            "decision": decision.get("result"),
        })
    elif event_type == "runtime.effect.performed":
        summary.update({
            "action": payload.get("actual_action"),
            "resource_ref": payload.get("actual_resource_ref"),
            "result": payload.get("result"),
        })
    elif event_type == "runtime.learning.candidate":
        summary.update({
            "candidate_ref": payload.get("candidate_ref") or payload.get("intake_id"),
            "lifecycle_state": payload.get("lifecycle_state"),
        })
    elif event_type == "runtime.maintenance.queued":
        summary.update({
            "handoff_id": payload.get("handoff_id"),
            "status": payload.get("status"),
        })
    return summary


def read_runtime_activation(
    database_path: Path | str | None,
    repo_root: Path | None = None,
    project: str | None = None,
) -> dict[str, Any]:
    explicit_db = database_path is not None
    root = (repo_root or repository_root()).resolve()

    # If a specific developer project is selected (e.g. dentalvoice-amie)
    if project and project != "all" and project != "cosmos":
        dev_projects = discover_developer_projects(root)
        matched = [
            p for p in dev_projects
            if p["id"] == project.lower() or p["raw_name"].lower() == project.lower()
        ]
        if matched:
            proj_path = Path(matched[0]["path"])
            proj_db = proj_path / ".cosmos" / "runtime.sqlite3"
            if proj_db.is_file():
                database_path = proj_db
            else:
                graph_file = proj_path / ".cosmos" / "graph.json"
                if graph_file.is_file():
                    try:
                        records = json.loads(graph_file.read_text(encoding="utf-8"))
                        active_nodes = [
                            r["id"] for r in records
                            if isinstance(r, dict) and (
                                r.get("lifecycle_state") == "active"
                                or r.get("node_type") in ("actor", "artifact", "entity")
                            )
                        ]
                        events = []
                        for r in records:
                            if r.get("node_type") == "event" or r.get("record_type") == "event":
                                payload = r.get("payload") or {}
                                qualifiers = r.get("qualifiers") or {}
                                action = payload.get("action") or qualifiers.get("action") or "modified"
                                res_ref = payload.get("abs_path") or qualifiers.get("abs_path") or r.get("id", "")
                                if len(res_ref) > 60:
                                    res_ref = "..." + res_ref[-57:]
                                events.append({
                                    "event_type": r.get("event_type", "event"),
                                    "occurred_at": r.get("occurred_at") or r.get("temporal", {}).get("created_at", ""),
                                    "action": action,
                                    "resource_ref": res_ref,
                                    "result": "captured",
                                })
                        if active_nodes or events:
                            return {
                                "connected": True,
                                "surface": "Cosmos Continuous Watcher",
                                "active_project_id": matched[0]["id"],
                                "selected_refs": active_nodes,
                                "roles": {n: "active_node" for n in active_nodes},
                                "events": list(reversed(events[-50:])),
                                "objective": f"Observing {matched[0]['name']} filesystem and live agent work",
                                "episode_state": "running",
                                "created_at": events[-1]["occurred_at"] if events else "",
                                "note": "Observable Cosmos event trace from active Continuous Watcher daemon.",
                            }
                    except Exception:
                        pass

    if database_path is None:
        default_db = root / ".cosmos" / "runtime.sqlite3"
        if default_db.is_file():
            database_path = default_db

    if database_path is not None:
        path = Path(database_path).resolve()
        if path.is_file():
            uri = f"file:{path.as_posix()}?mode=ro"
            try:
                conn = sqlite3.connect(uri, uri=True)
                conn.row_factory = sqlite3.Row
                binding = conn.execute(
                    """
                    SELECT b.*, ep.state AS episode_state, t.objective AS objective
                    FROM runtime_bindings b
                    JOIN runtime_episodes ep ON ep.episode_id = b.episode_id
                    LEFT JOIN runtime_tasks t ON t.task_ref = b.task_ref
                    ORDER BY b.created_at DESC, b.binding_id DESC
                    LIMIT 1
                    """
                ).fetchone()
                if binding is not None:
                    bundle = json.loads(binding["bundle_json"]) if binding["bundle_json"] else {}
                    items = bundle.get("items") or []
                    selected_refs = [
                        item["source_ref"]
                        for item in items
                        if item.get("source_ref")
                    ]
                    roles = {
                        item["source_ref"]: item.get("role", "context")
                        for item in items
                        if item.get("source_ref")
                    }
                    rows = conn.execute(
                        """
                        SELECT event_type, occurred_at, payload_json
                        FROM runtime_events
                        ORDER BY event_id DESC
                        LIMIT 100
                        """
                    ).fetchall()
                    conn.close()
                    events = []
                    for row in rows:
                        payload = json.loads(row["payload_json"])
                        item = _event_summary(row["event_type"], payload)
                        item["occurred_at"] = row["occurred_at"]
                        events.append(item)

                    b_keys = binding.keys()
                    live_proj_ids = ["cosmos"]
                    # If in multi-project mode and not scoped to an explicit test db, also include active refs from other live developer projects
                    if not explicit_db and (project is None or project == "all"):
                        dev_projects = discover_developer_projects(root)
                        for dp in dev_projects:
                            if dp["id"] == "cosmos":
                                continue
                            if dp.get("is_live"):
                                live_proj_ids.append(dp["id"])
                                g_file = Path(dp["path"]) / ".cosmos" / "graph.json"
                                if g_file.is_file():
                                    try:
                                        d_recs = json.loads(g_file.read_text(encoding="utf-8"))
                                        for dr in d_recs:
                                            if dr.get("record_type") == "node" and (
                                                dr.get("lifecycle_state") == "active"
                                                or dr.get("node_type") in ("actor", "artifact", "entity")
                                            ):
                                                nid = dr.get("id")
                                                if nid and nid not in selected_refs:
                                                    selected_refs.append(nid)
                                                    roles[nid] = "active_context"
                                    except Exception:
                                        pass

                    active_pid = "cosmos" if project == "cosmos" else ("all" if len(live_proj_ids) > 1 else "cosmos")
                    return {
                        "connected": True,
                        "database_path": str(path),
                        "active_project_id": active_pid,
                        "live_project_ids": live_proj_ids,
                        "binding_id": binding["binding_id"],
                        "episode_id": binding["episode_id"],
                        "task_ref": binding["task_ref"] if "task_ref" in b_keys else "",
                        "objective": binding["objective"] if "objective" in b_keys else "",
                        "episode_state": binding["episode_state"] if "episode_state" in b_keys else "running",
                        "graph_revision": binding["graph_revision"] if "graph_revision" in b_keys else "",
                        "created_at": binding["created_at"],
                        "selected_refs": selected_refs,
                        "roles": roles,
                        "events": events,
                        "note": "Observable Cosmos binding/effect trace only; no model-private reasoning is exposed.",
                    }
            except Exception:
                pass

    # Fallback to active graph nodes and filesystem watcher events
    root = (repo_root or repository_root()).resolve()
    graph_file = root / ".cosmos" / "graph.json"
    if graph_file.is_file():
        try:
            records = json.loads(graph_file.read_text(encoding="utf-8"))
            active_nodes = [
                r["id"] for r in records
                if isinstance(r, dict) and r.get("lifecycle_state") == "active"
            ]
            events = []
            for r in records:
                if r.get("node_type") == "event" or r.get("record_type") == "event":
                    events.append({
                        "event_type": r.get("event_type", "event"),
                        "occurred_at": r.get("temporal", {}).get("created_at", ""),
                        "action": r.get("qualifiers", {}).get("action", "modified"),
                        "resource_ref": r.get("qualifiers", {}).get("abs_path", r.get("id", "")),
                    })
            if active_nodes or events:
                return {
                    "connected": True,
                    "surface": "Cosmos Continuous Watcher",
                    "active_project_id": root.name.lower(),
                    "selected_refs": active_nodes,
                    "roles": {n: "active_node" for n in active_nodes},
                    "events": events[-16:],
                    "objective": "Observing project filesystem and semantic state",
                    "episode_state": "running",
                    "created_at": events[-1]["occurred_at"] if events else "",
                }
        except Exception:
            pass

    return {
        "connected": False,
        "selected_refs": [],
        "roles": {},
        "events": [],
    }


def read_defensibility_metrics(root: Path, runtime_db: Path | str | None = None) -> dict[str, Any]:
    """Read-only enterprise defensibility indicators, computed from this World's own state.

    Every field is derived from data actually present in the repository (the
    graph, the effect log) rather than asserted. A field this function has no
    honest way to compute from repo state is reported as ``None`` /
    ``"NOT_MEASURED"``, never a plausible-looking constant: a defensibility
    surface that always reports success regardless of the underlying system's
    actual state would be a false assurance, which is worse than reporting
    nothing.
    """
    graph_path = root / ".cosmos" / "graph.json"
    total_nodes = 0
    live_nodes = 0
    if graph_path.exists():
        try:
            records = json.loads(graph_path.read_text(encoding="utf-8"))
            nodes = [r for r in records if isinstance(r, dict) and r.get("record_type") == "node"]
            total_nodes = len(nodes)
            live_nodes = len([n for n in nodes if n.get("lifecycle_state") not in ("stale", "cold", "quarantine")])
        except Exception:
            pass
    live_reachability_rate = (live_nodes / total_nodes) if total_nodes else None

    effect_log = root / ".cosmos" / "studio" / "effect-log.jsonl"
    denied_count = 0
    total_effects = 0
    if effect_log.exists():
        try:
            lines = [ln for ln in effect_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
            total_effects = len(lines)
            denied_count = len([ln for ln in lines if '"denied"' in ln.lower() or '"blocked"' in ln.lower()])
        except Exception:
            pass

    return {
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "epistemic_moat": {
            "ground_truth_nodes": total_nodes,
            "live_nodes": live_nodes,
            "live_reachability_rate": live_reachability_rate,
        },
        "boundary_enforcement": {
            "effects_logged": total_effects,
            "denied_or_blocked_effects": denied_count,
            "note": "Path-traversal and cloud-metadata-SSRF denial are exercised live per call "
                    "via cosmos_propose_effect; see runtime/tests/test_cosmos_mcp_governed_tools.py "
                    "for the verified denial cases.",
        },
    }


def make_handler(
    root: Path | None = None,
    runtime_db: Path | str | None = None,
    project_manifest: Path | str | None = None,
) -> type[BaseHTTPRequestHandler]:
    repo_root = (root or repository_root()).resolve()
    static_root = repo_root / "tools" / "observatory"
    if not static_root.is_dir():
        static_root = Path(__file__).resolve().parent / "observatory"

    class ObservatoryHandler(BaseHTTPRequestHandler):
        server_version = "CosmosObservatory/1.5"

        def _json(self, payload: dict[str, Any], status: int = 200) -> None:
            raw = json.dumps(payload, sort_keys=True).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(raw)
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                pass

        def _method_not_allowed(self) -> None:
            self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
            self.send_header("Allow", "GET, HEAD")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            self._method_not_allowed()

        def do_PUT(self) -> None:
            self._method_not_allowed()

        def do_PATCH(self) -> None:
            self._method_not_allowed()

        def do_DELETE(self) -> None:
            self._method_not_allowed()

        def do_HEAD(self) -> None:
            self._handle_get()

        def do_GET(self) -> None:
            self._handle_get()

        def _handle_get(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/status":
                self._json({
                    "product": "Cosmos 1.5",
                    "surface": "Cosmos Observatory",
                    "mode": "read_only",
                    "runtime_db_configured": runtime_db is not None,
                    "project_manifest_configured": project_manifest is not None,
                })
                return
            if parsed.path == "/api/projects":
                self._json({"projects": discover_developer_projects(repo_root)})
                return
            if parsed.path == "/api/activation":
                qs = parse_qs(parsed.query)
                proj = (qs.get("project") or [None])[0]
                self._json(read_runtime_activation(runtime_db, repo_root, project=proj))
                return
            if parsed.path == "/api/graph":
                qs = parse_qs(parsed.query)
                world = (qs.get("world") or ["all"])[0]
                project = (qs.get("project") or ["all"])[0]
                if world not in {"all", "self_hosting", "personal", "developer", "company"}:
                    self._json({"error": "unknown world"}, status=404)
                    return
                self._json(build_world_payload(
                    world,
                    repo_root,
                    project_manifest=project_manifest,
                    project=project,
                ))
                return

            relative = "index.html" if parsed.path in {"/", ""} else parsed.path.lstrip("/")
            target = (static_root / relative).resolve()
            try:
                target.relative_to(static_root.resolve())
            except ValueError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            raw = target.read_bytes()
            content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(raw)
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                pass

        def log_message(self, format: str, *args: Any) -> None:
            # Keep the local Observatory quiet unless an error is emitted by the server.
            return

    return ObservatoryHandler


def _resolve_project_manifest(
    runtime_db: Path | str | None,
    project_manifest: Path | str | None = None,
) -> Path | None:
    if project_manifest is not None:
        manifest = Path(project_manifest).resolve()
        if not manifest.is_file():
            raise FileNotFoundError(f"project manifest not found: {manifest}")
        return manifest
    if runtime_db is None:
        return None
    db = Path(runtime_db).resolve()
    candidate = db.parent.parent / "cosmos.environment.json"
    return candidate if candidate.is_file() else None


def serve(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    runtime_db: Path | str | None = None,
    project_manifest: Path | str | None = None,
    root: Path | None = None,
) -> None:
    resolved_manifest = _resolve_project_manifest(runtime_db, project_manifest)
    handler = make_handler(root=root, runtime_db=runtime_db)
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"Cosmos Observatory 1.6 — read-only — http://{host}:{port}")
    if runtime_db:
        print(f"Activation source: {Path(runtime_db).resolve()}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the read-only Cosmos 1.5 Observatory")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--runtime-db", type=Path)
    args = parser.parse_args()
    serve(host=args.host, port=args.port, runtime_db=args.runtime_db)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
