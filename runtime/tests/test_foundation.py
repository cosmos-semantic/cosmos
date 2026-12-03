from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime.config import RuntimeConfig
from runtime.cosmos_runtime.model import ExecutionState, RuntimeErrorInfo, RuntimeEvent, utc_now
from runtime.cosmos_runtime.services import build_services


class RuntimeFoundationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = Path(self.tempdir.name) / "runtime.sqlite3"
        self.services = build_services(RuntimeConfig(database_path=self.db, environment_ref="cosmos:test"))

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _drive_to_running(self):
        ep = self.services.new_episode()
        for target in (ExecutionState.PREPARING, ExecutionState.READY, ExecutionState.RUNNING):
            self.services.store.transition_episode(ep.episode_id, target)
        return ep

    def test_invariant1_cannot_complete_without_result_observation(self) -> None:
        # LOOP-1 / DEC-2026-0920-07: no episode reaches COMPLETED without a
        # recorded result observation.
        from runtime.cosmos_runtime.store import ResultObservationRequired

        ep = self._drive_to_running()
        with self.assertRaises(ResultObservationRequired):
            self.services.store.transition_episode(ep.episode_id, ExecutionState.COMPLETED)
        # The episode must remain RUNNING, not silently advance.
        self.assertEqual(self.services.store.get_episode(ep.episode_id).state, ExecutionState.RUNNING)

    def test_invariant1_completes_after_result_observation(self) -> None:
        ep = self._drive_to_running()
        self.services.store.record_result_observation(
            ep.episode_id, correlation_id=ep.correlation_id, summary="done", verified=True)
        done = self.services.store.transition_episode(ep.episode_id, ExecutionState.COMPLETED)
        self.assertEqual(done.state, ExecutionState.COMPLETED)

    def test_invariant1_failed_is_exempt(self) -> None:
        # Failure is itself an observed result (Invariant 9): FAILED needs no observation.
        ep = self._drive_to_running()
        failed = self.services.store.transition_episode(ep.episode_id, ExecutionState.FAILED)
        self.assertEqual(failed.state, ExecutionState.FAILED)

    def test_episode_is_durable_across_service_recreation(self) -> None:
        episode = self.services.new_episode(
            task_ref="cosmos:test:task",
            actor_ref="cosmos:test:actor",
            environment_revision="rev-1",
        )
        self.services.store.transition_episode(
            episode.episode_id,
            ExecutionState.PREPARING,
            expected_state=ExecutionState.CREATED,
        )

        recreated = build_services(RuntimeConfig(database_path=self.db, environment_ref="cosmos:test"))
        loaded = recreated.store.get_episode(episode.episode_id)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded.state, ExecutionState.PREPARING)
        self.assertEqual(loaded.task_ref, "cosmos:test:task")
        self.assertEqual(loaded.actor_ref, "cosmos:test:actor")

    def test_illegal_transition_is_rejected(self) -> None:
        episode = self.services.new_episode()
        with self.assertRaises(ValueError):
            self.services.store.transition_episode(
                episode.episode_id,
                ExecutionState.COMPLETED,
                expected_state=ExecutionState.CREATED,
            )
        loaded = self.services.store.get_episode(episode.episode_id)
        assert loaded is not None
        self.assertEqual(loaded.state, ExecutionState.CREATED)

    def test_expected_state_prevents_stale_transition(self) -> None:
        episode = self.services.new_episode()
        self.services.store.transition_episode(
            episode.episode_id,
            ExecutionState.PREPARING,
            expected_state=ExecutionState.CREATED,
        )
        with self.assertRaises(ValueError):
            self.services.store.transition_episode(
                episode.episode_id,
                ExecutionState.READY,
                expected_state=ExecutionState.CREATED,
            )

    def test_structured_error_persists(self) -> None:
        episode = self.services.new_episode()
        error = RuntimeErrorInfo(code="runtime.bootstrap_failed", message="synthetic", retryable=False)
        self.services.store.transition_episode(
            episode.episode_id,
            ExecutionState.FAILED,
            expected_state=ExecutionState.CREATED,
            error=error,
        )
        loaded = self.services.store.get_episode(episode.episode_id)
        assert loaded is not None
        self.assertEqual(loaded.last_error.code, "runtime.bootstrap_failed")

    def test_event_stream_persists(self) -> None:
        episode = self.services.new_episode()
        self.services.store.append_event(RuntimeEvent(
            episode_id=episode.episode_id,
            event_type="runtime.synthetic",
            occurred_at=utc_now(),
            correlation_id=episode.correlation_id,
            payload={"value": 1},
        ))
        events = self.services.store.list_events(episode.episode_id)
        self.assertEqual([e.event_type for e in events], [
            "runtime.episode.created",
            "runtime.synthetic",
        ])

    def test_health_cli_clean_checkout_contract(self) -> None:
        health_db = Path(self.tempdir.name) / "health.sqlite3"
        proc = subprocess.run(
            [sys.executable, "-m", "runtime.cosmos_runtime", "health", "--db", str(health_db)],
            check=True,
            capture_output=True,
            text=True,
            timeout=600,
        )
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["runtime"], "cosmos")
        self.assertEqual(result["store"], "sqlite")
        self.assertTrue(health_db.exists())


if __name__ == "__main__":
    unittest.main()
