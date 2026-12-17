"""Read-only runtime/defensibility readers, extracted unchanged from the retired Observatory.

X-170 removed the Observatory web viewer (``tools/reference_observatory.py``).
Two of its readers are not UI: ``read_runtime_activation`` (the live
binding/effect trace an operator CLI reports) and ``read_defensibility_metrics``
(honest, computed enterprise indicators). They move here byte for byte, with
``discover_developer_projects`` and its cache, so the surviving CLI and
qualification surfaces keep the same output and the same honest
"NOT_MEASURED" behavior when repo state cannot prove a number.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools.reference_self_hosting import repository_root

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
