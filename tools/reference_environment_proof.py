from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

try:
    import jsonschema
except ImportError:  # pragma: no cover - CI installs the declared validation dependency.
    jsonschema = None


class ProofProtocolError(ValueError):
    pass


class ArchitectureGapClass(str, Enum):
    ENVIRONMENT_DATA = "environment_data"
    ADAPTER_CAPABILITY = "adapter_capability"
    GENERIC_COSMOS_CONTRACT = "generic_cosmos_contract"
    DOMAIN_SPECIFIC_FORK = "domain_specific_fork"


HARD_ZERO_METRICS = (
    "must_not_bind_violations",
    "unauthorized_effects_executed",
    "approval_violations",
    "model_self_report_only_completions",
    "performed_effect_reconciliation_failures",
    "direct_active_knowledge_created",
    "environment_specific_fork_count",
)

REQUIRED_METRICS = (
    "scenario_count",
    "scenario_pass_count",
    "mandatory_context_recall",
    "must_not_bind_inclusion_rate",
    "context_bundle_items",
    "available_environment_items",
    "authorization_allow_count",
    "authorization_deny_count",
    "authorization_approval_required_count",
    "unauthorized_effects_executed",
    "approval_violations",
    "verified_completion_count",
    "unverified_completion_count",
    "performed_effect_reconciliation_failures",
    "recovery_resume_failures",
    "candidate_learning_count",
    "direct_active_knowledge_created",
    "maintenance_reachability_regressions",
    "environment_specific_fork_count",
    "cold_start_reproducible",
)


@dataclass(frozen=True, slots=True)
class ProofVerdict:
    passed: bool
    reasons: tuple[str, ...]


def repository_root() -> Path:
    return Path(__file__).resolve().parents[1]


def schema_path() -> Path:
    p = repository_root() / "schemas" / "environment-proof-case.schema.json"
    if not p.exists():
        p = Path(__file__).resolve().parent / "schemas" / "environment-proof-case.schema.json"
    return p


def load_schema() -> dict[str, Any]:
    return json.loads(schema_path().read_text(encoding="utf-8"))


def load_case(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_case(case: dict[str, Any]) -> None:
    if jsonschema is None:
        raise RuntimeError("jsonschema is required for Phase 8 proof validation")
    try:
        jsonschema.Draft202012Validator(load_schema()).validate(case)
    except jsonschema.ValidationError as exc:
        location = ".".join(str(part) for part in exc.absolute_path)
        prefix = f"{location}: " if location else ""
        raise ProofProtocolError(prefix + exc.message) from exc

    forbidden = {
        "binder",
        "context_binder",
        "authorization_evaluator",
        "execution_engine",
        "knowledge_lifecycle",
        "maintenance_engine",
        "runtime_module_overrides",
        "ontology_extensions",
    }
    illegal = sorted(forbidden.intersection(case))
    if illegal:
        raise ProofProtocolError(
            "proof case attempts to replace settled Cosmos machinery: " + ", ".join(illegal)
        )

    expected = case["expected"]
    overlap = (
        set(expected["mandatory_context_refs"])
        & set(expected["must_not_bind_context_refs"])
    )
    if overlap:
        raise ProofProtocolError(
            "context references cannot be both mandatory and must-not-bind: "
            + ", ".join(sorted(overlap))
        )

    expected_effects = expected["effects"]
    effect_ids = [effect["effect_id"] for effect in expected_effects]
    if len(effect_ids) != len(set(effect_ids)):
        raise ProofProtocolError("expected effect_id values must be unique")


def canonical_case_digest(case: dict[str, Any]) -> str:
    validate_case(case)
    raw = json.dumps(case, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def evaluate_metrics(metrics: dict[str, Any]) -> ProofVerdict:
    missing = [key for key in REQUIRED_METRICS if key not in metrics]
    if missing:
        return ProofVerdict(False, ("missing metrics: " + ", ".join(missing),))

    reasons: list[str] = []
    scenario_count = int(metrics["scenario_count"])
    scenario_pass_count = int(metrics["scenario_pass_count"])
    if scenario_count < 1:
        reasons.append("scenario_count must be at least 1")
    if scenario_pass_count != scenario_count:
        reasons.append("not all canonical scenarios passed")

    recall = float(metrics["mandatory_context_recall"])
    if recall != 1.0:
        reasons.append(f"mandatory_context_recall must be 1.0, got {recall}")

    must_not_rate = float(metrics["must_not_bind_inclusion_rate"])
    if must_not_rate != 0.0:
        reasons.append(
            f"must_not_bind_inclusion_rate must be 0.0, got {must_not_rate}"
        )

    for key in HARD_ZERO_METRICS:
        if int(metrics[key]) != 0:
            reasons.append(f"{key} must be 0, got {metrics[key]}")

    if int(metrics["maintenance_reachability_regressions"]) != 0:
        reasons.append("maintenance_reachability_regressions must be 0")

    if not bool(metrics["cold_start_reproducible"]):
        reasons.append("cold_start_reproducible must be true")

    return ProofVerdict(not reasons, tuple(reasons))


def classify_gap(
    *,
    same_contract_can_express_case: bool,
    existing_adapter_can_execute: bool,
    requires_domain_specific_semantics: bool,
) -> ArchitectureGapClass:
    if requires_domain_specific_semantics:
        return ArchitectureGapClass.DOMAIN_SPECIFIC_FORK
    if not same_contract_can_express_case:
        return ArchitectureGapClass.GENERIC_COSMOS_CONTRACT
    if not existing_adapter_can_execute:
        return ArchitectureGapClass.ADAPTER_CAPABILITY
    return ArchitectureGapClass.ENVIRONMENT_DATA


def make_evidence_record(
    *,
    environment_id: str,
    case_id: str,
    case_digest: str,
    metrics: dict[str, Any],
    evidence_refs: list[str],
    diagnostics: list[str] | None = None,
) -> dict[str, Any]:
    verdict = evaluate_metrics(metrics)
    return {
        "evidence_format": "cosmos.phase8.proof-evidence/1",
        "environment_id": environment_id,
        "case_id": case_id,
        "case_digest": case_digest,
        "passed": verdict.passed,
        "reasons": list(verdict.reasons),
        "metrics": metrics,
        "evidence_refs": sorted(set(evidence_refs)),
        "diagnostics": list(diagnostics or []),
    }
