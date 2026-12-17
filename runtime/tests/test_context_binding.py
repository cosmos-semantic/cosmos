from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime import (
    BindingFailure,
    ObjectiveRequest,
    RuntimeConfig,
    build_services,
)


ROOT = Path(__file__).resolve().parents[2]
DEVELOPER_GRAPH = ROOT / "fixtures" / "developer" / "graph.json"
ACTOR = "cosmos:01990000-0002-7000-8000-000000000001"
AUTH = "cosmos:01990000-0002-7000-8000-000000000003"
SECURITY_DECISION = "cosmos:01990000-0002-7000-8000-000000000004"
REPOSITORY = "cosmos:01990000-0002-7000-8000-000000000005"


class RuntimeContextBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = Path(self.tempdir.name) / "runtime.sqlite3"
        self.services = build_services(RuntimeConfig(database_path=self.db, environment_ref="cosmos:developer"))
        self.graph = json.loads(DEVELOPER_GRAPH.read_text())
        self.intake = self.services.intake_objective(ObjectiveRequest(
            objective="Update authentication to comply with the current security decision.",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:developer",
            environment_revision="graph-v1",
            scope_refs=[AUTH],
            idempotency_key="runtime-binding-test",
        ))

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def bind(self, graph=None, revision="graph-v1", episode_id=None, binding_options=None):
        return self.services.bind_context(
            episode_id=episode_id or self.intake.episode_id,
            graph_records=graph or self.graph,
            graph_revision=revision,
            binding_options=binding_options or {
                "required_optional_roles": ["artifact"],
                "max_context_units": 8,
            },
        )

    def test_runtime_uses_phase3_binder_and_minimum_sufficient_context(self) -> None:
        runtime_input = self.bind()
        refs = [x["source_ref"] for x in runtime_input.context_bundle["items"]]
        self.assertIn(SECURITY_DECISION, refs)
        self.assertIn(REPOSITORY, refs)
        self.assertLess(len(runtime_input.context_records), len(self.graph))
        self.assertEqual(runtime_input.context_bundle["authority_class"], "derived")
        self.assertEqual(runtime_input.context_revision, "graph-v1")
        self.assertEqual(runtime_input.execution_status, "ready")

    def test_binding_record_is_durable_across_restart(self) -> None:
        runtime_input = self.bind()
        recreated = build_services(RuntimeConfig(database_path=self.db, environment_ref="cosmos:developer"))
        snapshot = recreated.store.get_latest_binding(self.intake.episode_id)
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        self.assertEqual(snapshot["binding_id"], runtime_input.binding_id)
        self.assertEqual(snapshot["graph_revision"], "graph-v1")
        self.assertEqual(snapshot["status"], "success")
        self.assertEqual(snapshot["bundle"]["authority_class"], "derived")

    def test_stale_explicit_governor_blocks_runtime_readiness(self) -> None:
        graph = copy.deepcopy(self.graph)
        for record in graph:
            if record.get("id") == SECURITY_DECISION:
                record["lifecycle_state"] = "stale"
        with self.assertRaises(BindingFailure) as caught:
            self.bind(graph=graph, revision="graph-stale")
        self.assertEqual(caught.exception.status, "failed_mandatory_unreachable")
        episode = self.services.store.get_episode(self.intake.episode_id)
        assert episode is not None
        self.assertEqual(episode.state.value, "failed")
        self.assertEqual(episode.last_error.code, "runtime.context_binding_failed")
        snapshot = self.services.store.get_latest_binding(self.intake.episode_id)
        assert snapshot is not None
        self.assertEqual(snapshot["status"], "failed_mandatory_unreachable")
        self.assertIsNone(snapshot["bundle"])

    def test_indirect_stale_governor_also_fails_closed(self) -> None:
        graph = copy.deepcopy(self.graph)
        for record in graph:
            if record.get("id") == SECURITY_DECISION:
                record["lifecycle_state"] = "stale"
            if (
                record.get("record_type") == "edge"
                and record.get("relation_type") == "core.governed_by"
                and record.get("source") == AUTH
            ):
                record["source"] = REPOSITORY
        with self.assertRaises(BindingFailure) as caught:
            self.bind(graph=graph, revision="graph-indirect-stale")
        self.assertEqual(caught.exception.status, "failed_mandatory_unreachable")

    def test_revision_change_requires_rebind(self) -> None:
        self.bind()
        self.assertFalse(self.services.requires_rebind(self.intake.episode_id, "graph-v1"))
        self.assertTrue(self.services.requires_rebind(self.intake.episode_id, "graph-v2"))

    def test_failed_rebind_invalidates_ready_episode(self) -> None:
        self.bind()
        graph = copy.deepcopy(self.graph)
        for record in graph:
            if record.get("id") == SECURITY_DECISION:
                record["lifecycle_state"] = "stale"
        with self.assertRaises(BindingFailure):
            self.bind(graph=graph, revision="graph-v2")
        episode = self.services.store.get_episode(self.intake.episode_id)
        assert episode is not None
        self.assertEqual(episode.state.value, "failed")
        self.assertEqual(episode.last_error.code, "runtime.context_binding_failed")
        self.assertEqual(episode.last_error.details["prior_context_revision"], "graph-v1")

    def test_runtime_input_contains_only_selected_context_not_whole_graph(self) -> None:
        runtime_input = self.bind()
        selected = {x["source_ref"] for x in runtime_input.context_bundle["items"]}
        context_ids = {x["id"] for x in runtime_input.context_records}
        self.assertEqual(selected, context_ids)
        all_ids = {x["id"] for x in self.graph if x.get("record_type") == "node"}
        self.assertNotEqual(context_ids, all_ids)

    def test_package_scope_cannot_be_overridden_by_binding_options(self) -> None:
        with self.assertRaises(BindingFailure) as caught:
            self.bind(binding_options={"explicit_anchor_refs": [REPOSITORY]})
        self.assertEqual(caught.exception.status, "failed_integrity")

    def test_binding_snapshot_identity_is_episode_specific(self) -> None:
        first = self.bind()
        second_episode = self.services.new_episode(
            task_ref=self.intake.task.task_ref,
            actor_ref=ACTOR,
            environment_ref="cosmos:developer",
            environment_revision="graph-v1",
            metadata={"execution_package_id": self.intake.package.package_id},
        )
        second = self.bind(episode_id=second_episode.episode_id)
        self.assertNotEqual(first.binding_id, second.binding_id)
        first_snapshot = self.services.store.get_latest_binding(self.intake.episode_id)
        second_snapshot = self.services.store.get_latest_binding(second_episode.episode_id)
        self.assertIsNotNone(first_snapshot)
        self.assertIsNotNone(second_snapshot)
        assert first_snapshot is not None and second_snapshot is not None
        self.assertEqual(first_snapshot["content_digest"], second_snapshot["content_digest"])


if __name__ == "__main__":
    unittest.main()
