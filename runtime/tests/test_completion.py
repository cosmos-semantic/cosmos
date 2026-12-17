"""Unit tests for Cosmos completion certification."""

import unittest

from runtime.cosmos_runtime.governance.completion import (
    CompletionCertificate,
    CompletionCertifier,
    CompletionState,
    CompletionStateMachine,
    EvidenceItem,
    GitLifecycleGate,
    LaunchReadinessGate,
    VerificationGate,
    verify_certificate,
)


def ev(kind: str, exit_code: int = 0, command: str = "cmd",
       result: str = "ok") -> EvidenceItem:
    return EvidenceItem(kind=kind, command=command,
                        exit_code=exit_code, result=result)


class TestCompletionStateMachine(unittest.TestCase):
    """Legal transitions only; no skipping stages."""

    def test_happy_path(self):
        m = CompletionStateMachine()
        self.assertEqual(m.state, CompletionState.PENDING)
        for target in (CompletionState.IN_PROGRESS,
                       CompletionState.IMPLEMENTATION_DONE,
                       CompletionState.VERIFIED,
                       CompletionState.GIT_LIFECYCLE_DONE,
                       CompletionState.LAUNCH_READY,
                       CompletionState.CERTIFIED):
            m.transition(target)
        self.assertTrue(m.is_terminal)
        self.assertEqual(len(m.history), 7)

    def test_illegal_skip_rejected(self):
        m = CompletionStateMachine()
        with self.assertRaises(ValueError):
            m.transition(CompletionState.VERIFIED)

    def test_certified_is_terminal(self):
        m = CompletionStateMachine()
        for target in (CompletionState.IN_PROGRESS,
                       CompletionState.IMPLEMENTATION_DONE,
                       CompletionState.VERIFIED,
                       CompletionState.GIT_LIFECYCLE_DONE,
                       CompletionState.LAUNCH_READY,
                       CompletionState.CERTIFIED):
            m.transition(target)
        with self.assertRaises(ValueError):
            m.transition(CompletionState.IN_PROGRESS)

    def test_rework_regression_allowed(self):
        m = CompletionStateMachine()
        m.transition(CompletionState.IN_PROGRESS)
        m.transition(CompletionState.IMPLEMENTATION_DONE)
        m.transition(CompletionState.IN_PROGRESS)  # rework
        self.assertEqual(m.state, CompletionState.IN_PROGRESS)


class TestEvidenceItem(unittest.TestCase):
    """Evidence items carry tamper-evident digests."""

    def test_digest_stable(self):
        a = ev("unit_tests", 0, "pytest", "42 passed")
        b = ev("unit_tests", 0, "pytest", "42 passed")
        self.assertEqual(a.digest, b.digest)

    def test_digest_changes_on_tamper(self):
        a = ev("unit_tests", 0, "pytest", "42 passed")
        b = ev("unit_tests", 1, "pytest", "42 passed")
        self.assertNotEqual(a.digest, b.digest)

    def test_ok_flag(self):
        self.assertTrue(ev("x", 0).ok)
        self.assertFalse(ev("x", 1).ok)

    def test_timestamp_auto_set(self):
        self.assertTrue(ev("x").timestamp)


class TestVerificationGate(unittest.TestCase):
    """Completion requires passing evidence for every required check."""

    def test_required_check_with_passing_evidence(self):
        gate = VerificationGate(required_checks=["unit_tests"])
        out = gate.evaluate(evidence=[ev("unit_tests", 0)])
        self.assertTrue(out.passed)

    def test_missing_evidence_fails(self):
        gate = VerificationGate(required_checks=["unit_tests"])
        out = gate.evaluate(evidence=[])
        self.assertFalse(out.passed)
        self.assertTrue(any("unit_tests" in r for r in out.reasons))

    def test_failing_evidence_fails(self):
        gate = VerificationGate(required_checks=["unit_tests"])
        out = gate.evaluate(evidence=[ev("unit_tests", 1)])
        self.assertFalse(out.passed)

    def test_wrong_kind_does_not_substitute(self):
        gate = VerificationGate(required_checks=["unit_tests"])
        out = gate.evaluate(evidence=[ev("lint", 0)])
        self.assertFalse(out.passed)

    def test_multiple_required_checks(self):
        gate = VerificationGate(required_checks=["unit_tests", "lint"])
        out = gate.evaluate(evidence=[ev("unit_tests", 0), ev("lint", 0)])
        self.assertTrue(out.passed)


class TestGitLifecycleGate(unittest.TestCase):
    """Git lifecycle enforced when required; order matters."""

    def setUp(self):
        self.gate = GitLifecycleGate()

    def test_not_required_passes(self):
        self.assertTrue(self.gate.evaluate(required_steps=None).passed)

    def test_full_lifecycle_in_order(self):
        out = self.gate.evaluate(
            required_steps=["commit", "push", "pr", "merge"],
            evidence=[ev("commit", 0, "git commit", "abc123"),
                      ev("push", 0, "git push", "origin/main"),
                      ev("pr", 0, "gh pr", "pr-7"),
                      ev("merge", 0, "gh merge", "merged")],
        )
        self.assertTrue(out.passed)

    def test_missing_step_fails(self):
        out = self.gate.evaluate(
            required_steps=["commit", "push"],
            evidence=[ev("commit", 0)],
        )
        self.assertFalse(out.passed)

    def test_out_of_order_fails(self):
        out = self.gate.evaluate(
            required_steps=["commit", "merge"],
            evidence=[ev("merge", 0), ev("commit", 0)],
        )
        self.assertFalse(out.passed)

    def test_failed_step_fails(self):
        out = self.gate.evaluate(
            required_steps=["commit"],
            evidence=[ev("commit", 1)],
        )
        self.assertFalse(out.passed)

    def test_unknown_step_fails(self):
        out = self.gate.evaluate(required_steps=["ship_it"], evidence=[])
        self.assertFalse(out.passed)


class TestLaunchReadinessGate(unittest.TestCase):
    """Readiness verified independently of implementation evidence."""

    def test_no_conditions_passes(self):
        self.assertTrue(LaunchReadinessGate().evaluate(evidence=[]).passed)

    def test_condition_with_valid_evidence_passes(self):
        gate = LaunchReadinessGate(required_conditions=["smoke-passes"])
        out = gate.evaluate(evidence=[ev("smoke_test", 0, "smoke", "smoke-passes")])
        self.assertTrue(out.passed)

    def test_implementation_evidence_rejected(self):
        gate = LaunchReadinessGate(required_conditions=["smoke-passes"])
        out = gate.evaluate(evidence=[ev("unit_tests", 0, "t", "smoke-passes")])
        self.assertFalse(out.passed)
        self.assertTrue(any("not admissible" in r for r in out.reasons))

    def test_missing_condition_fails(self):
        gate = LaunchReadinessGate(required_conditions=["smoke-passes"])
        out = gate.evaluate(evidence=[ev("preflight", 0, "pre", "other")])
        self.assertFalse(out.passed)



class TestCompletionCertifier(unittest.TestCase):
    """End-to-end certification with machine-verifiable certificates."""

    def _passing_kwargs(self):
        return dict(
            verification_evidence=[ev("unit_tests", 0, "pytest", "86 passed")],
            git_required_steps=["commit", "push"],
            git_evidence=[ev("commit", 0, "git commit", "abc123"),
                          ev("push", 0, "git push", "origin/main")],
            readiness_evidence=[ev("smoke_test", 0, "smoke", "boot-passes")],
        )

    def _certifier(self):
        return CompletionCertifier(
            readiness_gate=LaunchReadinessGate(
                required_conditions=["boot-passes"]),
        )

    def test_full_certification(self):
        result = self._certifier().certify("task-1", **self._passing_kwargs())
        self.assertTrue(result["certified"])
        self.assertEqual(result["state"], "certified")
        cert = result["certificate"]
        self.assertTrue(cert["certificate_hash"])
        self.assertEqual(
            len([g["gate"] for g in cert["gates"]]), 3)
        self.assertTrue(result["verifiable"])

    def test_failing_verification_not_certified(self):
        result = self._certifier().certify(
            "task-2", verification_evidence=[ev("unit_tests", 1)])
        self.assertFalse(result["certified"])
        self.assertEqual(result["failed_gate"], "verification")
        self.assertEqual(result["state"], "in_progress")

    def test_failing_git_not_certified(self):
        kwargs = self._passing_kwargs()
        kwargs["git_evidence"] = [ev("commit", 0)]
        result = self._certifier().certify("task-3", **kwargs)
        self.assertFalse(result["certified"])
        self.assertEqual(result["failed_gate"], "git_lifecycle")
        self.assertEqual(result["state"], "verified")  # advancement stopped

    def test_failing_readiness_not_certified(self):
        kwargs = self._passing_kwargs()
        kwargs["readiness_evidence"] = ev_list = []
        result = self._certifier().certify("task-4", **kwargs)
        self.assertFalse(result["certified"])
        self.assertEqual(result["failed_gate"], "launch_readiness")

    def test_no_git_requirement_skips_lifecycle(self):
        kwargs = self._passing_kwargs()
        kwargs["git_required_steps"] = None
        kwargs["git_evidence"] = []
        result = self._certifier().certify("task-5", **kwargs)
        self.assertTrue(result["certified"])

    def test_partial_failure_never_claims_done(self):
        """No failure path may yield 'certified': True."""
        for evidence in ([], [ev("unit_tests", 1)], [ev("lint", 0)]):
            result = CompletionCertifier().certify(
                "task-x", verification_evidence=evidence)
            self.assertFalse(result["certified"])


class TestCertificateVerification(unittest.TestCase):
    """Certificates are machine-re-verifiable."""

    def setUp(self):
        certifier = CompletionCertifier(
            readiness_gate=LaunchReadinessGate(
                required_conditions=["boot-passes"]),
        )
        self.result = certifier.certify(
            "task-9",
            verification_evidence=[ev("unit_tests", 0)],
            git_required_steps=["commit"],
            git_evidence=[ev("commit", 0)],
            readiness_evidence=[ev("smoke_test", 0, "smoke", "boot-passes")],
        )

    def rebuild(self) -> CompletionCertificate:
        data = self.result["certificate"]
        outcomes = []
        for g in data["gates"]:
            items = [EvidenceItem(
                kind=e["kind"], command=e["command"],
                exit_code=e["exit_code"], result=e["result"],
                timestamp=e["timestamp"],
            ) for e in g["evidence"]]
            from runtime.cosmos_runtime.governance.completion import GateOutcome
            outcomes.append(GateOutcome(
                gate=g["gate"], passed=g["passed"],
                reasons=g["reasons"], evidence=items))
        return CompletionCertificate(
            task_id=data["task_id"], issued_at=data["issued_at"],
            gate_outcomes=outcomes, state_history=data["history"],
            certificate_hash=data["certificate_hash"],
        )

    def test_rebuilt_certificate_verifies(self):
        self.assertTrue(verify_certificate(self.rebuild()))

    def test_tampered_certificate_fails(self):
        cert = self.rebuild()
        cert.gate_outcomes[0].evidence[0].result = "tampered"
        # Recompute is an attacker attempt to reforge; original hash survives
        # in the serialized artifact, so compare against it instead.
        original_hash = self.result["certificate"]["certificate_hash"]
        self.assertNotEqual(cert._compute_hash(), original_hash)

    def test_failed_gate_fails_verification(self):
        cert = self.rebuild()
        cert.gate_outcomes[0].passed = False
        cert.certificate_hash = ""  # force recompute to defeat hash check
        cert.certificate_hash = cert._compute_hash()
        self.assertFalse(verify_certificate(cert))


if __name__ == "__main__":
    unittest.main()

