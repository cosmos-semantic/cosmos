"""Evidence classes A–D for candidate admission (PV-D2 — AC-036 ext. 1).

Grade source quality at the epistemic boundary, so "the model said so"
can never satisfy a requirement that demands primary evidence:

    A  primary      official documentation, source code, specifications
    B  secondary    reputable secondary sources (vendor blogs, benchmarks,
                    established technical press)
    C  community    community knowledge (forums, Q&A, community posts)
    D  model inference  an LLM assertion with no external evidence

Normative behavior (AC-036 / claim-lifecycle policy):
  - Claim types bind to a MINIMUM evidence class ("a provider-API behavior
    claim requires A-class evidence").
  - Ranks: A > B > C > D. Evidence meets a requirement when its grade
    ranks at or above the requirement.
  - D-class evidence can NEVER satisfy an A- or B-class requirement (and
    C cannot satisfy A) — no composition of weaker sources upgrades a
    grade.
  - UNKNOWN source kinds classify as D and UNKNOWN claim types require A
    (fail-closed: unproven provenance is treated as the weakest class).

This module classifies, grades, and explains. It does not gate reasoning
(I-08) — it is a policy input for durable-knowledge admission and
downstream decision use, where I-06/I-07 already govern.
"""

from __future__ import annotations

from typing import Any

GRADE_RANK = {"D": 0, "C": 1, "B": 2, "A": 3}

GRADE_DEFINITIONS = {
    "A": "primary — official documentation, source code, specifications",
    "B": "secondary — reputable secondary sources (vendor blogs, "
         "benchmarks, established technical press)",
    "C": "community — community knowledge (forums, Q&A, community posts)",
    "D": "model inference — an LLM assertion with no external evidence",
}

SOURCE_KIND_GRADE = {
    "official_docs": "A",
    "source_code": "A",
    "specification": "A",
    "vendor_blog": "B",
    "benchmark": "B",
    "technical_press": "B",
    "community_post": "C",
    "forum": "C",
    "qa": "C",
    "model_inference": "D",
    "llm_claim": "D",
}

CLAIM_TYPE_REQUIREMENT = {
    "provider_api_behavior": "A",
    "dependency_capability": "A",
    "security_requirement": "A",
    "performance_claim": "B",
    "industry_standard": "C",
    "general_practice": "C",
}


def classify_evidence(source: dict[str, Any]) -> dict[str, Any]:
    """Classify one evidence source into its grade (fail-closed).

    An explicit, recognized `grade` on the source wins; otherwise the
    `kind` maps through SOURCE_KIND_GRADE; anything unknown classifies
    as D — unproven provenance is the weakest class, never assumed strong.
    """
    declared = source.get("grade")
    if declared in GRADE_RANK:
        grade = declared
    else:
        grade = SOURCE_KIND_GRADE.get(source.get("kind"), "D")
    return {
        "grade": grade,
        "ref": source.get("ref"),
        "kind": source.get("kind"),
        "definition": GRADE_DEFINITIONS[grade],
    }


def required_class_for_claim(claim_type: str) -> str:
    """Minimum evidence class bound to a claim type (unknown -> A)."""
    return CLAIM_TYPE_REQUIREMENT.get(claim_type, "A")


def evaluate_claim(claim_type: str, sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate whether evidence of the required class backs a claim.

    The claim's best evidence is its strongest single source. Returns an
    admission verdict with the requirement, the best grade, and a reason
    that names exactly why admission passed or failed.
    """
    required = required_class_for_claim(claim_type)
    classified = [classify_evidence(s) for s in sources]
    if classified:
        best = max(classified, key=lambda c: GRADE_RANK[c["grade"]])
        best_grade = best["grade"]
    else:
        best = None
        best_grade = None
    meets = (best_grade is not None
             and GRADE_RANK[best_grade] >= GRADE_RANK[required])
    if best_grade is None:
        reason = (f"no evidence presented; {claim_type} claims require "
                  f"{required}-class evidence")
    elif meets:
        reason = (f"{best_grade}-class evidence satisfies the "
                  f"{required}-class requirement for {claim_type} claims")
    elif GRADE_RANK.get(best_grade, 0) < GRADE_RANK[required]:
        reason = (f"best evidence is {best_grade}-class; {claim_type} claims "
                  f"require {required}-class — D-class evidence cannot "
                  f"satisfy A- or B-class requirements"
                  if best_grade == "D"
                  else f"best evidence is {best_grade}-class; {claim_type} "
                       f"claims require {required}-class")
    else:  # pragma: no cover - defensive
        reason = "requirement not met"
    return {
        "claim_type": claim_type,
        "required_class": required,
        "best_class": best_grade,
        "admitted": meets,
        "reason": reason,
        "evidence": classified,
    }


def evidence_provenance(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Provenance entries with the evidence class attached (I-06)."""
    return [classify_evidence(s) for s in sources]
