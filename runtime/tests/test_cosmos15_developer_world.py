from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.cosmos15_operator import bootstrap_developer_project
from tools.cosmos_developer_world import (
    MANAGED_EXTENSION,
    current_project_state,
    neighborhood,
    refresh_project_world,
    search_world,
)


class CosmosDeveloperWorldTests(unittest.TestCase):
    def make_project(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="cosmos-developer-world-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        (root / "docs").mkdir(parents=True)
        (root / "src").mkdir(parents=True)

        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Test"], check=True)
        subprocess.run(
            ["git", "-C", str(root), "config", "user.email", "cosmos@example.invalid"],
            check=True,
        )

        (root / "README.md").write_text("# Sample\n\nA sample project.\n", encoding="utf-8")
        (root / "src" / "app.ts").write_text("export const ready = true;\n", encoding="utf-8")
        (root / "docs" / "STATUS.md").write_text(
            "# Status\n\n"
            "**Current phase:** Feature A merged; Feature B is blocked until the audit passes.\n"
            "**Overall progress:** Feature A is complete.\n"
            "**Next:** Run the independent audit before Feature B.\n",
            encoding="utf-8",
        )
        (root / "docs" / "EXECUTIVE_DECISIONS.md").write_text(
            "# Executive Decisions\n\n"
            "## Gate\n\n"
            "STOP. Do not begin Feature B until a fresh independent audit returns PASS.\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True)

        bootstrap_developer_project(root, name="Sample Project")
        return root

    def test_projection_builds_current_task_and_navigable_world(self):
        root = self.make_project()
        result = refresh_project_world(root)

        self.assertTrue(result["refreshed"])
        self.assertEqual(
            result["current_objective"],
            "Run the independent audit before Feature B.",
        )
        self.assertGreater(result["node_count"], 4)
        self.assertGreater(result["edge_count"], 2)
        self.assertGreaterEqual(result["knowledge_signal_count"], 2)

        graph = json.loads((root / ".cosmos" / "graph.json").read_text(encoding="utf-8"))
        current_tasks = [
            record for record in graph
            if record.get("node_type") == "task"
            and (record.get("extensions") or {})
            .get(MANAGED_EXTENSION, {})
            .get("kind") == "current_task"
        ]
        self.assertEqual(len(current_tasks), 1)
        task_ref = current_tasks[0]["id"]

        rules = [
            record for record in graph
            if record.get("node_type") == "knowledge"
            and "Do not begin Feature B" in record.get("statement", "")
        ]
        self.assertTrue(rules)
        governed = [
            edge for edge in graph
            if edge.get("record_type") == "edge"
            and edge.get("relation_type") == "core.governed_by"
            and edge.get("source") == task_ref
            and edge.get("target") == rules[0]["id"]
        ]
        self.assertTrue(governed)

        current = current_project_state(root)
        self.assertEqual(
            current["current_task"]["objective"],
            "Run the independent audit before Feature B.",
        )

        search = search_world(root, "independent audit")
        self.assertTrue(search["results"])
        self.assertTrue(
            any("audit" in str(item).lower() for item in search["results"])
        )

        nearby = neighborhood(root, task_ref, hops=1)
        nearby_ids = {node["id"] for node in nearby["nodes"]}
        self.assertIn(rules[0]["id"], nearby_ids)

    def test_refresh_is_incremental_and_replaces_managed_current_state(self):
        root = self.make_project()
        first = refresh_project_world(root)
        second = refresh_project_world(root)
        self.assertFalse(second["refreshed"])
        self.assertEqual(first["fingerprint"], second["fingerprint"])

        status = root / "docs" / "STATUS.md"
        status.write_text(
            "# Status\n\n"
            "**Current phase:** Audit complete; Feature B is now ready.\n"
            "**Overall progress:** Audit passed.\n"
            "**Next:** Implement Feature B.\n",
            encoding="utf-8",
        )

        third = refresh_project_world(root)
        self.assertTrue(third["refreshed"])
        self.assertEqual(third["current_objective"], "Implement Feature B.")

        graph = json.loads((root / ".cosmos" / "graph.json").read_text(encoding="utf-8"))
        current_tasks = [
            record for record in graph
            if record.get("node_type") == "task"
            and (record.get("extensions") or {})
            .get(MANAGED_EXTENSION, {})
            .get("kind") == "current_task"
        ]
        self.assertEqual(len(current_tasks), 1)
        self.assertEqual(current_tasks[0]["objective"], "Implement Feature B.")
        self.assertNotIn(
            "Run the independent audit before Feature B.",
            (root / ".cosmos" / "CURRENT.md").read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
