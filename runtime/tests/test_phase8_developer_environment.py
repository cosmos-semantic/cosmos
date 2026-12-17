from __future__ import annotations

import unittest
from pathlib import Path

from tools.reference_environment_harness import load_environment_pack

ROOT = Path(__file__).resolve().parents[2]
DEVELOPER = ROOT / "fixtures" / "developer" / "phase8-proof-manifest.json"


class DeveloperEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.pack = load_environment_pack(DEVELOPER)

    def test_developer_pack_is_not_cosmos_self_hosting(self):
        self.assertEqual(self.pack.environment_id, "cosmos:phase8:developer")
        displays = {r.get("display_name") for r in self.pack.graph}
        self.assertIn("Atlas Commerce", displays)
        self.assertFalse(any(name and "Cosmos" in name for name in displays))

    def test_multi_repository_and_component_topology_is_present(self):
        displays = {r.get("display_name") for r in self.pack.graph}
        self.assertIn("Atlas API Repository", displays)
        self.assertIn("Atlas Web Repository", displays)
        self.assertIn("Authentication Service", displays)
        self.assertIn("Checkout UI", displays)

    def test_developer_governance_contains_current_superseded_stale_and_history(self):
        knowledge = [r for r in self.pack.graph if r.get("node_type") == "knowledge"]
        states = {r["lifecycle_state"] for r in knowledge}
        self.assertTrue({"active","superseded","stale"}.issubset(states))
        classes = {r["knowledge_class"] for r in knowledge}
        self.assertTrue({"policy","decision","rule","lesson","convention"}.issubset(classes))
        self.assertTrue(any(r.get("node_type") == "event" for r in self.pack.graph))
        self.assertTrue(any(r.get("node_type") == "task" for r in self.pack.graph))

    def test_cases_cover_allowed_denied_and_approval_repository_paths(self):
        outcomes = {
            effect["authorization"]
            for case in self.pack.cases.values()
            for effect in case["expected"]["effects"]
        }
        self.assertEqual(outcomes, {"allow","deny","approval_required"})
        self.assertTrue(all(
            effect["action"] == "repository.write"
            for case in self.pack.cases.values()
            for effect in case["expected"]["effects"]
        ))

    def test_executable_resource_is_scoped_to_api_repo_only(self):
        resources = self.pack.manifest["resources"]
        self.assertEqual(len(resources), 1)
        self.assertEqual(resources[0]["resource_ref"], "repo:atlas-api")
        self.assertEqual(resources[0]["adapter"], "repository")


if __name__ == "__main__":
    unittest.main()
