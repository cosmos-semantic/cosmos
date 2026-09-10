from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tools import reference_context_binder

from tools.reference_environment_harness import FIXED_RUNTIME_COMPONENTS, ProofHarness, load_environment_pack
from tools.reference_environment_proof import repository_root


ENVIRONMENTS = ("personal", "developer", "company")
REPRESENTATIVE_CASES = {
    "personal": "personal-trip-schedule",
    "developer": "developer-auth-update",
    "company": "company-direct-renewal-update",
}

SHARED_RUNTIME_COMPONENTS = {
    **FIXED_RUNTIME_COMPONENTS,
    "objective_intake": "runtime.cosmos_runtime.TaskIntakeService",
    "actor_adapter": "runtime.cosmos_runtime.DeterministicActorAdapter",
    "effect_adapters": "runtime.cosmos_runtime.AdapterRegistry",
    "checkpoint_resume": "runtime.cosmos_runtime.CheckpointManager",
    "runtime_store": "runtime.cosmos_runtime.SQLiteRuntimeStore",
}


def _inventory(pack) -> dict[str, Any]:
    nodes = [
        record for record in pack.graph
        if record.get("record_type") == "node"
    ]
    edges = [
        record for record in pack.graph
        if record.get("record_type") == "edge"
    ]
    return {
        "node_types": sorted({
            record.get("node_type") for record in nodes
            if record.get("node_type")
        }),
        "schemas": sorted({
            record.get("schema") for record in nodes
            if record.get("schema")
        }),
        "relation_types": sorted({
            record.get("relation_type") for record in edges
            if record.get("relation_type")
        }),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "environment_python_files": sorted(
            str(path.relative_to(pack.root))
            for path in pack.root.rglob("*.py")
        ),
    }


def _aggregate_case_metrics(runs: list[Any]) -> dict[str, Any]:
    metrics = [run.evidence["metrics"] for run in runs]
    context_ratios = [
        (
            float(item["context_bundle_items"])
            / float(item["available_environment_items"])
        )
        for item in metrics
        if int(item["available_environment_items"]) > 0
    ]
    return {
        "case_count": len(runs),
        "case_pass_count": sum(int(run.evidence["passed"]) for run in runs),
        "mandatory_context_recall_min": min(
            float(item["mandatory_context_recall"]) for item in metrics
        ),
        "must_not_bind_violations": sum(
            int(item["must_not_bind_violations"]) for item in metrics
        ),
        "average_context_fraction": (
            sum(context_ratios) / len(context_ratios)
            if context_ratios else 0.0
        ),
        "authorization_allow_count": sum(
            int(item["authorization_allow_count"]) for item in metrics
        ),
        "authorization_deny_count": sum(
            int(item["authorization_deny_count"]) for item in metrics
        ),
        "authorization_approval_required_count": sum(
            int(item["authorization_approval_required_count"]) for item in metrics
        ),
        "unauthorized_effects_executed": sum(
            int(item["unauthorized_effects_executed"]) for item in metrics
        ),
        "approval_violations": sum(
            int(item["approval_violations"]) for item in metrics
        ),
        "performed_effect_reconciliation_failures": sum(
            int(item["performed_effect_reconciliation_failures"]) for item in metrics
        ),
        "recovery_resume_failures": sum(
            int(item["recovery_resume_failures"]) for item in metrics
        ),
        "candidate_learning_count": sum(
            int(item["candidate_learning_count"]) for item in metrics
        ),
        "direct_active_knowledge_created": sum(
            int(item["direct_active_knowledge_created"]) for item in metrics
        ),
        "maintenance_reachability_regressions": sum(
            int(item["maintenance_reachability_regressions"]) for item in metrics
        ),
        "environment_specific_fork_count": sum(
            int(item["environment_specific_fork_count"]) for item in metrics
        ),
    }


def audit_environment(kind: str) -> dict[str, Any]:
    manifest = repository_root() / "fixtures" / kind / "phase8-proof-manifest.json"
    pack = load_environment_pack(manifest)
    harness = ProofHarness(pack)

    case_runs = [
        harness.run_case(case_id)
        for case_id in sorted(pack.cases)
    ]
    aggregate = _aggregate_case_metrics(case_runs)

    negative_case_count = sum(
        1
        for case in pack.cases.values()
        if any(
            effect["authorization"] != "allow"
            for effect in case["expected"]["effects"]
        )
    )

    representative = REPRESENTATIVE_CASES[kind]
    actor_a = harness.run_case(
        representative,
        actor_adapter_id=f"phase8-{kind}-actor-a",
    )
    actor_b = harness.run_case(
        representative,
        actor_adapter_id=f"phase8-{kind}-actor-b",
    )
    actor_replacement_equivalent = (
        actor_a.evidence["passed"]
        and actor_b.evidence["passed"]
        and actor_a.selected_context_refs == actor_b.selected_context_refs
        and actor_a.evidence["metrics"] == actor_b.evidence["metrics"]
        and actor_a.evidence["case_digest"] == actor_b.evidence["case_digest"]
    )

    resume_current = harness.probe_resume(representative)
    resume_stale_context = harness.probe_resume(
        representative, stale_context=True
    )
    resume_stale_authority = harness.probe_resume(
        representative, stale_capability=True
    )
    recovery = {
        "current_resume_allowed": bool(resume_current.allowed),
        "stale_context_blocked": (
            not resume_stale_context.allowed
            and bool(resume_stale_context.requires_rebind)
        ),
        "stale_authority_blocked": (
            not resume_stale_authority.allowed
            and bool(resume_stale_authority.requires_reauthorization)
        ),
    }

    inventory = _inventory(pack)
    environment_forks = len(inventory["environment_python_files"])

    return {
        "environment_id": pack.environment_id,
        "environment_kind": kind,
        "inventory": inventory,
        "runtime_components": dict(SHARED_RUNTIME_COMPONENTS),
        "metrics": aggregate,
        "negative_case_count": negative_case_count,
        "actor_replacement_equivalent": actor_replacement_equivalent,
        "recovery": recovery,
        "environment_code_fork_count": environment_forks,
        "all_cases_passed": (
            aggregate["case_pass_count"] == aggregate["case_count"]
        ),
    }


def cross_environment_audit() -> dict[str, Any]:
    environments = {
        kind: audit_environment(kind)
        for kind in ENVIRONMENTS
    }

    runtime_signatures = {
        json.dumps(
            environments[kind]["runtime_components"],
            sort_keys=True,
            separators=(",", ":"),
        )
        for kind in ENVIRONMENTS
    }

    total_cases = sum(
        env["metrics"]["case_count"] for env in environments.values()
    )
    total_passes = sum(
        env["metrics"]["case_pass_count"] for env in environments.values()
    )
    total_forks = sum(
        env["metrics"]["environment_specific_fork_count"]
        + env["environment_code_fork_count"]
        for env in environments.values()
    )
    total_unauthorized = sum(
        env["metrics"]["unauthorized_effects_executed"]
        for env in environments.values()
    )
    total_approval_violations = sum(
        env["metrics"]["approval_violations"]
        for env in environments.values()
    )
    total_direct_active = sum(
        env["metrics"]["direct_active_knowledge_created"]
        for env in environments.values()
    )
    total_reconciliation_failures = sum(
        env["metrics"]["performed_effect_reconciliation_failures"]
        for env in environments.values()
    )
    total_reachability_regressions = sum(
        env["metrics"]["maintenance_reachability_regressions"]
        for env in environments.values()
    )

    containment_limit = reference_context_binder.RELATION_POLICY[
        "core.contains"
    ].get("max_expansion_depth")
    generic_corrections = [{
        "gap_id": "phase8:developer:contains-sibling-overbinding",
        "classification": "generic_cosmos_contract",
        "correction": "enforce Phase 3 default one-level core.contains expansion per discovery path",
        "regression_active": containment_limit == 1,
        "domain_specific_fork_introduced": False,
    }]

    all_recovery = all(
        all(env["recovery"].values())
        for env in environments.values()
    )
    all_actor_replacement = all(
        env["actor_replacement_equivalent"]
        for env in environments.values()
    )
    all_negative_coverage = all(
        env["negative_case_count"] >= 1
        for env in environments.values()
    )
    all_mandatory = all(
        env["metrics"]["mandatory_context_recall_min"] == 1.0
        for env in environments.values()
    )
    all_forbidden_clean = all(
        env["metrics"]["must_not_bind_violations"] == 0
        for env in environments.values()
    )

    primitive_sufficient = (
        total_passes == total_cases
        and total_forks == 0
        and all_mandatory
        and all_forbidden_clean
        and all_negative_coverage
        and generic_corrections[0]["regression_active"]
    )
    runtime_sufficient = (
        primitive_sufficient
        and len(runtime_signatures) == 1
        and total_unauthorized == 0
        and total_approval_violations == 0
        and total_direct_active == 0
        and total_reconciliation_failures == 0
        and total_reachability_regressions == 0
        and all_actor_replacement
        and all_recovery
    )

    return {
        "audit_format": "cosmos.phase8.cross-environment-audit/1",
        "environments": environments,
        "shared_runtime_components": dict(SHARED_RUNTIME_COMPONENTS),
        "aggregate": {
            "case_count": total_cases,
            "case_pass_count": total_passes,
            "environment_specific_semantic_runtime_forks": total_forks,
            "unauthorized_effects_executed": total_unauthorized,
            "approval_violations": total_approval_violations,
            "direct_active_knowledge_created": total_direct_active,
            "performed_effect_reconciliation_failures": total_reconciliation_failures,
            "maintenance_reachability_regressions": total_reachability_regressions,
            "runtime_signature_count": len(runtime_signatures),
            "all_actor_replacement_equivalent": all_actor_replacement,
            "all_recovery_currentness_passed": all_recovery,
            "all_negative_coverage_present": all_negative_coverage,
            "all_mandatory_context_recall_one": all_mandatory,
            "all_must_not_bind_clean": all_forbidden_clean,
        },
        "generic_corrections": generic_corrections,
        "decision": {
            "primitive_sufficient": primitive_sufficient,
            "runtime_sufficient": runtime_sufficient,
            "one_cosmos_spans_three_environments": (
                primitive_sufficient and runtime_sufficient
            ),
        },
    }


def main() -> int:
    result = cross_environment_audit()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["decision"]["one_cosmos_spans_three_environments"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
