from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_certification import CertificationLedger
from tools.cosmos_hygiene import CosmosHygieneRunner, run_hygiene_cli

try:  # unittest discover -s runtime/tests
    from _world_isolation import isolate_world
except ImportError:  # dotted / pytest import
    from runtime.tests._world_isolation import isolate_world


class CosmosHygieneTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-hygiene-test-")
        self.repo_root = Path(self.temp_dir.name)
        # W1a.05: CertificationLedger() in the CLI path ignores --root and
        # defaults to <repo>/.cosmos/certifications/ledger.jsonl.
        isolate_world(self, self.repo_root)

        # Setup minimal repo structure
        schemas_dir = self.repo_root / "schemas"
        schemas_dir.mkdir(parents=True, exist_ok=True)
        (schemas_dir / "cosmos-record.schema.json").write_text('{"type": "object"}', encoding="utf-8")
        (schemas_dir / "relation-type.schema.json").write_text('{"type": "object"}', encoding="utf-8")
        (schemas_dir / "cosmos-certification.schema.json").write_text('{"type": "object"}', encoding="utf-8")

        self.ledger_file = self.repo_root / ".cosmos" / "certifications" / "ledger.jsonl"
        self.ledger = CertificationLedger(ledger_path=self.ledger_file, repo_root=self.repo_root)

        # Issue initial certificate
        self.ledger.issue_certificate(
            component_ref="cosmos:component:sample",
            dependencies=["schemas/cosmos-record.schema.json"],
            evidence_refs=["tests/test_sample.py"],
        )

        self.runner = CosmosHygieneRunner(repo_root=self.repo_root, ledger=self.ledger)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_schema_integrity_check(self):
        res = self.runner.check_schema_integrity()
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "PASS")

    def test_ledger_integrity_check(self):
        res = self.runner.check_ledger_integrity()
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "PASS")

    def test_feedback_reproduction_fixtures_check(self):
        res = self.runner.check_feedback_reproduction_fixtures()
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "CLEAN")

    def test_run_hygiene_incremental(self):
        report = self.runner.run_hygiene(mode="incremental")
        self.assertTrue(report.all_passed)
        self.assertEqual(report.total_checks, 4)
        self.assertEqual(report.passed_checks, 4)
        self.assertEqual(report.certificates_valid, 1)
        self.assertEqual(report.certificates_stale, 0)

    def test_cli_runner(self):
        ret = run_hygiene_cli(["--root", str(self.repo_root)])
        self.assertEqual(ret, 0)


if __name__ == "__main__":
    unittest.main()
