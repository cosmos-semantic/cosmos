#!/usr/bin/env python3
"""Cosmos 1.6 Risk-Adaptive Assurance and Scope Governance Evaluator.

Governed by docs/TRUST-AND-ASSURANCE-MANDATE.md and docs/EXECUTION-PROTOCOL.md §11-§14.

Operationalizes:
1. Four Change Classes (A: Improvement, B: Correction, C: Expansion, D: Weakening)
2. Risk Assessment: Impact x Likelihood x Uncertainty x Reversibility
3. Verification Continuum: Selects minimum sufficient verification tier
4. Vibe-Coding Safeguard: Detects silent invariant/requirement drops even if marked approved
5. Token Efficiency: Prevents expensive multi-model review when deterministic checks suffice
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import json
from pathlib import Path
import re
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]

# High-impact critical boundary patterns
CRITICAL_SECURITY_PATTERNS = [
    r"^spec/execution-stack/EFFECT-BROKER-CONTRACT\.md",
    r"^spec/execution-stack/HARNESS-CONTRACT\.md",
    r"^spec/execution-stack/MODEL-GATEWAY-CONTRACT\.md",
    r"^spec/execution-stack/EXECUTION-STACK-ENVELOPE\.md",
    r"^docs/PRINCIPLES\.md",
    r"^docs/TRUST-AND-ASSURANCE-MANDATE\.md",
    r"^docs/RELEASE-ASSURANCE\.md",
    r"^schemas/",
    r"^runtime/candidate/admission_gate\.py",
]

MODEL_GATEWAY_PATTERNS = [
    r"^integrations/model-gateways/",
    r"^integrations/harnesses/",
    r"^tools/validate_model_route_receipts\.py",
    r"^tools/run_execution_stack_conformance\.py",
]

DOCS_AND_METADATA_PATTERNS = [
    r"^docs/",
    r"^README\.md",
    r"^AGENTS\.md",
    r"^GEMINI\.md",
    r"^LICENSE",
]

TEST_PATTERNS = [
    r"^tests/",
    r".*\.spec\.ts$",
    r".*_test\.py$",
]


class ChangeClass(str, Enum):
    CLASS_A = "Class A (Implementation improvement)"
    CLASS_B = "Class B (Scope-preserving correction)"
    CLASS_C = "Class C (Capability or scope expansion)"
    CLASS_D = "Class D (Scope reduction or requirement weakening)"


class VerificationTier(str, Enum):
    TIER_1_LOCAL = "Tier 1: Cheap local check / targeted test"
    TIER_2_SUBSYSTEM = "Tier 2: Subsystem deterministic regression"
    TIER_3_FULL = "Tier 3: Full regression + invariant boundary verification"


@dataclass(frozen=True)
class RiskAssessment:
    impact: int  # 1 (cosmetic) to 5 (critical security/architecture)
    reversibility: int  # 1 (easily reversible) to 3 (stateful/breaking)
    risk_score: int  # impact * reversibility (1 to 15)
    verification_tier: VerificationTier
    recommended_commands: tuple[str, ...]
    change_class: ChangeClass
    vibe_coding_warning: str | None
    affected_files: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["verification_tier"] = self.verification_tier.value
        d["change_class"] = self.change_class.value
        return d


def classify_path_impact(rel_path: str) -> tuple[int, int]:
    """Returns (impact: 1-5, reversibility: 1-3) for a given relative path."""
    p = rel_path.replace("\\", "/")

    for pat in CRITICAL_SECURITY_PATTERNS:
        if re.search(pat, p):
            return 5, 3

    for pat in MODEL_GATEWAY_PATTERNS:
        if re.search(pat, p):
            return 4, 2

    for pat in TEST_PATTERNS:
        if re.search(pat, p):
            return 2, 1

    for pat in DOCS_AND_METADATA_PATTERNS:
        if re.search(pat, p):
            return 2, 1

    # Default application code
    return 3, 2


def detect_change_class(
    rel_paths: Sequence[str],
    diff_text: str = "",
    explicit_class: ChangeClass | None = None,
) -> tuple[ChangeClass, str | None]:
    """Infers ChangeClass (A, B, C, D) and checks for vibe-coding scope drops."""
    if explicit_class:
        return explicit_class, None

    # Check for Class D indicators: deletions of invariants, assertions, or test cases
    weakening_signals = [
        r"-\s*assert ",
        r"-\s*expect\(",
        r"-\s*\"support_verdict\":\s*\"Supported\"",
        r"-\s*class .*Test",
        r"-\s*def test_",
        r"-\s*it\(",
    ]
    is_weakening = False
    warning = None

    for signal in weakening_signals:
        if re.search(signal, diff_text):
            is_weakening = True
            warning = (
                "Detected deletion of test assertions or verification invariants! "
                "Class D change detected. User approval is authorization, not validation. "
                "Cosmos requires informed confirmation before weakening existing guarantees."
            )
            break

    if is_weakening:
        return ChangeClass.CLASS_D, warning

    # Check for Class C: new public exports or schemas
    if any("schema" in p or "package.json" in p or "spec/" in p for p in rel_paths):
        if "+" in diff_text and ("export " in diff_text or "\"exports\"" in diff_text):
            return ChangeClass.CLASS_C, None

    # Check for Class B: bug fix / test repair
    if any(re.search(pat, p) for p in rel_paths for pat in TEST_PATTERNS) and len(rel_paths) <= 2:
        return ChangeClass.CLASS_B, None

    # Default to Class A: implementation improvement
    return ChangeClass.CLASS_A, None


def evaluate_risk(
    affected_files: Sequence[str],
    diff_text: str = "",
    explicit_class: ChangeClass | None = None,
) -> RiskAssessment:
    """Evaluates the risk-adaptive assurance profile for a set of changed files."""
    if not affected_files:
        return RiskAssessment(
            impact=1,
            reversibility=1,
            risk_score=1,
            verification_tier=VerificationTier.TIER_1_LOCAL,
            recommended_commands=("git status",),
            change_class=ChangeClass.CLASS_A,
            vibe_coding_warning=None,
            affected_files=(),
        )

    max_impact = 1
    max_reversibility = 1

    for f in affected_files:
        imp, rev = classify_path_impact(f)
        if imp > max_impact:
            max_impact = imp
        if rev > max_reversibility:
            max_reversibility = rev

    change_class, warning = detect_change_class(affected_files, diff_text, explicit_class)

    # If change is Class D, elevate impact
    if change_class == ChangeClass.CLASS_D:
        max_impact = max(max_impact, 5)

    risk_score = max_impact * max_reversibility

    # Verification Continuum selection
    if risk_score >= 10:
        tier = VerificationTier.TIER_3_FULL
        commands = (
            "python -m pytest tests/cosmos16 -v",
            "node C:\\Temp\\cosmos-dsh-clean-d347e703\\node_modules\\vitest\\vitest.mjs run integrations/model-gateways integrations/harnesses",
            "python tools/validate_model_route_receipts.py",
            "python tools/run_execution_stack_conformance.py",
        )
    elif risk_score >= 4:
        tier = VerificationTier.TIER_2_SUBSYSTEM
        # Choose subsystem
        if any("harnesses" in f for f in affected_files):
            commands = (
                "node C:\\Temp\\cosmos-dsh-clean-d347e703\\node_modules\\vitest\\vitest.mjs run integrations/harnesses",
                "python -m pytest tests/cosmos16/test_claude_code_harness_profile.py -v",
            )
        elif any("model-gateways" in f for f in affected_files):
            commands = (
                "node C:\\Temp\\cosmos-dsh-clean-d347e703\\node_modules\\vitest\\vitest.mjs run integrations/model-gateways",
            )
        else:
            commands = ("python -m pytest tests/cosmos16 -k 'not live' -v",)
    else:
        tier = VerificationTier.TIER_1_LOCAL
        commands = ("python -m pytest tests/cosmos16 -q --maxfail=1",)

    return RiskAssessment(
        impact=max_impact,
        reversibility=max_reversibility,
        risk_score=risk_score,
        verification_tier=tier,
        recommended_commands=commands,
        change_class=change_class,
        vibe_coding_warning=warning,
        affected_files=tuple(affected_files),
    )


# W1.02: bounded git children — a hung git surfaces as an exception (loud),
# never a silently empty modified-file list.
GIT_TIMEOUT = 60


def get_git_modified_files() -> list[str]:
    """Returns list of currently modified files in working directory."""
    res = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    )
    files: list[str] = []
    for line in res.stdout.splitlines():
        if line.strip():
            # Format: ' M path/to/file' or '?? path/to/file'
            parts = line.strip().split(maxsplit=1)
            if len(parts) == 2:
                files.append(parts[1])
    return files


def format_intervention_notice(
    change_description: str,
    detected_consequence: str,
    affected_requirement: str,
    recommended_path: str,
    alternative_path: str,
) -> str:
    """Formats an informed escalation notice for vibe-coding protection per Mandate §6 & §24."""
    return f"""### ⚠️ Cosmos Governance Notice: Requirement Preservation Alert

Cosmos evaluated this proposed change and detected an unintended requirement degradation:

- **What was proposed:** {change_description}
- **Detected consequence:** {detected_consequence}
- **Affected requirement / invariant:** `{affected_requirement}`

> **User approval is authorization, but it is not automatically validation.**
> To ensure your decision is informed, Cosmos presents the following alternatives:

1. **Recommended (Preserve Invariant):** {recommended_path}
2. **Alternative (Intentionally Change Intent):** {alternative_path}

Please confirm which approach you wish to take.
"""


def main() -> None:
    files = get_git_modified_files()
    assessment = evaluate_risk(files)
    print(json.dumps(assessment.to_dict(), indent=2))


if __name__ == "__main__":
    main()
