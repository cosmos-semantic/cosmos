"""Unit tests for Cosmos Telemetry Event Bus & File Logging Subscriber (OBS-3.1)."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from runtime.cosmos_runtime.telemetry import bus as bus_module
from runtime.cosmos_runtime.telemetry.bus import (
    FileLogSubscriber,
    TelemetryBus,
    get_telemetry_bus,
    reset_telemetry_bus,
)
from runtime.cosmos_runtime.telemetry.events import (
    TripartiteComponent,
    TripartiteEvent,
)


class TestSubscriber:
    def __init__(self):
        self.received = []

    def on_event(self, event: TripartiteEvent) -> None:
        self.received.append(event)


class CosmosTelemetryBusTests(unittest.TestCase):
    def tearDown(self):
        reset_telemetry_bus()

    def test_bus_pub_sub_lifecycle(self):
        bus = TelemetryBus(max_buffer_size=100)
        sub = TestSubscriber()
        bus.subscribe(sub)

        event = bus.emit(
            component=TripartiteComponent.COSMOS,
            category="lifecycle",
            action="world.bound",
            payload={"world": "cosmos:phase8"},
        )

        self.assertEqual(len(sub.received), 1)
        self.assertEqual(sub.received[0].event_id, event.event_id)
        self.assertEqual(bus.get_recent(10)[0].event_id, event.event_id)

        bus.unsubscribe(sub)
        bus.emit(
            component=TripartiteComponent.MODEL,
            category="generation",
            action="tokens.completed",
        )
        self.assertEqual(len(sub.received), 1)  # No new events after unsubscribe
        self.assertEqual(len(bus.get_recent(10)), 2)

    def test_concurrent_event_emission(self):
        bus = TelemetryBus(max_buffer_size=2000)
        sub = TestSubscriber()
        bus.subscribe(sub)

        num_threads = 10
        events_per_thread = 100

        def worker(thread_idx: int):
            for i in range(events_per_thread):
                bus.emit(
                    component=TripartiteComponent.HARNESS,
                    category="concurrency",
                    action=f"thread.{thread_idx}.action",
                    payload={"index": i},
                )

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        expected_total = num_threads * events_per_thread
        self.assertEqual(len(sub.received), expected_total)
        self.assertEqual(len(bus.get_recent(2000)), expected_total)

    def test_file_log_subscriber_scrubs_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            log_file = tmp_path / "effect-log.jsonl"
            sub = FileLogSubscriber(log_path=log_file)

            bus = TelemetryBus()
            bus.subscribe(sub)

            bus.emit(
                component=TripartiteComponent.HARNESS,
                category="tool",
                action="tool.execute",
                payload={
                    "tool": "terminal",
                    "command": "export KEY=sk-proj-123456789012345678901234567890",
                },
            )

            self.assertTrue(log_file.is_file())
            content = log_file.read_text(encoding="utf-8").strip()
            self.assertTrue(content)
            record = json.loads(content)
            self.assertEqual(record["action"], "tool.execute")
            self.assertNotIn("sk-proj-", record["payload"]["command"])
            self.assertIn("[REDACTED_OPENAI_KEY]", record["payload"]["command"])

    def test_global_telemetry_bus_singleton(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bus1 = get_telemetry_bus(project_root=tmp_path)
            bus2 = get_telemetry_bus()
            self.assertIs(bus1, bus2)

            bus1.emit(
                component=TripartiteComponent.COSMOS,
                category="audit",
                action="checkpoint.verified",
            )
            recent = bus2.get_recent(5)
            self.assertEqual(len(recent), 1)
            self.assertEqual(recent[0].action, "checkpoint.verified")

    def test_default_sink_is_not_the_studio_effect_ledger(self):
        # Reconciliation fix (PR #261 snapshot triage, 2026-09-18): the
        # original snapshot defaulted get_telemetry_bus()'s FileLogSubscriber
        # to .cosmos/studio/effect-log.jsonl -- main's own actively-used,
        # hash-chained effect ledger (tools/cosmos_effect_log.py; extracted
        # from the retired Studio host by X-170), with a
        # structurally different event schema. Writing telemetry there would
        # interleave incompatible records into a file
        # tools/cosmos_effect_log.py.verify_effect_log() hash-chains and
        # several other tools (cosmos_delta.py, cosmos_lineage.py, ...)
        # depend on. Reset the module singleton directly so this test is not
        # order-dependent on whichever earlier test first called
        # get_telemetry_bus() and bound it to a different tmp root.
        bus_module._GLOBAL_BUS = None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                bus = get_telemetry_bus(project_root=tmp_path)
                file_subscribers = [s for s in bus._subscribers if isinstance(s, FileLogSubscriber)]
                self.assertEqual(len(file_subscribers), 1)
                sink_path = file_subscribers[0].path
                self.assertEqual(sink_path, (tmp_path / ".cosmos" / "telemetry" / "events.jsonl").resolve())
                self.assertNotEqual(sink_path, (tmp_path / ".cosmos" / "studio" / "effect-log.jsonl").resolve())
        finally:
            bus_module._GLOBAL_BUS = None


if __name__ == "__main__":
    unittest.main()
