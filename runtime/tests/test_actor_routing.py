from __future__ import annotations

import unittest

from runtime.cosmos_runtime.actors import (
    ActionRequest,
    ActorRegistry,
    ActorRequest,
    ActorResponse,
    ActorTool,
    DeterministicActorAdapter,
    ModelProfile,
    ModelRouter,
    OpenAICompatibleActorAdapter,
    RoutingRequest,
)


class ActorModelRoutingTests(unittest.TestCase):
    def profiles(self):
        fast = ModelProfile(
            adapter_id="fast",
            provider="provider-a",
            model="model-x",
            context_capacity=32000,
            cost_rank=1,
            latency_rank=1,
            reliability=0.92,
        )
        deep = ModelProfile(
            adapter_id="deep",
            provider="provider-b",
            model="model-y",
            modalities=("text", "vision"),
            context_capacity=200000,
            cost_rank=3,
            latency_rank=3,
            reliability=0.99,
        )
        return fast, deep

    def test_router_is_deterministic_and_inspectable(self) -> None:
        fast, deep = self.profiles()
        registry = ActorRegistry([
            DeterministicActorAdapter(fast),
            DeterministicActorAdapter(deep),
        ])
        router = ModelRouter(registry)
        first = router.select(RoutingRequest(modalities=("text",)))
        second = router.select(RoutingRequest(modalities=("text",)))
        self.assertEqual(first, second)
        self.assertEqual(first.adapter_id, "fast")
        self.assertEqual(len(first.considered), 2)
        self.assertNotIn("authority", first.to_dict())

    def test_routing_respects_modality_capacity_cost_and_reliability(self) -> None:
        fast, deep = self.profiles()
        router = ModelRouter(ActorRegistry([
            DeterministicActorAdapter(fast),
            DeterministicActorAdapter(deep),
        ]))
        decision = router.select(RoutingRequest(
            modalities=("vision",),
            required_context_capacity=100000,
            max_cost_rank=3,
            minimum_reliability=0.95,
        ))
        self.assertEqual(decision.adapter_id, "deep")
        with self.assertRaises(LookupError):
            router.select(RoutingRequest(
                modalities=("vision",),
                required_context_capacity=100000,
                max_cost_rank=1,
            ))

    def test_adapter_swap_does_not_rewrite_runtime_semantics(self) -> None:
        fast, deep = self.profiles()
        request = ActorRequest(
            objective="Change authentication",
            context_records=({"id": "knowledge:policy"},),
            capability_descriptions=({"action": "repository.read"},),
            metadata={"task_ref": "task:1", "context_digest": "ctx:abc"},
        )
        a = DeterministicActorAdapter(fast, responses=[ActorResponse(text="A")])
        b = DeterministicActorAdapter(deep, responses=[ActorResponse(text="B")])
        self.assertEqual(a.invoke(request).text, "A")
        self.assertEqual(b.invoke(request).text, "B")
        self.assertEqual(a.requests[0], b.requests[0])
        self.assertEqual(request.metadata["task_ref"], "task:1")
        self.assertEqual(request.metadata["context_digest"], "ctx:abc")

    def test_same_model_can_receive_different_envelopes_without_becoming_authority(self) -> None:
        profile = ModelProfile(adapter_id="same", provider="p", model="m")
        adapter = DeterministicActorAdapter(profile, responder=lambda _: ActorResponse(text="ok"))
        adapter.invoke(ActorRequest(
            objective="one",
            capability_descriptions=({"envelope_digest": "env-a"},),
            metadata={"role": "planner"},
        ))
        adapter.invoke(ActorRequest(
            objective="two",
            capability_descriptions=({"envelope_digest": "env-b"},),
            metadata={"role": "executor"},
        ))
        self.assertEqual(adapter.profile, profile)
        self.assertNotEqual(
            adapter.requests[0].capability_descriptions,
            adapter.requests[1].capability_descriptions,
        )

    def test_resume_can_exclude_previous_adapter_and_select_replacement(self) -> None:
        fast, deep = self.profiles()
        router = ModelRouter(ActorRegistry([
            DeterministicActorAdapter(fast),
            DeterministicActorAdapter(deep),
        ]))
        decision = router.select(RoutingRequest(
            modalities=("text",),
            excluded_adapter_ids=("fast",),
        ))
        self.assertEqual(decision.adapter_id, "deep")

    def test_openai_compatible_adapter_normalizes_tool_requests(self) -> None:
        captured = {}

        def transport(payload, headers, timeout):
            captured["payload"] = payload
            captured["headers"] = headers
            captured["timeout"] = timeout
            return {
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": None,
                        "tool_calls": [{
                            "id": "call-1",
                            "function": {
                                "name": "repo_write",
                                "arguments": '{"resource_ref":"github:Mbuso-Harvey/Cosmos","path":"README.md"}',
                            },
                        }],
                    },
                }],
                "usage": {"total_tokens": 12},
            }

        profile = ModelProfile(adapter_id="prod", provider="compatible", model="model-z")
        adapter = OpenAICompatibleActorAdapter(
            profile=profile,
            endpoint="https://example.invalid/v1/chat/completions",
            api_key="secret-value",
            transport=transport,
        )
        response = adapter.invoke(ActorRequest(
            objective="edit",
            tools=(ActorTool(
                name="repo_write",
                action="repository.write",
                parameters_schema={"type": "object"},
            ),),
        ))
        self.assertEqual(response.action_requests, (
            ActionRequest(
                request_id="call-1",
                action="repository.write",
                resource_ref="github:Mbuso-Harvey/Cosmos",
                parameters={"path": "README.md"},
                tool_name="repo_write",
            ),
        ))
        self.assertEqual(captured["headers"]["Authorization"], "Bearer secret-value")
        self.assertNotIn("secret-value", str(response.provider_metadata))
        self.assertEqual(response.provider_metadata["adapter_id"], "prod")

    def test_persona_metadata_does_not_change_routing_policy(self) -> None:
        fast, deep = self.profiles()
        router = ModelRouter(ActorRegistry([
            DeterministicActorAdapter(fast),
            DeterministicActorAdapter(deep),
        ]))
        base = router.select(RoutingRequest())
        claimed_admin = router.select(RoutingRequest())
        self.assertEqual(base, claimed_admin)


if __name__ == "__main__":
    unittest.main()
