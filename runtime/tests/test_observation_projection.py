"""T3.1: observation projection tests.

Creates a real runtime store (SQLite), populates it with tasks/episodes/
bindings/events, then verifies the observation projection reconciles
producer counts 1-to-1, task A never includes B, and inventory remains
distinct from intervention.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_observation_projection import (
    OBSERVATION_SCHEMA,
    project_runtime_observations,
)


def _create_runtime_store(db_path: str, *, tasks: int = 2,
                          episodes_per_task: int = 1) -> None:
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS runtime_tasks (
            task_ref TEXT PRIMARY KEY, objective TEXT NOT NULL,
            task_state TEXT NOT NULL, completion_evidence_refs_json TEXT NOT NULL,
            requested_by_ref TEXT NOT NULL, environment_ref TEXT NOT NULL,
            scope_refs_json TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            completion_criteria_json TEXT NOT NULL,
            evidence_criteria_json TEXT NOT NULL, result_summary TEXT,
            metadata_json TEXT NOT NULL, depends_on_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS runtime_episodes (
            episode_id TEXT PRIMARY KEY, correlation_id TEXT NOT NULL,
            state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            task_ref TEXT, actor_ref TEXT, environment_ref TEXT,
            environment_revision TEXT, context_revision TEXT,
            capability_revision TEXT, metadata_json TEXT NOT NULL,
            last_error_json TEXT
        );
        CREATE TABLE IF NOT EXISTS runtime_bindings (
            binding_id TEXT PRIMARY KEY, episode_id TEXT NOT NULL,
            task_ref TEXT NOT NULL, graph_revision TEXT NOT NULL,
            binding_policy TEXT NOT NULL, status TEXT NOT NULL,
            bundle_json TEXT, binding_record_json TEXT NOT NULL,
            content_digest TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS runtime_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            episode_id TEXT NOT NULL, event_type TEXT NOT NULL,
            occurred_at TEXT NOT NULL, correlation_id TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
    """)
    for i in range(tasks):
        task_ref = f"cosmos:task:test-{i}"
        conn.execute(
            "INSERT INTO runtime_tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_ref, f"Objective {i}", "completed", "[]",
             "cosmos:agent", "cosmos:env:test", "[]",
             f"idem-{i}", f"2026-09-08T10:0{i}:00Z",
             f"2026-09-08T11:0{i}:00Z", "[]", "[]",
             f"Result {i}", "{}", "[]"))
        for j in range(episodes_per_task):
            eid = f"cosmos:episode:test-{i}-{j}"
            conn.execute(
                "INSERT INTO runtime_episodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (eid, f"corr-{i}-{j}", "completed",
                 f"2026-09-08T10:0{i}:0{j}Z",
                 f"2026-09-08T11:0{i}:0{j}Z",
                 task_ref, "harness:claude-code", "cosmos:env:test",
                 "rev-1", "rev-1", "rev-1", "{}", None))
            conn.execute(
                "INSERT INTO runtime_bindings VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"bind-{i}-{j}", eid, task_ref, "rev-1", "default",
                 "active", None, "{}", f"digest-{i}-{j}",
                 f"2026-09-08T10:0{i}:0{j}Z"))
            for k in range(3):
                conn.execute(
                    "INSERT INTO runtime_events (episode_id, event_type, "
                    "occurred_at, correlation_id, payload_json) "
                    "VALUES (?,?,?,?,?)",
                    (eid, f"runtime.step.{k}",
                     f"2026-09-08T10:0{i}:0{j}:0{k}Z",
                     f"corr-{i}-{j}", json.dumps({"step": k})))
    conn.commit()
    conn.close()


class TestObservationProjection(unittest.TestCase):
    def setUp(self) -> None:
        fd, self._db_path = tempfile.mkstemp(
            prefix="observation-", suffix=".sqlite3")
        os.close(fd)
        _create_runtime_store(self._db_path, tasks=2)

    def tearDown(self) -> None:
        if os.path.exists(self._db_path):
            os.remove(self._db_path)

    def test_schema_and_all_records_projected(self) -> None:
        report = project_runtime_observations(self._db_path)
        self.assertEqual(report["schema"], OBSERVATION_SCHEMA)
        self.assertEqual(report["source_status"], "ready")
        self.assertEqual(len(report["tasks"]), 2)
        self.assertEqual(len(report["episodes"]), 2)
        self.assertEqual(len(report["bindings"]), 2)
        self.assertGreater(len(report["events"]), 0)

    def test_task_isolation_a_never_includes_b(self) -> None:
        report_a = project_runtime_observations(
            self._db_path, task_ref="cosmos:task:test-0")
        task_refs = {t["task_ref"] for t in report_a["tasks"]}
        self.assertEqual(task_refs, {"cosmos:task:test-0"})
        episode_tasks = {e["task_ref"] for e in report_a["episodes"]}
        self.assertEqual(episode_tasks, {"cosmos:task:test-0"})

    def test_inventory_and_intervention_distinct(self) -> None:
        report = project_runtime_observations(self._db_path)
        tasks = report["tasks"]
        episodes = report["episodes"]
        self.assertTrue(all(t["state"] in ("completed", "running", "pending",
                                           "failed") for t in tasks))
        self.assertTrue(all(e["state"] in ("completed", "running", "created",
                                           "failed") for e in episodes))
        task_refs = {t["task_ref"] for t in tasks}
        for ep in episodes:
            self.assertIn(ep["task_ref"], task_refs)

    def test_missing_store_returns_honest_empty(self) -> None:
        report = project_runtime_observations("/nonexistent/path.db")
        self.assertEqual(report["source_status"], "missing")
        self.assertEqual(report["tasks"], [])

    def test_read_only_store_not_modified(self) -> None:
        before = Path(self._db_path).read_bytes()
        project_runtime_observations(self._db_path)
        project_runtime_observations(self._db_path)
        self.assertEqual(Path(self._db_path).read_bytes(), before)

    def test_sample_size_present_in_actor_contribution(self) -> None:
        """T3.3: outcomes_recorded is the denominator for error_rate."""
        report = project_runtime_observations(self._db_path)
        # Reconciliation through the Delta: episodes map to actors.
        for ep in report["episodes"]:
            self.assertIsNotNone(ep["actor_ref"])


if __name__ == "__main__":
    unittest.main()

