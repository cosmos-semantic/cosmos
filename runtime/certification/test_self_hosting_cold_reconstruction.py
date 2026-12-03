from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.reference_cold_reconstruction import (
    COLD_BINDING_POLICY,
    mandatory_project_refs,
    resolve_cold_anchors,
    run_cold_reconstruction,
)
from tools.reference_repository_projection import stable_cosmos_ref
from tools.reference_self_hosting import COLD_OBJECTIVE
from tools.reference_self_hosting_environment import build_self_hosting_environment


class SelfHostingColdReconstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.environment = build_self_hosting_environment()
        cls.projection = cls.environment.projection

    def run_proof(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-p9-cold-test-")
        self.addCleanup(temp.cleanup)
        return run_cold_reconstruction(
            database_path=Path(temp.name) / "runtime.sqlite3",
        )

    def test_literal_objective_and_durable_anchor_resolution(self):
        result = self.run_proof()
        self.assertEqual(result.objective, COLD_OBJECTIVE)
        self.assertEqual(result.current_phase, self.projection.current_phase)
        self.assertEqual(result.current_next_task, self.projection.current_next_task)
        self.assertEqual(result.anchors, resolve_cold_anchors(self.projection))
        if self.projection.current_next_task:
            self.assertIn(
                stable_cosmos_ref(f"task:{self.projection.current_next_task}"),
                result.anchors,
            )
        else:
            self.assertNotIn(
                stable_cosmos_ref("task:None"),
                result.anchors,
            )

    def test_mandatory_project_state_recall_is_one(self):
        result = self.run_proof()
        self.assertEqual(result.mandatory_project_state_recall, 1.0)
        self.assertEqual(
            set(result.mandatory_expected_refs),
            set(mandatory_project_refs(self.projection, result.anchors)),
        )
        self.assertTrue(
            set(result.mandatory_expected_refs).issubset(set(result.selected_refs))
        )

    def test_project_purpose_decomposition_rules_and_recent_changes_are_bound(self):
        result = self.run_proof()
        names = {record.get("display_name") for record in result.selected_records}
        self.assertIn("Cosmos", names)
        self.assertIn("Cosmos Repository", names)
        self.assertIn("Phase 9", names)
        self.assertIn("Cosmos Purpose", names)
        self.assertIn("Approved Phase 9 Decomposition", names)
        self.assertIn("Cosmos Execution Protocol", names)
        self.assertIn("Architectural thesis", names)
        self.assertIn("Recent Repository Changes", names)
        if result.current_next_task:
            self.assertTrue(
                any(
                    record.get("node_type") == "task"
                    and record.get("display_name", "").startswith(result.current_next_task + " —")
                    for record in result.selected_records
                )
            )
        else:
            phase9_tasks = [
                record for record in self.projection.graph
                if record.get("node_type") == "task"
                and record.get("display_name", "").startswith("P9.")
            ]
            self.assertTrue(phase9_tasks)
            self.assertTrue(all(record.get("task_state") == "completed" for record in phase9_tasks))

    def test_prior_evidence_and_superseded_history_are_visible_but_not_governing(self):
        result = self.run_proof()
        by_ref = {record["id"]: record for record in result.selected_records}
        items = {item["source_ref"]: item for item in result.binding_record["bundle_preview"]["items"]}
        history = [
            ref for ref, item in items.items()
            if item["role"] == "history"
        ]
        artifacts = [
            ref for ref, item in items.items()
            if item["role"] == "artifact"
        ]
        self.assertTrue(history)
        self.assertTrue(artifacts)
        self.assertTrue(
            any(by_ref[ref].get("lifecycle_state") == "superseded" for ref in history)
        )
        self.assertEqual(result.must_not_bind_governing_violations, 0)

    def test_binding_record_explains_paths_reasons_and_omissions(self):
        result = self.run_proof()
        record = result.binding_record
        self.assertEqual(record["status"], "success")
        self.assertEqual(record["anchor_result"]["status"], "resolved")
        self.assertEqual(
            set(record["anchor_result"]["seeds"]),
            set(result.anchors),
        )
        self.assertGreater(len(record["discovery"]["candidates"]), 0)
        self.assertGreater(len(record["applicability"]), 0)
        self.assertGreater(len(record["mandatory_classification"]), 0)
        self.assertIn("omissions", record["selection"])
        self.assertEqual(
            record["selection"]["context_units_used"],
            result.context_units_used,
        )
        self.assertEqual(
            record["selection"]["context_units_available"],
            COLD_BINDING_POLICY["max_context_units"],
        )

    def test_narrow_follow_up_uses_same_world_with_smaller_context(self):
        result = self.run_proof()
        self.assertGreater(result.context_units_used, result.narrow_follow_up_count)
        expected_ref = (
            stable_cosmos_ref(f"task:{result.current_next_task}")
            if result.current_next_task
            else stable_cosmos_ref(f"phase:{result.current_phase}")
        )
        self.assertIn(expected_ref, result.narrow_follow_up_refs)
        if result.current_next_task is None:
            self.assertIn(
                stable_cosmos_ref("artifact:docs/ROADMAP.md"),
                result.narrow_follow_up_refs,
            )

    def test_projection_covers_runtime_and_research_surfaces(self):
        names = {
            record.get("display_name")
            for record in self.projection.graph
            if record.get("record_type") == "node"
        }
        self.assertIn("Cosmos Runtime", names)
        self.assertIn("Cosmos Research Provenance", names)
        self.assertIn("ContextBindingService", names)
        self.assertIn("AuthorizationGateway", names)
        self.assertIn("ExecutionEngine", names)
        self.assertIn("RepositoryAdapter", names)


if __name__ == "__main__":
    unittest.main()
