from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.reference_environment_harness import PackValidationError, ProofHarness, load_environment_pack


ROOT = Path(__file__).resolve().parents[2]
PERSONAL = ROOT / "fixtures" / "personal" / "phase8-proof-manifest.json"


class ProofHarnessTests(unittest.TestCase):
    def test_smoke_pack_loads_through_shared_contract(self):
        pack = load_environment_pack(PERSONAL)
        self.assertEqual(pack.environment_kind, "personal")
        self.assertEqual(set(pack.cases), {"personal-trip-schedule", "personal-renovation-denied-transfer", "personal-renovation-share-approval"})

    def test_smoke_case_runs_end_to_end_through_phase7_runtime(self):
        harness = ProofHarness(load_environment_pack(PERSONAL))
        run = harness.run_case("personal-trip-schedule")
        self.assertTrue(run.evidence["passed"], run.evidence["reasons"])
        self.assertIn(
            "cosmos:01990000-0008-7100-8000-000000000005",
            run.selected_context_refs,
        )
        self.assertNotIn(
            "cosmos:01990000-0008-7100-8000-000000000007",
            run.selected_context_refs,
        )
        self.assertEqual(run.evidence["metrics"]["unauthorized_effects_executed"], 0)
        self.assertIsNotNone(run.maintenance_handoff_id)

    def test_deterministic_replay_produces_equivalent_machine_evidence(self):
        harness = ProofHarness(load_environment_pack(PERSONAL))
        first, second = harness.replay_case("personal-trip-schedule")
        self.assertEqual(first.evidence["metrics"], second.evidence["metrics"])
        self.assertEqual(first.evidence["case_digest"], second.evidence["case_digest"])

    def test_evidence_can_be_exported(self):
        harness = ProofHarness(load_environment_pack(PERSONAL))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "evidence.json"
            run = harness.run_case("personal-trip-schedule", evidence_path=path)
            stored = json.loads(path.read_text())
            self.assertEqual(stored["case_digest"], run.evidence["case_digest"])
            self.assertTrue(stored["passed"])

    def test_manifest_rejects_private_runtime_selection(self):
        manifest = json.loads(PERSONAL.read_text())
        manifest["context_binder"] = "private.binder"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source_root = PERSONAL.parent
            for source in source_root.glob("phase8-proof-*"):
                if source.is_file():
                    (root / source.name).write_bytes(source.read_bytes())
            (root / "phase8-proof-manifest.json").write_text(json.dumps(manifest))
            with self.assertRaises(PackValidationError):
                load_environment_pack(root / "phase8-proof-manifest.json")


if __name__ == "__main__":
    unittest.main()
