from __future__ import annotations

import unittest
from pathlib import Path

from tools.reference_environment_harness import load_environment_pack


ROOT = Path(__file__).resolve().parents[2]
PERSONAL = ROOT / "fixtures" / "personal" / "phase8-proof-manifest.json"


class PersonalEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.pack = load_environment_pack(PERSONAL)

    def test_personal_pack_has_required_world_categories(self):
        nodes = [r for r in self.pack.graph if r.get("record_type") == "node"]
        types = {r.get("node_type") for r in nodes}
        self.assertTrue({"actor", "entity", "knowledge", "artifact", "event", "task"}.issubset(types))

        lifecycle = {r.get("lifecycle_state") for r in nodes if r.get("node_type") == "knowledge"}
        self.assertTrue({"active", "candidate", "stale", "superseded"}.issubset(lifecycle))

        displays = {r.get("display_name") for r in nodes}
        self.assertIn("Lisbon Trip", displays)
        self.assertIn("Kitchen Renovation", displays)
        self.assertIn("Personal Finance", displays)
        self.assertIn("Lisbon Flight Research", displays)
        self.assertIn("Missed Connection", displays)
        self.assertIn("Research Lisbon Flights", displays)

    def test_cases_cover_allowed_denied_and_approval_gated_effects(self):
        outcomes = {
            effect["authorization"]
            for case in self.pack.cases.values()
            for effect in case["expected"]["effects"]
        }
        self.assertEqual(outcomes, {"allow", "deny", "approval_required"})

    def test_trip_case_declares_current_history_and_preference_as_mandatory(self):
        case = self.pack.cases["personal-trip-schedule"]
        mandatory = set(case["expected"]["mandatory_context_refs"])
        self.assertEqual(mandatory, {
            "cosmos:01990000-0008-7100-8000-000000000005",
            "cosmos:01990000-0008-7100-8000-000000000006",
            "cosmos:01990000-0008-7100-8000-000000000008",
        })
        forbidden = set(case["expected"]["must_not_bind_context_refs"])
        self.assertIn("cosmos:01990000-0008-7100-8000-000000000007", forbidden)
        self.assertIn("cosmos:01990000-0008-7100-8000-000000000010", forbidden)

    def test_personal_pack_remains_data_only(self):
        allowed_manifest_keys = {
            "pack_version","environment_id","environment_kind","graph",
            "cases","actor_scripts","learning","resources",
        }
        self.assertEqual(set(self.pack.manifest), allowed_manifest_keys)


if __name__ == "__main__":
    unittest.main()
