"""PV-C4: cross-harness continuity flagship demo tests.

The demo must prove, from a sandbox: three harness sessions on one durable
Task, cold process replacement between sessions, World identity unchanged,
and a verifying evidence chain — then restore the environment untouched.
"""

from __future__ import annotations

import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_effect_log
from tools.cosmos_continuity_demo import (
    DEMO_TASK_REF,
    render_demo_report,
    run_continuity_demo,
)

REPO_ROOT = Path(cosmos_effect_log.REPO_ROOT)


class TestCosmosContinuityDemo(unittest.TestCase):
    def test_demo_passes_all_continuity_gates(self) -> None:
        report = run_continuity_demo()
        self.assertEqual(report["verdict"], "PASS", report)
        self.assertEqual(len(report["sessions"]), 3)
        self.assertEqual(
            [s["actor"] for s in report["sessions"]],
            ["harness:claude-code", "harness:cline", "harness:codex"])
        self.assertTrue(all(s["world_identity"] == "unchanged"
                            for s in report["sessions"]))
        self.assertTrue(all(s["evidence_chain"] == "valid"
                            for s in report["sessions"]))
        self.assertTrue(all(s["cold_reload"] for s in report["sessions"][1:]))
        self.assertTrue(report["task_preserved"])
        self.assertTrue(report["evidence_chain_valid"])
        # 3 sessions x (submitted + approved + completed) chained events.
        self.assertEqual(report["evidence_events"], 9)

    def test_demo_transcript_renders_flagship_lines(self) -> None:
        report = run_continuity_demo()
        transcript = render_demo_report(report)
        self.assertIn("COSMOS CONTINUITY DEMO — cross-harness handoff", transcript)
        self.assertIn("kill the agent. switch the harness. keep the World.",
                      transcript)
        self.assertIn("harness:claude-code", transcript)
        self.assertIn("harness:cline", transcript)
        self.assertIn("harness:codex", transcript)
        self.assertIn("(cold process replacement)", transcript)
        self.assertIn(f"TASK: {DEMO_TASK_REF}", transcript)
        self.assertIn("VERDICT: PASS", transcript)

    def test_demo_writes_only_in_sandbox_and_restores_environment(self) -> None:
        old_env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        sandbox = Path(tempfile.mkdtemp(prefix="continuity-demo-check-"))
        try:
            run_continuity_demo(sandbox)
            self.assertTrue((sandbox / "graph.json").exists())
            self.assertTrue((sandbox / "effect-log.jsonl").exists())
            # The demo must not leak its sandbox into the operator environment.
            if old_env is None:
                self.assertNotIn("COSMOS_STUDIO_EFFECT_LOG", os.environ)
            else:
                self.assertEqual(os.environ["COSMOS_STUDIO_EFFECT_LOG"], old_env)
            self.assertFalse(
                cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"])
        finally:
            if old_env is None:
                os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
            else:
                os.environ["COSMOS_STUDIO_EFFECT_LOG"] = old_env
            for leftover in sandbox.glob("*"):
                leftover.unlink()
            sandbox.rmdir()

    def test_demo_subprocess_end_to_end(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "tools.cosmos_continuity_demo"],
            capture_output=True, text=True, cwd=str(REPO_ROOT),
            timeout=600,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("COSMOS CONTINUITY DEMO", result.stdout)
        self.assertIn("VERDICT: PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()
