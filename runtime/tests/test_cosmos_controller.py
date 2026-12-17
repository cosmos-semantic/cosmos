"""Tests for the Objective Loop Controller (LOOP-1 / DEC-2026-0920-07).

The property that matters: Cosmos owns the loop. One controller.run() call drives
many units of work to a terminal state — the model does NOT have to remember to
keep going — and a stuck loop is bounded into an honest escalation, never an
infinite loop.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime.config import RuntimeConfig
from runtime.cosmos_runtime.model import TaskRecord, TaskState
from runtime.cosmos_runtime.services import build_services

ACTOR = "cosmos:test:actor"


def make_task(store, task_ref: str, *, state: TaskState = TaskState.PENDING) -> TaskRecord:
    now = "2026-09-20T00:00:00+00:00"
    return store.create_task(TaskRecord(
        task_ref=task_ref, objective="authorized unit of work", task_state=state,
        completion_evidence_refs=[], requested_by_ref=ACTOR, environment_ref="cosmos:test",
        scope_refs=[], idempotency_key="key-" + task_ref, created_at=now, updated_at=now,
    ))


class ObjectiveLoopControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="cosmos-controller-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.services = build_services(RuntimeConfig(
            database_path=Path(self.tmp) / "runtime.sqlite3", environment_ref="cosmos:test"))
        self.store = self.services.store
        self.controller = self.services.controller()

    def test_controller_drives_to_finish_in_one_call(self):
        make_task(self.store, "task:solo")
        calls = {"n": 0}

        def executor(task_ref):
            calls["n"] += 1
            self.store.complete_task(task_ref, evidence_refs=["ev:1"], result_summary="done")

        outcome = self.controller.run("task:solo", executor)
        self.assertEqual(outcome.decision, "finish")
        self.assertEqual(calls["n"], 1, "executor should be called once to complete")
        self.assertEqual(outcome.cycles, 1)

    def test_controller_owns_the_loop_across_many_units(self):
        # The model does not re-invoke; ONE run() call drives multiple units.
        make_task(self.store, "task:multi")
        calls = {"n": 0}

        def executor(task_ref):
            calls["n"] += 1
            if calls["n"] >= 3:  # completes only on the third unit of work
                self.store.complete_task(task_ref, evidence_refs=["ev"], result_summary="done")

        outcome = self.controller.run("task:multi", executor)
        self.assertEqual(outcome.decision, "finish")
        self.assertEqual(calls["n"], 3, "controller, not the model, drove three cycles")

    def test_stuck_executor_is_bounded_into_escalation(self):
        make_task(self.store, "task:stuck")

        def noop_executor(task_ref):
            pass  # never advances state

        outcome = self.controller.run("task:stuck", noop_executor, cycle_budget=5)
        self.assertEqual(outcome.decision, "budget_exhausted")
        self.assertTrue(outcome.requires_human)
        self.assertEqual(outcome.cycles, 5)

    def test_human_required_escalates_without_acting(self):
        make_task(self.store, "task:decision", state=TaskState.HUMAN_REQUIRED)
        called = {"n": 0}

        def executor(task_ref):
            called["n"] += 1

        outcome = self.controller.run("task:decision", executor)
        self.assertEqual(outcome.decision, "escalate")
        self.assertTrue(outcome.requires_human)
        self.assertEqual(called["n"], 0, "must not act on a task awaiting human authority")

    def test_already_completed_objective_finishes_immediately(self):
        make_task(self.store, "task:done")
        self.store.complete_task("task:done", evidence_refs=["ev"], result_summary="done")
        outcome = self.controller.run("task:done", lambda r: None)
        self.assertEqual(outcome.decision, "finish")
        self.assertEqual(outcome.cycles, 0)

    def test_loop_outcome_exposes_objective_convergence_fields(self):
        # LC1.17: the outcome is the vehicle the live engine path uses to report
        # objective-level convergence; defaults must never overstate it.
        make_task(self.store, "task:fields")
        self.store.complete_task("task:fields", evidence_refs=["ev"], result_summary="done")
        outcome = self.controller.run("task:fields", lambda r: None)
        payload = outcome.to_dict()
        for key in ("obligation_ref", "spine_state", "converged",
                    "divergences", "evidence_refs"):
            self.assertIn(key, payload)
        self.assertIsNone(payload["obligation_ref"])
        self.assertFalse(payload["converged"])
        self.assertEqual(payload["divergences"], [])
        self.assertEqual(payload["evidence_refs"], [])

    def test_controller_alone_never_claims_convergence(self):
        # Convergence is claimed only by the path that observed the result
        # (ExecutionEngine.run_objective); the loop alone must not self-certify.
        make_task(self.store, "task:plain")
        self.store.link_obligation("task:plain", "OBL-ANY")
        self.store.complete_task("task:plain", evidence_refs=["ev"], result_summary="done")
        outcome = self.controller.run("task:plain", lambda r: None)
        self.assertEqual(outcome.decision, "finish")
        self.assertFalse(outcome.converged)
        self.assertEqual(outcome.evidence_refs, [])


if __name__ == "__main__":
    unittest.main()
