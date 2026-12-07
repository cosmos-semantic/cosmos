from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime import ObjectiveRequest, RuntimeConfig, TaskState, build_services


class ObjectiveIntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = Path(self.tempdir.name) / "runtime.sqlite3"
        self.config = RuntimeConfig(database_path=self.db, environment_ref="cosmos:process-default")
        self.services = build_services(self.config)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def request(self, **overrides):
        data = dict(
            objective="Change authentication in Project A while preserving the approved session policy.",
            requester_ref="cosmos:01990000-0001-7000-8000-000000000001",
            environment_ref="cosmos:01990000-0002-7000-8000-000000000001",
            environment_revision="graph-rev-42",
            scope_refs=["cosmos:01990000-0002-7000-8000-000000000003"],
            execution_actor_ref="cosmos:01990000-0002-7000-8000-000000000009",
            modality_hints=["text"],
            tool_hints=["repository"],
            completion_criteria=["authentication change implemented"],
            evidence_criteria=["tests pass"],
            idempotency_key="request-123",
        )
        data.update(overrides)
        return ObjectiveRequest(**data)

    def test_intake_persists_task_package_and_episode(self) -> None:
        result = self.services.intake_objective(self.request())
        self.assertTrue(result.created)
        self.assertRegex(
            result.task.task_ref,
            r"^cosmos:[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
        )
        self.assertEqual(result.task.task_state, TaskState.PENDING)
        self.assertEqual(result.task.objective, self.request().objective)
        self.assertEqual(result.package.task_ref, result.task.task_ref)
        self.assertEqual(result.package.environment_ref, self.request().environment_ref)

        episode = self.services.store.get_episode(result.episode_id)
        self.assertIsNotNone(episode)
        assert episode is not None
        self.assertEqual(episode.task_ref, result.task.task_ref)
        self.assertEqual(episode.environment_ref, self.request().environment_ref)
        self.assertEqual(episode.environment_revision, "graph-rev-42")

    def test_duplicate_intake_is_idempotent_across_restart(self) -> None:
        first = self.services.intake_objective(self.request())
        recreated = build_services(self.config)
        second = recreated.intake_objective(self.request())

        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.task.task_ref, second.task.task_ref)
        self.assertEqual(first.package.package_id, second.package.package_id)
        self.assertEqual(first.episode_id, second.episode_id)

    def test_objective_is_preserved_without_reasoning_script(self) -> None:
        objective = "Explore options, then choose the safest implementation."
        result = self.services.intake_objective(self.request(
            objective=objective,
            idempotency_key="free-intent",
        ))
        self.assertEqual(result.task.objective, objective)
        package = result.package.to_dict()
        self.assertNotIn("reasoning_steps", package)
        self.assertNotIn("persona", package)
        self.assertNotIn("plan", package)

    def test_intake_does_not_grant_capability_authority(self) -> None:
        result = self.services.intake_objective(self.request())
        package = result.package.to_dict()
        self.assertNotIn("capability", package)
        self.assertNotIn("capabilities", package)
        self.assertNotIn("authorization", package)
        self.assertNotIn("approval", package)

    def test_cancel_is_idempotent(self) -> None:
        result = self.services.intake_objective(self.request())
        first = self.services.cancel_task(result.task.task_ref)
        second = self.services.cancel_task(result.task.task_ref)
        self.assertEqual(first.task_state, TaskState.CANCELLED)
        self.assertEqual(second.task_state, TaskState.CANCELLED)
        package = self.services.store.get_execution_package_for_task(result.task.task_ref)
        assert package is not None
        self.assertEqual(package.status, "cancelled")

    def test_empty_objective_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.services.intake_objective(self.request(
                objective="   ",
                idempotency_key="empty",
            ))


if __name__ == "__main__":
    unittest.main()
