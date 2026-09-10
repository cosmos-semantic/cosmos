"""Cosmos Adaptive Reasoning & Deliberation Policy Engine.

Governs cognitive resource allocation so that Cosmos itself determines
how much deliberation, branching, and verification a task deserves before
and during execution.

Principles:
- Intelligence = Model + Bound Context + Capabilities + Current Objective
- Proportionality (EXECUTION-PROTOCOL §12):
  Governance Cost ∝ Impact × Likelihood × Uncertainty × Reversibility
- Tier 0 must execute with zero LLM reasoning latency (<2ms deterministic classification).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from enum import IntEnum
from typing import Any, Sequence


class DeliberationTier(IntEnum):
    """Progressive reasoning depths allocated by Cosmos."""

    TIER_0_DIRECT = 0          # Routine, obvious, reversible (no deliberate branching)
    TIER_1_COMPARATIVE = 1     # Moderate scope/ambiguity (compare 2-3 approaches)
    TIER_2_EXPLORE = 2         # Architectural / high uncertainty (3 candidate dry-runs)
    TIER_3_HIGH_ASSURANCE = 3  # Consequential, low reversibility, security-sensitive


SECURITY_KEYWORDS_RE = re.compile(
    r"\b(auth|authenticate|authorization|token|secret|credential|password|key|cmek|"
    r"crypto|signing|cipher|aes|ed25519|firewall|egress|ingress|ssrf|sandbox|privilege|"
    r"permission|rbac|root|jail|vulnerability|exploit)\b",
    re.IGNORECASE,
)

IRREVERSIBLE_KEYWORDS_RE = re.compile(
    r"\b(delete|drop|purge|overwrite|destroy|publish|release|deploy|push|production|"
    r"migrate|wipe|unlink|truncate)\b",
    re.IGNORECASE,
)

ARCHITECTURAL_KEYWORDS_RE = re.compile(
    r"\b(architecture|contract|refactor|subsystem|boundary|protocol|schema|ontology|"
    r"migration|integration|interface|abstract)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class DeliberationBudget:
    """Quantitative computational boundaries attached to a deliberation tier."""

    tier: DeliberationTier
    max_candidate_branches: int
    requires_critique: bool
    requires_human_approval: bool
    max_deliberation_tokens: int

    @classmethod
    def for_tier(cls, tier: DeliberationTier) -> DeliberationBudget:
        if tier == DeliberationTier.TIER_0_DIRECT:
            return cls(
                tier=tier,
                max_candidate_branches=1,
                requires_critique=False,
                requires_human_approval=False,
                max_deliberation_tokens=500,
            )
        elif tier == DeliberationTier.TIER_1_COMPARATIVE:
            return cls(
                tier=tier,
                max_candidate_branches=3,
                requires_critique=False,
                requires_human_approval=False,
                max_deliberation_tokens=2000,
            )
        elif tier == DeliberationTier.TIER_2_EXPLORE:
            return cls(
                tier=tier,
                max_candidate_branches=3,
                requires_critique=True,
                requires_human_approval=False,
                max_deliberation_tokens=6000,
            )
        else:  # TIER_3_HIGH_ASSURANCE
            return cls(
                tier=tier,
                max_candidate_branches=5,
                requires_critique=True,
                requires_human_approval=True,
                max_deliberation_tokens=15000,
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": int(self.tier),
            "tier_name": self.tier.name,
            "max_candidate_branches": self.max_candidate_branches,
            "requires_critique": self.requires_critique,
            "requires_human_approval": self.requires_human_approval,
            "max_deliberation_tokens": self.max_deliberation_tokens,
        }


@dataclass(frozen=True, slots=True)
class RiskScoreBreakdown:
    """Component factors and justification for a deliberation tier assignment."""

    scope_score: float                # 1.0 - 10.0 (blast radius / target extent)
    reversibility_score: float        # 1.0 - 10.0 (10 = fully git-revertable, 1 = irreversible)
    security_score: float             # 0.0 - 10.0 (presence of auth/secrets/boundary keywords)
    historical_fragility: float       # 0.0 - 10.0 (past failure rate in affected area)
    total_risk: float                 # 0.0 - 100.0 composite risk score
    assigned_tier: DeliberationTier
    budget: DeliberationBudget
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "scope_score": round(self.scope_score, 2),
            "reversibility_score": round(self.reversibility_score, 2),
            "security_score": round(self.security_score, 2),
            "historical_fragility": round(self.historical_fragility, 2),
            "total_risk": round(self.total_risk, 2),
            "assigned_tier": int(self.assigned_tier),
            "tier_name": self.assigned_tier.name,
            "budget": self.budget.to_dict(),
            "rationale": self.rationale,
        }


class RiskClassifier:
    """Deterministic classifier evaluating task risk and assigning deliberation budgets."""

    @staticmethod
    def classify(
        objective: str,
        *,
        scope_refs: Sequence[str] | None = None,
        completion_criteria: Sequence[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> RiskScoreBreakdown:
        scope_list = list(scope_refs or [])
        criteria_list = list(completion_criteria or [])
        meta = dict(metadata or {})
        text = f"{objective} {' '.join(criteria_list)} {' '.join(scope_list)}".lower()

        # 1. Scope / Blast Radius (S: 1..10)
        scope_count = len(scope_list)
        if scope_count == 0:
            scope_score = 2.0
        elif scope_count <= 2:
            scope_score = 4.0
        elif scope_count <= 5:
            scope_score = 7.0
        else:
            scope_score = 10.0

        arch_matches = len(ARCHITECTURAL_KEYWORDS_RE.findall(text))
        arch_score = min(10.0, arch_matches * 2.5)

        # 2. Reversibility (V: 1..10, 10 = easily reversible)
        reversibility_score = 9.0
        irreversible_matches = len(IRREVERSIBLE_KEYWORDS_RE.findall(text))
        if irreversible_matches > 0:
            reversibility_score = max(1.0, reversibility_score - irreversible_matches * 3.0)

        # 3. Security Boundary (X: 0..10)
        security_matches = len(SECURITY_KEYWORDS_RE.findall(text))
        security_score = min(10.0, security_matches * 3.5)

        # 4. Historical Fragility (H: 0..10)
        historical_fragility = float(meta.get("historical_failure_rate", 0.0) * 10.0)
        historical_fragility = max(0.0, min(10.0, historical_fragility))

        # Composite Risk Formula (0..100)
        irreversibility_penalty = 10.0 - reversibility_score
        total_risk = (
            2.0 * scope_score
            + 2.5 * arch_score
            + 3.0 * irreversibility_penalty
            + 3.0 * security_score
            + 1.0 * historical_fragility
        )
        total_risk = max(0.0, min(100.0, total_risk))

        if "deliberation_tier" in meta:
            try:
                assigned_tier = DeliberationTier(int(meta["deliberation_tier"]))
                rationale = f"Explicit override to {assigned_tier.name} from metadata"
            except (ValueError, TypeError):
                assigned_tier = DeliberationTier.TIER_0_DIRECT
                rationale = "Fallback to TIER_0_DIRECT due to invalid metadata override"
        else:
            if total_risk < 16.0:
                assigned_tier = DeliberationTier.TIER_0_DIRECT
                rationale = "Low-risk, localized, reversible task requiring direct execution."
            elif total_risk < 40.0:
                assigned_tier = DeliberationTier.TIER_1_COMPARATIVE
                rationale = "Moderate scope or ambiguity; comparative formulation of alternatives warranted."
            elif total_risk < 65.0:
                assigned_tier = DeliberationTier.TIER_2_EXPLORE
                rationale = "High blast radius or architectural uncertainty; explore-then-commit required."
            else:
                assigned_tier = DeliberationTier.TIER_3_HIGH_ASSURANCE
                rationale = "High consequence, irreversible effect, or security boundary touched; high assurance required."

        budget = DeliberationBudget.for_tier(assigned_tier)
        return RiskScoreBreakdown(
            scope_score=scope_score,
            reversibility_score=reversibility_score,
            security_score=security_score,
            historical_fragility=historical_fragility,
            total_risk=total_risk,
            assigned_tier=assigned_tier,
            budget=budget,
            rationale=rationale,
        )


def escalate_deliberation(
    current_tier: DeliberationTier,
    *,
    failure_signal: str | None = None,
    attempt_count: int = 1,
) -> tuple[DeliberationTier, DeliberationBudget, str]:
    """Dynamically escalates deliberation budget when continuation encounters difficulty."""
    if failure_signal in ("swap", "regression") or attempt_count >= 2:
        new_tier_val = min(int(DeliberationTier.TIER_3_HIGH_ASSURANCE), int(current_tier) + 1)
        new_tier = DeliberationTier(new_tier_val)
        reason = (
            f"Escalated from {current_tier.name} to {new_tier.name} due to "
            f"failure signal '{failure_signal}' at attempt {attempt_count}"
        )
    else:
        new_tier = current_tier
        reason = f"Maintained {current_tier.name}"

    return new_tier, DeliberationBudget.for_tier(new_tier), reason

