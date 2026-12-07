"""Cosmos observation projection (PV-T3.1).

Maps the runtime store's durable records (tasks, episodes, bindings,
events) into the same normalized observation shape the Delta projection
uses, so the Control Center can show real runtime activity alongside
Studio effect-log events. Every observation is tagged with its task_ref
for isolation (task A never includes B). Read-only: opens the SQLite
store in read-only mode and writes nothing.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

OBSERVATION_SCHEMA = "cosmos.observation-projection/1"


def _open_readonly(db_path: str | Path) -> sqlite3.Connection:
    """Open the runtime store in read-only mode (no writes, no schema init)."""
    uri = f"file:{Path(db_path).resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def project_runtime_observations(
    db_path: str | Path,
    *,
    task_ref: str | None = None,
) -> dict[str, Any]:
    """Project runtime store records into the observation format.

    Returns a dict with tasks, episodes, bindings, and events, each tagged
    with its task_ref. If task_ref is given, only observations for that
    task are included (isolation).
    """
    if not Path(db_path).exists():
        return {"schema": OBSERVATION_SCHEMA, "tasks": [], "episodes": [],
                "bindings": [], "events": [], "source_status": "missing"}

    conn = _open_readonly(db_path)
    try:
        tasks = _project_tasks(conn, task_ref)
        task_refs = {t["task_ref"] for t in tasks}
        episodes = _project_episodes(conn, task_refs or None)
        episode_ids = {e["episode_id"] for e in episodes}
        bindings = _project_bindings(conn, episode_ids or None)
        events = _project_events(conn, episode_ids or None)
    finally:
        conn.close()

    return {
        "schema": OBSERVATION_SCHEMA,
        "source_status": "ready",
        "tasks": tasks,
        "episodes": episodes,
        "bindings": bindings,
        "events": events,
    }


def _project_tasks(conn: sqlite3.Connection,
                   task_ref: str | None) -> list[dict[str, Any]]:
    if task_ref:
        rows = conn.execute(
            "SELECT * FROM runtime_tasks WHERE task_ref = ? ORDER BY created_at",
            (task_ref,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM runtime_tasks ORDER BY created_at").fetchall()
    return [{
        "task_ref": r["task_ref"],
        "objective": r["objective"],
        "state": r["task_state"],
        "requested_by": r["requested_by_ref"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
        "result_summary": r["result_summary"],
    } for r in rows]


def _project_episodes(conn: sqlite3.Connection,
                      task_refs: set[str] | None) -> list[dict[str, Any]]:
    if task_refs is None:
        rows = conn.execute(
            "SELECT * FROM runtime_episodes ORDER BY created_at").fetchall()
    else:
        placeholders = ",".join("?" for _ in task_refs)
        rows = conn.execute(
            f"SELECT * FROM runtime_episodes WHERE task_ref IN "
            f"({placeholders}) ORDER BY created_at",
            tuple(task_refs)).fetchall()
    return [{
        "episode_id": r["episode_id"],
        "task_ref": r["task_ref"],
        "actor_ref": r["actor_ref"],
        "state": r["state"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    } for r in rows]


def _project_bindings(conn: sqlite3.Connection,
                      episode_ids: set[str] | None) -> list[dict[str, Any]]:
    if episode_ids is None:
        rows = conn.execute(
            "SELECT * FROM runtime_bindings ORDER BY created_at").fetchall()
    else:
        placeholders = ",".join("?" for _ in episode_ids)
        rows = conn.execute(
            f"SELECT * FROM runtime_bindings WHERE episode_id IN "
            f"({placeholders}) ORDER BY created_at",
            tuple(episode_ids)).fetchall()
    return [{
        "binding_id": r["binding_id"],
        "episode_id": r["episode_id"],
        "task_ref": r["task_ref"],
        "status": r["status"],
        "content_digest": r["content_digest"],
        "created_at": r["created_at"],
    } for r in rows]


def _project_events(conn: sqlite3.Connection,
                    episode_ids: set[str] | None) -> list[dict[str, Any]]:
    if episode_ids is None:
        rows = conn.execute(
            "SELECT * FROM runtime_events ORDER BY event_id").fetchall()
    else:
        placeholders = ",".join("?" for _ in episode_ids)
        rows = conn.execute(
            f"SELECT * FROM runtime_events WHERE episode_id IN "
            f"({placeholders}) ORDER BY event_id",
            tuple(episode_ids)).fetchall()
    return [{
        "event_id": r["event_id"],
        "episode_id": r["episode_id"],
        "event_type": r["event_type"],
        "occurred_at": r["occurred_at"],
        "payload": json.loads(r["payload_json"]),
    } for r in rows]
