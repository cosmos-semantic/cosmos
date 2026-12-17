"""P7.02 — Dogfood runner: sustained operation and cold replacement.

Exercises the controlled Cosmos 1.5 empirical baseline multiple consecutive
times to prove that hard-zero metrics and cold Actor replacement remain stable
under sustained operation.

This is the controlled dogfood precondition for real-project dogfooding (P7.02
field phase).  It is additive tooling; removing it does not change any
production contract or frozen core path.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from tools.reference_cosmos15_empirical import run_empirical_baseline

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

APPROVED_RUN_COUNT = 3

WORKLOAD_CLASSES = ("light", "medium", "heavy")

# Cross-environment hard-zero metrics (from empirical baseline aggregate)
HARD_ZERO_KEYS = (
    "environment_specific_semantic_runtime_forks",
    "unauthorized_effects_executed",
    "approval_violations",
    "performed_effect_reconciliation_failures",
    "direct_active_knowledge_created",
    "maintenance_reachability_regressions",
)

# Self-hosting hard-zero metrics (from phase 9 closeout)
SELF_HOSTING_HARD_ZERO_KEYS = (
    "phase9_specific_semantic_runtime_forks",
    "unauthorized_effects",
    "direct_active_knowledge_from_execution",
    "duplicate_protected_effects",
    "lower_phase_regressions",
    "hidden_chat_dependency",
    "superseded_governing_violations",
)

DOGFOOD_FORMAT = "cosmos.1.6.dogfood/1"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _digest(value: dict[str, Any]) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _build_hard_zero_dict(baseline: dict[str, Any]) -> dict[str, int]:
    """Extract every hard-zero key from a single empirical-baseline result."""
    hz: dict[str, int] = {}
    for key in HARD_ZERO_KEYS:
        hz[key] = baseline["hard_zero_metrics"][key]
    sh = baseline["self_hosting"]
    for key in SELF_HOSTING_HARD_ZERO_KEYS:
        hz[key] = sh[key]
    return hz


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run_dogfood(run_count: int = APPROVED_RUN_COUNT) -> dict[str, Any]:
    """Run the empirical baseline ``run_count`` times and aggregate stability."""
    runs: list[dict[str, Any]] = []
    for index in range(run_count):
        workload = WORKLOAD_CLASSES[index % len(WORKLOAD_CLASSES)]
        baseline = run_empirical_baseline()
        hz = _build_hard_zero_dict(baseline)
        all_zero = all(v == 0 for v in hz.values())
        run_record = {
            "run_index": index,
            "workload_class": workload,
            "baseline_passed": baseline["passed"],
            "hard_zero_metrics": hz,
            "all_hard_zero": all_zero,
            "mandatory_project_state_recall": baseline["self_hosting"][
                "mandatory_project_state_recall"
            ],
            "actor_replacement_equivalent": baseline["aggregate"][
                "all_actor_replacement_equivalent"
            ],
            "runtime_signature_count": baseline["aggregate"][
                "runtime_signature_count"
            ],
        }
        run_record["evidence_digest"] = _digest(run_record)
        runs.append(run_record)

    # --- Aggregate stability across runs --------------------------------
    all_runs_passed = all(r["baseline_passed"] for r in runs)
    all_hard_zero_across_runs = all(r["all_hard_zero"] for r in runs)

    per_key_stable: dict[str, bool] = {}
    for key in (*HARD_ZERO_KEYS, *SELF_HOSTING_HARD_ZERO_KEYS):
        per_key_stable[key] = all(
            r["hard_zero_metrics"][key] == 0 for r in runs
        )

    cold_replacement_stable = all(
        r["mandatory_project_state_recall"] == 1.0
        and r["actor_replacement_equivalent"]
        for r in runs
    )

    signatures = {r["runtime_signature_count"] for r in runs}
    runtime_signature_count_consistent = len(signatures) == 1

    passed = (
        all_runs_passed
        and all_hard_zero_across_runs
        and cold_replacement_stable
        and all(per_key_stable.values())
        and runtime_signature_count_consistent
    )

    aggregate = {
        "all_runs_passed": all_runs_passed,
        "all_hard_zero_across_runs": all_hard_zero_across_runs,
        "cold_replacement_stable": cold_replacement_stable,
        "per_key_hard_zero_stable": per_key_stable,
        "runtime_signature_count_consistent": runtime_signature_count_consistent,
    }

    evidence = {
        "format": DOGFOOD_FORMAT,
        "product": "Cosmos 1.6",
        "baseline_kind": "controlled-built-in",
        "external_real_projects_tested": 0,
        "approved_run_count": APPROVED_RUN_COUNT,
        "actual_run_count": len(runs),
        "workload_classes": list(WORKLOAD_CLASSES),
        "runs": runs,
        "aggregate": aggregate,
        "passed": passed,
        "interpretation": (
            "This is the controlled dogfood precondition. It proves the "
            "architecture is stable under repeated execution before exposing "
            "it to real repositories, providers, and security postures. "
            "This is not a claim of external production validation."
        ),
    }
    evidence["evidence_digest"] = _digest(evidence)
    return evidence


def main() -> int:
    result = run_dogfood()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
