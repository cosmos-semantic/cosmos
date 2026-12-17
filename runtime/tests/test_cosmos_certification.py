from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_certification import CertificationLedger, CosmosCertificate


class CosmosCertificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-cert-test-")
        self.ledger_file = Path(self.temp_dir.name) / "ledger.jsonl"
        self.ledger = CertificationLedger(ledger_path=self.ledger_file)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_issue_certificate(self):
        cert = self.ledger.issue_certificate(
            component_ref="cosmos:component:auth-gateway",
            dependencies=["runtime/cosmos_runtime/authorization.py"],
            evidence_refs=["runtime/tests/test_authorization_gateway.py"],
            verifier="hygiene:test-runner",
            commit="abcd1234efgh5678",
            tree_digest="sha256:1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff",
        )

        self.assertEqual(cert.state, "VALID")
        self.assertEqual(cert.component_ref, "cosmos:component:auth-gateway")
        self.assertEqual(cert.certificate_id, "cert:component-auth-gateway")
        self.assertTrue(cert.certificate_digest.startswith("sha256:"))
        self.assertTrue(cert.chain_digest.startswith("sha256:"))
        self.assertIsNone(cert.previous_chain_digest)

        # File persisted
        self.assertTrue(self.ledger_file.is_file())
        records = self.ledger.list_all_records()
        self.assertEqual(len(records), 1)

    def test_state_transition_stale_and_revoked(self):
        cert1 = self.ledger.issue_certificate(
            component_ref="cosmos:component:context-binder",
            dependencies=["runtime/cosmos_runtime/binding.py"],
            evidence_refs=["runtime/tests/test_context_binding.py"],
        )

        # Invalidate to STALE
        cert2 = self.ledger.update_certificate_state(
            component_ref="cosmos:component:context-binder",
            new_state="STALE",
            reason="Dependency runtime/cosmos_runtime/binding.py was modified",
        )
        self.assertEqual(cert2.state, "STALE")
        self.assertEqual(cert2.previous_chain_digest, cert1.chain_digest)

        # Revoke
        cert3 = self.ledger.update_certificate_state(
            component_ref="cosmos:component:context-binder",
            new_state="REVOKED",
            reason="Confirmed regression in binding revision check",
        )
        self.assertEqual(cert3.state, "REVOKED")
        self.assertEqual(cert3.previous_chain_digest, cert2.chain_digest)

        # Active certificates returns latest
        active = self.ledger.get_active_certificates()
        self.assertEqual(active["cosmos:component:context-binder"].state, "REVOKED")

    def test_ledger_integrity_verification(self):
        self.ledger.issue_certificate("comp:A", ["a.py"], ["test_a.py"])
        self.ledger.issue_certificate("comp:B", ["b.py"], ["test_b.py"])
        self.ledger.update_certificate_state("comp:A", "STALE", reason="Dependency changed")

        verify = self.ledger.verify_ledger_integrity()
        self.assertTrue(verify["valid"])
        self.assertEqual(verify["count"], 3)
        self.assertEqual(len(verify["errors"]), 0)

    def test_ledger_detects_tampering(self):
        self.ledger.issue_certificate("comp:A", ["a.py"], ["test_a.py"])
        self.ledger.issue_certificate("comp:B", ["b.py"], ["test_b.py"])

        # Tamper with the file
        lines = self.ledger_file.read_text(encoding="utf-8").splitlines()
        record0 = json.loads(lines[0])
        record0["verifier"] = "hacked-verifier"
        lines[0] = json.dumps(record0)
        self.ledger_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        verify = self.ledger.verify_ledger_integrity()
        self.assertFalse(verify["valid"])
        self.assertTrue(any("digest mismatch" in err for err in verify["errors"]))


if __name__ == "__main__":
    unittest.main()
