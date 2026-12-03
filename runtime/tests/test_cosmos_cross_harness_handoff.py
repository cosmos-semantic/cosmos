"""Unit tests for Cosmos Cross-Harness Continuation & Handoff Protocol (OBS-5)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime.continuity.handoff import (
    create_handoff,
    resume_handoff,
)
from runtime.cosmos_runtime.telemetry.bus import (
    get_telemetry_bus,
    reset_telemetry_bus,
)


class CosmosCrossHarnessHandoffTests(unittest.TestCase):
    def setUp(self):
        reset_telemetry_bus()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        reset_telemetry_bus()
        self.tmp.cleanup()

    def test_handoff_creation_and_resumption(self):
        bus = get_telemetry_bus(self.root)
        envelope = create_handoff(
            source_harness="cline",
            target_harness="claude-code",
            project_root=self.root,
            task_ref="cosmos:task:obs-5.1",
            task_objective="Implement cross-harness handoff protocol",
            subatomic_plan_ref="docs/plans/2026-09-13-TRIPARTITE-OBSERVABILITY-AND-HARNESS-SWITCHING-MASTER-PLAN.md",
            subatomic_step="OBS-5.1",
        )

        self.assertTrue(envelope.handoff_id.startswith("cosmos:"))
        self.assertEqual(envelope.source_harness, "cline")
        self.assertEqual(envelope.target_harness, "claude-code")
        self.assertTrue(len(envelope.checkpoint_hash) == 64)

        # Confirm receipt was saved to disk
        receipt_file = self.root / ".cosmos" / "handoffs" / f"{envelope.handoff_id.replace(':', '_')}.json"
        self.assertTrue(receipt_file.is_file())

        # Resume handoff in target harness
        receipt = resume_handoff(
            handoff_id=envelope.handoff_id,
            target_harness="claude-code",
            project_root=self.root,
        )

        self.assertTrue(receipt["resumed"])
        self.assertEqual(receipt["source_harness"], "cline")
        self.assertEqual(receipt["target_harness"], "claude-code")
        self.assertEqual(receipt["task_ref"], "cosmos:task:obs-5.1")
        self.assertEqual(receipt["checkpoint_hash"], envelope.checkpoint_hash)

        # Check telemetry event stream
        recent_events = bus.get_recent(10)
        actions = [e.action for e in recent_events]
        self.assertIn("handoff.prepared", actions)
        self.assertIn("harness.switched", actions)

    def test_tampered_receipt_fails_closed(self):
        envelope = create_handoff(
            source_harness="cursor",
            target_harness="cline",
            project_root=self.root,
            task_ref="cosmos:task:tamper-test",
        )

        receipt_file = self.root / ".cosmos" / "handoffs" / f"{envelope.handoff_id.replace(':', '_')}.json"
        data = json.loads(receipt_file.read_text(encoding="utf-8"))
        # Tamper with the task reference
        data["task_ref"] = "cosmos:task:malicious-injection"
        receipt_file.write_text(json.dumps(data), encoding="utf-8")

        with self.assertRaises(ValueError) as ctx:
            resume_handoff(envelope.handoff_id, "cline", self.root)
        self.assertIn("Checkpoint hash mismatch", str(ctx.exception))

    def test_missing_receipt_fails_closed(self):
        with self.assertRaises(FileNotFoundError):
            resume_handoff("cosmos:nonexistent-handoff", "cline", self.root)


if __name__ == "__main__":
    unittest.main()
