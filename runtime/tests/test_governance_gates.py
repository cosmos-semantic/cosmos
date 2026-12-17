"""Unit tests for Cosmos governance gates."""

import unittest

from runtime.cosmos_runtime.governance.gates import (
    ChangeClass,
    ContextSufficiencyGate,
    ExecutionRequest,
    Gate,
    GatePipeline,
    GateVerdict,
    PermissionGate,
    PlanContinuationGate,
    ResponseGate,
    RiskGate,
    RiskLevel,
    UserInterruptionGate,
)
from runtime.cosmos_runtime.governance.scope_types import Scope


class TestPlanContinuationGate(unittest.TestCase):
    """Plan continuation must be deterministic; no unnecessary pauses."""

    def setUp(self):
        self.gate = PlanContinuationGate()

    def test_approved_plan_with_tasks_passes(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="implement", plan_approved=True, plan_tasks_remaining=3))
        self.assertEqual(r.verdict, GateVerdict.PASS)
        self.assertEqual(r.evidence["tasks_remaining"], 3)

    def test_completed_plan_blocks(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="implement", plan_approved=True, plan_tasks_remaining=0))
        self.assertEqual(r.verdict, GateVerdict.BLOCK)

    def test_scope_expansion_without_plan_requires_confirmation(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="implement", change_class=ChangeClass.C))
        self.assertEqual(r.verdict, GateVerdict.REQUIRE_CONFIRMATION)

    def test_scope_reduction_without_plan_requires_confirmation(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="implement", change_class=ChangeClass.D))
        self.assertEqual(r.verdict, GateVerdict.REQUIRE_CONFIRMATION)

    def test_class_a_and_b_pass_without_plan(self):
        for cls in (ChangeClass.A, ChangeClass.B):
            r = self.gate.evaluate(ExecutionRequest(
                action="fix", change_class=cls))
            self.assertEqual(r.verdict, GateVerdict.PASS, cls)

    def test_is_deterministic(self):
        req = ExecutionRequest(
            action="x", plan_approved=True, plan_tasks_remaining=1)
        r1 = self.gate.evaluate(req)
        r2 = self.gate.evaluate(req)
        self.assertEqual(r1.to_dict(), r2.to_dict())


class TestContextSufficiencyGate(unittest.TestCase):
    """Never answer with retrievable-but-missing context."""

    def setUp(self):
        self.gate = ContextSufficiencyGate()

    def test_all_requirements_satisfied(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="answer",
            context_requirements=["file", "doc"],
            retrieved_context=[{"kind": "file", "path": "a.py"},
                               {"kind": "doc", "path": "b.md"}],
        ))
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_missing_requirement_blocks_with_missing_list(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="answer",
            context_requirements=["file", "doc"],
            retrieved_context=[{"kind": "file", "path": "a.py"}],
        ))
        self.assertEqual(r.verdict, GateVerdict.REQUIRE_CONTEXT)
        self.assertEqual(r.evidence["missing"], ["doc"])

    def test_empty_requirements_passes(self):
        r = self.gate.evaluate(ExecutionRequest(action="answer"))
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_none_requirement_is_noop(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="answer", context_requirements=["none"],
            retrieved_context=[]))
        self.assertEqual(r.verdict, GateVerdict.PASS)


class TestUserInterruptionGate(unittest.TestCase):
    """Model questions that are resolvable must be suppressed."""

    def setUp(self):
        self.gate = UserInterruptionGate()

    def test_no_question_passes(self):
        r = self.gate.evaluate(ExecutionRequest(action="answer"))
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_resolvable_question_suppresses_interruption_without_blocking(self):
        # Reconciliation fix (PR #261 snapshot triage, 2026-09-18): this gate
        # previously returned GateVerdict.BLOCK here, which GatePipeline
        # .overall_verdict() treats as the single worst outcome across every
        # gate — a "don't bother the user, just answer" case would have
        # halted the whole pipeline instead of letting it proceed.
        r = self.gate.evaluate(ExecutionRequest(
            action="answer",
            proposed_question="Where is scopes.py?",
            question_resolvable=True,
        ))
        self.assertEqual(r.verdict, GateVerdict.SUPPRESS_INTERRUPTION)
        self.assertNotEqual(r.verdict, GateVerdict.BLOCK)
        self.assertIn({"question": "Where is scopes.py?"}, [r.evidence])

    def test_genuine_decision_routes_to_operator(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="answer",
            proposed_question="Deploy to production now?",
            question_resolvable=False,
        ))
        self.assertEqual(r.verdict, GateVerdict.REQUIRE_CONFIRMATION)


class TestRiskGate(unittest.TestCase):
    """Risk boundaries are respected and escalate properly."""

    def setUp(self):
        self.gate = RiskGate()

    def test_low_risk_local_passes(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="read", risk_level=RiskLevel.LOW))
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_destructive_escalates_to_high(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="delete", risk_level=RiskLevel.LOW, destructive=True))
        self.assertEqual(r.verdict, GateVerdict.REQUIRE_CONFIRMATION)
        self.assertEqual(r.evidence["effective_risk"], "high")

    def test_secrets_escalate_to_critical(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="vault", risk_level=RiskLevel.LOW, touches_secrets=True))
        self.assertEqual(r.verdict, GateVerdict.REQUIRE_CONFIRMATION)
        self.assertEqual(r.evidence["effective_risk"], "critical")

    def test_external_escalates_to_medium(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="call", risk_level=RiskLevel.LOW, external=True,
            plan_approved=True))
        self.assertEqual(r.evidence["effective_risk"], "medium")
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_medium_without_plan_needs_confirmation(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="modify", risk_level=RiskLevel.MEDIUM))
        self.assertEqual(r.verdict, GateVerdict.REQUIRE_CONFIRMATION)



class TestPermissionGate(unittest.TestCase):
    """Scope boundary enforcement is hard and absolute."""

    def setUp(self):
        self.gate = PermissionGate()
        self.repo_scope = Scope(
            organization_id="org-a", team_id="t1", project_id="p1",
            repository_id="r1",
        )

    def test_no_action_scope_passes(self):
        r = self.gate.evaluate(ExecutionRequest(action="x"))
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_contained_scope_passes(self):
        inside = Scope(
            organization_id="org-a", team_id="t1", project_id="p1",
            repository_id="r1", sandbox_id="s1",
        )
        r = self.gate.evaluate(ExecutionRequest(
            action="x",
            request_scope=self.repo_scope,
            action_scope=inside,
        ))
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_outside_scope_blocks(self):
        outside = Scope(organization_id="org-b")
        r = self.gate.evaluate(ExecutionRequest(
            action="x",
            request_scope=self.repo_scope,
            action_scope=outside,
        ))
        self.assertEqual(r.verdict, GateVerdict.BLOCK)

    def test_no_permission_held_fails_closed(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="x",
            request_scope=None,
            action_scope=Scope(organization_id="org-a"),
        ))
        self.assertEqual(r.verdict, GateVerdict.BLOCK)


class TestResponseGate(unittest.TestCase):
    """Outputs are checked before reaching the user."""

    def setUp(self):
        self.gate = ResponseGate()

    def test_no_response_passes(self):
        r = self.gate.evaluate(ExecutionRequest(action="x"))
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_clean_response_passes(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="x", response_text="Implemented in gates.py, see tests."))
        self.assertEqual(r.verdict, GateVerdict.PASS)

    def test_secret_material_is_blocked(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="x",
            response_text="Use this header: Bearer abc123",
        ))
        self.assertEqual(r.verdict, GateVerdict.BLOCK)

    def test_completion_claim_without_evidence_is_blocked(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="x",
            response_text="All tests pass now.",
            retrieved_context=[],
        ))
        self.assertEqual(r.verdict, GateVerdict.BLOCK)

    def test_completion_claim_with_retrieval_evidence_passes(self):
        r = self.gate.evaluate(ExecutionRequest(
            action="x",
            response_text="All tests pass now.",
            retrieved_context=[{"kind": "test_run", "result": "ok"}],
        ))
        self.assertEqual(r.verdict, GateVerdict.PASS)


class TestGatePipeline(unittest.TestCase):
    """Pipeline runs in order and is fail-closed."""

    def test_all_pass(self):
        req = ExecutionRequest(
            action="implement",
            change_class=ChangeClass.A,
            risk_level=RiskLevel.LOW,
        )
        results = GatePipeline().evaluate(req)
        self.assertTrue(all(r.passed for r in results))
        self.assertEqual(
            GatePipeline.overall_verdict(results), GateVerdict.PASS)

    def test_first_block_wins(self):
        req = ExecutionRequest(
            action="deploy", plan_approved=True, plan_tasks_remaining=0,
        )
        results = GatePipeline().evaluate(req)
        self.assertEqual(
            GatePipeline.overall_verdict(results), GateVerdict.BLOCK)

    def test_gate_malfunction_fails_closed(self):
        class BrokenGate(Gate):
            name = "broken"

            def evaluate(self, request):
                raise RuntimeError("boom")

        pipeline = GatePipeline(gates=[BrokenGate()])
        results = pipeline.evaluate(ExecutionRequest(action="x"))
        self.assertEqual(results[0].verdict, GateVerdict.BLOCK)
        self.assertIn("malfunction", results[0].reasons[0])

    def test_empty_pipeline_blocks(self):
        self.assertEqual(
            GatePipeline.overall_verdict([]), GateVerdict.BLOCK)

    def test_verdict_precedence(self):
        results = []
        for gate_cls in GatePipeline.DEFAULT_ORDER:
            gate = gate_cls()
            req = ExecutionRequest(
                action="x",
                context_requirements=["doc"],
                proposed_question="ok?",
                question_resolvable=True,
                response_text="Bearer token",
            )
            results.append(gate.evaluate(req))
        self.assertEqual(
            GatePipeline.overall_verdict(results), GateVerdict.BLOCK)

    def test_resolvable_question_does_not_halt_the_pipeline(self):
        # Regression for the fix above: an otherwise-clean request whose only
        # notable fact is a resolvable proposed question must let execution
        # proceed (PASS-equivalent), not report the pipeline's single worst
        # outcome as BLOCK. Proven to fail on pre-fix code (asserted BLOCK).
        req = ExecutionRequest(
            action="implement",
            change_class=ChangeClass.A,
            risk_level=RiskLevel.LOW,
            proposed_question="Where is scopes.py?",
            question_resolvable=True,
        )
        results = GatePipeline().evaluate(req)
        overall = GatePipeline.overall_verdict(results)
        self.assertNotEqual(overall, GateVerdict.BLOCK)
        self.assertIn(overall, (GateVerdict.PASS, GateVerdict.SUPPRESS_INTERRUPTION))
        interruption_result = next(r for r in results if r.gate == "user_interruption")
        self.assertEqual(interruption_result.verdict, GateVerdict.SUPPRESS_INTERRUPTION)


if __name__ == "__main__":
    unittest.main()

