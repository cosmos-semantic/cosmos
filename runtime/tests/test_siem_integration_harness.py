from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from tools.siem_integration_harness import (
    MockSiemReceiver,
    SiemIntegrationHarness,
    build_not_connected_report,
    main,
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

    def test_run_all_is_labeled_mock_not_product_live(self):
        # LC1.19: a mock-driven run must never be presentable as live proof.
        report = self.harness.run_all(self.receiver)
        self.assertEqual(report.metadata["sink_state"], "MOCK")

    def test_endpoint_resolution_explicit_then_env(self):
        with mock.patch.dict(os.environ, {"COSMOS_SIEM_ENDPOINT": " http://env.example/ingest "}):
            self.assertEqual(SiemIntegrationHarness.resolve_endpoint(None), "http://env.example/ingest")
            self.assertEqual(SiemIntegrationHarness.resolve_endpoint("http://explicit.example/ingest"),
                             "http://explicit.example/ingest")
        with mock.patch.dict(os.environ, {"COSMOS_SIEM_ENDPOINT": ""}):
            self.assertIsNone(SiemIntegrationHarness.resolve_endpoint(None))


class SiemProductModeTests(unittest.TestCase):
    """LC1.19: product mode emits to the real sink contract or reports
    NOT_CONNECTED - never a mock pass dressed up as live."""

    def test_without_real_sink_main_reports_not_connected_and_fails(self):
        with mock.patch.dict(os.environ, {"COSMOS_SIEM_ENDPOINT": ""}):
            out = io.StringIO()
            with redirect_stdout(out):
                code = main([])
        self.assertEqual(code, 1)
        self.assertIn("NOT_CONNECTED", out.getvalue())
        self.assertIn("All passed: False", out.getvalue())
        self.assertNotIn("All passed: True", out.getvalue())

    def test_not_connected_report_shape(self):
        report = build_not_connected_report()
        self.assertFalse(report.all_passed)
        self.assertEqual(report.metadata["sink_state"], "NOT_CONNECTED")
        self.assertEqual(report.results[0].status, "NOT_CONNECTED")
        self.assertFalse(report.results[0].passed)

    def test_with_real_endpoint_main_emits_for_real(self):
        receiver = MockSiemReceiver(port=0)
        receiver.start()
        self.addCleanup(receiver.stop)
        endpoint = f"http://127.0.0.1:{receiver.port}/ingest"
        with mock.patch.dict(os.environ, {"COSMOS_SIEM_ENDPOINT": ""}):
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["--endpoint", endpoint])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("Sink state: CONNECTED", out.getvalue())
        self.assertIn("ACKNOWLEDGED", out.getvalue())
        # The emit really crossed the wire to the configured endpoint.
        self.assertEqual(len(receiver.received_batches), 1)
        self.assertEqual(len(receiver.received_events), 1)


if __name__ == "__main__":
    unittest.main()
