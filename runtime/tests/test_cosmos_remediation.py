from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_remediation import RemediationOrchestrator


class CosmosRemediationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-rem-test-")
        self.repo_root = Path(self.temp_dir.name)
        self.log_file = self.repo_root / ".cosmos" / "remediations" / "log.jsonl"
        self.orchestrator = RemediationOrchestrator(log_path=self.log_file, repo_root=self.repo_root)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_remediation_packet(self):
        packet = self.orchestrator.create_remediation_packet(
            component_ref="cosmos:component:context-binder",
            finding_summary="ContextBundle revision mismatch on rebind",
            target_files=["runtime/cosmos_runtime/binding.py"],
            verification_gate="pytest runtime/tests/test_context_binding.py",
        )

        self.assertEqual(packet.status, "PENDING")
        self.assertEqual(packet.attempt_number, 1)
        self.assertEqual(len(packet.subatomic_tasks), 2)
        self.assertEqual(packet.verification_gate, "pytest runtime/tests/test_context_binding.py")

    def test_loop_guardrail_escalates_on_fourth_attempt(self):
        # 3 attempts
        for _ in range(3):
            p = self.orchestrator.create_remediation_packet(
                component_ref="cosmos:component:failing-auth",
                finding_summary="Persistent failure in credential evaluation",
                target_files=["runtime/cosmos_runtime/authorization.py"],
                verification_gate="pytest runtime/tests/test_authorization_gateway.py",
            )
            self.assertEqual(p.status, "PENDING")

        # 4th attempt triggers guardrail
        p4 = self.orchestrator.create_remediation_packet(
            component_ref="cosmos:component:failing-auth",
            finding_summary="Persistent failure in credential evaluation",
            target_files=["runtime/cosmos_runtime/authorization.py"],
            verification_gate="pytest runtime/tests/test_authorization_gateway.py",
        )

        self.assertEqual(p4.status, "ESCALATED")
        self.assertEqual(p4.attempt_number, 4)
        self.assertEqual(len(p4.subatomic_tasks), 0)

        # Check that hypothesis failure was recorded
        effect_log = self.repo_root / ".cosmos" / "studio" / "effect-log.jsonl"
        self.assertTrue(effect_log.is_file())
        lines = effect_log.read_text(encoding="utf-8").splitlines()
        self.assertTrue(len(lines) >= 1)
        record = json.loads(lines[-1])
        self.assertEqual(record["action"], "hypothesis.rejected")


if __name__ == "__main__":
    unittest.main()
