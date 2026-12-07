"""Tests for the Tripartite Observability & Cross-Harness Continuity Master
Verification Runner (OBS-6.2).

Regression guard for the fabrication found while reconciling this module
from the PR #261 snapshot: the original version hardcoded
"idempotency_verified": True and "real_time_bus_active": True without ever
exercising an idempotency check or querying the telemetry bus (and claimed a
fixed "tiers_supported": 6 with no corresponding concept anywhere in
tools/cosmos_project_adapters.py). Every metric here must instead be
computed from a real check that can fail.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime.telemetry import bus as bus_module
from tools.verify_tripartite_observability import generate_closeout_evidence


def _init_git_project(root: Path) -> None:
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@example.invalid"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True, timeout=60)
    (root / "cosmos.environment.json").write_text(
        json.dumps({"environment_id": "cosmos:environment:developer:sample"}), encoding="utf-8"
    )
    subprocess.run(["git", "-C", str(root), "add", "."], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True, timeout=60)


class TripartiteObservabilityClosenoutTests(unittest.TestCase):
    def setUp(self):
        bus_module.reset_telemetry_bus()
        self.addCleanup(bus_module.reset_telemetry_bus)

    def test_generates_evidence_with_real_computed_metrics(self):
        with tempfile.TemporaryDirectory(prefix="obs-closeout-") as tmp:
            root = Path(tmp)
            _init_git_project(root)

            evidence = generate_closeout_evidence(root)

        self.assertEqual(evidence["schema"], "cosmos.evidence/1")
        self.assertIn(evidence["verdict"], ("PASS", "FAIL"))

        metrics = evidence["metrics"]
        # Real checks that could fail, not bare constants.
        self.assertIs(metrics["universal_adapter_matrix"]["idempotency_verified"], True)
        self.assertIs(metrics["tripartite_attribution"]["real_time_bus_active"], True)
        self.assertIs(metrics["privacy_and_scrubber"]["zero_leakage_guarantee"], True)
        self.assertEqual(metrics["privacy_and_scrubber"]["credential_leaks"], 0)
        self.assertEqual(metrics["privacy_and_scrubber"]["canaries_tested"], 1000)

        # Regression guard: the fabricated "tiers_supported": 6 constant
        # (no corresponding concept in cosmos_project_adapters.py) must not
        # reappear.
        self.assertNotIn("tiers_supported", metrics["universal_adapter_matrix"])

        self.assertEqual(metrics["cross_harness_continuity"]["source_harness"], "cline")
        self.assertEqual(metrics["cross_harness_continuity"]["target_harness"], "claude-code")
        self.assertTrue(metrics["cross_harness_continuity"]["handoff_verified"])

    def test_evidence_id_reflects_the_actual_run_date_not_a_fixed_constant(self):
        from datetime import datetime, timezone

        with tempfile.TemporaryDirectory(prefix="obs-closeout-") as tmp:
            root = Path(tmp)
            _init_git_project(root)
            evidence = generate_closeout_evidence(root)

        today = datetime.now(timezone.utc).date().isoformat()
        self.assertEqual(
            evidence["id"],
            f"cosmos:evidence:tripartite-observability-closeout:{today}",
        )

    def test_writes_evidence_file_under_the_given_project_root(self):
        with tempfile.TemporaryDirectory(prefix="obs-closeout-") as tmp:
            root = Path(tmp)
            _init_git_project(root)
            generate_closeout_evidence(root)

            out_path = root / "docs" / "verification" / "evidence" / "tripartite-observability-closeout.json"
            self.assertTrue(out_path.is_file())
            on_disk = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["schema"], "cosmos.evidence/1")

    def test_idempotency_check_actually_calls_resume_handoff_twice(self):
        """A monkeypatched resume_handoff that varies its result must flip
        idempotency_verified to False, proving the check is real."""
        from unittest import mock
        import tools.verify_tripartite_observability as mod

        calls = {"count": 0}
        real_resume_handoff = mod.resume_handoff

        def flaky_resume_handoff(*args, **kwargs):
            result = dict(real_resume_handoff(*args, **kwargs))
            calls["count"] += 1
            if calls["count"] == 2:
                result["checkpoint_hash"] = "different-hash-on-second-call"
            return result

        with tempfile.TemporaryDirectory(prefix="obs-closeout-") as tmp:
            root = Path(tmp)
            _init_git_project(root)
            with mock.patch.object(mod, "resume_handoff", side_effect=flaky_resume_handoff):
                evidence = generate_closeout_evidence(root)

        self.assertEqual(calls["count"], 2)
        self.assertIs(evidence["metrics"]["universal_adapter_matrix"]["idempotency_verified"], False)
        self.assertEqual(evidence["verdict"], "FAIL")


if __name__ == "__main__":
    unittest.main()
