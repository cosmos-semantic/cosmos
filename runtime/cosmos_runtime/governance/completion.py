"""Completion certification for Cosmos (Task GOV-02).

"Done" is a system state, not a model statement. A task is complete only
when a deterministic state machine reaches CERTIFIED, guarded by:

    CompletionStateMachine — legal transitions, no skipping stages
    VerificationGate       — machine-verifiable evidence per check
    GitLifecycleGate       — commit/push/PR/merge enforcement when required
    LaunchReadinessGate    — readiness verified independently of implementation

The CompletionCertificate bundles all gate evidence with content hashes so
a third party can re-verify the certificate without trusting the issuer.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


def compute_hash(content: str) -> str:
    """SHA-256 hex digest of a string."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CompletionState(Enum):
    """Ordered completion lifecycle states."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    IMPLEMENTATION_DONE = "implementation_done"
    VERIFIED = "verified"
    GIT_LIFECYCLE_DONE = "git_lifecycle_done"
    LAUNCH_READY = "launch_ready"
    CERTIFIED = "certified"


# Legal transitions; any move not listed here is rejected.
ALLOWED_TRANSITIONS = {
    CompletionState.PENDING: {CompletionState.IN_PROGRESS},
    CompletionState.IN_PROGRESS: {CompletionState.IMPLEMENTATION_DONE},
    CompletionState.IMPLEMENTATION_DONE: {
        CompletionState.IN_PROGRESS,   # rework
        CompletionState.VERIFIED,
    },
    CompletionState.VERIFIED: {
        CompletionState.IN_PROGRESS,   # verification later invalidated
        CompletionState.GIT_LIFECYCLE_DONE,
    },
    CompletionState.GIT_LIFECYCLE_DONE: {
        CompletionState.IN_PROGRESS,   # rework after lifecycle violations
        CompletionState.LAUNCH_READY,
    },
    CompletionState.LAUNCH_READY: {
        CompletionState.IN_PROGRESS,   # readiness voided
        CompletionState.CERTIFIED,
    },
    CompletionState.CERTIFIED: set(),  # terminal
}


class CompletionStateMachine:
    """Deterministic state machine; illegal transitions raise ValueError."""

    def __init__(self):
        self.state = CompletionState.PENDING
        self.history: List[Dict[str, str]] = [
            {"state": self.state.value, "at": utc_now_iso()}
        ]

    def transition(self, target: CompletionState) -> CompletionState:
        if target not in ALLOWED_TRANSITIONS[self.state]:
            raise ValueError(
                "illegal transition %s -> %s" % (self.state.value, target.value)
            )
        self.state = target
        self.history.append({"state": target.value, "at": utc_now_iso()})
        return self.state

    @property
    def is_terminal(self) -> bool:
        return self.state == CompletionState.CERTIFIED


@dataclass
class EvidenceItem:
    """A single piece of machine-verifiable evidence.

    digest = sha256(f"{kind}|{command}|{exit_code}|{result}")
    Any tampering with fields invalidates the digest.
    """
    kind: str          # e.g. "test_run", "lint", "commit", "pr_merged"
    command: str       # the deterministic verification command or git ref
    exit_code: int
    result: str        # captured output summary or artifact reference
    timestamp: str = ""

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = utc_now_iso()

    @property
    def digest(self) -> str:
        return compute_hash(
            "%s|%s|%s|%s" % (self.kind, self.command, self.exit_code, self.result)
        )

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "command": self.command,
            "exit_code": self.exit_code,
            "result": self.result,
            "timestamp": self.timestamp,
            "digest": self.digest,
        }


@dataclass
class GateOutcome:
    """Outcome of a completion gate check."""
    gate: str
    passed: bool
    reasons: List[str] = field(default_factory=list)
    evidence: List[EvidenceItem] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "gate": self.gate,
            "passed": self.passed,
            "reasons": list(self.reasons),
            "evidence": [e.to_dict() for e in self.evidence],
        }


class VerificationGate:
    """Implementation completion requires passing machine evidence.

    Every required check (e.g. 'unit_tests', 'lint') must be backed by an
    EvidenceItem with exit_code == 0. A claimed pass without evidence, or
    evidence for an unrequired check in place of a required one, fails.
    """

    name = "verification"

    def __init__(self, required_checks: Optional[List[str]] = None):
        self.required_checks = required_checks or ["unit_tests"]

    def evaluate(
        self,
        required: Optional[List[str]] = None,
        evidence: List[EvidenceItem] = (),
    ) -> GateOutcome:
        checks = required or self.required_checks
        by_kind: Dict[str, List[EvidenceItem]] = {}
        for item in evidence:
            by_kind.setdefault(item.kind, []).append(item)

        reasons: List[str] = []
        for check in checks:
            items = by_kind.get(check, [])
            if not items:
                reasons.append("no evidence for required check %r" % check)
            elif not any(item.ok for item in items):
                reasons.append(
                    "all evidence for %r has non-zero exit code" % check
                )

        return GateOutcome(
            gate=self.name,
            passed=not reasons,
            reasons=reasons or ["all required checks have passing evidence"],
            evidence=list(evidence),
        )


class GitLifecycleGate:
    """Git lifecycle enforcement when the workflow requires it.

    Required steps (e.g. commit -> push -> pr -> merge) must be backed by
    evidence in ORDER. If git is not required, the gate passes with an
    explicit record that the lifecycle was waived.
    """

    name = "git_lifecycle"
    STEP_ORDER = ("commit", "push", "pr", "merge")

    def evaluate(
        self,
        required_steps: Optional[List[str]] = None,
        evidence: List[EvidenceItem] = (),
    ) -> GateOutcome:
        if not required_steps:
            return GateOutcome(
                gate=self.name,
                passed=True,
                reasons=["git lifecycle not required for this work"],
                evidence=list(evidence),
            )

        unknown = [s for s in required_steps if s not in self.STEP_ORDER]
        if unknown:
            return GateOutcome(
                gate=self.name,
                passed=False,
                reasons=["unknown git lifecycle steps: %s" % ", ".join(unknown)],
                evidence=list(evidence),
            )

        # Evidence kind matches step name, e.g. kind="commit".
        completed = [item.kind for item in evidence if item.ok]

        reasons: List[str] = []
        for step in required_steps:
            if step not in completed:
                reasons.append("missing passing evidence for git step %r" % step)

        # Order enforcement: recorded evidence order must respect lifecycle order.
        positions = [
            (self.STEP_ORDER.index(item.kind), i)
            for i, item in enumerate(evidence)
            if item.kind in self.STEP_ORDER
        ]
        for (rank_a, idx_a), (rank_b, idx_b) in zip(positions, positions[1:]):
            if rank_b < rank_a:
                reasons.append(
                    "git steps out of order at evidence index %d" % idx_b
                )

        return GateOutcome(
            gate=self.name,
            passed=not reasons,
            reasons=reasons or ["all required git steps evidenced in order"],
            evidence=list(evidence),
        )


class LaunchReadinessGate:
    """Readiness is verified independently of implementation completion.

    Each readiness condition must carry its own passing evidence; reusing
    implementation-verification evidence kinds is not accepted here —
    readiness is about deployment surfaces, not tests.
    """

    name = "launch_readiness"

    def __init__(
        self,
        required_conditions: Optional[List[str]] = None,
        allowed_evidence_kinds: Optional[List[str]] = None,
    ):
        self.required_conditions = required_conditions or []
        # Readiness evidence kinds distinct from implementation checks.
        self.allowed_evidence_kinds = allowed_evidence_kinds or [
            "preflight", "smoke_test", "config_check", "rollback_plan",
        ]

    def evaluate(
        self,
        evidence: List[EvidenceItem] = (),
    ) -> GateOutcome:
        reasons: List[str] = []

        invalid = [
            item.kind for item in evidence
            if item.kind not in self.allowed_evidence_kinds
        ]
        if invalid:
            reasons.append(
                "evidence kinds not admissible for readiness: %s"
                % ", ".join(sorted(set(invalid)))
            )

        valid = [item for item in evidence
                 if item.kind in self.allowed_evidence_kinds and item.ok]

        for condition in self.required_conditions:
            matched = [e for e in valid if e.result.startswith(condition)]
            if not matched:
                reasons.append(
                    "readiness condition %r has no passing evidence" % condition
                )

        return GateOutcome(
            gate=self.name,
            passed=not reasons,
            reasons=reasons or ["launch readiness independently verified"],
            evidence=list(evidence),
        )



@dataclass
class CompletionCertificate:
    """Machine-verifiable certificate of task completion.

    certificate_hash chains: task_id, every gate outcome digest ordering,
    and every evidence digest. Re-verifiable via verify_certificate().
    """
    task_id: str
    issued_at: str
    gate_outcomes: List[GateOutcome]
    state_history: List[Dict[str, str]]
    certificate_hash: str = ""

    def __post_init__(self):
        if not self.certificate_hash:
            self.certificate_hash = self._compute_hash()

    def _compute_hash(self) -> str:
        payload = {
            "task_id": self.task_id,
            "issued_at": self.issued_at,
            "gates": [o.to_dict() for o in self.gate_outcomes],
            "history": self.state_history,
        }
        return compute_hash(json.dumps(payload, sort_keys=True))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "issued_at": self.issued_at,
            "certificate_hash": self.certificate_hash,
            "gates": [o.to_dict() for o in self.gate_outcomes],
            "history": self.state_history,
        }


def verify_certificate(cert: CompletionCertificate) -> bool:
    """Re-verify a certificate: hash intact and every evidence item passes."""
    if cert.certificate_hash != cert._compute_hash():
        return False
    for outcome in cert.gate_outcomes:
        if not outcome.passed:
            return False
        for item in outcome.evidence:
            if not item.ok:
                return False
    return True


class CompletionCertifier:
    """Drives the completion lifecycle and issues certificates.

    certify() advances the state machine through every designated stage.
    Any gate failure leaves the machine in its current state and returns
    the failing outcomes — completion is never claimed on partial evidence.
    """

    def __init__(
        self,
        verification_gate: Optional[VerificationGate] = None,
        git_gate: Optional[GitLifecycleGate] = None,
        readiness_gate: Optional[LaunchReadinessGate] = None,
    ):
        self.verification_gate = verification_gate or VerificationGate()
        self.git_gate = git_gate or GitLifecycleGate()
        self.readiness_gate = readiness_gate or LaunchReadinessGate()

    def certify(
        self,
        task_id: str,
        verification_evidence: List[EvidenceItem],
        git_required_steps: Optional[List[str]] = None,
        git_evidence: List[EvidenceItem] = (),
        readiness_evidence: List[EvidenceItem] = (),
    ) -> Dict[str, Any]:
        machine = CompletionStateMachine()
        outcomes: List[GateOutcome] = []

        def fail(outcome: GateOutcome) -> Dict[str, Any]:
            return {
                "task_id": task_id,
                "certified": False,
                "failed_gate": outcome.gate,
                "reasons": outcome.reasons,
                "state": machine.state.value,
                "gate_outcomes": [o.to_dict() for o in outcomes + [outcome]],
            }

        # 1. Implementation stage
        machine.transition(CompletionState.IN_PROGRESS)
        machine.transition(CompletionState.IMPLEMENTATION_DONE)

        # 2. Verification gate
        verification = self.verification_gate.evaluate(
            evidence=verification_evidence)
        if not verification.passed:
            machine.transition(CompletionState.IN_PROGRESS)
            return fail(verification)
        outcomes.append(verification)
        machine.transition(CompletionState.VERIFIED)

        # 3. Git lifecycle gate
        git = self.git_gate.evaluate(
            required_steps=git_required_steps, evidence=git_evidence)
        if not git.passed:
            return fail(git)
        outcomes.append(git)
        machine.transition(CompletionState.GIT_LIFECYCLE_DONE)

        # 4. Launch readiness gate (independent of implementation evidence)
        readiness = self.readiness_gate.evaluate(evidence=readiness_evidence)
        if not readiness.passed:
            return fail(readiness)
        outcomes.append(readiness)
        machine.transition(CompletionState.LAUNCH_READY)

        # 5. Certification
        machine.transition(CompletionState.CERTIFIED)
        certificate = CompletionCertificate(
            task_id=task_id,
            issued_at=utc_now_iso(),
            gate_outcomes=outcomes,
            state_history=machine.history,
        )
        return {
            "task_id": task_id,
            "certified": True,
            "state": machine.state.value,
            "certificate": certificate.to_dict(),
            "verifiable": verify_certificate(certificate),
        }

