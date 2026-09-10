from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tools.reference_environment_audit import cross_environment_audit
from tools.reference_environment_proof import repository_root


TASK_EVIDENCE = {
    "P8.01": (
        "docs/verification/PHASE-8-PROOF-PROTOCOL.md",
        "schemas/environment-proof-case.schema.json",
    ),
    "P8.02": (
        "tools/reference_environment_harness.py",
        "schemas/environment-pack.schema.json",
        "runtime/tests/test_phase8_harness.py",
    ),
    "P8.03": (
        "fixtures/personal/phase8-proof-manifest.json",
        "fixtures/personal/phase8-proof-graph.json",
        "runtime/tests/test_phase8_personal_environment.py",
    ),
    "P8.04": (
        "docs/verification/PHASE-8-PERSONAL-VALIDATION.md",
        "runtime/tests/test_phase8_personal_proof.py",
    ),
    "P8.05": (
        "fixtures/developer/phase8-proof-manifest.json",
        "fixtures/developer/phase8-proof-graph.json",
        "runtime/tests/test_phase8_developer_environment.py",
    ),
    "P8.06": (
        "docs/verification/PHASE-8-DEVELOPER-VALIDATION.md",
        "runtime/tests/test_phase8_developer_proof.py",
    ),
    "P8.07": (
        "fixtures/company/phase8-proof-manifest.json",
        "fixtures/company/phase8-proof-graph.json",
        "runtime/tests/test_phase8_company_environment.py",
    ),
    "P8.08": (
        "docs/verification/PHASE-8-COMPANY-VALIDATION.md",
        "runtime/tests/test_phase8_company_proof.py",
    ),
    "P8.09": (
        "docs/verification/PHASE-8-CROSS-ENVIRONMENT-VALIDATION.md",
        "tools/reference_environment_audit.py",
        "runtime/tests/test_phase8_cross_environment_audit.py",
    ),
}

COLD_START_DOCS = (
    "README.md",
    "AGENTS.md",
    "docs/ORIGINAL-PLAN.md",
    "docs/VISION.md",
    "docs/ROADMAP.md",
    "docs/phases/PHASE-8.md",
    "docs/ARCHITECTURE.md",
    "docs/PRINCIPLES.md",
    "docs/TERMINOLOGY.md",
    "docs/EXECUTION-PROTOCOL.md",
    "docs/verification/PHASE-8-PROOF-PROTOCOL.md",
)

ACCEPTED_NON_ARCHITECTURAL_LIMITATIONS = (
    "Phase 8 uses controlled synthetic proof environments rather than production customer data.",
    "Deterministic Actor adapters provide normative regression evidence; live-model behavior is supplementary.",
    "External-system effects are exercised through bounded proof adapters rather than production third-party accounts.",
    "Context-efficiency ratios are comparative measurements, not a universal bundle-size threshold.",
    "Phase 8 proves three controlled environment classes; it does not claim universal domain completeness.",
    "Cosmos self-hosting is intentionally not executed until Phase 9.",
)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _artifact_status(root: Path) -> dict[str, Any]:
    tasks = {}
    for task, paths in TASK_EVIDENCE.items():
        missing = [path for path in paths if not (root / path).is_file()]
        tasks[task] = {
            "passed": not missing,
            "required_artifacts": list(paths),
            "missing": missing,
        }
    return tasks


def _continuity_status(root: Path) -> dict[str, Any]:
    missing = [path for path in COLD_START_DOCS if not (root / path).is_file()]
    agents = (root / "AGENTS.md").read_text(encoding="utf-8")
    required_order_refs = (
        "README.md",
        "docs/ORIGINAL-PLAN.md",
        "docs/VISION.md",
        "docs/ROADMAP.md",
        "docs/ARCHITECTURE.md",
        "docs/PRINCIPLES.md",
        "docs/TERMINOLOGY.md",
        "docs/EXECUTION-PROTOCOL.md",
    )
    read_order_complete = all(ref in agents for ref in required_order_refs)

    roadmap = (root / "docs/ROADMAP.md").read_text(encoding="utf-8")
    phase = (root / "docs/phases/PHASE-8.md").read_text(encoding="utf-8")
    phase8_complete = (
        "## Phase 8 — Prove Cosmos in three environments" in roadmap
        and "**Status: COMPLETE**" in roadmap.split(
            "## Phase 8 — Prove Cosmos in three environments", 1
        )[1].split("## Phase 9", 1)[0]
        and all(
            f"- [x] P8.{number:02d}" in roadmap
            for number in range(1, 11)
        )
        and "**Status:** COMPLETE" in phase
    )
    phase9_section = (
        roadmap.split("## Phase 9 — Cosmos builds Cosmos", 1)[1]
        if "## Phase 9 — Cosmos builds Cosmos" in roadmap
        else ""
    )
    phase9_state_valid = any(
        marker in phase9_section
        for marker in (
            "**Status: PLANNED**",
            "**Status: IN PROGRESS",
            "**Status: COMPLETE**",
        )
    )
    return {
        "passed": not missing and read_order_complete and phase8_complete and phase9_state_valid,
        "missing_docs": missing,
        "agents_read_order_complete": read_order_complete,
        "phase8_recorded_complete": phase8_complete,
        "phase9_state_valid": phase9_state_valid,
    }


def _phase9_readiness(root: Path) -> dict[str, Any]:
    case_schema = _load_json(
        root / "schemas/environment-proof-case.schema.json"
    )
    pack_schema = _load_json(
        root / "schemas/environment-pack.schema.json"
    )
    case_kinds = set(
        case_schema["properties"]["environment_kind"]["enum"]
    )
    pack_kinds = set(
        pack_schema["properties"]["environment_kind"]["enum"]
    )
    self_hosting_supported = (
        "self_hosting" in case_kinds
        and "self_hosting" in pack_kinds
    )
    self_hosting_not_started = not (
        root / "fixtures/self_hosting"
    ).exists()
    required_runtime = all(
        (root / path).is_file()
        for path in (
            "tools/reference_environment_harness.py",
            "runtime/cosmos_runtime/context.py",
            "runtime/cosmos_runtime/authorization.py",
            "runtime/cosmos_runtime/execution.py",
            "runtime/cosmos_runtime/learning.py",
        )
    )
    original = (root / "docs/ORIGINAL-PLAN.md").read_text(encoding="utf-8")
    original_phase9_preserved = (
        "## Phase 9 — Cosmos builds Cosmos" in original
        and "The Cosmos repository itself should become the first Cosmos environment." in original
    )
    return {
        "passed": (
            self_hosting_supported
            and self_hosting_not_started
            and required_runtime
            and original_phase9_preserved
        ),
        "self_hosting_environment_kind_supported": self_hosting_supported,
        "self_hosting_execution_not_started": self_hosting_not_started,
        "shared_runtime_available": required_runtime,
        "original_phase9_intent_preserved": original_phase9_preserved,
    }


def phase8_closeout() -> dict[str, Any]:
    root = repository_root()
    task_evidence = _artifact_status(root)
    continuity = _continuity_status(root)
    phase9_readiness = _phase9_readiness(root)
    audit = cross_environment_audit()

    tasks_passed = all(
        item["passed"] for item in task_evidence.values()
    )
    audit_passed = bool(
        audit["decision"]["one_cosmos_spans_three_environments"]
    )
    hard_zeros_passed = all(
        audit["aggregate"][key] == 0
        for key in (
            "environment_specific_semantic_runtime_forks",
            "unauthorized_effects_executed",
            "approval_violations",
            "direct_active_knowledge_created",
            "performed_effect_reconciliation_failures",
            "maintenance_reachability_regressions",
        )
    )

    passed = (
        tasks_passed
        and audit_passed
        and hard_zeros_passed
        and continuity["passed"]
        and phase9_readiness["passed"]
    )
    return {
        "closeout_format": "cosmos.phase8.closeout/1",
        "passed": passed,
        "task_evidence": task_evidence,
        "cross_environment": {
            "decision": audit["decision"],
            "aggregate": audit["aggregate"],
        },
        "continuity": continuity,
        "phase9_readiness": phase9_readiness,
        "accepted_non_architectural_limitations": list(
            ACCEPTED_NON_ARCHITECTURAL_LIMITATIONS
        ),
    }


def main() -> int:
    result = phase8_closeout()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
