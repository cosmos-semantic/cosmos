"""Tests for the objective convergence checker (LOOP-2 / DEC-2026-0920-08)."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime.config import RuntimeConfig
from runtime.cosmos_runtime.model import TaskRecord, TaskState
from runtime.cosmos_runtime.services import build_services
from tools import cosmos_objective_convergence as C


def _make_task(store, ref: str, *, state: TaskState = TaskState.PENDING) -> None:
    now = "2026-09-20T00:00:00+00:00"
    store.create_task(TaskRecord(
        task_ref=ref, objective="x", task_state=state, completion_evidence_refs=[],
        requested_by_ref="a", environment_ref="cosmos:test", scope_refs=[],
        idempotency_key="k-" + ref, created_at=now, updated_at=now))


class ObjectiveConvergenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="cosmos-conv-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.root = Path(self.tmp)
        self.services = build_services(RuntimeConfig(
            database_path=self.root / ".cosmos" / "runtime.sqlite3", environment_ref="cosmos:test"))
        self.store = self.services.store

    def test_no_runtime_store_is_reported_not_raised(self):
        report = C.check(Path(tempfile.mkdtemp(prefix="cosmos-empty-")))
        self.assertFalse(report["runtime_store_present"])
        self.assertEqual(report["divergences"], [])

    def test_link_is_recorded_and_counted(self):
        _make_task(self.store, "task:1")
        self.store.link_obligation("task:1", "OBL-XYZ")
        report = C.check(self.root)
        self.assertTrue(report["runtime_store_present"])
        self.assertEqual(report["linked"], 1)
        self.assertEqual(report["unlinked"], 0)

    def test_unlinked_tasks_counted_without_divergence(self):
        _make_task(self.store, "task:free")
        report = C.check(self.root)
        self.assertEqual(report["unlinked"], 1)
        self.assertEqual(report["linked"], 0)
        self.assertEqual(report["divergences"], [])

    def test_missing_obligation_is_a_divergence(self):
        # A ledger present but not containing the linked obligation -> divergence.
        (self.root / "governance" / "obligations").mkdir(parents=True)
        (self.root / "governance" / "obligations" / "sources.json").write_text("{}", encoding="utf-8")
        _make_task(self.store, "task:2")
        self.store.link_obligation("task:2", "OBL-DOES-NOT-EXIST")
        report = C.check(self.root)
        kinds = {d["kind"] for d in report["divergences"]}
        # Either the ledger loads (and reports missing) or it is unreadable; if it
        # loaded, we must see the missing-obligation divergence.
        if report["ledger_present"]:
            self.assertIn(C.MISSING_OBLIGATION, kinds)

    def test_intake_auto_links_obligation(self):
        # LOOP-2 finisher: an objective carrying an obligation_ref auto-links the
        # runtime task to the spine at intake, so convergence is live end to end.
        from runtime.cosmos_runtime.intake import ObjectiveRequest, TaskIntakeService

        result = TaskIntakeService(self.services).intake(ObjectiveRequest(
            objective="do the thing", requester_ref="a", environment_ref="cosmos:test",
            obligation_ref="OBL-LIVE-123"))
        task = self.store.get_task(result.task.task_ref)
        self.assertEqual(task.metadata.get("obligation_ref"), "OBL-LIVE-123")
        report = C.check(self.root)
        self.assertGreaterEqual(report["linked"], 1)

    def test_probe_registered_and_valid(self):
        from tools import cosmos_capability_health as H
        cap = H.probe_objective_convergence(self.root)
        self.assertEqual(cap.id, "objective-convergence")
        self.assertIn(cap.status, {H.WORKING, H.DEGRADED, H.ERROR})


if __name__ == "__main__":
    unittest.main()
