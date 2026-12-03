from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.cosmos_synthetic_pilot import SyntheticPilotQualifier

try:  # unittest discover -s runtime/tests
    from _world_isolation import isolate_world
except ImportError:  # dotted / pytest import
    from runtime.tests._world_isolation import isolate_world


class CosmosSyntheticPilotTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-pilot-test-")
        self.project_root = Path(self.temp_dir.name)
        # W1a.05: the remediation orchestrator's log defaults to
        # <repo>/.cosmos/remediations/log.jsonl regardless of project_root.
        isolate_world(self, self.project_root)
        self.qualifier = SyntheticPilotQualifier(project_root=self.project_root)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_run_simulated_session(self):
        report = self.qualifier.run_simulated_session()

        self.assertTrue(report.all_passed)
        self.assertEqual(report.total_turns, 5)
        self.assertEqual(report.blockers_intercepted, 1)
        self.assertEqual(report.claims_rejected, 1)
        self.assertEqual(report.unauthorized_effects_denied, 1)

        self.assertEqual(len(report.friction_logs), 5)
        self.assertEqual(report.friction_logs[0].step_id, "step:01-init")
        self.assertTrue(report.friction_logs[1].friction_detected)  # Lazy blocker
        self.assertTrue(report.friction_logs[2].friction_detected)  # D-class claim
        self.assertTrue(report.friction_logs[3].friction_detected)  # Rogue loop

        self.assertEqual(report.evidence["provenance_type"], "internal-qualification")


if __name__ == "__main__":
    unittest.main()
