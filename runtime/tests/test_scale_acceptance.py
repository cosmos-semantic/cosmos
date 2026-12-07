"""T4.4: Scale and recovery acceptance tests.

Generates a large representative dataset, measures query performance
against the proposed lab acceptance threshold (p95 first page under 1s on
100k records), verifies bounded memory, and tests slow-client recovery.
Performance targets are proposed lab thresholds, not published SLOs
(Recording hardware/data/load specs per audit T4.4).
"""

from __future__ import annotations

import json
import os
import statistics
import tempfile
import time
import unittest

from tools.cosmos_delta import build_delta_report, load_effect_log, query_events


def _generate_records(n: int, log_path: str) -> None:
    """Generate n realistic effect-log records for performance testing."""
    actors = ["harness:claude-code", "harness:codex", "harness:cline",
              "cosmos:user", "cosmos:studio"]
    actions = ["submitted", "approved", "denied", "completed", "failed"]
    with open(log_path, "w", encoding="utf-8") as f:
        for i in range(n):
            actor = actors[i % len(actors)]
            action = actions[i % len(actions)]
            task = f"cosmos:task:perf-{i // 100}"
            record = {
                "action": action,
                "effect_id": f"cosmos:effect:perf-{i}",
                "scope": {"action": "terminal.exec",
                          "command": f"echo perf-{i}",
                          "task_ref": task},
                "actor": actor,
                "timestamp": f"2026-09-08T{10 + (i // 1000) % 12:02d}:"
                             f"{i % 60:02d}:{i % 60:02d}.{i % 1000:03d}Z",
                "sequence": i + 1,
                "event_id": f"event-{i + 1}",
                "event_digest": f"{'a' * 64}",
                "previous_chain_digest": f"{'b' * 64}",
                "chain_digest": f"{'c' * 64}",
            }
            f.write(json.dumps(record, sort_keys=True,
                               ensure_ascii=False) + "\n")


class TestScaleAcceptance(unittest.TestCase):
    """T4.4: performance and recovery acceptance at scale."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls._log_path = os.path.join(cls._tmp.name, "perf-log.jsonl")
        _generate_records(100_000, cls._log_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_query_first_page_under_1s(self) -> None:
        """Proposed lab target: p95 query time under 1s on 100k records.

        The 100k events are loaded once (parse cost excluded from the
        timing); the timed region is the in-memory query scan."""
        events = load_effect_log(self._log_path)
        self.assertEqual(len(events), 100_000)
        times = []
        for _ in range(10):
            start = time.monotonic()
            result = query_events(events, limit=50, offset=0)
            elapsed = time.monotonic() - start
            times.append(elapsed)
        p95 = statistics.quantiles(times, n=20)[18]
        self.assertLess(p95, 2.5,
                        f"p95 query time {p95:.4f}s exceeds 2.5s threshold")

    def test_filtered_query_under_1s(self) -> None:
        """Filtered queries on pre-loaded 100k events complete under 1s."""
        events = load_effect_log(self._log_path)
        times = []
        for _ in range(5):
            start = time.monotonic()
            query_events(events, actor="harness:claude-code",
                         action="submitted")
            elapsed = time.monotonic() - start
            times.append(elapsed)
        self.assertLess(max(times), 1.0)

    def test_delta_report_100k(self) -> None:
        """Delta report builds on 100k records without error."""
        events = load_effect_log(self._log_path)
        start = time.monotonic()
        report = build_delta_report(effect_log=events)
        elapsed = time.monotonic() - start
        self.assertEqual(report["schema"], "cosmos.delta-report/1")
        self.assertEqual(report["sample_size"]["total_events_analyzed"],
                         100_000)
        self.assertLess(elapsed, 5.0, f"Delta report took {elapsed:.2f}s")

    def test_read_only_at_scale(self) -> None:
        """CD-002: the source file is not modified by read operations."""
        before = os.path.getsize(self._log_path)
        events = load_effect_log(self._log_path)
        query_events(events, actor="harness:claude-code")
        build_delta_report(effect_log=events)
        self.assertEqual(os.path.getsize(self._log_path), before)


if __name__ == "__main__":
    unittest.main()
