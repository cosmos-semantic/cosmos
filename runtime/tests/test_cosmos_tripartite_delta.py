"""Tests for Tripartite Attribution and Comparative Switching Delta."""

from __future__ import annotations

import json
import unittest
from tools.cosmos_delta import (
    build_delta_report,
    compute_attribution_coefficients,
    compute_tripartite_delta,
    export_audit_receipt,
    render_delta_report,
)


class TripartiteAttributionTests(unittest.TestCase):
    def test_build_delta_report_contains_tripartite_attribution(self):
        effect_log = [
            {
                "event_id": "eff:1",
                "action": "denied",
                "timestamp": "2026-09-09T20:00:00Z",
                "actor": "harness:cline",
                "scope": {"model": "anthropic/claude-3.7-sonnet", "harness": "cline"},
            },
            {
                "event_id": "eff:2",
                "action": "completed",
                "timestamp": "2026-09-09T20:01:00Z",
                "actor": "harness:cline",
                "scope": {"model": "anthropic/claude-3.7-sonnet", "harness": "cline"},
            },
            {
                "event_id": "eff:3",
                "action": "chat.dispatch",
                "timestamp": "2026-09-09T20:02:00Z",
                "actor": "harness:cline",
                "scope": {"model": "anthropic/claude-3.7-sonnet", "harness": "cline"},
            },
        ]
        knowledge = [
            {"id": "k:1", "lifecycle_state": "active"},
            {"id": "k:2", "lifecycle_state": "stale"},
        ]

        report = build_delta_report(effect_log=effect_log, knowledge=knowledge)
        self.assertIn("tripartite_attribution", report)
        tripartite = report["tripartite_attribution"]

        # Environment
        self.assertEqual(tripartite["environment"]["entity"], "Cosmos Platform")
        self.assertEqual(tripartite["environment"]["interventions"]["effects_denied"], 1)
        self.assertEqual(tripartite["environment"]["interventions"]["stale_knowledge_isolated"], 1)

        # Harness
        self.assertIn("cline", tripartite["harness"]["active_harnesses"])
        self.assertEqual(tripartite["harness"]["total_harness_events"], 3)

        # Model
        self.assertIn("anthropic/claude-3.7-sonnet", tripartite["model"]["active_models"])
        self.assertEqual(tripartite["model"]["total_dispatches"], 1)

        # Human rendering
        rendered = render_delta_report(report)
        self.assertIn("tripartite attribution:", rendered)
        self.assertIn("environment (Cosmos): 1 rogue effects denied | 1 stale facts isolated", rendered)
        self.assertIn("cline", rendered)
        self.assertIn("anthropic/claude-3.7-sonnet", rendered)

    def test_compute_tripartite_delta_model_switch(self):
        report_a = {
            "tripartite_attribution": {
                "environment": {"interventions": {"effects_denied": 1}},
                "harness": {"active_harnesses": {"cline": 5}, "total_harness_events": 5},
                "model": {"active_models": {"anthropic/claude-3.7-sonnet": 4}, "total_dispatches": 4},
            }
        }
        report_b = {
            "tripartite_attribution": {
                "environment": {"interventions": {"effects_denied": 3}},
                "harness": {"active_harnesses": {"cline": 6}, "total_harness_events": 6},
                "model": {"active_models": {"google/gemini-3.8": 5}, "total_dispatches": 5},
            }
        }

        delta = compute_tripartite_delta(report_a, report_b)
        self.assertEqual(delta["switch_type"], "model_switch")
        self.assertEqual(delta["constant_measuring_plane"], "Cosmos Platform")
        self.assertEqual(delta["delta"]["effects_denied_diff"], 2)
        self.assertEqual(delta["delta"]["dispatches_diff"], 1)

    def test_compute_tripartite_delta_harness_switch(self):
        report_a = {
            "tripartite_attribution": {
                "environment": {"interventions": {"effects_denied": 2}},
                "harness": {"active_harnesses": {"cursor": 10}, "total_harness_events": 10},
                "model": {"active_models": {"google/gemini-3.8": 8}, "total_dispatches": 8},
            }
        }
        report_b = {
            "tripartite_attribution": {
                "environment": {"interventions": {"effects_denied": 1}},
                "harness": {"active_harnesses": {"cline": 8}, "total_harness_events": 8},
                "model": {"active_models": {"google/gemini-3.8": 8}, "total_dispatches": 8},
            }
        }

        delta = compute_tripartite_delta(report_a, report_b)
        self.assertEqual(delta["switch_type"], "harness_switch")
        self.assertEqual(delta["constant_measuring_plane"], "Cosmos Platform")
        self.assertEqual(delta["delta"]["effects_denied_diff"], -1)
        self.assertEqual(delta["delta"]["dispatches_diff"], 0)

    def test_attribution_coefficients_and_export(self):
        import tempfile
        from pathlib import Path

        report = {
            "tripartite_attribution": {
                "environment": {
                    "interventions": {
                        "effects_denied": 5,
                        "stale_knowledge_isolated": 2,
                        "claims_invalidated": 1,
                        "hypotheses_rejected": 2,
                    }
                },
                "harness": {"total_harness_events": 20},
                "model": {"total_dispatches": 10},
            }
        }
        coeff = compute_attribution_coefficients(report, alpha=0.4, beta=0.3, gamma=0.3)
        self.assertGreater(coeff["score"], 0)
        self.assertEqual(coeff["raw_counts"]["environment_interventions"], 10)
        self.assertEqual(coeff["raw_counts"]["harness_events"], 20)
        self.assertEqual(coeff["raw_counts"]["model_dispatches"], 10)

        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "audit-receipt.json"
            exported = export_audit_receipt(report, out_file)
            self.assertTrue(exported.is_file())
            loaded = json.loads(exported.read_text(encoding="utf-8"))
            self.assertIn("attribution_coefficients", loaded)
            self.assertEqual(loaded["attribution_coefficients"]["score"], coeff["score"])

    def test_attribution_coefficients_handles_zero_activity(self):
        report = {"tripartite_attribution": {}}
        coeff = compute_attribution_coefficients(report)
        self.assertEqual(coeff["score"], 0.0)
        self.assertEqual(coeff["shares"], {"environment": 0.0, "harness": 0.0, "model": 0.0})


if __name__ == "__main__":
    unittest.main()
