from __future__ import annotations

import unittest

from tools.siem_integration_harness import (
    MockSiemReceiver,
    SiemIntegrationHarness,
)


class SiemIntegrationHarnessTests(unittest.TestCase):
    def setUp(self):
        self.receiver = MockSiemReceiver(port=0)
        self.receiver.start()
        self.endpoint = f"http://127.0.0.1:{self.receiver.port}/ingest"
        self.harness = SiemIntegrationHarness(self.endpoint)

    def tearDown(self):
        self.receiver.stop()

    def test_real_acknowledgement(self):
        res = self.harness.run_acknowledgement_test()
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "ACKNOWLEDGED")
        self.assertEqual(len(self.receiver.received_batches), 1)
        self.assertEqual(len(self.receiver.received_events), 1)

    def test_outage_and_retry_reconciliation(self):
        res = self.harness.run_outage_and_retry_test(self.receiver)
        self.assertTrue(res.passed)
        self.assertEqual(res.status, "RECONCILED")

    def test_run_all(self):
        report = self.harness.run_all(self.receiver)
        self.assertTrue(report.all_passed)
        self.assertEqual(report.passed_tests, 2)
        self.assertEqual(report.failed_tests, 0)


if __name__ == "__main__":
    unittest.main()
