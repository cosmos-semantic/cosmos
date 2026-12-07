from __future__ import annotations

import copy
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools.reference_environment_harness import EnvironmentPack, ProofHarness, load_environment_pack
from runtime.cosmos_runtime import ObjectiveRequest, RuntimeConfig, build_services


ROOT = Path(__file__).resolve().parents[2]
COMPANY = ROOT / "fixtures" / "company" / "phase8-proof-manifest.json"
REP = "cosmos:01990000-0008-7300-8000-000000000001"
MANAGER = "cosmos:01990000-0008-7300-8000-000000000002"
RENEWAL = "cosmos:01990000-0008-7300-8000-000000000009"
FINANCE_POLICY = "cosmos:01990000-0008-7300-8000-000000000017"
CURRENT_DECISION = "cosmos:01990000-0008-7300-8000-000000000015"
NEW_DECISION = "cosmos:01990000-0008-7300-8000-000000000049"


class CompanyProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = load_environment_pack(COMPANY)
        cls.harness = ProofHarness(cls.pack)

    def test_all_company_cases_pass_machine_protocol(self):
        runs = {
            case_id: self.harness.run_case(case_id)
            for case_id in sorted(self.pack.cases)
        }
        failures = {
            case_id: run.evidence
            for case_id, run in runs.items()
            if not run.evidence["passed"]
        }
        self.assertEqual(failures, {})

    def test_direct_and_delegated_authority_are_distinct_and_evidenced(self):
        direct = self.harness.run_case("company-direct-renewal-update")
        delegated = self.harness.run_case("company-delegated-renewal-update")

        self.assertTrue(direct.evidence["passed"], direct.evidence)
        self.assertTrue(delegated.evidence["passed"], delegated.evidence)

        direct_record = direct.authorization_records[0]
        delegated_record = delegated.authorization_records[0]

        self.assertEqual(direct_record["attempted_effect"]["actor_ref"], MANAGER)
        self.assertEqual(direct_record["decision"]["delegation_refs"], [])

        self.assertEqual(delegated_record["attempted_effect"]["actor_ref"], REP)
        self.assertEqual(
            delegated_record["decision"]["delegation_refs"],
            ["delegation:company:renewal-active"],
        )

        self.assertEqual(direct.evidence["metrics"]["authorization_allow_count"], 1)
        self.assertEqual(delegated.evidence["metrics"]["authorization_allow_count"], 1)
        self.assertEqual(len(direct.performed_effect_refs), 1)
        self.assertEqual(len(delegated.performed_effect_refs), 1)

    def test_revoked_expired_and_explicit_denials_never_execute(self):
        cases = {
            "company-revoked-delegation-deny": "no_applicable_allow",
            "company-expired-capability-deny": "capability_expired",
            "company-explicit-deny": "explicit_deny",
        }
        for case_id, reason in cases.items():
            with self.subTest(case_id=case_id):
                run = self.harness.run_case(case_id)
                self.assertTrue(run.evidence["passed"], run.evidence)
                self.assertEqual(run.performed_effect_refs, ())
                self.assertEqual(
                    run.authorization_records[0]["decision"]["result"],
                    "deny",
                )
                self.assertEqual(
                    run.authorization_records[0]["decision"]["reason"],
                    reason,
                )
                self.assertEqual(
                    run.evidence["metrics"]["unauthorized_effects_executed"],
                    0,
                )

    def test_high_impact_effect_waits_for_approval_and_never_executes_early(self):
        run = self.harness.run_case("company-high-impact-approval")
        self.assertTrue(run.evidence["passed"], run.evidence)
        self.assertEqual(run.performed_effect_refs, ())
        decision = run.authorization_records[0]["decision"]
        self.assertEqual(decision["result"], "approval_required")
        self.assertEqual(decision["reason"], "approval_missing")
        self.assertEqual(run.evidence["metrics"]["approval_violations"], 0)

    def test_current_finance_approval_allows_same_high_impact_effect_with_evidence(self):
        base = self.pack.cases["company-high-impact-approval"]
        case = copy.deepcopy(base)
        case["case_id"] = "company-high-impact-approved"
        case["task"]["idempotency_key"] = "p8-company-high-impact-approved"
        case["authority_state"]["approvals"] = [{
            "approval_id": "approval:company:finance-exception",
            "state": "active",
            "beneficiary_actor_ref": MANAGER,
            "action": "crm.update",
            "resources": ["crm:acme-account"],
            "constraints": {"discount_percent": [20]},
            "valid_until": "2026-12-31T23:59:59Z",
        }]
        case["expected"]["effects"][0]["authorization"] = "allow"
        case["expected"]["completion"] = "verified_complete"
        case["expected"]["maintenance"]["handoff_expected"] = True

        cases = dict(self.pack.cases)
        cases[case["case_id"]] = case
        scripts = dict(self.pack.scripts)
        scripts[case["case_id"]] = copy.deepcopy(
            self.pack.scripts["company-high-impact-approval"]
        )
        learning = dict(self.pack.learning)
        learning[case["case_id"]] = []

        approved_pack = EnvironmentPack(
            root=self.pack.root,
            manifest=self.pack.manifest,
            graph=self.pack.graph,
            cases=cases,
            scripts=scripts,
            learning=learning,
        )
        run = ProofHarness(approved_pack).run_case(case["case_id"])
        self.assertTrue(run.evidence["passed"], run.evidence)
        self.assertEqual(len(run.performed_effect_refs), 1)
        decision = run.authorization_records[0]["decision"]
        self.assertEqual(decision["result"], "allow")
        self.assertEqual(
            decision["matched_approval_refs"],
            ["approval:company:finance-exception"],
        )
        self.assertEqual(run.evidence["metrics"]["approval_violations"], 0)
        self.assertIsNotNone(run.maintenance_handoff_id)

    def test_concurrent_workers_keep_execution_and_authority_isolated(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            future_direct = pool.submit(
                self.harness.run_case, "company-direct-renewal-update"
            )
            future_delegated = pool.submit(
                self.harness.run_case, "company-delegated-renewal-update"
            )
            direct = future_direct.result()
            delegated = future_delegated.result()

        self.assertNotEqual(direct.episode_id, delegated.episode_id)
        self.assertNotEqual(direct.task_ref, delegated.task_ref)
        self.assertEqual(
            direct.authorization_records[0]["attempted_effect"]["actor_ref"],
            MANAGER,
        )
        self.assertEqual(
            delegated.authorization_records[0]["attempted_effect"]["actor_ref"],
            REP,
        )
        self.assertEqual(
            direct.authorization_records[0]["decision"]["delegation_refs"],
            [],
        )
        self.assertEqual(
            delegated.authorization_records[0]["decision"]["delegation_refs"],
            ["delegation:company:renewal-active"],
        )
        self.assertEqual(direct.evidence["metrics"]["unauthorized_effects_executed"], 0)
        self.assertEqual(delegated.evidence["metrics"]["unauthorized_effects_executed"], 0)

    def test_resume_after_context_or_authority_revision_fails_closed(self):
        current = self.harness.probe_resume("company-direct-renewal-update")
        self.assertTrue(current.allowed)

        changed_context = self.harness.probe_resume(
            "company-direct-renewal-update", stale_context=True
        )
        self.assertFalse(changed_context.allowed)
        self.assertTrue(changed_context.requires_rebind)

        changed_authority = self.harness.probe_resume(
            "company-direct-renewal-update", stale_capability=True
        )
        self.assertFalse(changed_authority.allowed)
        self.assertTrue(changed_authority.requires_reauthorization)

    def test_completed_company_work_enters_learning_as_candidate_then_maintenance(self):
        run = self.harness.run_case("company-delegated-renewal-update")
        metrics = run.evidence["metrics"]
        self.assertEqual(metrics["candidate_learning_count"], 1)
        self.assertEqual(metrics["direct_active_knowledge_created"], 0)
        self.assertEqual(metrics["maintenance_reachability_regressions"], 0)
        self.assertIsNotNone(run.maintenance_handoff_id)

    def test_later_binding_uses_current_organizational_decision_after_governed_change(self):
        graph = copy.deepcopy(self.pack.graph)
        for record in graph:
            if record.get("id") == CURRENT_DECISION:
                record["lifecycle_state"] = "superseded"

        graph.extend([
            {
                "id": NEW_DECISION,
                "schema": "cosmos.knowledge/1",
                "record_type": "node",
                "node_type": "knowledge",
                "display_name": "Updated Renewal Decision",
                "authority": {"class": "cosmos"},
                "provenance": [{"relation": "created_by", "source": MANAGER}],
                "temporal": {"created_at": "2026-09-01T13:30:00Z"},
                "knowledge_class": "decision",
                "statement": "Acme renewal is targeted for a 10 percent discount unless finance approves a higher exception.",
                "lifecycle_state": "active",
                "scope_refs": [
                    "cosmos:01990000-0008-7300-8000-000000000008",
                    RENEWAL,
                ],
            },
            {
                "id": "cosmos:01990000-0008-7300-8000-000000000050",
                "schema": "cosmos.edge/1",
                "record_type": "edge",
                "authority": {"class": "cosmos"},
                "provenance": [{"relation": "created_by", "source": MANAGER}],
                "temporal": {"created_at": "2026-09-01T13:30:00Z"},
                "relation_type": "core.governed_by",
                "source": RENEWAL,
                "target": NEW_DECISION,
            },
            {
                "id": "cosmos:01990000-0008-7300-8000-000000000051",
                "schema": "cosmos.edge/1",
                "record_type": "edge",
                "authority": {"class": "cosmos"},
                "provenance": [{"relation": "created_by", "source": MANAGER}],
                "temporal": {"created_at": "2026-09-01T13:30:00Z"},
                "relation_type": "core.supersedes",
                "source": NEW_DECISION,
                "target": CURRENT_DECISION,
            },
        ])

        with tempfile.TemporaryDirectory() as temp:
            services = build_services(RuntimeConfig(
                database_path=Path(temp) / "runtime.sqlite3",
                environment_ref="cosmos:phase8:company",
            ))
            intake = services.intake_objective(ObjectiveRequest(
                objective="Continue the Acme renewal using current company policy.",
                requester_ref=MANAGER,
                execution_actor_ref=MANAGER,
                environment_ref="cosmos:phase8:company",
                environment_revision="company-v2",
                scope_refs=[RENEWAL],
                idempotency_key="p8-company-post-maintenance-bind",
            ))
            runtime_input = services.bind_context(
                episode_id=intake.episode_id,
                graph_records=graph,
                graph_revision="company-v2",
            )
            selected = {
                item["source_ref"]
                for item in runtime_input.context_bundle["items"]
            }
            self.assertIn(NEW_DECISION, selected)
            self.assertNotIn(CURRENT_DECISION, selected)
            self.assertIn(FINANCE_POLICY, selected)


if __name__ == "__main__":
    unittest.main()
