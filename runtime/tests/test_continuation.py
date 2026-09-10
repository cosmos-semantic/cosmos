"""Autonomous continuation engine tests — spec scenarios A-J in miniature.

Covers the approved detour spec
`docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-SPEC.md` §35 scenarios:
A ordinary completion, B routine bug, C human decision, D user unavailable,
E genuine blocker, F partial blocker, G repeated failure, H scope exhaustion,
I cross-agent continuation, J user resolves blocker.

Teardown note: uses mkdtemp + ignore_errors rmtree instead of
TemporaryDirectory.cleanup because frozen 1.5 runtime tests are documented as
not Windows-clean on SQLite-handle cleanup
(docs/releases/COSMOS-1.5-ARCHIVE-AND-ROLLBACK.md:43). The engine under test
is unaffected; this only keeps the suite green on this platform.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime.model import TaskRecord, TaskState
from runtime.cosmos_runtime.services import build_services
from runtime.cosmos_runtime.config import RuntimeConfig


ACTOR = "cosmos:01990000-0002-7000-8000-000000000001"


def make_task(
    store,
    task_ref: str,
    *,
    objective: str = "authorized unit of work",
    depends_on: list[str] | None = None,
    state: TaskState = TaskState.PENDING,
    key: str | None = None,
) -> TaskRecord:
    now = "2026-09-05T00:00:00+00:00"
    task = TaskRecord(
        task_ref=task_ref,
        objective=objective,
        task_state=state,
        completion_evidence_refs=[],
        requested_by_ref=ACTOR,
        environment_ref="cosmos:test",
        scope_refs=[],
        idempotency_key=key or ("key-" + task_ref),
        created_at=now,
        updated_at=now,
        depends_on=list(depends_on or []),
    )
    return store.create_task(task)


class ContinuationScenarioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cosmos-continuation-"))
        self.services = build_services(RuntimeConfig(
            database_path=self.tmp / "runtime.sqlite3",
            environment_ref="cosmos:test",
        ))
        self.engine = self.services.continuation()
        self.store = self.services.store

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- Scenario A: ordinary completion unlocks dependent work ----------

    def test_scenario_a_completion_unlocks_dependent_task(self) -> None:
        make_task(self.store, "task:A", objective="upstream")
        make_task(self.store, "task:B", objective="downstream", depends_on=["task:A"])

        waiting = self.engine.actionable_tasks()
        self.assertEqual([t.task_ref for t in waiting], ["task:A"])

        self.store.complete_task("task:A", evidence_refs=["ev:1"], result_summary="done")
        verdict = self.engine.on_outcome("task:A")

        self.assertEqual(verdict.decision.value, "continue")
        self.assertEqual(verdict.next_task_ref, "task:B")
        self.assertFalse(verdict.requires_human)

    # --- Scenario B: routine bug repairs without the user ----------------

    def test_scenario_b_routine_failure_repairs_autonomously(self) -> None:
        make_task(self.store, "task:fix", state=TaskState.FAILED)
        verdict = self.engine.on_outcome("task:fix", failure_signals=["lint_error"])

        self.assertEqual(verdict.decision.value, "repair")
        self.assertFalse(verdict.requires_human)
        self.assertEqual(self.store.get_task("task:fix").task_state, TaskState.REPAIRING)

        # Repair lands; targeted verification passes; completion continues.
        self.engine.mark_verified("task:fix", verified=True, evidence_refs=["ev:fix"])
        done = self.engine.on_outcome("task:fix")
        self.assertEqual(done.decision.value, "finish")  # nothing else authorized

    # --- Scenario C: consequential choice escalates, informed -------------

    def test_scenario_c_human_decision_escalates_without_stopping_project(self) -> None:
        make_task(self.store, "task:decision", state=TaskState.ACTIVE)
        make_task(self.store, "task:independent", objective="safe parallel work")
        self.engine.require_human("task:decision", reason="weakening an invariant requires owner")

        verdict = self.engine.on_outcome("task:decision")
        self.assertEqual(verdict.decision.value, "escalate")
        self.assertTrue(verdict.requires_human)

        nxt = self.engine.select_next()
        self.assertEqual(nxt.decision.value, "continue")
        self.assertEqual(nxt.next_task_ref, "task:independent")

    # --- Scenario D: user unavailable, low-risk decision inferred ---------

    def test_scenario_d_low_risk_reversible_work_continues_unattended(self) -> None:
        make_task(self.store, "task:solo", objective="reversible local edit")
        verdict = self.engine.select_next()
        self.assertEqual(verdict.decision.value, "continue")
        self.assertEqual(verdict.next_task_ref, "task:solo")
        self.assertFalse(verdict.requires_human)

    # --- Scenario E: genuine blocker holds only affected work -------------

    def test_scenario_e_genuine_blocker_is_parked_not_propagated(self) -> None:
        make_task(self.store, "task:blocked", state=TaskState.BLOCKED)
        make_task(self.store, "task:healthy", objective="unrelated authorized work")

        verdict = self.engine.on_outcome("task:blocked", failure_signals=["missing_credential"])
        self.assertEqual(verdict.decision.value, "repair")
        self.assertIn("task:blocked", [t.task_ref for t in self.engine.in_flight_tasks()])
        self.assertIn("task:healthy", [t.task_ref for t in self.engine.actionable_tasks()])

    # --- Scenario F: partial blocker parks one branch ---------------------

    def test_scenario_f_blocked_branch_parked_independent_branch_actionable(self) -> None:
        make_task(self.store, "task:C", objective="needs human", state=TaskState.ACTIVE)
        make_task(self.store, "task:D", objective="independent D")
        make_task(self.store, "task:E", objective="independent E", depends_on=["task:D"])
        self.engine.require_human("task:C", reason="consequential irreversible choice")

        verdict = self.engine.on_outcome("task:C")
        self.assertEqual(verdict.decision.value, "escalate")

        nxt = self.engine.select_next()
        self.assertEqual(nxt.decision.value, "continue")
        self.assertEqual(nxt.next_task_ref, "task:D")  # E waits on D (dependency waiting)

        self.engine.defer("task:C", reason="parked pending owner")
        self.assertEqual(self.store.get_task("task:C").task_state, TaskState.DEFERRED)
        self.assertIn("task:D", [t.task_ref for t in self.engine.actionable_tasks()])

    # --- Scenario G: repeated non-progress escalates (bounded autonomy) ---

    def test_scenario_g_repeated_identical_failure_hard_blocks_at_five(self) -> None:
        make_task(self.store, "task:stuck", state=TaskState.FAILED)
        verdict = None
        for round_no in range(1, 6):
            verdict = self.engine.on_outcome("task:stuck", failure_signals=["same_bug"])
            if round_no < 5:
                self.assertEqual(verdict.decision.value, "repair")
                # simulate the repair attempt failing again
                self.store.set_task_state("task:stuck", TaskState.FAILED)
        self.assertEqual(verdict.decision.value, "escalate")
        self.assertTrue(verdict.requires_human)
        self.assertEqual(self.store.get_task("task:stuck").task_state, TaskState.HUMAN_REQUIRED)

    def test_scenario_g_oscillation_counts_as_stuck(self) -> None:
        make_task(self.store, "task:osc", state=TaskState.FAILED)
        self.engine.on_outcome("task:osc", failure_signals=["a"])
        self.store.set_task_state("task:osc", TaskState.FAILED)
        verdict2 = self.engine.on_outcome("task:osc", failure_signals=["b"])
        self.assertEqual(verdict2.detail["interpretation"], "swap")
        book = self.store.get_task("task:osc").metadata["continuation"]
        self.assertEqual(book["consecutive_failures"], 2)

    def test_scenario_g_partial_progress_does_not_advance_counter(self) -> None:
        make_task(self.store, "task:improving", state=TaskState.FAILED)
        self.engine.on_outcome("task:improving", failure_signals=["x", "y"])
        self.store.set_task_state("task:improving", TaskState.FAILED)
        verdict = self.engine.on_outcome("task:improving", failure_signals=["y"])
        self.assertEqual(verdict.detail["interpretation"], "progress")
        book = self.store.get_task("task:improving").metadata["continuation"]
        self.assertEqual(book["consecutive_failures"], 1)  # unchanged by progress

    # --- Scenario H: scope exhaustion stops honestly -----------------------

    def test_scenario_h_exhausted_scope_finishes_without_manufacturing(self) -> None:
        make_task(self.store, "task:only", state=TaskState.COMPLETED)
        verdict = self.engine.select_next()
        self.assertEqual(verdict.decision.value, "finish")
        self.assertIsNone(verdict.next_task_ref)
        self.assertEqual(self.engine.actionable_tasks(), [])

    # --- Scenario I: cross-agent continuation from durable truth ----------

    def test_scenario_i_cold_agent_continues_from_store_not_memory(self) -> None:
        make_task(self.store, "task:1", objective="first")
        make_task(self.store, "task:2", objective="second", depends_on=["task:1"])
        self.store.complete_task("task:1", evidence_refs=["ev:1"], result_summary="done")

        # A brand-new engine over the same durable store (fresh services).
        other_services = build_services(RuntimeConfig(
            database_path=self.tmp / "runtime.sqlite3",
            environment_ref="cosmos:test",
        ))
        cold_engine = other_services.continuation()
        verdict = cold_engine.select_next()
        self.assertEqual(verdict.decision.value, "continue")
        self.assertEqual(verdict.next_task_ref, "task:2")

    # --- Scenario J: a human decision itself resumes execution ------------

    def test_scenario_j_user_resolution_reactivates_without_continue(self) -> None:
        make_task(self.store, "task:held", state=TaskState.ACTIVE)
        make_task(self.store, "task:after", objective="unlocked by decision", depends_on=["task:held"])
        self.engine.require_human("task:held", reason="owner must choose")

        self.assertNotIn("task:held", [t.task_ref for t in self.engine.actionable_tasks()])

        verdict = self.engine.resolve_human_decision(
            "task:held", approved=True, decided_by="owner", note="approved",
        )
        self.assertEqual(verdict.decision.value, "continue")
        self.assertEqual(verdict.next_task_ref, "task:held")
        self.assertEqual(self.store.get_task("task:held").task_state, TaskState.PENDING)

        self.store.complete_task("task:held", evidence_refs=["ev:h"], result_summary="done")
        unlocked = self.engine.on_outcome("task:held")
        self.assertEqual(unlocked.next_task_ref, "task:after")

    def test_scenario_j_denied_decision_cancels_honestly(self) -> None:
        make_task(self.store, "task:denied", state=TaskState.ACTIVE)
        self.engine.require_human("task:denied", reason="owner must choose")
        verdict = self.engine.resolve_human_decision(
            "task:denied", approved=False, decided_by="owner", note="out of scope",
        )
        self.assertEqual(verdict.decision.value, "finish")
        self.assertEqual(self.store.get_task("task:denied").task_state, TaskState.CANCELLED)

    # --- dependency waiting + verification failure paths ------------------

    def test_dependency_waiting_reports_unmet(self) -> None:
        make_task(self.store, "task:dep", objective="not done yet")
        make_task(self.store, "task:leaf", objective="waits", depends_on=["task:dep", "task:ghost"])
        verdict = self.engine.on_outcome("task:leaf")
        self.assertEqual(verdict.decision.value, "defer")
        self.assertEqual(verdict.detail["unmet_dependencies"], ["task:dep", "task:ghost"])

    def test_verification_failure_creates_repair_state(self) -> None:
        make_task(self.store, "task:vr", state=TaskState.VERIFICATION_REQUIRED)
        verdict = self.engine.on_outcome("task:vr")
        self.assertEqual(verdict.decision.value, "continue")
        self.assertEqual(verdict.detail["action"], "verify")

        self.engine.mark_verified("task:vr", verified=False, note="assertion failed")
        failed = self.engine.on_outcome("task:vr", failure_signals=["assert_x"])
        self.assertEqual(failed.decision.value, "repair")
        self.assertEqual(self.store.get_task("task:vr").task_state, TaskState.REPAIRING)

    def test_unknown_dependency_fails_safe(self) -> None:
        make_task(self.store, "task:orphan", objective="depends on ghost", depends_on=["task:ghost"])
        self.assertEqual(self.engine.actionable_tasks(), [])


if __name__ == "__main__":
    unittest.main()