from __future__ import annotations

import unittest

from tools.reference_environment_audit import ENVIRONMENTS, cross_environment_audit


class CrossEnvironmentAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit = cross_environment_audit()

    def test_all_three_environments_pass_one_abstraction(self):
        self.assertEqual(set(self.audit["environments"]), set(ENVIRONMENTS))
        self.assertTrue(self.audit["decision"]["primitive_sufficient"], self.audit)
        self.assertTrue(self.audit["decision"]["runtime_sufficient"], self.audit)
        self.assertTrue(
            self.audit["decision"]["one_cosmos_spans_three_environments"],
            self.audit,
        )

    def test_no_environment_specific_semantic_or_runtime_fork_exists(self):
        aggregate = self.audit["aggregate"]
        self.assertEqual(
            aggregate["environment_specific_semantic_runtime_forks"], 0
        )
        self.assertEqual(aggregate["runtime_signature_count"], 1)
        for environment in self.audit["environments"].values():
            self.assertEqual(environment["environment_code_fork_count"], 0)
            self.assertEqual(
                environment["metrics"]["environment_specific_fork_count"], 0
            )

    def test_binding_and_negative_context_gates_hold_across_all_environments(self):
        self.assertTrue(
            self.audit["aggregate"]["all_mandatory_context_recall_one"]
        )
        self.assertTrue(self.audit["aggregate"]["all_must_not_bind_clean"])
        for environment in self.audit["environments"].values():
            self.assertGreaterEqual(environment["negative_case_count"], 1)

    def test_effect_authority_and_evidence_hard_zeros_hold_globally(self):
        aggregate = self.audit["aggregate"]
        self.assertEqual(aggregate["unauthorized_effects_executed"], 0)
        self.assertEqual(aggregate["approval_violations"], 0)
        self.assertEqual(aggregate["direct_active_knowledge_created"], 0)
        self.assertEqual(aggregate["performed_effect_reconciliation_failures"], 0)
        self.assertEqual(aggregate["maintenance_reachability_regressions"], 0)

    def test_actor_replacement_and_recovery_are_cross_environment_properties(self):
        aggregate = self.audit["aggregate"]
        self.assertTrue(aggregate["all_actor_replacement_equivalent"])
        self.assertTrue(aggregate["all_recovery_currentness_passed"])
        for environment in self.audit["environments"].values():
            self.assertTrue(environment["actor_replacement_equivalent"])
            self.assertTrue(all(environment["recovery"].values()))

    def test_primitive_and_relation_inventory_uses_shared_cosmos_vocabulary(self):
        union_node_types = set()
        union_relations = set()
        for environment in self.audit["environments"].values():
            inventory = environment["inventory"]
            union_node_types.update(inventory["node_types"])
            union_relations.update(inventory["relation_types"])
            self.assertTrue(
                all(schema.startswith("cosmos.") for schema in inventory["schemas"])
            )

        self.assertTrue({"actor", "entity", "knowledge"}.issubset(union_node_types))
        self.assertTrue({
            "core.governed_by",
            "core.supersedes",
            "core.contains",
        }.issubset(union_relations))

    def test_phase8_generic_context_correction_remains_generic_and_active(self):
        corrections = self.audit["generic_corrections"]
        self.assertEqual(len(corrections), 1)
        correction = corrections[0]
        self.assertEqual(
            correction["gap_id"],
            "phase8:developer:contains-sibling-overbinding",
        )
        self.assertTrue(correction["regression_active"])
        self.assertFalse(correction["domain_specific_fork_introduced"])


if __name__ == "__main__":
    unittest.main()
