"""Unit tests for Cosmos Tripartite Telemetry Events & Correlation (OBS-2.1)."""
from __future__ import annotations

import asyncio
import unittest

from runtime.cosmos_runtime.telemetry.events import (
    CorrelationContext,
    TripartiteComponent,
    TripartiteEvent,
    bind_correlation,
    get_current_correlation,
)


class CosmosTripartiteEventsTests(unittest.TestCase):
    def test_tripartite_components_exist(self):
        self.assertEqual(TripartiteComponent.MODEL.value, "model")
        self.assertEqual(TripartiteComponent.HARNESS.value, "harness")
        self.assertEqual(TripartiteComponent.COSMOS.value, "cosmos")

    def test_correlation_context_serialization(self):
        ctx = CorrelationContext(
            session_id="session-123",
            task_ref="cosmos:task:abc",
            harness_id="cline",
            model_id="claude-3-7-sonnet",
            turn_index=2,
            parent_event_id="cosmos:event:parent",
            metadata={"source": "cli"},
        )
        data = ctx.to_dict()
        self.assertEqual(data["session_id"], "session-123")
        self.assertEqual(data["turn_index"], 2)

        restored = CorrelationContext.from_dict(data)
        self.assertEqual(restored.session_id, ctx.session_id)
        self.assertEqual(restored.turn_index, ctx.turn_index)
        self.assertEqual(restored.metadata, {"source": "cli"})

        advanced = restored.next_turn()
        self.assertEqual(advanced.turn_index, 3)

    def test_scoped_correlation_binding(self):
        with bind_correlation(session_id="sess-alpha", harness_id="cursor") as c1:
            self.assertEqual(get_current_correlation().session_id, "sess-alpha")
            self.assertEqual(get_current_correlation().harness_id, "cursor")

            with bind_correlation(turn_index=5, model_id="gpt-4o") as c2:
                current = get_current_correlation()
                self.assertEqual(current.session_id, "sess-alpha")
                self.assertEqual(current.harness_id, "cursor")
                self.assertEqual(current.turn_index, 5)
                self.assertEqual(current.model_id, "gpt-4o")

            # Out of inner scope: restored to outer
            restored = get_current_correlation()
            self.assertEqual(restored.session_id, "sess-alpha")
            self.assertEqual(restored.turn_index, 0)

    def test_async_correlation_propagation(self):
        async def worker(task_id: str, harness: str):
            with bind_correlation(session_id=f"sess-{task_id}", harness_id=harness):
                await asyncio.sleep(0.01)
                ctx = get_current_correlation()
                return ctx.session_id, ctx.harness_id

        async def run_workers():
            res1, res2 = await asyncio.gather(
                worker("A", "cline"),
                worker("B", "claude-code"),
            )
            return res1, res2

        res1, res2 = asyncio.run(run_workers())
        self.assertEqual(res1, ("sess-A", "cline"))
        self.assertEqual(res2, ("sess-B", "claude-code"))

    def test_tripartite_event_lifecycle(self):
        with bind_correlation(session_id="sess-xyz", harness_id="trae", turn_index=1):
            event = TripartiteEvent.create(
                component=TripartiteComponent.HARNESS,
                category="tool",
                action="tool.invoked",
                payload={"tool_name": "read_file", "path": "docs/STATUS.md"},
            )
            self.assertTrue(event.event_id.startswith("cosmos:"))
            self.assertEqual(event.component, TripartiteComponent.HARNESS)
            self.assertEqual(event.category, "tool")
            self.assertEqual(event.action, "tool.invoked")
            self.assertEqual(event.correlation["session_id"], "sess-xyz")
            self.assertEqual(event.correlation["harness_id"], "trae")
            self.assertEqual(event.correlation["turn_index"], 1)

            data = event.to_dict()
            restored = TripartiteEvent.from_dict(data)
            self.assertEqual(restored.event_id, event.event_id)
            self.assertEqual(restored.component, TripartiteComponent.HARNESS)
            self.assertEqual(restored.payload["tool_name"], "read_file")


if __name__ == "__main__":
    unittest.main()
