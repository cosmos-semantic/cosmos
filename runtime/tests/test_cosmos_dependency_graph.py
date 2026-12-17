from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.cosmos_certification import CertificationLedger
from tools.cosmos_dependency_graph import (
    DependencyInvalidationEngine,
    RepositoryDependencyGraph,
)


class DependencyInvalidationEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-dep-test-")
        self.repo_root = Path(self.temp_dir.name)
        self.ledger_file = self.repo_root / "ledger.jsonl"
        self.ledger = CertificationLedger(ledger_path=self.ledger_file, repo_root=self.repo_root)

        # Mock dependency graph
        self.dep_graph = RepositoryDependencyGraph.__new__(RepositoryDependencyGraph)
        self.dep_graph.repo_root = self.repo_root
        self.dep_graph.forward_graph = {
            "services/router.py": {"core/canonical.py"},
            "services/auth.py": {"core/canonical.py"},
            "demo/app.py": {"services/router.py"},
        }
        self.dep_graph.reverse_graph = {
            "core/canonical.py": {"services/router.py", "services/auth.py"},
            "services/router.py": {"demo/app.py"},
            "services/auth.py": set(),
            "demo/app.py": set(),
        }

        self.engine = DependencyInvalidationEngine(self.ledger, self.dep_graph)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_scenario_a_unrelated_code_change_preserves_certificate(self):
        # Issue certificate for demo/app.py
        cert = self.ledger.issue_certificate(
            component_ref="cosmos:component:demo",
            dependencies=["demo/app.py", "services/router.py"],
            evidence_refs=["tests/test_demo.py"],
        )
        self.assertEqual(cert.state, "VALID")

        # Mutate an unrelated file
        report = self.engine.evaluate_invalidation(["unrelated/docs.md"])

        self.assertEqual(report.staled_certificates, [])
        self.assertIn("cert:component-demo", report.unaffected_certificates)
        self.assertEqual(self.ledger.get_latest_certificate("cosmos:component:demo").state, "VALID")

    def test_scenario_b_direct_change_invalidates_certificate(self):
        cert = self.ledger.issue_certificate(
            component_ref="cosmos:component:auth",
            dependencies=["services/auth.py"],
            evidence_refs=["tests/test_auth.py"],
        )
        self.assertEqual(cert.state, "VALID")

        report = self.engine.evaluate_invalidation(["services/auth.py"])

        self.assertIn("cert:component-auth", report.staled_certificates)
        updated = self.ledger.get_latest_certificate("cosmos:component:auth")
        self.assertEqual(updated.state, "STALE")
        self.assertIn("Direct dependency modified", updated.stale_reason)

    def test_scenario_c_indirect_transitive_change_invalidates_downstream_certificate(self):
        # Demo depends on services/router.py, which depends on core/canonical.py
        cert = self.ledger.issue_certificate(
            component_ref="cosmos:component:demo",
            dependencies=["demo/app.py", "services/router.py"],
            evidence_refs=["tests/test_demo.py"],
        )
        self.assertEqual(cert.state, "VALID")

        # Mutate upstream canonical.py
        report = self.engine.evaluate_invalidation(["core/canonical.py"])

        self.assertIn("services/router.py", report.impacted_files)
        self.assertIn("demo/app.py", report.impacted_files)
        self.assertIn("cert:component-demo", report.staled_certificates)

        updated = self.ledger.get_latest_certificate("cosmos:component:demo")
        self.assertEqual(updated.state, "STALE")
        self.assertIn("Upstream transitive dependency modified", updated.stale_reason)


if __name__ == "__main__":
    unittest.main()
