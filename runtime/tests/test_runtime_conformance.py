from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRegistry,
    ActorRequest,
    ActorResponse,
    AdapterRegistry,
    AdapterResult,
    AuthorizationGateway,
    CandidateProposal,
    CompletionDecision,
    DeterministicActorAdapter,
    EvidenceRecord,
    ExecutionEngine,
    LearningMaintenanceBridge,
    ModelProfile,
    ModelRouter,
    ObjectiveRequest,
    RoutingRequest,
    RuntimeConfig,
    build_services,
)
from runtime.cosmos_runtime.ids import new_runtime_id
from runtime.cosmos_runtime.model import ExecutionState, utc_now


ROOT = Path(__file__).resolve().parents[2]
GRAPH_PATH = ROOT / "fixtures" / "developer" / "graph.json"
ACTOR = "cosmos:01990000-0002-7000-8000-000000000001"
AUTH = "cosmos:01990000-0002-7000-8000-000000000003"
TOOL = "tool:echo"


class RuntimeConformanceTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.services = build_services(RuntimeConfig(
            database_path=Path(self.tempdir.name) / "runtime.sqlite3",
            environment_ref="cosmos:developer",
        ))
        self.graph = json.loads(GRAPH_PATH.read_text())

    def tearDown(self):
        self.tempdir.cleanup()

    def intake_and_bind(self, key="conformance"):
        intake = self.services.intake_objective(ObjectiveRequest(
            objective="Update authentication with verified bounded execution.",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:developer",
            environment_revision="graph-v1",
            scope_refs=[AUTH],
            idempotency_key=key,
            completion_criteria=["independent verification passes"],
            evidence_criteria=["verified execution evidence"],
        ))
        runtime_input = self.services.bind_context(
            episode_id=intake.episode_id,
            graph_records=self.graph,
            graph_revision="graph-v1",
        )
        return intake, runtime_input

    def verification_hook(self, episode_id):
        def verify(task, effects, evidence, artifacts):
            return [EvidenceRecord(
                evidence_ref=new_runtime_id("verify"),
                episode_id=episode_id,
                evidence_kind="verification",
                source_ref=task.task_ref,
                data={"verified_performed_effects": [effect.performed_effect_id for effect in effects]},
                verified=True,
                recorded_at=utc_now(),
            )]
        return verify

    @staticmethod
    def completion(task, effects, evidence, artifacts):
        refs = tuple(e.evidence_ref for e in evidence if e.evidence_kind == "verification" and e.verified)
        return CompletionDecision(
            verified=bool(refs),
            reason="independent verification present" if refs else "verification missing",
            evidence_refs=refs,
        )

    def test_full_objective_to_candidate_learning_and_maintenance_handoff(self):
        intake, runtime_input = self.intake_and_bind()
        profile_a = ModelProfile(
            adapter_id="test-fast",
            provider="deterministic",
            model="model-a",
            context_capacity=32000,
            cost_rank=1,
            latency_rank=1,
            reliability=0.95,
        )
        profile_b = ModelProfile(
            adapter_id="test-deep",
            provider="deterministic",
            model="model-b",
            context_capacity=200000,
            cost_rank=3,
            latency_rank=3,
            reliability=0.99,
        )
        actor_a = DeterministicActorAdapter(profile_a, responses=[
            ActorResponse(
                action_requests=(ActionRequest(
                    request_id="call-1",
                    action="tool.invoke",
                    resource_ref=TOOL,
                    parameters={"value": "verified"},
                    tool_name="echo",
                ),),
                finish_reason="tool_calls",
            ),
            ActorResponse(text="execution finished", finish_reason="stop"),
        ])
        registry = ActorRegistry([
            actor_a,
            DeterministicActorAdapter(profile_b),
        ])
        router = ModelRouter(registry)
        actor, route = router.resolve(RoutingRequest(
            modalities=("text",),
            required_context_capacity=len(json.dumps(runtime_input.to_dict())),
        ))
        self.assertEqual(route.adapter_id, "test-fast")

        authority_state = {
            "policy_revision": "conformance:1",
            "capabilities": [{
                "capability_id": "cap:echo",
                "grantee_refs": [ACTOR],
                "action": "tool.invoke",
                "decision": "allow",
                "resources": [TOOL],
                "constraints": {},
                "task_ref": intake.task.task_ref,
            }],
            "approvals": [],
            "delegations": [],
        }
        authorization = AuthorizationGateway(self.services, lambda _: authority_state)
        envelope = authorization.derive_envelope(intake.episode_id)

        adapters = AdapterRegistry()
        adapters.register("tool.invoke", lambda authorized: AdapterResult(
            actual_action="tool.invoke",
            actual_resource_ref=TOOL,
            actual_parameters=dict(authorized.effect.parameters),
            output={"receipt": "echo:verified"},
            evidence=({
                "kind": "tool_receipt",
                "receipt": "echo:verified",
                "verified": True,
            },),
        ))
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=authorization,
            adapters=adapters,
            verification_hook=self.verification_hook(intake.episode_id),
            completion_verifier=self.completion,
        )
        summary = engine.run(
            episode_id=intake.episode_id,
            actor_request=ActorRequest.from_runtime_input(
                runtime_input,
                metadata={
                    "routing_decision": route.to_dict(),
                    "envelope_digest": envelope.envelope_digest,
                },
            ),
            expected_envelope_digest=envelope.envelope_digest,
        )
        self.assertTrue(summary.verified_complete)

        bridge = LearningMaintenanceBridge(self.services)
        handoff = bridge.extract_and_queue(
            intake.episode_id,
            lambda source: [CandidateProposal(
                statement="The bounded echo execution produced a verified receipt.",
                knowledge_class="lesson",
                scope_refs=(AUTH,),
                source_kind="execution_observation",
                source_refs=(source.task_ref, source.episode_ref),
                evidence_refs=source.evidence_refs,
                authority_claim="derived",
                provenance_entries=({
                    "relationship": "derived_from",
                    "source_refs": [source.task_ref, source.episode_ref],
                },),
                proposed_by_ref=ACTOR,
            )],
        )
        self.assertEqual(len(handoff.candidates), 1)
        self.assertEqual(handoff.candidates[0].lifecycle_state, "candidate")
        self.assertEqual(handoff.maintenance.status, "queued")
        self.assertFalse(handoff.maintenance.no_learning)
        self.assertIn(intake.task.task_ref, handoff.maintenance.provenance_refs)

        events = self.services.store.list_events(intake.episode_id)
        learning = [e for e in events if e.event_type == "runtime.learning.candidate"]
        self.assertEqual(len(learning), 1)
        self.assertEqual(learning[0].payload["lifecycle_state"], "candidate")
        self.assertFalse(any(
            e.event_type == "runtime.learning.candidate"
            and e.payload.get("lifecycle_state") == "active"
            for e in events
        ))

    def test_denied_effect_never_becomes_performed_effect(self):
        intake, runtime_input = self.intake_and_bind("conformance-denied")
        actor = DeterministicActorAdapter(
            ModelProfile(adapter_id="deny-actor", provider="test", model="test"),
            responses=[
                ActorResponse(
                    action_requests=(ActionRequest(
                        request_id="denied",
                        action="repository.write",
                        resource_ref="repo:unauthorized",
                        parameters={},
                    ),),
                    finish_reason="tool_calls",
                ),
                ActorResponse(text="cannot perform denied write", finish_reason="stop"),
            ],
        )
        authorization = AuthorizationGateway(
            self.services,
            lambda _: {"capabilities": [], "approvals": [], "delegations": []},
        )
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=authorization,
            adapters=AdapterRegistry(),
        )
        summary = engine.run(
            episode_id=intake.episode_id,
            actor_request=ActorRequest.from_runtime_input(runtime_input),
        )
        self.assertFalse(summary.verified_complete)
        events = self.services.store.list_events(intake.episode_id)
        self.assertTrue(any(
            e.event_type == "runtime.authorization.decision"
            and e.payload["decision"]["result"] == "deny"
            for e in events
        ))
        self.assertFalse(any(e.event_type == "runtime.effect.performed" for e in events))

    def test_approval_gated_effect_waits_before_adapter_execution(self):
        intake, runtime_input = self.intake_and_bind("conformance-approval")
        actor = DeterministicActorAdapter(
            ModelProfile(adapter_id="approval-actor", provider="test", model="test"),
            responses=[ActorResponse(
                action_requests=(ActionRequest(
                    request_id="merge",
                    action="repository.merge",
                    resource_ref="repo:protected",
                    parameters={},
                ),),
                finish_reason="tool_calls",
            )],
        )
        state = {
            "capabilities": [{
                "capability_id": "cap:merge",
                "grantee_refs": [ACTOR],
                "action": "repository.merge",
                "decision": "approval_required",
                "resources": ["repo:protected"],
                "constraints": {},
                "task_ref": intake.task.task_ref,
            }],
            "approvals": [],
            "delegations": [],
        }
        authorization = AuthorizationGateway(self.services, lambda _: state)
        adapter_calls = {"count": 0}
        adapters = AdapterRegistry()
        adapters.register("repository.merge", lambda authorized: (
            adapter_calls.__setitem__("count", adapter_calls["count"] + 1)
            or AdapterResult(
                actual_action="repository.merge",
                actual_resource_ref="repo:protected",
            )
        ))
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=authorization,
            adapters=adapters,
        )
        summary = engine.run(
            episode_id=intake.episode_id,
            actor_request=ActorRequest.from_runtime_input(runtime_input),
        )
        self.assertFalse(summary.verified_complete)
        self.assertEqual(adapter_calls["count"], 0)
        self.assertEqual(
            self.services.store.get_episode(intake.episode_id).state,
            ExecutionState.WAITING_FOR_APPROVAL,
        )

    def test_learning_handoff_is_idempotent_and_no_learning_is_valid(self):
        intake, runtime_input = self.intake_and_bind("conformance-no-learning")
        # Complete a no-effect task through independent verification.
        actor = DeterministicActorAdapter(
            ModelProfile(adapter_id="no-learning", provider="test", model="test"),
            responses=[ActorResponse(text="routine work complete", finish_reason="stop")],
        )
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=AuthorizationGateway(
                self.services,
                lambda _: {"capabilities": [], "approvals": [], "delegations": []},
            ),
            adapters=AdapterRegistry(),
            verification_hook=self.verification_hook(intake.episode_id),
            completion_verifier=self.completion,
        )
        summary = engine.run(
            episode_id=intake.episode_id,
            actor_request=ActorRequest.from_runtime_input(runtime_input),
        )
        self.assertTrue(summary.verified_complete)
        bridge = LearningMaintenanceBridge(self.services)
        first = bridge.extract_and_queue(intake.episode_id, lambda source: [])
        second = bridge.extract_and_queue(intake.episode_id, lambda source: [])
        self.assertTrue(first.maintenance.no_learning)
        self.assertEqual(first.maintenance.handoff_id, second.maintenance.handoff_id)
        queued = [
            e for e in self.services.store.list_events(intake.episode_id)
            if e.event_type == "runtime.maintenance.queued"
        ]
        self.assertEqual(len(queued), 1)

    def test_candidate_requires_provenance_and_cannot_request_active_state(self):
        intake, runtime_input = self.intake_and_bind("conformance-provenance")
        actor = DeterministicActorAdapter(
            ModelProfile(adapter_id="prov", provider="test", model="test"),
            responses=[ActorResponse(text="complete", finish_reason="stop")],
        )
        engine = ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=AuthorizationGateway(
                self.services,
                lambda _: {"capabilities": [], "approvals": [], "delegations": []},
            ),
            adapters=AdapterRegistry(),
            verification_hook=self.verification_hook(intake.episode_id),
            completion_verifier=self.completion,
        )
        engine.run(
            episode_id=intake.episode_id,
            actor_request=ActorRequest.from_runtime_input(runtime_input),
        )
        bridge = LearningMaintenanceBridge(self.services)
        with self.assertRaises(ValueError):
            bridge.extract_and_queue(
                intake.episode_id,
                lambda source: [CandidateProposal(
                    statement="Unsupported learning",
                    knowledge_class="lesson",
                    scope_refs=(),
                    source_kind="model_inference",
                    source_refs=(source.episode_ref,),
                    evidence_refs=(),
                    authority_claim="derived",
                    provenance_entries=(),
                    proposed_by_ref=ACTOR,
                )],
            )


if __name__ == "__main__":
    unittest.main()
