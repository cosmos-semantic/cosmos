"""Track 3: Multi-Harness Simulated Stress Runs and Diagnostic Triage Tests.

Verifies:
1. Multi-harness continuous turn stress across 5 distinct agent harnesses with
   epistemic hypothesis memory retention and cold-start recall isolation.
2. Privacy-scrubbed diagnostic bundle triage and subatomic remediation convergence
   loop (3-attempt cap with owner escalation and hypothesis memory recording).
3. Rapid claim lineage invalidation and blast-radius projection across tasks.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_studio_app
from tools.cosmos_feedback import FeedbackManager, scrub_text
from tools.cosmos_hypothesis import cold_start_briefing, record_rejected_approach
from tools.cosmos_lineage import impact_of_invalidation, invalidate_claim, record_claim, record_decision
from tools.cosmos_remediation import RemediationOrchestrator


class TestMultiHarnessStress(unittest.TestCase):
    """Stress testing multi-harness switching, triage, and continuous resilience."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-stress-")
        self.root = Path(self.temp_dir.name)
        self.effect_log = self.root / ".cosmos" / "studio" / "effect-log.jsonl"
        self.effect_log.parent.mkdir(parents=True, exist_ok=True)
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(self.effect_log)
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def tearDown(self) -> None:
        cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        self.temp_dir.cleanup()

    def test_multi_harness_agent_swapping_stress(self) -> None:
        """Simulates 5 distinct harnesses executing 25 rapid interleaved turns across 3 tasks."""
        harnesses = [
            "harness:claude-code",
            "harness:codex",
            "harness:cline",
            "harness:opencode",
            "harness:local-ollama",
        ]
        tasks = ["task:alpha", "task:beta", "task:gamma"]

        # Run 25 rapid interleaved turns
        for i in range(25):
            harness = harnesses[i % len(harnesses)]
            task = tasks[i % len(tasks)]
            hypothesis = f"approach-variant-{i}"
            reason = f"Simulation failure turn {i} under {harness}"

            record_rejected_approach(
                hypothesis=hypothesis,
                failure_reason=reason,
                evidence_refs=[f"evidence:turn-{i}"],
                task_ref=task,
                actor=harness,
                log_path=self.effect_log,
            )

        # Verify task-scoped cold-start briefings
        for task in tasks:
            briefing = cold_start_briefing(self.effect_log, task_ref=task)
            self.assertIn("Rejected approaches on record", briefing)
            self.assertIn("approach-variant", briefing)

        # Briefing for an unused task must indicate no approaches on record
        empty_briefing = cold_start_briefing(self.effect_log, task_ref="task:nonexistent")
        self.assertEqual(empty_briefing, "No rejected approaches on record for this scope.")
    def test_diagnostic_bundle_scrubbing_and_triage(self) -> None:
        """Verifies deterministic secret and path scrubbing in diagnostic reporting."""
        raw_text = (
            "Agent encountered failure connecting to OpenAI with sk-proj1234567890123456789012 "
            "and GitHub token ghp_abcdefghijklmnopqrstuvwxyz123456. "
            "File path was C:\\Users\\Harvey\\Cosmos\\secret.py and /home/alice/project.ts."
        )
        scrubbed = scrub_text(raw_text)

        self.assertNotIn("sk-proj", scrubbed)
        self.assertNotIn("ghp_", scrubbed)
        self.assertNotIn("Harvey", scrubbed)
        self.assertNotIn("alice", scrubbed)
        self.assertIn("[REDACTED_SECRET]", scrubbed)
        self.assertIn("<USER_HOME>", scrubbed)

        mgr = FeedbackManager(project_root=self.root)
        report = mgr.record_feedback(
            title="Multi-harness auth failure",
            description=raw_text,
            category="bug",
            severity="high",
            consent=True,
        )
        self.assertTrue(report.consent_granted)
        self.assertNotIn("sk-proj", report.description)
        self.assertNotIn("Harvey", report.description)

        pending = mgr.list_pending_fixtures()
        self.assertGreaterEqual(len(pending), 1)

    def test_remediation_convergence_guardrail_3_attempt_cap(self) -> None:
        """Verifies 3-attempt convergence cap and owner escalation upon 4th attempt."""
        remed_log = self.root / ".cosmos" / "remediations" / "log.jsonl"
        orchestrator = RemediationOrchestrator(log_path=remed_log, repo_root=self.root)
        comp = "cosmos:component:core-runtime"

        for i in range(1, 4):
            packet = orchestrator.create_remediation_packet(
                component_ref=comp,
                finding_summary=f"AST syntax drift in core attempt {i}",
                target_files=["runtime/core.py"],
                verification_gate="pytest",
            )
            self.assertEqual(packet.attempt_number, i)
            self.assertEqual(packet.status, "PENDING")

        p4 = orchestrator.create_remediation_packet(
            component_ref=comp,
            finding_summary="AST syntax drift in core non-converging retry",
            target_files=["runtime/core.py"],
            verification_gate="pytest",
        )
        self.assertEqual(p4.attempt_number, 4)
        self.assertEqual(p4.status, "ESCALATED")

        briefing = cold_start_briefing(self.effect_log, task_ref=f"remediation:{comp}")
        self.assertIn("Rejected approaches on record", briefing)
        self.assertIn("Failed to converge", briefing)

    def test_rapid_claim_invalidation_blast_radius(self) -> None:
        """Verifies claim invalidation projection fans out only to affected decisions."""
        task_a = "task:checkout-v1"
        task_b = "task:inventory-v2"

        c1 = record_claim(
            claim="Redis cache latency is sub-1ms under load",
            claim_type="performance_claim",
            evidence_sources=[{"grade": "B", "ref": "benchmark.log"}],
            task_ref=task_a,
            log_path=self.effect_log,
        )
        c2 = record_claim(
            claim="Database schema migration 004 is applied",
            claim_type="provider_api_behavior",
            evidence_sources=[{"grade": "A", "ref": "migration.sql"}],
            task_ref=task_b,
            log_path=self.effect_log,
        )

        d1 = record_decision(
            decision="Route read traffic through Redis cache",
            claim_refs=[c1["effect_id"]],
            task_ref=task_a,
            log_path=self.effect_log,
        )
        d2 = record_decision(
            decision="Deploy updated queries requiring migration 004",
            claim_refs=[c2["effect_id"]],
            task_ref=task_b,
            log_path=self.effect_log,
        )

        invalidate_claim(
            claim_ref=c1["effect_id"],
            reason="P99 cache latency exceeded 15ms in test",
            log_path=self.effect_log,
        )

        impact = impact_of_invalidation(c1["effect_id"], log_path=self.effect_log)
        self.assertEqual(impact["claim_ref"], c1["effect_id"])
        self.assertTrue(impact["invalidated"])
        self.assertEqual(impact["invalidation_reason"], "P99 cache latency exceeded 15ms in test")
        self.assertEqual(len(impact["affected_decisions"]), 1)
        self.assertEqual(impact["affected_decisions"][0]["decision"], "Route read traffic through Redis cache")
        self.assertEqual(impact["affected_tasks"], [task_a])
        self.assertNotIn(task_b, impact["affected_tasks"])


if __name__ == "__main__":
    unittest.main()

