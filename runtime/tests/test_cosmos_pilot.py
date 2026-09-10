from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_pilot import PilotManager, run_pilot_cli


class CosmosPilotTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-test-pilot-")
        self.project_root = Path(self.temp_dir.name)
        self.mgr = PilotManager(self.project_root)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_init_and_load_metadata(self):
        meta = self.mgr.init_pilot("pilot:test-01", cohort="fintech-preview", organization="Acme Corp")
        self.assertEqual(meta.pilot_id, "pilot:test-01")
        self.assertEqual(meta.cohort, "fintech-preview")
        self.assertEqual(meta.target_weeks, 8)
        self.assertTrue(self.mgr.pilot_file.is_file())

        loaded = self.mgr.load_metadata()
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.pilot_id, "pilot:test-01")

    def test_record_and_load_incidents(self):
        self.mgr.init_pilot("pilot:test-01", cohort="fintech-preview")
        inc1 = self.mgr.record_incident("denial", "Blocked unauthorized write to spec", severity="high")
        inc2 = self.mgr.record_incident("observation", "Performance benchmark complete", severity="low")

        incidents = self.mgr.load_incidents()
        self.assertEqual(len(incidents), 2)
        self.assertEqual(incidents[0].incident_id, inc1.incident_id)
        self.assertEqual(incidents[1].severity, "low")

    def test_status_calculation(self):
        self.mgr.init_pilot("pilot:test-01", cohort="fintech-preview")
        self.mgr.record_incident("denial", "Denied scope escape")

        status = self.mgr.get_status()
        self.assertEqual(status["status"], "active")
        self.assertEqual(status["incidents_count"], 1)
        self.assertIn("telemetry", status)

    def test_export_evidence(self):
        self.mgr.init_pilot("pilot:test-01", cohort="fintech-preview")
        self.mgr.record_incident("failure", "Transient network timeout")

        export_file = self.project_root / "export.json"
        res = self.mgr.export_evidence(export_file)

        self.assertTrue(export_file.is_file())
        self.assertEqual(res["exported_incidents"], 1)
        self.assertIn("sha256_digest", res)

        content = json.loads(export_file.read_text(encoding="utf-8"))
        self.assertEqual(content["export_version"], "cosmos.pilot-evidence/1")
        self.assertEqual(content["sha256_digest"], res["sha256_digest"])

    def test_cli_runner(self):
        ret = run_pilot_cli(["init", "pilot:cli-01", "--cohort", "batch-1", "--root", str(self.project_root)])
        self.assertEqual(ret, 0)

        ret = run_pilot_cli(["status", "--root", str(self.project_root)])
        self.assertEqual(ret, 0)


if __name__ == "__main__":
    unittest.main()
