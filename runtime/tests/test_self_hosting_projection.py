from __future__ import annotations

import re
import unittest

from tools.reference_repository_projection import (
    PROJECT_REF,
    REPOSITORY_REF,
    project_repository,
    projection_summary,
    stable_cosmos_ref,
)


# Stable IDs are semantic, not path/revision derived.
class SelfHostingProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.reference_self_hosting import repository_root
        cls.root = repository_root()
        cls.first = project_repository()
        cls.second = project_repository()

    def test_same_repository_revision_produces_same_projection(self):
        self.assertEqual(self.first.repository_revision, self.second.repository_revision)
        self.assertEqual(self.first.digest, self.second.digest)
        self.assertEqual(self.first.graph, self.second.graph)

    def test_stable_semantic_identity_is_independent_of_repository_revision(self):
        self.assertEqual(PROJECT_REF, stable_cosmos_ref("project:cosmos"))
        self.assertEqual(REPOSITORY_REF, stable_cosmos_ref("repository:cosmos"))
        self.assertEqual(
            stable_cosmos_ref("task:P9.02"),
            stable_cosmos_ref("task:P9.02"),
        )
        self.assertRegex(
            stable_cosmos_ref("task:P9.02"),
            r"^cosmos:[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
        )

    def test_projection_uses_only_canonical_cosmos_record_types(self):
        allowed = {
            "cosmos.node/1",
            "cosmos.knowledge/1",
            "cosmos.task/1",
            "cosmos.artifact/1",
            "cosmos.event/1",
            "cosmos.edge/1",
        }
        self.assertTrue({record["schema"] for record in self.first.graph}.issubset(allowed))

    def test_repository_and_git_remain_source_authority(self):
        for record in self.first.graph:
            if record["record_type"] != "node":
                continue
            authority = record["authority"]
            if authority["class"] in {"derived", "external"}:
                self.assertEqual(authority["source"]["system"], "git")
                self.assertTrue(authority["source"]["revision"])

    def test_projection_recovers_phase9_and_current_next_task(self):
        self.assertEqual(self.first.current_phase, 9)
        roadmap = (self.first.source_paths and (self.root / "docs/ROADMAP.md").read_text(encoding="utf-8"))
        expected = re.search(r"- \[ \] (P9\.\d{2})\s+—", roadmap)
        self.assertEqual(
            self.first.current_next_task,
            expected.group(1) if expected else None,
        )

    def test_major_project_governance_is_graph_addressable(self):
        names = {
            record.get("display_name")
            for record in self.first.graph
            if record.get("node_type") == "knowledge"
        }
        self.assertIn("I-01 — Durable environment", names)
        self.assertIn("I-03 — Bind context", names)
        self.assertIn("I-05 — One authoritative home", names)
        self.assertIn("I-08 — Effect boundaries", names)
        self.assertIn("I-10 — Cold-start recoverability", names)
        self.assertIn("G-01 — Repository over conversation", names)
        self.assertIn("G-02 — Evidence-backed completion", names)

    def test_all_phase9_tasks_are_projected_with_durable_state(self):
        tasks = {
            record["display_name"].split(" — ", 1)[0]: record["task_state"]
            for record in self.first.graph
            if record.get("node_type") == "task"
        }
        self.assertEqual(set(tasks), {f"P9.{number:02d}" for number in range(1, 11)})
        self.assertEqual(tasks["P9.01"], "completed")
        self.assertEqual(tasks["P9.02"], "completed")

    def test_completed_task_evidence_refs_resolve_and_verify_task(self):
        nodes = {
            record["id"]: record
            for record in self.first.graph
            if record.get("record_type") == "node"
        }
        verifies = {
            (record["source"], record["target"])
            for record in self.first.graph
            if record.get("record_type") == "edge"
            and record.get("relation_type") == "core.verifies"
        }
        completed = [
            record
            for record in nodes.values()
            if record.get("node_type") == "task"
            and record.get("task_state") == "completed"
        ]
        self.assertGreaterEqual(len(completed), 3)
        for task in completed:
            refs = task.get("completion_evidence_refs") or []
            self.assertTrue(refs, task["display_name"])
            for evidence_ref in refs:
                self.assertIn(evidence_ref, nodes, task["display_name"])
                self.assertEqual(nodes[evidence_ref].get("node_type"), "artifact")
                self.assertIn(
                    (evidence_ref, task["id"]),
                    verifies,
                    task["display_name"],
                )

    def test_recent_git_history_is_projected_as_external_events(self):
        events = [
            record for record in self.first.graph
            if record.get("node_type") == "event"
            and record.get("event_type") == "repository.commit"
        ]
        self.assertGreaterEqual(len(events), 1)
        for event in events:
            self.assertEqual(event["authority"]["class"], "external")
            self.assertEqual(event["authority"]["source"]["system"], "git")

    def test_projection_summary_is_human_and_machine_inspectable(self):
        summary = projection_summary(self.first)
        self.assertEqual(summary["current_phase"], 9)
        self.assertEqual(summary["current_next_task"], self.first.current_next_task)
        self.assertGreater(summary["node_count"], 20)
        self.assertGreater(summary["edge_count"], 20)


if __name__ == "__main__":
    unittest.main()
