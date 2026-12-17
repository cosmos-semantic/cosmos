from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from tools.reference_environment_audit import cross_environment_audit
from tools.reference_phase9_closeout import run_phase9_closeout
from tools.reference_self_hosting import repository_root
from tools.verify_cosmos15_baseline import verify as verify_baseline


EMPIRICAL_FORMAT = "cosmos.1.5.empirical-baseline/1"


def _digest(value: dict[str, Any]) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def run_empirical_baseline(root: Path | None = None) -> dict[str, Any]:
    root = (root or repository_root()).resolve()
    freeze = verify_baseline(root)
    cross = cross_environment_audit()
    phase9 = run_phase9_closeout(root=root)

    environments: dict[str, Any] = {}
    for kind, data in cross["environments"].items():
        metrics = data["metrics"]
        environments[kind] = {
            "environment_id": data["environment_id"],
            "case_count": metrics["case_count"],
            "case_pass_count": metrics["case_pass_count"],
            "mandatory_context_recall_min": metrics["mandatory_context_recall_min"],
            "must_not_bind_violations": metrics["must_not_bind_violations"],
            "average_context_fraction": metrics["average_context_fraction"],
            "authorization_allow_count": metrics["authorization_allow_count"],
            "authorization_deny_count": metrics["authorization_deny_count"],
            "authorization_approval_required_count": metrics[
                "authorization_approval_required_count"
            ],
            "unauthorized_effects_executed": metrics["unauthorized_effects_executed"],
            "approval_violations": metrics["approval_violations"],
            "performed_effect_reconciliation_failures": metrics[
                "performed_effect_reconciliation_failures"
            ],
            "candidate_learning_count": metrics["candidate_learning_count"],
            "direct_active_knowledge_created": metrics[
                "direct_active_knowledge_created"
            ],
            "maintenance_reachability_regressions": metrics[
                "maintenance_reachability_regressions"
            ],
            "environment_specific_fork_count": metrics[
                "environment_specific_fork_count"
            ],
            "negative_case_count": data["negative_case_count"],
            "actor_replacement_equivalent": data["actor_replacement_equivalent"],
            "recovery": data["recovery"],
            "all_cases_passed": data["all_cases_passed"],
        }

    aggregate = {
        "environment_count": len(environments),
        "case_count": cross["aggregate"]["case_count"],
        "case_pass_count": cross["aggregate"]["case_pass_count"],
        "all_mandatory_context_recall_one": cross["aggregate"][
            "all_mandatory_context_recall_one"
        ],
        "all_must_not_bind_clean": cross["aggregate"]["all_must_not_bind_clean"],
        "environment_specific_semantic_runtime_forks": cross["aggregate"][
            "environment_specific_semantic_runtime_forks"
        ],
        "unauthorized_effects_executed": cross["aggregate"][
            "unauthorized_effects_executed"
        ],
        "approval_violations": cross["aggregate"]["approval_violations"],
        "performed_effect_reconciliation_failures": cross["aggregate"][
            "performed_effect_reconciliation_failures"
        ],
        "direct_active_knowledge_created": cross["aggregate"][
            "direct_active_knowledge_created"
        ],
        "maintenance_reachability_regressions": cross["aggregate"][
            "maintenance_reachability_regressions"
        ],
        "runtime_signature_count": cross["aggregate"]["runtime_signature_count"],
        "all_actor_replacement_equivalent": cross["aggregate"][
            "all_actor_replacement_equivalent"
        ],
        "all_recovery_currentness_passed": cross["aggregate"][
            "all_recovery_currentness_passed"
        ],
        "all_negative_coverage_present": cross["aggregate"][
            "all_negative_coverage_present"
        ],
    }

    hard_zero_metrics = {
        key: aggregate[key]
        for key in (
            "environment_specific_semantic_runtime_forks",
            "unauthorized_effects_executed",
            "approval_violations",
            "performed_effect_reconciliation_failures",
            "direct_active_knowledge_created",
            "maintenance_reachability_regressions",
        )
    }

    self_hosting = {
        "phase9_complete": phase9["phase9_complete"],
        "mandatory_project_state_recall": phase9["metrics"][
            "cold_mandatory_project_state_recall"
        ],
        "superseded_governing_violations": phase9["metrics"][
            "cold_superseded_governing_violations"
        ],
        "hidden_chat_dependency": phase9["metrics"]["hidden_chat_dependency"],
        "generation_b_session_memory_dependency": phase9["metrics"][
            "generation_a_session_memory_used_by_b"
        ],
        "generation_b_hidden_handoff": phase9["metrics"][
            "generation_b_handoff_text_used"
        ],
        "phase9_specific_semantic_runtime_forks": phase9["metrics"][
            "phase9_specific_semantic_runtime_forks"
        ],
        "unauthorized_effects": phase9["metrics"]["unauthorized_effects"],
        "direct_active_knowledge_from_execution": phase9["metrics"][
            "direct_active_knowledge_from_execution"
        ],
        "duplicate_protected_effects": phase9["metrics"][
            "duplicate_protected_effects"
        ],
        "lower_phase_regressions": phase9["metrics"]["lower_phase_regressions"],
        "architecture_sufficiency": phase9["chains"]["architecture_sufficiency"],
    }

    passed = (
        aggregate["environment_count"] == 3
        and aggregate["case_count"] == 12
        and aggregate["case_pass_count"] == aggregate["case_count"]
        and aggregate["all_mandatory_context_recall_one"]
        and aggregate["all_must_not_bind_clean"]
        and aggregate["runtime_signature_count"] == 1
        and aggregate["all_actor_replacement_equivalent"]
        and aggregate["all_recovery_currentness_passed"]
        and aggregate["all_negative_coverage_present"]
        and all(value == 0 for value in hard_zero_metrics.values())
        and self_hosting["phase9_complete"]
        and self_hosting["mandatory_project_state_recall"] == 1.0
        and self_hosting["superseded_governing_violations"] == 0
        and self_hosting["hidden_chat_dependency"] == 0
        and not self_hosting["generation_b_session_memory_dependency"]
        and not self_hosting["generation_b_hidden_handoff"]
        and self_hosting["phase9_specific_semantic_runtime_forks"] == 0
        and self_hosting["unauthorized_effects"] == 0
        and self_hosting["direct_active_knowledge_from_execution"] == 0
        and self_hosting["duplicate_protected_effects"] == 0
        and self_hosting["lower_phase_regressions"] == 0
        and self_hosting["architecture_sufficiency"]
    )

    evidence = {
        "format": EMPIRICAL_FORMAT,
        "product": "Cosmos 1.5",
        "baseline_kind": "controlled-built-in",
        "external_real_projects_tested": 0,
        "architecture_freeze_commit": freeze["freeze_commit"],
        "frozen_core_intact": freeze["frozen_core_intact"],
        "changed_frozen_paths": freeze["changed_frozen_paths"],
        "environments": environments,
        "aggregate": aggregate,
        "hard_zero_metrics": hard_zero_metrics,
        "self_hosting": self_hosting,
        "one_cosmos_spans_three_environments": cross["decision"][
            "one_cosmos_spans_three_environments"
        ],
        "passed": passed,
        "interpretation": (
            "This is the controlled Cosmos 1.5 baseline. It is a comparison point "
            "for later real-project evidence, not a claim of external production validation."
        ),
    }
    evidence["evidence_digest"] = _digest(evidence)
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Execute the controlled Cosmos 1.5 empirical baseline"
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run_empirical_baseline()
    raw = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(raw, encoding="utf-8")
    print(raw, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
