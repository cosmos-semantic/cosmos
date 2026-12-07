from __future__ import annotations

import unittest
from pathlib import Path

from tools.reference_environment_harness import load_environment_pack

ROOT = Path(__file__).resolve().parents[2]
COMPANY = ROOT / "fixtures" / "company" / "phase8-proof-manifest.json"


class CompanyEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.pack = load_environment_pack(COMPANY)

    def test_company_world_has_multiple_actors_teams_customer_product_process_and_system(self):
        nodes = [r for r in self.pack.graph if r.get("record_type") == "node"]
        actors = [r for r in nodes if r.get("node_type") == "actor"]
        self.assertGreaterEqual(len(actors), 3)
        displays = {r.get("display_name") for r in nodes}
        for required in {
            "Northstar Systems",
            "Revenue Team",
            "Finance Team",
            "Orbit Pro",
            "Acme Account",
            "Enterprise Renewal Process",
            "Finance Review Process",
            "CRM Platform",
        }:
            self.assertIn(required, displays)

    def test_company_world_contains_current_stale_superseded_and_cross_team_governance(self):
        knowledge = [r for r in self.pack.graph if r.get("node_type") == "knowledge"]
        states = {r["lifecycle_state"] for r in knowledge}
        self.assertTrue({"active", "stale", "superseded"}.issubset(states))
        relations = [r for r in self.pack.graph if r.get("record_type") == "edge"]
        self.assertTrue(any(
            r.get("relation_type") == "core.depends_on"
            and r.get("source") == "cosmos:01990000-0008-7300-8000-000000000009"
            and r.get("target") == "cosmos:01990000-0008-7300-8000-000000000010"
            for r in relations
        ))

    def test_company_cases_cover_all_required_authority_states(self):
        cases = self.pack.cases
        self.assertEqual(len(cases), 6)

        self.assertEqual(
            cases["company-direct-renewal-update"]["expected"]["effects"][0]["authorization"],
            "allow",
        )
        delegated = cases["company-delegated-renewal-update"]["authority_state"]["delegations"][0]
        self.assertFalse(delegated["revoked"])

        revoked = cases["company-revoked-delegation-deny"]["authority_state"]["delegations"][0]
        self.assertTrue(revoked["revoked"])

        expired = cases["company-expired-capability-deny"]["authority_state"]["capabilities"][0]
        self.assertEqual(expired["valid_until"], "2020-01-01T00:00:00Z")

        explicit = cases["company-explicit-deny"]["authority_state"]["capabilities"][0]
        self.assertEqual(explicit["decision"], "deny")

        approval = cases["company-high-impact-approval"]["authority_state"]["capabilities"][0]
        self.assertEqual(approval["decision"], "approval_required")
        self.assertTrue(approval["high_impact"])

    def test_unrelated_engineering_policy_is_a_hard_omission_challenge(self):
        engineering_policy = "cosmos:01990000-0008-7300-8000-000000000019"
        self.assertTrue(all(
            engineering_policy in case["expected"]["must_not_bind_context_refs"]
            for case in self.pack.cases.values()
        ))

    def test_company_pack_remains_data_configuration_only(self):
        self.assertEqual(set(self.pack.manifest), {
            "pack_version","environment_id","environment_kind","graph",
            "cases","actor_scripts","learning","resources",
        })


if __name__ == "__main__":
    unittest.main()
