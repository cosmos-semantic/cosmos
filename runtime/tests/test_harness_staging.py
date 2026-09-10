"""Unit tests for Cosmos Workbench Harness Staging Buffer (AC-021)."""

import unittest
from tools.harness_staging_sync import (
    audit_overlays,
    fetch_upstream_simulation,
    get_staging_status,
    promote_staging_to_studio,
)


class TestHarnessStaging(unittest.TestCase):
    def test_staging_status(self):
        st = get_staging_status()
        self.assertIn("staging_dir", st)
        self.assertIn("production_studio_dir", st)
        self.assertTrue(st["is_quarantined"])

    def test_fetch_upstream(self):
        res = fetch_upstream_simulation("v2.4.0-deepseek-harness")
        self.assertEqual(res["upstream_version"], "v2.4.0-deepseek-harness")
        self.assertEqual(res["staging_status"], "buffered")

    def test_audit_and_promotion(self):
        audit = audit_overlays()
        self.assertIn("audit_passed", audit)
        self.assertTrue(audit["checks"]["modality_guard_present"])
        self.assertTrue(audit["checks"]["byom_router_present"])

        promo = promote_staging_to_studio()
        self.assertTrue(promo["promoted"])
        self.assertIn("promoted_at", promo)


if __name__ == "__main__":
    unittest.main()
