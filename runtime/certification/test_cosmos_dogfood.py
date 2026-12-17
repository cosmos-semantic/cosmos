"""Regression tests for the P7.02 dogfood sustained-operation proof."""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import unittest
from pathlib import Path

from tools.reference_dogfood_runner import (
    APPROVED_RUN_COUNT,
    HARD_ZERO_KEYS,
    SELF_HOSTING_HARD_ZERO_KEYS,
    WORKLOAD_CLASSES,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

# W1a.10: run_dogfood() is not deadlocked, it is expensive. Each of the
# APPROVED_RUN_COUNT runs executes the full empirical baseline
# (tools/reference_dogfood_runner.py:80 -> tools/reference_cosmos15_empirical.py:26-27,
# cross-environment audit + Phase 9 closeout), measured at ~85-140 s per run on
# Windows. The cost is dominated by jsonschema graph validation
# (tools/reference_repository_projection.py:627 validate_projection) and ~120
# git subprocesses per run (every site bounded since W1.02: 60s per call —
# tools/reference_self_hosting_environment.py _git,
# tools/reference_repository_projection.py _run_git). In-process, a stuck
# git call could still stall the whole suite for a minute per call, so the proof runs in a child
# process with a hard wall-clock budget: a stall becomes a test failure.
DOGFOOD_TIMEOUT_SECONDS = int(os.environ.get("COSMOS_DOGFOOD_TIMEOUT_SECONDS", "1500"))
_RESULT_MARKER = "@@DOGFOOD-RESULT@@"
_CHILD_PROGRAM = (
    "import json, sys\n"
    "from tools.reference_dogfood_runner import run_dogfood\n"
    "result = run_dogfood(run_count=int(sys.argv[1]))\n"
    f"sys.stdout.write('\\n{_RESULT_MARKER}' + json.dumps(result))\n"
)


def _run_dogfood_with_budget(run_count: int) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(REPO_ROOT), env.get("PYTHONPATH", "")) if part
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-c", _CHILD_PROGRAM, str(run_count)],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=DOGFOOD_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        stderr = exc.stderr if isinstance(exc.stderr, str) else ""
        raise AssertionError(
            f"run_dogfood(run_count={run_count}) exceeded {DOGFOOD_TIMEOUT_SECONDS}s "
            f"(COSMOS_DOGFOOD_TIMEOUT_SECONDS); stderr tail:\n{stderr[-2000:]}"
        ) from None
    if completed.returncode != 0 or _RESULT_MARKER not in completed.stdout:
        raise AssertionError(
            f"dogfood child failed (exit {completed.returncode}):\n{completed.stderr[-4000:]}"
        )
    return json.loads(completed.stdout.rsplit(_RESULT_MARKER, 1)[1])


class DogfoodRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = _run_dogfood_with_budget(APPROVED_RUN_COUNT)

    def test_dogfood_passes(self):
        self.assertTrue(
            self.result["passed"],
            "Dogfood must pass: all hard-zero metrics must hold across all runs",
        )

    def test_approved_run_count_executed(self):
        self.assertEqual(self.result["actual_run_count"], APPROVED_RUN_COUNT)
        self.assertEqual(len(self.result["runs"]), APPROVED_RUN_COUNT)

    def test_workload_classes_assigned(self):
        for run in self.result["runs"]:
            self.assertIn(run["workload_class"], WORKLOAD_CLASSES)

    def test_every_run_passed_baseline(self):
        for run in self.result["runs"]:
            self.assertTrue(
                run["baseline_passed"],
                f"Run {run['run_index']} did not pass the empirical baseline",
            )

    def test_hard_zero_metrics_are_zero_in_every_run(self):
        for run in self.result["runs"]:
            self.assertTrue(
                run["all_hard_zero"],
                f"Run {run['run_index']} has non-zero hard-zero metrics",
            )

    def test_per_key_hard_zero_stability(self):
        per_key = self.result["aggregate"]["per_key_hard_zero_stable"]
        for key, stable in per_key.items():
            self.assertTrue(
                stable, f"Hard-zero metric '{key}' is not stable across all runs"
            )

    def test_cold_replacement_is_stable(self):
        self.assertTrue(self.result["aggregate"]["cold_replacement_stable"])
        for run in self.result["runs"]:
            self.assertEqual(run["mandatory_project_state_recall"], 1.0)
            self.assertTrue(run["actor_replacement_equivalent"])

    def test_runtime_signature_is_consistent(self):
        self.assertTrue(self.result["aggregate"]["runtime_signature_count_consistent"])
        signatures = {run["runtime_signature_count"] for run in self.result["runs"]}
        self.assertEqual(len(signatures), 1)

    def test_hard_zero_keys_are_present(self):
        for run in self.result["runs"]:
            hz = run["hard_zero_metrics"]
            for key in HARD_ZERO_KEYS:
                self.assertIn(key, hz, f"Missing hard-zero key: {key}")
            for key in SELF_HOSTING_HARD_ZERO_KEYS:
                self.assertIn(key, hz, f"Missing self-hosting hard-zero key: {key}")

    def test_evidence_digest_is_present(self):
        self.assertTrue(self.result.get("evidence_digest"))
        for run in self.result["runs"]:
            self.assertTrue(run.get("evidence_digest"))

    def test_external_projects_not_claimed(self):
        self.assertEqual(self.result["external_real_projects_tested"], 0)
        self.assertIn("not a claim of external production validation", self.result["interpretation"])

    def test_format_is_correct(self):
        self.assertEqual(self.result["format"], "cosmos.1.6.dogfood/1")


if __name__ == "__main__":
    unittest.main()
