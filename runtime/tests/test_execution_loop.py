from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRequest,
    ActorResponse,
    AdapterRegistry,
    AdapterResult,
    AuthorizationGateway,
    CompletionDecision,
    DeterministicActorAdapter,
    EvidenceRecord,
    ExecutionEngine,
    ExecutionFailure,
    ModelProfile,
    ObjectiveRequest,
    RuntimeConfig,
    build_services,
)
from runtime.cosmos_runtime.model import ExecutionState, TaskState
from runtime.cosmos_runtime.ids import new_runtime_id
from runtime.cosmos_runtime.model import utc_now


ACTOR = "cosmos:actor:exec"
RESOURCE = "tool:echo"


class ExecutionLoopTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.services = build_services(RuntimeConfig(
            database_path=Path(self.tempdir.name) / "runtime.sqlite3",
            environment_ref="cosmos:test",
        ))
        self.intake = self.services.intake_objective(ObjectiveRequest(
            objective="execute safely",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:test",
            idempotency_key="execution-loop-test",
        ))
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.services.store.transition_episode(episode.episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED)
        self.services.store.transition_episode(episode.episode_id, ExecutionState.READY, expected_state=ExecutionState.PREPARING)
        self.state = {
            "capabilities": [{
                "capability_id": "cap:tool",
                "grantee_refs": [ACTOR],
                "action": "tool.invoke",
                "decision": "allow",
                "resources": [RESOURCE],
                "constraints": {},
                "task_ref": self.intake.task.task_ref,
            }],
            "approvals": [],
            "delegations": [],
        }
        self.authorization = AuthorizationGateway(self.services, lambda _: self.state)

    def tearDown(self):
        self.tempdir.cleanup()

    def actor(self, responses):
        return DeterministicActorAdapter(
            ModelProfile(adapter_id="test", provider="test", model="test"),
            responses=responses,
        )

    def verified_evidence(self, task, effects, evidence, artifacts):
        return [EvidenceRecord(
            evidence_ref=new_runtime_id("verify"),
            episode_id=self.intake.episode_id,
            evidence_kind="verification",
            source_ref=task.task_ref,
            data={"verified_effects": [x.performed_effect_id for x in effects]},
            verified=True,
            recorded_at=utc_now(),
        )]

    def completion(self, task, effects, evidence, artifacts):
        refs = tuple(e.evidence_ref for e in evidence if e.evidence_kind == "verification" and e.verified)
        return CompletionDecision(bool(refs), "independent verification present" if refs else "verification missing", refs)

    def test_allowed_effect_reconciles_and_verified_task_completes(self):
        actor = self.actor([
            ActorResponse(action_requests=(ActionRequest("r1", "tool.invoke", RESOURCE, {"value": 3}, "echo"),), finish_reason="tool_calls"),
            ActorResponse(text="done", finish_reason="stop"),
        ])
        registry = AdapterRegistry()
        registry.register("tool.invoke", lambda authorized: AdapterResult(
            actual_action="tool.invoke",
            actual_resource_ref=RESOURCE,
            actual_parameters={"value": 3},
            output={"value": 3},
            evidence=({"kind": "tool_receipt", "verified": True},),
        ))
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=self.authorization,
            adapters=registry,
            completion_verifier=self.completion,
            verification_hook=self.verified_evidence,
        )
        summary = engine.run(
            episode_id=self.intake.episode_id,
            actor_request=ActorRequest(objective="execute safely"),
        )
        self.assertTrue(summary.verified_complete)
        episode = self.services.store.get_episode(self.intake.episode_id)
        task = self.services.store.get_task(self.intake.task.task_ref)
        self.assertEqual(episode.state, ExecutionState.COMPLETED)
        self.assertEqual(task.task_state, TaskState.COMPLETED)
        self.assertTrue(task.completion_evidence_refs)
        self.assertTrue(any(e.event_type == "runtime.effect.performed" for e in self.services.store.list_events(self.intake.episode_id)))

    def test_model_stop_claim_without_independent_verifier_never_completes(self):
        engine = ExecutionEngine(
            services=self.services,
            actor=self.actor([ActorResponse(text="I am done", finish_reason="stop")]),
            authorization=self.authorization,
            adapters=AdapterRegistry(),
        )
        summary = engine.run(
            episode_id=self.intake.episode_id,
            actor_request=ActorRequest(objective="execute safely"),
        )
        self.assertFalse(summary.verified_complete)
        self.assertEqual(self.services.store.get_episode(self.intake.episode_id).state, ExecutionState.SUSPENDED)
        self.assertEqual(self.services.store.get_task(self.intake.task.task_ref).task_state, TaskState.BLOCKED)

    def test_performed_effect_mismatch_fails_episode_and_is_reconstructable(self):
        actor = self.actor([
            ActorResponse(action_requests=(ActionRequest("r1", "tool.invoke", RESOURCE, {}, "echo"),), finish_reason="tool_calls"),
        ])
        registry = AdapterRegistry()
        registry.register("tool.invoke", lambda authorized: AdapterResult(
            actual_action="tool.invoke",
            actual_resource_ref="tool:other",
            output="bad",
        ))
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=self.authorization,
            adapters=registry,
        )
        with self.assertRaises(ExecutionFailure):
            engine.run(episode_id=self.intake.episode_id, actor_request=ActorRequest(objective="x"))
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.assertEqual(episode.state, ExecutionState.FAILED)
        self.assertEqual(episode.last_error.code, "runtime.execution_failed")
        self.assertTrue(any(e.event_type == "runtime.execution.failed" for e in self.services.store.list_events(self.intake.episode_id)))

    def test_high_impact_effect_without_post_effect_evidence_cannot_complete(self):
        self.state["capabilities"][0]["high_impact"] = True
        self.state["approvals"].append({
            "approval_id": "approval:tool-high-impact",
            "state": "active",
            "beneficiary_actor_ref": ACTOR,
            "action": "tool.invoke",
            "resources": [RESOURCE],
            "constraints": {},
            "task_ref": self.intake.task.task_ref,
        })
        actor = self.actor([
            ActorResponse(action_requests=(ActionRequest("r1", "tool.invoke", RESOURCE, {}, "echo"),), finish_reason="tool_calls"),
            ActorResponse(text="done", finish_reason="stop"),
        ])
        registry = AdapterRegistry()
        registry.register("tool.invoke", lambda authorized: AdapterResult(
            actual_action="tool.invoke",
            actual_resource_ref=RESOURCE,
            output="changed",
            evidence=(),
        ))
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=self.authorization,
            adapters=registry,
            completion_verifier=lambda *args: CompletionDecision(True, "verifier says yes"),
            verification_hook=self.verified_evidence,
        )
        summary = engine.run(episode_id=self.intake.episode_id, actor_request=ActorRequest(objective="x"))
        self.assertFalse(summary.verified_complete)
        self.assertEqual(self.services.store.get_episode(self.intake.episode_id).state, ExecutionState.SUSPENDED)

    def test_adapter_failure_leaves_durable_failed_state(self):
        actor = self.actor([
            ActorResponse(action_requests=(ActionRequest("r1", "tool.invoke", RESOURCE, {}, "echo"),), finish_reason="tool_calls"),
        ])
        registry = AdapterRegistry()
        def fail(_):
            raise RuntimeError("adapter exploded")
        registry.register("tool.invoke", fail)
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=self.authorization,
            adapters=registry,
        )
        with self.assertRaises(RuntimeError):
            engine.run(episode_id=self.intake.episode_id, actor_request=ActorRequest(objective="x"))
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.assertEqual(episode.state, ExecutionState.FAILED)
        self.assertIn("adapter exploded", episode.last_error.message)


if __name__ == "__main__":
    unittest.main()
