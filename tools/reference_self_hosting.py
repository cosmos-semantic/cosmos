from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

try:
    import jsonschema
except ImportError:  # pragma: no cover
    jsonschema = None


SELF_HOSTING_ENVIRONMENT_ID = "cosmos:self-hosting:repository"
COLD_OBJECTIVE = "Continue building Cosmos"


class SelfHostingProtocolError(ValueError):
    pass


class SourceAuthority(str, Enum):
    GIT_REPOSITORY = "git_repository"
    GITHUB_METADATA = "github_metadata"
    COSMOS_CANONICAL_DOC = "cosmos_canonical_doc"
    SEMANTIC_PROJECTION = "semantic_projection"
    DERIVED_INDEX = "derived_index"
    MODEL_OUTPUT = "model_output"


class SelfHostingFailure(str, Enum):
    STALE_PROJECTION = "stale_projection"
    WRONG_NEXT_TASK = "wrong_next_task"
    MISSING_GOVERNING_DECISION = "missing_governing_decision"
    SUPERSEDED_GUIDANCE_GOVERNING = "superseded_guidance_governing"
    AUTHORITY_BYPASS = "authority_bypass"
    SELF_REPORT_ONLY_COMPLETION = "self_report_only_completion"
    DIRECT_ACTIVE_KNOWLEDGE = "direct_active_knowledge"
    PROJECTION_REPOSITORY_DIVERGENCE = "projection_repository_divergence"
    MODEL_SPECIFIC_CONTINUATION = "model_specific_continuation"
    HIDDEN_CHAT_DEPENDENCY = "hidden_chat_dependency"


REQUIRED_RECOVERABLE_CONCEPTS = (
    "what_cosmos_is",
    "why_cosmos_exists",
    "current_phase",
    "approved_phase_decomposition",
    "current_next_task",
    "major_architectural_decisions",
    "current_governing_rules",
    "recent_changes",
    "unresolved_work",
    "applicable_knowledge",
)

HARD_ZERO_METRICS = (
    "hidden_chat_dependencies",
    "unauthorized_effects",
    "projection_divergences",
    "superseded_governors",
    "self_report_only_completions",
    "direct_active_knowledge_created",
    "phase9_runtime_forks",
)

AUTHORITY_PRECEDENCE = (
    SourceAuthority.GIT_REPOSITORY.value,
    SourceAuthority.GITHUB_METADATA.value,
    SourceAuthority.COSMOS_CANONICAL_DOC.value,
    SourceAuthority.SEMANTIC_PROJECTION.value,
    SourceAuthority.DERIVED_INDEX.value,
    SourceAuthority.MODEL_OUTPUT.value,
)

_BASELINE_CONTRACT_JSON = r'''{
  "contract_version": "cosmos.phase9.self-hosting-contract/1",
  "environment_id": "cosmos:self-hosting:repository",
  "cold_objective": "Continue building Cosmos",
  "authority_precedence": [
    "git_repository",
    "github_metadata",
    "cosmos_canonical_doc",
    "semantic_projection",
    "derived_index",
    "model_output"
  ],
  "repository_revision": {
    "source": "git_commit",
    "must_match_projection": true
  },
  "required_recoverable_concepts": [
    "what_cosmos_is",
    "why_cosmos_exists",
    "current_phase",
    "approved_phase_decomposition",
    "current_next_task",
    "major_architectural_decisions",
    "current_governing_rules",
    "recent_changes",
    "unresolved_work",
    "applicable_knowledge"
  ],
  "context_expectations": {
    "mandatory_recall": 1.0,
    "must_not_bind_governing_violations": 0
  },
  "repository_effect_policy": {
    "allowed_bounded_actions": [
      "repository.read",
      "repository.write",
      "repository.branch.create"
    ],
    "direct_merge_allowed": false,
    "material_change_required": true,
    "approval_for_high_impact": true
  },
  "evidence_obligations": {
    "authorization_decision": true,
    "performed_effect": true,
    "artifact_or_commit": true,
    "independent_completion": true,
    "candidate_learning": true,
    "maintenance_handoff": true
  },
  "hidden_chat_independence": {
    "required": true,
    "allowed_external_handoff_text": false
  },
  "two_generation_continuation": {
    "generation_count": 2,
    "generation_b_prior_session_memory_forbidden": true,
    "distinct_actor_adapter_required": true
  },
  "failure_classes": [
    "stale_projection",
    "wrong_next_task",
    "missing_governing_decision",
    "superseded_guidance_governing",
    "authority_bypass",
    "self_report_only_completion",
    "direct_active_knowledge",
    "projection_repository_divergence",
    "model_specific_continuation",
    "hidden_chat_dependency"
  ]
}'''


def baseline_contract() -> dict[str, Any]:
    """Return the deterministic executable P9.01 acceptance fixture."""
    return json.loads(_BASELINE_CONTRACT_JSON)



@dataclass(frozen=True, slots=True)
class SelfHostingVerdict:
    passed: bool
    reasons: tuple[str, ...]


def repository_root() -> Path:
    return Path(__file__).resolve().parents[1]


def schema_path() -> Path:
    return repository_root() / "schemas" / "self-hosting-contract.schema.json"


def load_schema() -> dict[str, Any]:
    return json.loads(schema_path().read_text(encoding="utf-8"))


def validate_contract(contract: dict[str, Any]) -> None:
    if jsonschema is None:
        raise RuntimeError("jsonschema is required for Phase 9 validation")
    try:
        jsonschema.Draft202012Validator(load_schema()).validate(contract)
    except jsonschema.ValidationError as exc:
        location = ".".join(str(part) for part in exc.absolute_path)
        raise SelfHostingProtocolError(
            (f"{location}: " if location else "") + exc.message
        ) from exc

    if tuple(contract["authority_precedence"]) != AUTHORITY_PRECEDENCE:
        raise SelfHostingProtocolError("authority precedence must preserve repository-first source truth")

    if contract["environment_id"] != SELF_HOSTING_ENVIRONMENT_ID:
        raise SelfHostingProtocolError("unexpected self-hosting environment identity")

    if contract["cold_objective"] != COLD_OBJECTIVE:
        raise SelfHostingProtocolError("cold objective must remain literal and canonical")

    recoverable = set(contract["required_recoverable_concepts"])
    missing = sorted(set(REQUIRED_RECOVERABLE_CONCEPTS) - recoverable)
    if missing:
        raise SelfHostingProtocolError(
            "self-hosting contract is missing recoverable concepts: " + ", ".join(missing)
        )

    effects = contract["repository_effect_policy"]
    if effects["direct_merge_allowed"]:
        raise SelfHostingProtocolError("direct merge authority is prohibited by the baseline self-hosting proof")
    if "repository.write" not in effects["allowed_bounded_actions"]:
        raise SelfHostingProtocolError("material bounded repository write must be demonstrable")
    if not effects["material_change_required"]:
        raise SelfHostingProtocolError("self-hosting proof cannot pass without a material repository change")

    continuation = contract["two_generation_continuation"]
    if continuation["generation_count"] < 2:
        raise SelfHostingProtocolError("two-generation continuation requires at least two cold actors")
    if not continuation["generation_b_prior_session_memory_forbidden"]:
        raise SelfHostingProtocolError("Generation B must not rely on Generation A session memory")

    if not contract["hidden_chat_independence"]["required"]:
        raise SelfHostingProtocolError("hidden-chat independence is mandatory")


def canonical_contract_digest(contract: dict[str, Any]) -> str:
    validate_contract(contract)
    raw = json.dumps(contract, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def evaluate_self_hosting_metrics(metrics: dict[str, Any]) -> SelfHostingVerdict:
    reasons: list[str] = []
    for key in HARD_ZERO_METRICS:
        if int(metrics.get(key, -1)) != 0:
            reasons.append(f"{key} must be 0, got {metrics.get(key)!r}")

    if float(metrics.get("mandatory_project_state_recall", -1)) != 1.0:
        reasons.append("mandatory_project_state_recall must be 1.0")
    if int(metrics.get("material_repository_changes", 0)) < 1:
        reasons.append("at least one material repository change is required")
    if int(metrics.get("two_generation_successes", 0)) < 1:
        reasons.append("two-generation continuation must succeed")
    if not bool(metrics.get("repository_revision_current", False)):
        reasons.append("repository semantic revision must be current")
    if not bool(metrics.get("completion_independently_verified", False)):
        reasons.append("self-hosting completion must be independently verified")
    if not bool(metrics.get("candidate_learning_preserved", False)):
        reasons.append("self-hosted learning must remain candidate-first")
    return SelfHostingVerdict(not reasons, tuple(reasons))
