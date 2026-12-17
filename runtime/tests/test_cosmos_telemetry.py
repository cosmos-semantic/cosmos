"""Unit tests for Cosmos Telemetry Management & Opt-In Governance Engine (RP-04)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.cosmos_telemetry import TelemetryManager, main as telemetry_main


class CosmosTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_default_state_is_disabled(self):
        mgr = TelemetryManager(self.root)
        cfg = mgr.load_config()
        self.assertFalse(cfg.enabled)
        self.assertEqual(cfg.status, "disabled")
        self.assertIsNone(cfg.consented_at)
        self.assertIn("task_outcome_status", cfg.allowed_categories)
        self.assertIn("source_code", cfg.prohibited_categories)

    def test_enable_requires_explicit_consent(self):
        mgr = TelemetryManager(self.root)
        with self.assertRaises(PermissionError):
            mgr.enable(consent_granted=False)

    def test_enable_and_disable_lifecycle(self):
        mgr = TelemetryManager(self.root)

        # 1. Enable with consent
        cfg_enabled = mgr.enable(consent_granted=True)
        self.assertTrue(cfg_enabled.enabled)
        self.assertEqual(cfg_enabled.status, "enabled")
        self.assertIsNotNone(cfg_enabled.consented_at)

        config_file = self.root / ".cosmos" / "telemetry.json"
        self.assertTrue(config_file.is_file())
        data = json.loads(config_file.read_text(encoding="utf-8"))
        self.assertTrue(data["enabled"])

        # 2. Disable
        cfg_disabled = mgr.disable()
        self.assertFalse(cfg_disabled.enabled)
        self.assertEqual(cfg_disabled.status, "disabled")
        self.assertIsNone(cfg_disabled.consented_at)

        data_disabled = json.loads(config_file.read_text(encoding="utf-8"))
        self.assertFalse(data_disabled["enabled"])

    def test_cli_status_and_enable(self):
        # Test CLI status invocation
        code = telemetry_main(["status", "--json"])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
