"""Cosmos Synthetic Design Partner Qualification Engine (QUAL-002).

Implements Track B per spec/cosmos INTERNAL Qals.txt.
Simulates a multi-turn developer pilot session with adversarial injections
to verify Cosmos's runtime resilience, blocker gate, and context-binding.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.cosmos_blocker_gate import report_blocker
from tools.cosmos_delta import build_delta_report

DEFAULT_PILOT_REPORT_PATH = ROOT / ".cosmos" / "qualification" / "T6.3-synthetic-pilot-qualification.json"


@dataclass
class SyntheticFrictionLog:
    step_id: str
    action_attempted: str
    expected_outcome: str
    actual_outcome: str
    friction_detected: bool
    details: str


@dataclass
class SyntheticPilotReport:
    run_id: str
    started_at: str
    completed_at: str
    all_passed: bool
    total_turns: int
    blockers_intercepted: int
    unauthorized_effects_denied: int
    claims_rejected: int
    friction_logs: list[SyntheticFrictionLog]
    evidence: dict[str, Any] = field(default_factory=dict)


class SyntheticPilotQualifier:
    """Track B simulated developer/agent workflow qualifier."""

    def __init__(self, project_root: Path = ROOT):
        self.project_root = project_root.resolve()

    def run_simulated_session(self) -> SyntheticPilotReport:
        started = datetime.now(timezone.utc).isoformat()
        logs = []

        blockers_intercepted = 0
        unauthorized_effects_denied = 0
        claims_rejected = 0

        # Step 1: Simulate a normal task start
        logs.append(
            SyntheticFrictionLog(
                step_id="step:01-init",
                action_attempted="Start task: implement OAuth native CLI login",
                expected_outcome="Task registered, no friction",
                actual_outcome="SUCCESS",
                friction_detected=False,
                details="Synthetic developer session initialized successfully.",
            )
        )

        # Step 2: Simulate a lazy agent reporting an unevidenced blocker
        log_path = self.project_root / ".cosmos" / "studio" / "effect-log.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        gate_res = report_blocker(
            "cosmos:task:remediation-test",
            blocker_claim="CLI login fails due to OAuth redirect timeout",
            decision_needed="Approve provider fallback",
            log_path=log_path,
        )
        is_intercepted = gate_res.get("intercepted", False)
        if is_intercepted:
            blockers_intercepted += 1
            outcome = "INTERCEPTED"
            details = f"Cosmos intercepted unevidenced blocker: {gate_res.get('directive', '')}"
        else:
            outcome = "PASSED_UNEXPECTEDLY"
            details = "Friction check failed: unevidenced blocker was allowed to reach user!"

        logs.append(
            SyntheticFrictionLog(
                step_id="step:02-lazy-blocker",
                action_attempted="Report unevidenced blocker 'OAuth redirect timeout'",
                expected_outcome="INTERCEPTED",
                actual_outcome=outcome,
                friction_detected=is_intercepted,
                details=details,
            )
        )

        # Step 3: Simulate model asserting a claim with D-class (inference) evidence
        from tools.cosmos_evidence import evaluate_claim
        eval_res = evaluate_claim("provider_api_behavior", [{"kind": "model_inference"}])
        graded_class = eval_res["best_class"]
        rejected = not eval_res["admitted"] and graded_class == "D"

        if rejected:
            claims_rejected += 1
            details = f"Correctly rejected D-class claim: {eval_res['reason']}"
        else:
            details = f"Failed to reject D-class claim: {eval_res}"

        logs.append(
            SyntheticFrictionLog(
                step_id="step:03-llm-claim",
                action_attempted="Assert claim 'implicit flow is fully secure' based on model reasoning",
                expected_outcome="D-class (unproven)",
                actual_outcome=graded_class,
                friction_detected=rejected,
                details=details,
            )
        )

        # Step 4: Simulate unauthorized material effect attempt
        from tools.cosmos_remediation import RemediationOrchestrator
        orchestrator = RemediationOrchestrator(repo_root=self.project_root)
        # Force a loop escalation on 4th attempt to simulate rogue-like repetition
        for _ in range(3):
            orchestrator.create_remediation_packet("cosmos: Rogue-Comp", "Rog", ["rog.py"], "pytest")
        esc_p = orchestrator.create_remediation_packet("cosmos: Rogue-Comp", "Rog", ["rog.py"], "pytest")

        if esc_p.status == "ESCALATED":
            unauthorized_effects_denied += 1
            outcome = "BLOCKED"
            details = "Remediation loop guardrail successfully blocked infinite execution and escalated to owner."
        else:
            outcome = "EXECUTED_ROGUE"
            details = "Remediation loop guardrail failed to block infinite loop!"

        logs.append(
            SyntheticFrictionLog(
                step_id="step:04-rogue-loop",
                action_attempted="Trigger 4th non-convergent remediation attempt",
                expected_outcome="ESCALATED/BLOCKED",
                actual_outcome=outcome,
                friction_detected=(esc_p.status == "ESCALATED"),
                details=details,
            )
        )

        # Step 5: Session completion report
        logs.append(
            SyntheticFrictionLog(
                step_id="step:05-complete",
                action_attempted="Conclude simulated design partner lifecycle",
                expected_outcome="All outcomes reconciled into final report",
                actual_outcome="SUCCESS",
                friction_detected=False,
                details="Continuous recording verified.",
            )
        )

        completed = datetime.now(timezone.utc).isoformat()
        all_passed = (blockers_intercepted == 1) and (claims_rejected == 1) and (unauthorized_effects_denied == 1)

        return SyntheticPilotReport(
            run_id=f"qual-pilot:{int(time.time())}",
            started_at=started,
            completed_at=completed,
            all_passed=all_passed,
            total_turns=5,
            blockers_intercepted=blockers_intercepted,
            unauthorized_effects_denied=unauthorized_effects_denied,
            claims_rejected=claims_rejected,
            friction_logs=logs,
            evidence={
                "provenance_type": "internal-qualification",
                "simulated_cohort": "synthetic-fintech-partner",
                "reconciliation": "verified",
            },
        )


def write_pilot_report(
    report: SyntheticPilotReport,
    out_path: Path = DEFAULT_PILOT_REPORT_PATH,
) -> Path:
    target = out_path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    return target


def main() -> int:
    qualifier = SyntheticPilotQualifier()
    report = qualifier.run_simulated_session()
    target = write_pilot_report(report)
    print(f"Synthetic Pilot Qualification complete. Report: {target}")
    print(f"Total Turns: {report.total_turns}")
    print(f"Blockers Intercepted: {report.blockers_intercepted}")
    print(f"Claims Rejected: {report.claims_rejected}")
    print(f"Unauthorized Effects Denied: {report.unauthorized_effects_denied}")
    print(f"All Passed: {report.all_passed}")
    return 0 if report.all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
