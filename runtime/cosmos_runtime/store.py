from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .model import (
    ExecutionEpisode,
    ExecutionPackage,
    ExecutionState,
    RuntimeErrorInfo,
    RuntimeEvent,
    TaskRecord,
    TaskState,
    utc_now,
    validate_transition,
)


class SQLiteRuntimeStore:
    """Durable Phase 7 continuity store.

    SQLite is the baseline implementation, not a Cosmos semantic invariant.
    Runtime callers consume this interface rather than SQLite directly.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runtime_tasks (
                    task_ref TEXT PRIMARY KEY,
                    objective TEXT NOT NULL,
                    task_state TEXT NOT NULL,
                    completion_evidence_refs_json TEXT NOT NULL,
                    requested_by_ref TEXT NOT NULL,
                    environment_ref TEXT NOT NULL,
                    scope_refs_json TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completion_criteria_json TEXT NOT NULL,
                    evidence_criteria_json TEXT NOT NULL,
                    result_summary TEXT,
                    metadata_json TEXT NOT NULL,
                    depends_on_json TEXT NOT NULL DEFAULT '[]'
                );

                CREATE TABLE IF NOT EXISTS execution_packages (
                    package_id TEXT PRIMARY KEY,
                    task_ref TEXT NOT NULL UNIQUE,
                    objective TEXT NOT NULL,
                    requester_ref TEXT NOT NULL,
                    execution_actor_ref TEXT,
                    environment_ref TEXT NOT NULL,
                    environment_revision TEXT,
                    scope_refs_json TEXT NOT NULL,
                    modality_hints_json TEXT NOT NULL,
                    tool_hints_json TEXT NOT NULL,
                    completion_criteria_json TEXT NOT NULL,
                    evidence_criteria_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    FOREIGN KEY(task_ref) REFERENCES runtime_tasks(task_ref)
                );

                CREATE TABLE IF NOT EXISTS runtime_episodes (
                    episode_id TEXT PRIMARY KEY,
                    correlation_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    task_ref TEXT,
                    actor_ref TEXT,
                    environment_ref TEXT,
                    environment_revision TEXT,
                    context_revision TEXT,
                    capability_revision TEXT,
                    metadata_json TEXT NOT NULL,
                    last_error_json TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_runtime_episode_correlation
                    ON runtime_episodes(correlation_id, episode_id);
                CREATE INDEX IF NOT EXISTS idx_runtime_episode_task
                    ON runtime_episodes(task_ref, created_at);

                CREATE TABLE IF NOT EXISTS runtime_bindings (
                    binding_id TEXT PRIMARY KEY,
                    episode_id TEXT NOT NULL,
                    task_ref TEXT NOT NULL,
                    graph_revision TEXT NOT NULL,
                    binding_policy TEXT NOT NULL,
                    status TEXT NOT NULL,
                    bundle_json TEXT,
                    binding_record_json TEXT NOT NULL,
                    content_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(episode_id) REFERENCES runtime_episodes(episode_id)
                );
                CREATE INDEX IF NOT EXISTS idx_runtime_bindings_episode
                    ON runtime_bindings(episode_id, created_at);

                CREATE TABLE IF NOT EXISTS runtime_checkpoints (
                    checkpoint_id TEXT PRIMARY KEY,
                    episode_id TEXT NOT NULL,
                    context_revision TEXT,
                    capability_revision TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(episode_id) REFERENCES runtime_episodes(episode_id)
                );
                CREATE INDEX IF NOT EXISTS idx_runtime_checkpoints_episode
                    ON runtime_checkpoints(episode_id, created_at);

                CREATE TABLE IF NOT EXISTS runtime_idempotency (
                    idempotency_key TEXT PRIMARY KEY,
                    episode_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(episode_id) REFERENCES runtime_episodes(episode_id)
                );

                CREATE TABLE IF NOT EXISTS runtime_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    episode_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    correlation_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    FOREIGN KEY(episode_id) REFERENCES runtime_episodes(episode_id)
                );
                CREATE INDEX IF NOT EXISTS idx_runtime_events_episode
                    ON runtime_events(episode_id, event_id);
                """
            )
            # Additive schema migration: pre-existing runtime databases created
            # before the autonomous-continuation extension lack the dependency
            # edge column. Adding it (with a JSON default) preserves all rows.
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(runtime_tasks)")}
            if "depends_on_json" not in cols:
                conn.execute(
                    "ALTER TABLE runtime_tasks ADD COLUMN depends_on_json TEXT NOT NULL DEFAULT '[]'"
                )

    def health(self) -> dict[str, Any]:
        with self._connect() as conn:
            version = conn.execute("select sqlite_version()").fetchone()[0]
            conn.execute("select 1").fetchone()
        return {"status": "ok", "store": "sqlite", "sqlite_version": version}

    # ---- Task continuity -------------------------------------------------

    def create_task(self, task: TaskRecord) -> TaskRecord:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO runtime_tasks (
                    task_ref, objective, task_state, completion_evidence_refs_json,
                    requested_by_ref, environment_ref, scope_refs_json,
                    idempotency_key, created_at, updated_at,
                    completion_criteria_json, evidence_criteria_json,
                    result_summary, metadata_json, depends_on_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task.task_ref,
                    task.objective,
                    task.task_state.value,
                    json.dumps(task.completion_evidence_refs, sort_keys=True),
                    task.requested_by_ref,
                    task.environment_ref,
                    json.dumps(task.scope_refs, sort_keys=True),
                    task.idempotency_key,
                    task.created_at,
                    task.updated_at,
                    json.dumps(task.completion_criteria, sort_keys=True),
                    json.dumps(task.evidence_criteria, sort_keys=True),
                    task.result_summary,
                    json.dumps(task.metadata, sort_keys=True),
                    json.dumps(sorted(set(task.depends_on)), sort_keys=True),
                ),
            )
        return task

    def _task_from_row(self, row: sqlite3.Row) -> TaskRecord:
        return TaskRecord.from_dict({
            "task_ref": row["task_ref"],
            "objective": row["objective"],
            "task_state": row["task_state"],
            "completion_evidence_refs": json.loads(row["completion_evidence_refs_json"]),
            "requested_by_ref": row["requested_by_ref"],
            "environment_ref": row["environment_ref"],
            "scope_refs": json.loads(row["scope_refs_json"]),
            "idempotency_key": row["idempotency_key"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completion_criteria": json.loads(row["completion_criteria_json"]),
            "evidence_criteria": json.loads(row["evidence_criteria_json"]),
            "result_summary": row["result_summary"],
            "metadata": json.loads(row["metadata_json"]),
            "depends_on": json.loads(row["depends_on_json"]),
        })

    def get_task(self, task_ref: str) -> TaskRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runtime_tasks WHERE task_ref = ?", (task_ref,)
            ).fetchone()
        return self._task_from_row(row) if row is not None else None

    def get_task_by_idempotency_key(self, key: str) -> TaskRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runtime_tasks WHERE idempotency_key = ?", (key,)
            ).fetchone()
        return self._task_from_row(row) if row is not None else None

    def list_tasks(self) -> list[TaskRecord]:
        """All durable tasks in deterministic (created_at, task_ref) order.

        The continuation engine enumerates the authorized task pool from this
        method; ordering is stable so scheduling decisions are reproducible
        across agents and processes (spec §5, §23).
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runtime_tasks ORDER BY created_at, task_ref"
            ).fetchall()
        return [self._task_from_row(row) for row in rows]

    def set_task_state(self, task_ref: str, state: TaskState) -> TaskRecord:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runtime_tasks SET task_state = ?, updated_at = ? WHERE task_ref = ?",
                (state.value, utc_now(), task_ref),
            )
            if cur.rowcount != 1:
                raise KeyError(f"unknown task: {task_ref}")
        result = self.get_task(task_ref)
        assert result is not None
        return result

    def complete_task(
        self,
        task_ref: str,
        *,
        evidence_refs: list[str],
        result_summary: str,
    ) -> TaskRecord:
        with self._connect() as conn:
            cur = conn.execute(
                """UPDATE runtime_tasks
                   SET task_state = ?, completion_evidence_refs_json = ?,
                       result_summary = ?, updated_at = ?
                   WHERE task_ref = ?""",
                (
                    TaskState.COMPLETED.value,
                    json.dumps(sorted(set(evidence_refs)), sort_keys=True),
                    result_summary,
                    utc_now(),
                    task_ref,
                ),
            )
            if cur.rowcount != 1:
                raise KeyError(f"unknown task: {task_ref}")
        result = self.get_task(task_ref)
        assert result is not None
        return result

    # ---- Execution packages ---------------------------------------------

    def create_execution_package(self, package: ExecutionPackage) -> ExecutionPackage:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO execution_packages (
                    package_id, task_ref, objective, requester_ref, execution_actor_ref,
                    environment_ref, environment_revision, scope_refs_json,
                    modality_hints_json, tool_hints_json, completion_criteria_json,
                    evidence_criteria_json, created_at, status, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    package.package_id,
                    package.task_ref,
                    package.objective,
                    package.requester_ref,
                    package.execution_actor_ref,
                    package.environment_ref,
                    package.environment_revision,
                    json.dumps(package.scope_refs, sort_keys=True),
                    json.dumps(package.modality_hints, sort_keys=True),
                    json.dumps(package.tool_hints, sort_keys=True),
                    json.dumps(package.completion_criteria, sort_keys=True),
                    json.dumps(package.evidence_criteria, sort_keys=True),
                    package.created_at,
                    package.status,
                    json.dumps(package.metadata, sort_keys=True),
                ),
            )
        return package

    def _package_from_row(self, row: sqlite3.Row) -> ExecutionPackage:
        return ExecutionPackage(
            package_id=row["package_id"],
            task_ref=row["task_ref"],
            objective=row["objective"],
            requester_ref=row["requester_ref"],
            execution_actor_ref=row["execution_actor_ref"],
            environment_ref=row["environment_ref"],
            environment_revision=row["environment_revision"],
            scope_refs=json.loads(row["scope_refs_json"]),
            modality_hints=json.loads(row["modality_hints_json"]),
            tool_hints=json.loads(row["tool_hints_json"]),
            completion_criteria=json.loads(row["completion_criteria_json"]),
            evidence_criteria=json.loads(row["evidence_criteria_json"]),
            created_at=row["created_at"],
            status=row["status"],
            metadata=json.loads(row["metadata_json"]),
        )

    def get_execution_package(self, package_id: str) -> ExecutionPackage | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM execution_packages WHERE package_id = ?", (package_id,)
            ).fetchone()
        return self._package_from_row(row) if row is not None else None

    def get_execution_package_for_task(self, task_ref: str) -> ExecutionPackage | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM execution_packages WHERE task_ref = ?", (task_ref,)
            ).fetchone()
        return self._package_from_row(row) if row is not None else None

    def set_execution_package_status(self, task_ref: str, status: str) -> ExecutionPackage:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE execution_packages SET status = ? WHERE task_ref = ?",
                (status, task_ref),
            )
            if cur.rowcount != 1:
                raise KeyError(f"no execution package for task: {task_ref}")
        result = self.get_execution_package_for_task(task_ref)
        assert result is not None
        return result

    # ---- Runtime episodes ------------------------------------------------

    def create_episode(self, episode: ExecutionEpisode) -> ExecutionEpisode:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO runtime_episodes (
                    episode_id, correlation_id, state, created_at, updated_at,
                    task_ref, actor_ref, environment_ref, environment_revision,
                    context_revision, capability_revision, metadata_json, last_error_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    episode.episode_id,
                    episode.correlation_id,
                    episode.state.value,
                    episode.created_at,
                    episode.updated_at,
                    episode.task_ref,
                    episode.actor_ref,
                    episode.environment_ref,
                    episode.environment_revision,
                    episode.context_revision,
                    episode.capability_revision,
                    json.dumps(episode.metadata, sort_keys=True),
                    json.dumps(episode.last_error.to_dict(), sort_keys=True) if episode.last_error else None,
                ),
            )
        return episode

    def _episode_from_row(self, row: sqlite3.Row) -> ExecutionEpisode:
        error = json.loads(row["last_error_json"]) if row["last_error_json"] else None
        return ExecutionEpisode.from_dict({
            "episode_id": row["episode_id"],
            "correlation_id": row["correlation_id"],
            "state": row["state"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "task_ref": row["task_ref"],
            "actor_ref": row["actor_ref"],
            "environment_ref": row["environment_ref"],
            "environment_revision": row["environment_revision"],
            "context_revision": row["context_revision"],
            "capability_revision": row["capability_revision"],
            "metadata": json.loads(row["metadata_json"]),
            "last_error": error,
        })

    def get_episode(self, episode_id: str) -> ExecutionEpisode | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runtime_episodes WHERE episode_id = ?", (episode_id,)
            ).fetchone()
        return self._episode_from_row(row) if row is not None else None

    def get_latest_episode_for_task(self, task_ref: str) -> ExecutionEpisode | None:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM runtime_episodes
                   WHERE task_ref = ?
                   ORDER BY created_at DESC, episode_id DESC
                   LIMIT 1""",
                (task_ref,),
            ).fetchone()
        return self._episode_from_row(row) if row is not None else None

    def transition_episode(
        self,
        episode_id: str,
        target: ExecutionState,
        *,
        error: RuntimeErrorInfo | None = None,
        expected_state: ExecutionState | None = None,
    ) -> ExecutionEpisode:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runtime_episodes WHERE episode_id = ?", (episode_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown episode: {episode_id}")
            current = ExecutionState(row["state"])
            if expected_state is not None and current != expected_state:
                raise ValueError(
                    f"runtime state conflict: expected {expected_state.value}, got {current.value}"
                )
            validate_transition(current, target)
            updated_at = utc_now()
            conn.execute(
                """UPDATE runtime_episodes
                   SET state = ?, updated_at = ?, last_error_json = ?
                   WHERE episode_id = ?""",
                (
                    target.value,
                    updated_at,
                    json.dumps(error.to_dict(), sort_keys=True) if error else None,
                    episode_id,
                ),
            )
        result = self.get_episode(episode_id)
        assert result is not None
        return result

    def set_episode_context_revision(self, episode_id: str, revision: str) -> ExecutionEpisode:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runtime_episodes SET context_revision = ?, updated_at = ? WHERE episode_id = ?",
                (revision, utc_now(), episode_id),
            )
            if cur.rowcount != 1:
                raise KeyError(f"unknown episode: {episode_id}")
        result = self.get_episode(episode_id)
        assert result is not None
        return result

    def set_episode_capability_revision(self, episode_id: str, revision: str) -> ExecutionEpisode:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE runtime_episodes SET capability_revision = ?, updated_at = ? WHERE episode_id = ?",
                (revision, utc_now(), episode_id),
            )
            if cur.rowcount != 1:
                raise KeyError(f"unknown episode: {episode_id}")
        result = self.get_episode(episode_id)
        assert result is not None
        return result

    # ---- Binding snapshots ----------------------------------------------

    def save_binding_snapshot(
        self,
        *,
        binding_id: str,
        episode_id: str,
        task_ref: str,
        graph_revision: str,
        binding_policy: str,
        status: str,
        bundle: dict[str, Any] | None,
        binding_record: dict[str, Any],
        content_digest: str,
        created_at: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO runtime_bindings (
                    binding_id, episode_id, task_ref, graph_revision, binding_policy,
                    status, bundle_json, binding_record_json, content_digest, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    binding_id,
                    episode_id,
                    task_ref,
                    graph_revision,
                    binding_policy,
                    status,
                    json.dumps(bundle, sort_keys=True) if bundle is not None else None,
                    json.dumps(binding_record, sort_keys=True),
                    content_digest,
                    created_at,
                ),
            )

    def get_latest_binding(self, episode_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM runtime_bindings
                   WHERE episode_id = ?
                   ORDER BY created_at DESC, binding_id DESC
                   LIMIT 1""",
                (episode_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "binding_id": row["binding_id"],
            "episode_id": row["episode_id"],
            "task_ref": row["task_ref"],
            "graph_revision": row["graph_revision"],
            "binding_policy": row["binding_policy"],
            "status": row["status"],
            "bundle": json.loads(row["bundle_json"]) if row["bundle_json"] else None,
            "binding_record": json.loads(row["binding_record_json"]),
            "content_digest": row["content_digest"],
            "created_at": row["created_at"],
        }

    # ---- Resilience state -----------------------------------------------

    def save_checkpoint(self, checkpoint: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO runtime_checkpoints (
                    checkpoint_id, episode_id, context_revision, capability_revision,
                    payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    checkpoint["checkpoint_id"],
                    checkpoint["episode_id"],
                    checkpoint.get("context_revision"),
                    checkpoint.get("capability_revision"),
                    json.dumps(checkpoint.get("payload", {}), sort_keys=True),
                    checkpoint["created_at"],
                ),
            )

    def get_latest_checkpoint(self, episode_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT * FROM runtime_checkpoints
                   WHERE episode_id = ?
                   ORDER BY created_at DESC, checkpoint_id DESC
                   LIMIT 1""",
                (episode_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "checkpoint_id": row["checkpoint_id"],
            "episode_id": row["episode_id"],
            "context_revision": row["context_revision"],
            "capability_revision": row["capability_revision"],
            "payload": json.loads(row["payload_json"]),
            "created_at": row["created_at"],
        }

    def claim_idempotency(self, key: str, episode_id: str) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """INSERT OR IGNORE INTO runtime_idempotency
                   (idempotency_key, episode_id, status, result_json, created_at, updated_at)
                   VALUES (?, ?, 'pending', NULL, ?, ?)""",
                (key, episode_id, now, now),
            )
            claimed = cur.rowcount == 1
            row = conn.execute(
                "SELECT * FROM runtime_idempotency WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
        assert row is not None
        if row["episode_id"] != episode_id:
            raise ValueError("idempotency key belongs to another episode")
        return {
            "claimed": claimed,
            "status": row["status"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
        }

    def complete_idempotency(self, key: str, result: Any) -> None:
        with self._connect() as conn:
            cur = conn.execute(
                """UPDATE runtime_idempotency
                   SET status = 'completed', result_json = ?, updated_at = ?
                   WHERE idempotency_key = ? AND status = 'pending'""",
                (json.dumps(result, sort_keys=True), utc_now(), key),
            )
            if cur.rowcount != 1:
                raise ValueError("idempotency entry is not pending")

    def mark_idempotency_indeterminate(self, key: str) -> None:
        with self._connect() as conn:
            cur = conn.execute(
                """UPDATE runtime_idempotency
                   SET status = 'indeterminate', updated_at = ?
                   WHERE idempotency_key = ? AND status = 'pending'""",
                (utc_now(), key),
            )
            if cur.rowcount != 1:
                raise ValueError("idempotency entry is not pending")

    # ---- Runtime event stream -------------------------------------------

    def append_event(self, event: RuntimeEvent) -> RuntimeEvent:
        with self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO runtime_events
                   (episode_id, event_type, occurred_at, correlation_id, payload_json)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    event.episode_id,
                    event.event_type,
                    event.occurred_at,
                    event.correlation_id,
                    json.dumps(event.payload, sort_keys=True),
                ),
            )
            event.event_id = int(cur.lastrowid)
        return event

    def list_events(self, episode_id: str) -> list[RuntimeEvent]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runtime_events WHERE episode_id = ? ORDER BY event_id",
                (episode_id,),
            ).fetchall()
        return [
            RuntimeEvent(
                event_id=row["event_id"],
                episode_id=row["episode_id"],
                event_type=row["event_type"],
                occurred_at=row["occurred_at"],
                correlation_id=row["correlation_id"],
                payload=json.loads(row["payload_json"]),
            )
            for row in rows
        ]
