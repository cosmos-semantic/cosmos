"""Premise Quality Engine (PQE) — Decision-foundation evaluation gate (AC-041).

"Execution correctness relative to a flawed premise is merely high-velocity failure."

The Premise Quality Engine evaluates foundational premises, measurements,
sources of truth, and architectural assumptions BEFORE downstream implementation
proceeds. It prevents epistemic failures (such as the Ziemmo failure mode, where
word count was selected as a proxy for LLM cost savings, leading to 100% execution
correctness across schemas and tests around a hollow foundation).

Core capabilities:
1. Four MVP Premise Classes (MEASUREMENT, SOURCE_OF_TRUTH, ARCHITECTURAL, EVALUATION).
2. Proxy Directness Hierarchy (Authoritative Ground Truth -> Direct -> Strong Proxy -> Weak Proxy).
3. Goodhart Vulnerability Check (Ensures metric maximization does not degrade the core objective).
4. Consequence Thresholds (Level 0-1 pass silently; Level 3-4 enforce strict epistemic gates).
5. Structured Premise Provenance (Immutable record of objective, alternatives, guardrails, and triggers).
"""

from __future__ import annotations

import argparse
import enum
import json
import sys
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


class PremiseClass(str, enum.Enum):
    """The four consequential premise classes governed by PQE."""
    MEASUREMENT = "MEASUREMENT"              # Metrics, proxies, cost accounting, KPIs, benchmarks
    SOURCE_OF_TRUTH = "SOURCE_OF_TRUTH"      # System of record, durable state authority
    ARCHITECTURAL = "ARCHITECTURAL"          # Isolation boundaries, auth models, trust perimeters
    EVALUATION = "EVALUATION"                # Acceptance criteria, test gates, quality thresholds


class ConsequenceLevel(int, enum.Enum):
    """Consequence tier determining review threshold and autonomy."""
    LEVEL_0_LOCAL = 0        # Variable naming, cosmetic formatting -> silent bypass
    LEVEL_1_REVERSIBLE = 1   # Isolated helper functions -> silent bypass
    LEVEL_2_STRUCTURAL = 2   # Shared internal utilities -> background check
    LEVEL_3_FOUNDATIONAL = 3 # Core metrics, schemas, public contracts -> mandatory gate
    LEVEL_4_IRREVERSIBLE = 4 # Billing, contractual SLOs, customer-facing KPIs -> strict evidence


class DirectnessGrade(int, enum.Enum):
    """Hierarchy of directness for measurement and proxy selection."""
    AUTHORITATIVE_GROUND_TRUTH = 5  # Direct provider invoice, cryptographically signed receipt
    DIRECT_MEASURE = 4              # Unmediated primary observation of the exact phenomenon
    VALIDATED_STRONG_PROXY = 3      # High-correlation proxy (R^2 >= 0.95) with bounded error
    ESTIMATED_STRONG_PROXY = 2      # Principled proxy with theoretical justification
    WEAK_PROXY = 1                  # Uncorrelated, indirect, or convenience metric (e.g. word count)
    UNVALIDATED_PROXY = 0           # Pure heuristic or assumption without empirical grounding


class PremiseStatus(str, enum.Enum):
    ACCEPTED = "ACCEPTED"
    PROVISIONAL = "PROVISIONAL"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class PremiseConfidence(str, enum.Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


@dataclass
class AlternativeEvaluation:
    name: str
    directness: DirectnessGrade
    reason_rejected_or_accepted: str
    feasible: bool = True


@dataclass
class PremiseRecord:
    premise_id: str
    objective: str
    decision: str
    premise_class: PremiseClass
    consequence_level: ConsequenceLevel
    directness: DirectnessGrade
    status: PremiseStatus
    confidence: PremiseConfidence
    goodhart_vulnerability: bool
    goodhart_guardrails: List[str] = field(default_factory=list)
    diagnostic_metrics: List[str] = field(default_factory=list)
    alternatives_evaluated: List[Dict[str, Any]] = field(default_factory=list)
    dependencies: List[str] = field(default_factory=list)
    revalidate_triggers: List[str] = field(default_factory=list)
    rationale: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["premise_class"] = self.premise_class.value
        data["consequence_level"] = int(self.consequence_level)
        data["directness"] = int(self.directness)
        data["status"] = self.status.value
        data["confidence"] = self.confidence.value
        return data


@dataclass
class PremiseEvaluationResult:
    passed: bool
    status: PremiseStatus
    confidence: PremiseConfidence
    premise_record: PremiseRecord
    reasons: List[str]
    recommendations: List[str]


class PremiseQualityEngine:
    """Evaluates foundational premises and metrics against epistemic criteria."""

    def evaluate(
        self,
        *,
        objective: str,
        decision: str,
        premise_class: PremiseClass,
        consequence_level: ConsequenceLevel,
        directness: DirectnessGrade,
        alternatives: Optional[List[AlternativeEvaluation]] = None,
        goodhart_guardrails: Optional[List[str]] = None,
        diagnostic_metrics: Optional[List[str]] = None,
        dependencies: Optional[List[str]] = None,
        revalidate_triggers: Optional[List[str]] = None,
        rationale: str = "",
    ) -> PremiseEvaluationResult:
        reasons: List[str] = []
        recommendations: List[str] = []
        alternatives = alternatives or []
        goodhart_guardrails = goodhart_guardrails or []
        diagnostic_metrics = diagnostic_metrics or []
        dependencies = dependencies or []
        revalidate_triggers = revalidate_triggers or []

        premise_id = f"premise:{uuid.uuid4()}"

        # 1. Consequence threshold check (Levels 0 and 1 pass silently)
        if consequence_level < ConsequenceLevel.LEVEL_2_STRUCTURAL:
            rec = PremiseRecord(
                premise_id=premise_id,
                objective=objective,
                decision=decision,
                premise_class=premise_class,
                consequence_level=consequence_level,
                directness=directness,
                status=PremiseStatus.ACCEPTED,
                confidence=PremiseConfidence.HIGH,
                goodhart_vulnerability=False,
                goodhart_guardrails=goodhart_guardrails,
                diagnostic_metrics=diagnostic_metrics,
                alternatives_evaluated=[asdict(a) for a in alternatives],
                dependencies=dependencies,
                revalidate_triggers=revalidate_triggers,
                rationale="Local or highly reversible decision below consequence threshold.",
            )
            return PremiseEvaluationResult(
                passed=True,
                status=PremiseStatus.ACCEPTED,
                confidence=PremiseConfidence.HIGH,
                premise_record=rec,
                reasons=["Consequence level is low/reversible; bypassed silently."],
                recommendations=[],
            )

        # 2. Proxy Hierarchy Evaluation
        has_stronger_alternative = any(
            a.feasible and int(a.directness) > int(directness) for a in alternatives
        )

        status = PremiseStatus.ACCEPTED
        confidence = PremiseConfidence.HIGH
        passed = True

        # Level 3 & Level 4 Strict Directness Gates
        if consequence_level >= ConsequenceLevel.LEVEL_3_FOUNDATIONAL:
            if directness <= DirectnessGrade.WEAK_PROXY:
                passed = False
                status = PremiseStatus.REJECTED
                confidence = PremiseConfidence.LOW
                reasons.append(
                    f"Directness grade '{directness.name}' is inadequate for consequence level '{consequence_level.name}'. "
                    f"Foundational systems cannot be anchored on weak or unvalidated proxies."
                )
                if has_stronger_alternative:
                    better = [a.name for a in alternatives if a.feasible and int(a.directness) > int(directness)]
                    recommendations.append(
                        f"Adopt feasible direct measurement alternative: {', '.join(better)}."
                    )
            elif directness == DirectnessGrade.ESTIMATED_STRONG_PROXY:
                status = PremiseStatus.PROVISIONAL
                confidence = PremiseConfidence.MEDIUM
                reasons.append(
                    "Estimated proxy accepted provisionally; requires empirical calibration before release."
                )

        # 3. Goodhart Vulnerability Check
        goodhart_vulnerable = False
        if premise_class == PremiseClass.MEASUREMENT:
            if consequence_level >= ConsequenceLevel.LEVEL_2_STRUCTURAL and len(goodhart_guardrails) == 0:
                goodhart_vulnerable = True
                reasons.append(
                    "Metric lacks balancing guardrails. Maximizing this metric in isolation risks Goodhart degradation."
                )
                recommendations.append(
                    "Add at least one guardrail metric (e.g. task success rate, quality score, latency ceiling)."
                )
                if consequence_level >= ConsequenceLevel.LEVEL_3_FOUNDATIONAL:
                    if passed:
                        status = PremiseStatus.PROVISIONAL
                        confidence = PremiseConfidence.MEDIUM

        # Construct authoritative record
        rec = PremiseRecord(
            premise_id=premise_id,
            objective=objective,
            decision=decision,
            premise_class=premise_class,
            consequence_level=consequence_level,
            directness=directness,
            status=status,
            confidence=confidence,
            goodhart_vulnerability=goodhart_vulnerable,
            goodhart_guardrails=goodhart_guardrails,
            diagnostic_metrics=diagnostic_metrics,
            alternatives_evaluated=[
                {
                    "name": a.name,
                    "directness": int(a.directness),
                    "directness_name": a.directness.name,
                    "reason": a.reason_rejected_or_accepted,
                    "feasible": a.feasible,
                }
                for a in alternatives
            ],
            dependencies=dependencies,
            revalidate_triggers=revalidate_triggers,
            rationale=rationale or "; ".join(reasons) or "Premise meets epistemic directness and guardrail criteria.",
        )

        return PremiseEvaluationResult(
            passed=passed,
            status=status,
            confidence=confidence,
            premise_record=rec,
            reasons=reasons or ["Premise verified against directness and consequence hierarchy."],
            recommendations=recommendations,
        )



def main() -> None:
    parser = argparse.ArgumentParser(description="Cosmos Premise Quality Engine (PQE)")
    parser.add_argument("--objective", required=True, help="Underlying business or technical objective")
    parser.add_argument("--decision", required=True, help="Proposed foundational decision or metric")
    parser.add_argument(
        "--premise-class",
        choices=[c.value for c in PremiseClass],
        default=PremiseClass.MEASUREMENT.value,
        help="Class of the premise",
    )
    parser.add_argument(
        "--consequence",
        type=int,
        choices=[0, 1, 2, 3, 4],
        default=3,
        help="Consequence level (0=local, 3=foundational, 4=irreversible)",
    )
    parser.add_argument(
        "--directness",
        type=int,
        choices=[0, 1, 2, 3, 4, 5],
        default=1,
        help="Directness grade (0=unvalidated, 1=weak proxy, 4=direct, 5=authoritative)",
    )
    parser.add_argument(
        "--guardrails",
        nargs="*",
        default=[],
        help="Guardrail metrics to prevent Goodhart degradation",
    )
    parser.add_argument("--json", action="store_true", help="Output full JSON result")

    args = parser.parse_args()

    engine = PremiseQualityEngine()
    result = engine.evaluate(
        objective=args.objective,
        decision=args.decision,
        premise_class=PremiseClass(args.premise_class),
        consequence_level=ConsequenceLevel(args.consequence),
        directness=DirectnessGrade(args.directness),
        goodhart_guardrails=args.guardrails,
    )

    if args.json:
        out = {
            "passed": result.passed,
            "status": result.status.value,
            "confidence": result.confidence.value,
            "reasons": result.reasons,
            "recommendations": result.recommendations,
            "record": result.premise_record.to_dict(),
        }
        print(json.dumps(out, indent=2))
    else:
        status_symbol = "PASSED" if result.passed else "REJECTED"
        print(f"PQE Evaluation: {status_symbol} [{result.status.value}] (Confidence: {result.confidence.value})")
        for r in result.reasons:
            print(f" - Reason: {r}")
        for rec in result.recommendations:
            print(f" - Recommendation: {rec}")

    sys.exit(0 if result.passed else 1)


if __name__ == "__main__":
    main()

