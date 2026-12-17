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

    def test_milestone_review_generation(self):
        self.mgr.init_pilot("pilot:test-01", cohort="fintech-preview", target_weeks=8)
        self.mgr.record_incident("observation", "Week 2 progress normal", severity="low")

        review = self.mgr.generate_milestone_review(milestone_week=2)
        self.assertEqual(review.milestone_week, 2)
        self.assertEqual(review.status, "ON_TRACK")
        self.assertEqual(review.incidents_total, 1)
        self.assertTrue(len(review.sha256_digest) > 20)

        milestone_path = self.project_root / ".cosmos" / "milestones" / "milestone_week_2.json"
        self.assertTrue(milestone_path.is_file())

        ret = run_pilot_cli(["milestone", "--week", "2", "--root", str(self.project_root), "--json"])
        self.assertEqual(ret, 0)

    def test_init_with_template(self):
        meta = self.mgr.init_pilot("pilot:ent-01", cohort="alpha", cohort_template="enterprise")
        self.assertEqual(meta.cohort_template, "enterprise")

        loaded = self.mgr.load_metadata()
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.cohort_template, "enterprise")

    def test_milestone_schedule(self):
        self.mgr.init_pilot("pilot:test-01", cohort="fintech-preview", target_weeks=8)
        sched = self.mgr.get_milestone_schedule()
        self.assertEqual(sched["pilot_id"], "pilot:test-01")
        self.assertEqual(sched["target_weeks"], 8)
        self.assertEqual(len(sched["milestones"]), 4)
        self.assertEqual(sched["milestones"][0]["milestone_week"], 2)
        self.assertEqual(sched["milestones"][0]["status"], "SCHEDULED")

        # Now generate week 2 review and check updated status in schedule
        self.mgr.generate_milestone_review(milestone_week=2)
        sched_after = self.mgr.get_milestone_schedule()
        self.assertEqual(sched_after["milestones"][0]["status"], "ON_TRACK")
        self.assertTrue(len(sched_after["milestones"][0]["sha256_digest"]) > 20)

    def test_list_milestones_and_tamper_detection(self):
        self.mgr.init_pilot("pilot:test-01", cohort="fintech-preview")
        self.mgr.generate_milestone_review(milestone_week=2)

        reviews = self.mgr.list_milestones()
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["milestone_week"], 2)
        self.assertTrue(reviews[0]["digest_valid"])

        # Tamper with the milestone review
        milestone_path = self.project_root / ".cosmos" / "milestones" / "milestone_week_2.json"
        data = json.loads(milestone_path.read_text(encoding="utf-8"))
        data["incidents_total"] = 999  # Tampered field
        milestone_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

        reviews_tampered = self.mgr.list_milestones()
        self.assertEqual(len(reviews_tampered), 1)
        self.assertFalse(reviews_tampered[0]["digest_valid"])

    def test_generate_onboarding_kit(self):
        kit_dir = self.project_root / "test-kit"
        kit_files = self.mgr.generate_onboarding_kit(kit_dir, template="enterprise")

        self.assertTrue(Path(kit_files["agreement"]).is_file())
        self.assertTrue(Path(kit_files["quickstart"]).is_file())
        self.assertTrue(Path(kit_files["profile"]).is_file())

        profile_data = json.loads(Path(kit_files["profile"]).read_text(encoding="utf-8"))
        self.assertEqual(profile_data["template_id"], "enterprise")
        self.assertIn("capability_envelopes", profile_data["focus_areas"])

    def test_extended_cli_commands(self):
        self.mgr.init_pilot("pilot:test-01", cohort="fintech-preview", cohort_template="fullstack")
        self.mgr.generate_milestone_review(milestone_week=2)

        ret = run_pilot_cli(["schedule", "--root", str(self.project_root)])
        self.assertEqual(ret, 0)

        ret = run_pilot_cli(["schedule", "--root", str(self.project_root), "--json"])
        self.assertEqual(ret, 0)

        ret = run_pilot_cli(["list-milestones", "--root", str(self.project_root)])
        self.assertEqual(ret, 0)

        ret = run_pilot_cli(["list-milestones", "--root", str(self.project_root), "--json"])
        self.assertEqual(ret, 0)

        kit_out = self.project_root / "cli-kit"
        ret = run_pilot_cli(["kit", "--output", str(kit_out), "--template", "fullstack", "--root", str(self.project_root)])
        self.assertEqual(ret, 0)
        self.assertTrue((kit_out / "PILOT_AGREEMENT.md").is_file())


if __name__ == "__main__":
    unittest.main()
