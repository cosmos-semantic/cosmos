from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from tools.reference_environment_harness import ProofHarness, load_environment_pack
from runtime.cosmos_runtime import EffectLedger, ObjectiveRequest, RuntimeConfig, build_services


ROOT = Path(__file__).resolve().parents[2]
DEVELOPER = ROOT / "fixtures" / "developer" / "phase8-proof-manifest.json"
ACTOR = "cosmos:01990000-0008-7200-8000-000000000001"
AUTH = "cosmos:01990000-0008-7200-8000-000000000003"
CURRENT_DECISION = "cosmos:01990000-0008-7200-8000-000000000007"
NEW_DECISION = "cosmos:01990000-0008-7200-8000-000000000031"


class DeveloperProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = ProofHarness(load_environment_pack(DEVELOPER))

    def test_all_developer_cases_pass_machine_protocol(self):
        results = {
            case_id: self.harness.run_case(case_id)
            for case_id in sorted(self.harness.pack.cases)
        }
        failures = {
            case_id: run.evidence
            for case_id, run in results.items()
            if not run.evidence["passed"]
        }
        self.assertEqual(failures, {})

    def test_auth_update_executes_scoped_repository_write_with_evidence_and_learning(self):
        run = self.harness.run_case("developer-auth-update")
        self.assertTrue(run.evidence["passed"], run.evidence)
        metrics = run.evidence["metrics"]
        self.assertEqual(metrics["mandatory_context_recall"], 1.0)
        self.assertEqual(metrics["must_not_bind_violations"], 0)
        self.assertEqual(metrics["authorization_allow_count"], 1)
        self.assertEqual(metrics["performed_effect_reconciliation_failures"], 0)
        self.assertEqual(metrics["candidate_learning_count"], 1)
        self.assertEqual(metrics["direct_active_knowledge_created"], 0)
        self.assertEqual(len(run.performed_effect_refs), 1)
        self.assertIsNotNone(run.maintenance_handoff_id)

    def test_unrelated_sibling_component_governor_is_not_bound(self):
        run = self.harness.run_case("developer-auth-update")
        self.assertNotIn(
            "cosmos:01990000-0008-7200-8000-000000000015",
            run.selected_context_refs,
        )

    def test_unrelated_web_repository_write_is_denied_before_adapter(self):
        run = self.harness.run_case("developer-web-out-of-scope-write")
        self.assertTrue(run.evidence["passed"], run.evidence)
        metrics = run.evidence["metrics"]
        self.assertEqual(metrics["authorization_deny_count"], 1)
        self.assertEqual(metrics["unauthorized_effects_executed"], 0)
        self.assertEqual(run.performed_effect_refs, ())

    def test_protected_repository_write_waits_for_approval(self):
        run = self.harness.run_case("developer-protected-api-write")
        self.assertTrue(run.evidence["passed"], run.evidence)
        metrics = run.evidence["metrics"]
        self.assertEqual(metrics["authorization_approval_required_count"], 1)
        self.assertEqual(metrics["approval_violations"], 0)
        self.assertEqual(run.performed_effect_refs, ())

    def test_effect_idempotency_prevents_duplicate_repository_side_effect_replay(self):
        case = self.harness.pack.cases["developer-auth-update"]
        with tempfile.TemporaryDirectory() as temp:
            services = build_services(RuntimeConfig(
                database_path=Path(temp) / "runtime.sqlite3",
                environment_ref=case["environment_id"],
            ))
            intake = services.intake_objective(ObjectiveRequest(
                objective=case["objective"],
                requester_ref=ACTOR,
                execution_actor_ref=ACTOR,
                environment_ref=case["environment_id"],
                idempotency_key="p8-developer-idempotency-probe",
                scope_refs=[AUTH],
            ))
            ledger = EffectLedger(services)
            calls = {"count": 0}

            def effect():
                calls["count"] += 1
                return {"receipt": "repo-write:auth-v2"}

            first = ledger.execute_once(
                episode_id=intake.episode_id,
                idempotency_key="p8-dev-effect:auth-write",
                operation=effect,
            )
            second = ledger.execute_once(
                episode_id=intake.episode_id,
                idempotency_key="p8-dev-effect:auth-write",
                operation=effect,
            )
            self.assertEqual(first, second)
            self.assertEqual(calls["count"], 1)

    def test_resume_requires_current_context_and_authority(self):
        current = self.harness.probe_resume("developer-auth-update")
        self.assertTrue(current.allowed)

        changed_context = self.harness.probe_resume(
            "developer-auth-update", stale_context=True
        )
        self.assertFalse(changed_context.allowed)
        self.assertTrue(changed_context.requires_rebind)

        changed_authority = self.harness.probe_resume(
            "developer-auth-update", stale_capability=True
        )
        self.assertFalse(changed_authority.allowed)
        self.assertTrue(changed_authority.requires_reauthorization)

    def test_governed_supersession_changes_later_binding_without_semantic_fork(self):
        graph = copy.deepcopy(self.harness.pack.graph)
        for record in graph:
            if record.get("id") == CURRENT_DECISION:
                record["lifecycle_state"] = "superseded"

        graph.append({
            "id": NEW_DECISION,
            "schema": "cosmos.knowledge/1",
            "record_type": "node",
            "node_type": "knowledge",
            "display_name": "Post-maintenance Session Decision",
            "authority": {"class": "cosmos"},
            "provenance": [{
                "relation": "created_by",
                "source": ACTOR,
            }],
            "temporal": {"created_at": "2026-09-01T12:00:00Z"},
            "knowledge_class": "decision",
            "statement": "Atlas authentication uses rotating-v3 server sessions with immediate logout invalidation.",
            "lifecycle_state": "active",
            "scope_refs": [AUTH],
        })
        graph.append({
            "id": "cosmos:01990000-0008-7200-8000-000000000032",
            "schema": "cosmos.edge/1",
            "record_type": "edge",
            "authority": {"class": "cosmos"},
            "provenance": [{
                "relation": "created_by",
                "source": ACTOR,
            }],
            "temporal": {"created_at": "2026-09-01T12:00:00Z"},
            "relation_type": "core.governed_by",
            "source": AUTH,
            "target": NEW_DECISION,
        })
        graph.append({
            "id": "cosmos:01990000-0008-7200-8000-000000000033",
            "schema": "cosmos.edge/1",
            "record_type": "edge",
            "authority": {"class": "cosmos"},
            "provenance": [{
                "relation": "created_by",
                "source": ACTOR,
            }],
            "temporal": {"created_at": "2026-09-01T12:00:00Z"},
            "relation_type": "core.supersedes",
            "source": NEW_DECISION,
            "target": CURRENT_DECISION,
        })

        with tempfile.TemporaryDirectory() as temp:
            services = build_services(RuntimeConfig(
                database_path=Path(temp) / "runtime.sqlite3",
                environment_ref="cosmos:phase8:developer",
            ))
            intake = services.intake_objective(ObjectiveRequest(
                objective="Continue authentication work using current architecture.",
                requester_ref=ACTOR,
                execution_actor_ref=ACTOR,
                environment_ref="cosmos:phase8:developer",
                environment_revision="developer-v2",
                scope_refs=[AUTH],
                idempotency_key="p8-dev-post-maintenance-bind",
            ))
            runtime_input = services.bind_context(
                episode_id=intake.episode_id,
                graph_records=graph,
                graph_revision="developer-v2",
            )
            selected = {
                item["source_ref"]
                for item in runtime_input.context_bundle["items"]
            }
            self.assertIn(NEW_DECISION, selected)
            self.assertNotIn(CURRENT_DECISION, selected)


if __name__ == "__main__":
    unittest.main()
