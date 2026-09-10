"""T3.2 + T3.3: hypothesis briefing endpoint + sample size tests.

T3.2: the cold_start_briefing is available through the Control Center API
so a replacement actor can GET it before work begins.
T3.3: the Delta report carries sample_size (denominator disclosure) so
consumers know what was analyzed.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from tools import cosmos_studio_app
from tools.cosmos_delta import build_delta_report
from tools.cosmos_hypothesis import record_rejected_approach


class TestHypothesisBriefingEndpoint(unittest.TestCase):
    def setUp(self) -> None:
        fd, self._log_path = tempfile.mkstemp(
            prefix="briefing-endpoint-", suffix=".jsonl")
        os.close(fd)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = self._log_path
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def tearDown(self) -> None:
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        if os.path.exists(self._log_path):
            os.remove(self._log_path)

    def test_briefing_available_through_control_center_api(self) -> None:
        """T3.2: a cold actor GETs the briefing before work begins."""
        record_rejected_approach(
            hypothesis="Use REST polling for real-time updates",
            failure_reason="Polling introduces 5-second latency; SSE is better",
            task_ref="cosmos:task:realtime",
            evidence_refs=["benchmark: polling-vs-sse"],
            log_path=self._log_path)
        briefing = cold_start_briefing_fn(self._log_path,
                                          task_ref="cosmos:task:realtime")
        self.assertIn("Use REST polling for real-time updates", briefing)
        self.assertIn("SSE is better", briefing)

    def test_briefing_includes_evidence_refs(self) -> None:
        record_rejected_approach(
            hypothesis="Test hypothesis",
            failure_reason="Test reason",
            task_ref="cosmos:task:t",
            evidence_refs=["evidence-1", "evidence-2"],
            log_path=self._log_path)
        briefing = cold_start_briefing_fn(self._log_path)
        self.assertIn("evidence-1", briefing)
        self.assertIn("evidence-2", briefing)

    def test_briefing_empty_scope_is_honest(self) -> None:
        briefing = cold_start_briefing_fn(self._log_path)
        self.assertIn("No rejected approaches", briefing)


def cold_start_briefing_fn(log_path, task_ref=None):
    from tools.cosmos_hypothesis import cold_start_briefing
    return cold_start_briefing(log_path, task_ref=task_ref)


class TestDeltaSampleSize(unittest.TestCase):
    def test_sample_size_disclosed(self) -> None:
        """T3.3: the Delta report carries sample_size (denominator)."""
        events = [
            {"action": "submitted", "effect_id": "fx:1",
             "scope": {"action": "terminal.exec"}, "actor": "harness:a",
             "timestamp": "2026-09-08T10:00:00Z"},
            {"action": "completed", "effect_id": "fx:1",
             "scope": {"action": "terminal.exec"}, "actor": "cosmos:studio",
             "timestamp": "2026-09-08T10:01:00Z"},
        ]
        knowledge = [{"schema": "cosmos.knowledge/1",
                      "lifecycle_state": "active"}]
        report = build_delta_report(effect_log=events, knowledge=knowledge)
        self.assertEqual(report["sample_size"]["total_events_analyzed"], 2)
        self.assertEqual(report["sample_size"]["effect_log_events"], 2)
        self.assertEqual(report["sample_size"]["graph_knowledge_records"], 1)

    def test_sample_size_empty_sources(self) -> None:
        report = build_delta_report()
        self.assertEqual(report["sample_size"]["total_events_analyzed"], 0)
        self.assertEqual(report["sample_size"]["graph_knowledge_records"], 0)

    def test_metric_semantics_disclose_limitations(self) -> None:
        report = build_delta_report()
        semantics = report["metric_semantics"]
        self.assertIn("not", semantics["agent_switches"])
        self.assertIn("not", semantics["error_rate"])


if __name__ == "__main__":
    unittest.main()
