from __future__ import annotations

import unittest
from pathlib import Path

from tools.verify_cosmos15_baseline import FREEZE_COMMIT, verify


class Cosmos15BaselineTests(unittest.TestCase):
    def test_baseline_verifier_reports_frozen_core_drift(self):
        # Drift reporter, not an absolute freeze assertion (docs/VERSIONING.md):
        # once a later version intentionally changes frozen paths, the 1.5
        # regression authority is the immutable cosmos-v1.5.0 release archive,
        # and the live-tree check must not fail expected later-version
        # evolution. The verifier must still run and enumerate any drift.
        result = verify()
        self.assertEqual(result["freeze_commit"], FREEZE_COMMIT)
        self.assertEqual(sorted(result["changed_frozen_paths"]), result["changed_frozen_paths"])
        self.assertIsInstance(result["frozen_core_intact"], bool)

    def test_certification_and_version_policy_exist(self):
        root = Path(__file__).resolve().parents[2]
        self.assertTrue((root / "docs/VERSIONING.md").is_file())
        self.assertTrue((root / "docs/versions/COSMOS-1.5.md").is_file())
        self.assertTrue(
            (root / "docs/verification/COSMOS-1.5-BASELINE-CERTIFICATION.md").is_file()
        )


if __name__ == "__main__":
    unittest.main()
