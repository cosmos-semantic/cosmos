"""Concurrency and Storage SPI tests for Cosmos Runtime SQLite store (DEF-4.2)."""
from __future__ import annotations

import concurrent.futures
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime.model import (
    ExecutionEpisode,
    ExecutionState,
    RuntimeEvent,
    TaskRecord,
    TaskState,
    utc_now,
)
from runtime.cosmos_runtime.store import SQLiteRuntimeStore, StorageBackend


class StoreConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-store-test-")
        self.db_path = Path(self.temp_dir.name) / "runtime.sqlite3"
        self.store = SQLiteRuntimeStore(self.db_path, timeout=30.0)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_implements_storage_backend_spi(self):
        self.assertIsInstance(self.store, StorageBackend)

    def test_concurrent_multi_worker_reads_and_writes(self):
        num_threads = 20
        ops_per_thread = 5

        def worker_task(thread_id: int):
            for i in range(ops_per_thread):
                task_ref = f"task:worker-{thread_id}-{i}"
                task = TaskRecord(
                    task_ref=task_ref,
                    objective=f"Worker objective {thread_id}-{i}",
                    task_state=TaskState.PENDING,
                    completion_evidence_refs=(),
                    requested_by_ref="user:tester",
                    environment_ref="env:test",
                    scope_refs=(),
                    idempotency_key=f"idem-{thread_id}-{i}",
                    created_at=utc_now(),
                    updated_at=utc_now(),
                    completion_criteria={},
                    evidence_criteria={},
                )
                self.store.create_task(task)

                # Put episode
                episode_id = f"ep:worker-{thread_id}-{i}"
                episode = ExecutionEpisode(
                    episode_id=episode_id,
                    correlation_id=f"corr-{thread_id}",
                    state=ExecutionState.RUNNING,
                    created_at=utc_now(),
                    updated_at=utc_now(),
                    task_ref=task_ref,
                )
                self.store.create_episode(episode)

                # Append event
                event = RuntimeEvent(
                    episode_id=episode_id,
                    correlation_id=f"corr-{thread_id}",
                    occurred_at=utc_now(),
                    event_type="test.step",
                    payload={"thread": thread_id, "step": i},
                )
                self.store.append_event(event)

                # Concurrent read
                fetched_task = self.store.get_task(task_ref)
                assert fetched_task is not None
                assert fetched_task.task_ref == task_ref

                events = self.store.list_events(episode_id)
                assert len(events) == 1

        with concurrent.futures.ThreadPoolExecutor(max_workers=num_threads) as executor:
            futures = [executor.submit(worker_task, tid) for tid in range(num_threads)]
            for future in concurrent.futures.as_completed(futures):
                future.result()  # Will raise if any thread encountered sqlite3.OperationalError

        # Verify all tasks were committed
        tasks = self.store.list_tasks()
        self.assertEqual(len(tasks), num_threads * ops_per_thread)

    def test_wal_checkpoint_execution(self):
        task = TaskRecord(
            task_ref="task:checkpoint-test",
            objective="Checkpoint test",
            task_state=TaskState.PENDING,
            completion_evidence_refs=(),
            requested_by_ref="user:tester",
            environment_ref="env:test",
            scope_refs=(),
            idempotency_key="idem-chk-01",
            created_at=utc_now(),
            updated_at=utc_now(),
            completion_criteria={},
            evidence_criteria={},
        )
        self.store.create_task(task)

        busy, log_frames, checkpointed = self.store.checkpoint("PASSIVE")
        self.assertEqual(busy, 0)
        self.assertGreaterEqual(checkpointed, 0)


if __name__ == "__main__":
    unittest.main()

