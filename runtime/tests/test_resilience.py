from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from runtime.cosmos_runtime import (
    CheckpointManager,
    ConcurrentWorkerPool,
    EffectLedger,
    ExecutionControl,
    IndeterminateEffectError,
    ObjectiveRequest,
    RetryController,
    RetryPolicy,
    RuntimeConfig,
    RuntimeTimeout,
    TransientRuntimeError,
    WorkerContext,
    build_services,
    run_with_timeout,
)
from runtime.cosmos_runtime.model import ExecutionState, TaskState


ACTOR = "cosmos:actor:resilience"


class ResilienceTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.services = build_services(RuntimeConfig(
            database_path=Path(self.tempdir.name) / "runtime.sqlite3",
            environment_ref="cosmos:test",
        ))
        self.intake = self.services.intake_objective(ObjectiveRequest(
            objective="recover safely",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:test",
            idempotency_key="resilience-test",
        ))

    def tearDown(self):
        self.tempdir.cleanup()

    def test_bounded_retry_retries_transient_but_not_terminal_errors(self):
        attempts = {"count": 0}
        def operation():
            attempts["count"] += 1
            if attempts["count"] < 3:
                raise TransientRuntimeError("temporary")
            return "ok"
        controller = RetryController(RetryPolicy(max_attempts=3))
        self.assertEqual(controller.run(operation), "ok")
        self.assertEqual(attempts["count"], 3)

        terminal = {"count": 0}
        def bad():
            terminal["count"] += 1
            raise ValueError("terminal")
        with self.assertRaises(ValueError):
            controller.run(bad)
        self.assertEqual(terminal["count"], 1)

    def test_timeout_is_explicit(self):
        with self.assertRaises(RuntimeTimeout):
            run_with_timeout(lambda: time.sleep(0.05), 0.001)

    def test_effect_ledger_reuses_completed_result_without_duplicate_effect(self):
        ledger = EffectLedger(self.services)
        calls = {"count": 0}
        def effect():
            calls["count"] += 1
            return {"receipt": "r1"}
        first = ledger.execute_once(
            episode_id=self.intake.episode_id,
            idempotency_key="effect:1",
            operation=effect,
        )
        second = ledger.execute_once(
            episode_id=self.intake.episode_id,
            idempotency_key="effect:1",
            operation=effect,
        )
        self.assertEqual(first, second)
        self.assertEqual(calls["count"], 1)

    def test_ambiguous_failed_effect_is_not_blindly_retried(self):
        ledger = EffectLedger(self.services)
        calls = {"count": 0}
        def effect():
            calls["count"] += 1
            raise RuntimeError("connection lost after submit")
        with self.assertRaises(RuntimeError):
            ledger.execute_once(
                episode_id=self.intake.episode_id,
                idempotency_key="effect:ambiguous",
                operation=effect,
            )
        with self.assertRaises(IndeterminateEffectError):
            ledger.execute_once(
                episode_id=self.intake.episode_id,
                idempotency_key="effect:ambiguous",
                operation=effect,
            )
        self.assertEqual(calls["count"], 1)

    def test_resume_rejects_stale_context_or_capability_revision(self):
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.services.store.transition_episode(episode.episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED)
        self.services.store.set_episode_context_revision(episode.episode_id, "ctx:1")
        self.services.store.set_episode_capability_revision(episode.episode_id, "cap:1")
        self.services.store.transition_episode(episode.episode_id, ExecutionState.SUSPENDED, expected_state=ExecutionState.PREPARING)
        checkpoints = CheckpointManager(self.services)
        checkpoints.save(episode.episode_id, {"step": 2})

        blocked = checkpoints.resume(
            episode.episode_id,
            current_context_revision="ctx:2",
            current_capability_revision="cap:1",
        )
        self.assertFalse(blocked.allowed)
        self.assertTrue(blocked.requires_rebind)
        self.assertEqual(self.services.store.get_episode(episode.episode_id).state, ExecutionState.SUSPENDED)

        allowed = checkpoints.resume(
            episode.episode_id,
            current_context_revision="ctx:1",
            current_capability_revision="cap:1",
        )
        self.assertTrue(allowed.allowed)
        self.assertEqual(self.services.store.get_episode(episode.episode_id).state, ExecutionState.READY)

    def test_cancellation_updates_task_and_episode_durably(self):
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.services.store.transition_episode(episode.episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED)
        control = ExecutionControl(self.services)
        control.cancel(episode.episode_id, "operator request")
        self.assertEqual(self.services.store.get_episode(episode.episode_id).state, ExecutionState.CANCELLED)
        self.assertEqual(self.services.store.get_task(self.intake.task.task_ref).task_state, TaskState.CANCELLED)
        self.assertTrue(any(e.event_type == "runtime.execution.cancelled" for e in self.services.store.list_events(episode.episode_id)))

    def test_parallel_workers_keep_context_and_capabilities_isolated(self):
        contexts = [
            WorkerContext(
                worker_id="w1",
                episode_id=self.intake.episode_id,
                task_ref=self.intake.task.task_ref,
                context_revision="ctx:1",
                capability_revision="cap:1",
                context_refs=("knowledge:a",),
                capability_refs=("cap:a",),
                metadata={"slot": "a"},
            ),
            WorkerContext(
                worker_id="w2",
                episode_id=self.intake.episode_id,
                task_ref=self.intake.task.task_ref,
                context_revision="ctx:2",
                capability_revision="cap:2",
                context_refs=("knowledge:b",),
                capability_refs=("cap:b",),
                metadata={"slot": "b"},
            ),
        ]
        pool = ConcurrentWorkerPool(max_workers=2)
        result = pool.run(contexts, lambda ctx: (
            ctx.context_refs,
            ctx.capability_refs,
            ctx.metadata["slot"],
        ))
        self.assertEqual(result["w1"][0], ("knowledge:a",))
        self.assertEqual(result["w2"][0], ("knowledge:b",))
        self.assertNotEqual(result["w1"][1], result["w2"][1])
        self.assertEqual(contexts[0].metadata, {"slot": "a"})
        self.assertEqual(contexts[1].metadata, {"slot": "b"})


if __name__ == "__main__":
    unittest.main()
