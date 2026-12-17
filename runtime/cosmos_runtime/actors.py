from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


@dataclass(frozen=True, slots=True)
class ModelProfile:
    adapter_id: str
    provider: str
    model: str
    modalities: tuple[str, ...] = ("text",)
    context_capacity: int = 8192
    cost_rank: float = 1.0
    latency_rank: float = 1.0
    reliability: float = 0.9
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "provider": self.provider,
            "model": self.model,
            "modalities": list(self.modalities),
            "context_capacity": self.context_capacity,
            "cost_rank": self.cost_rank,
            "latency_rank": self.latency_rank,
            "reliability": self.reliability,
            "available": self.available,
        }


@dataclass(frozen=True, slots=True)
class ActorTool:
    name: str
    action: str
    description: str = ""
    parameters_schema: dict[str, Any] = field(default_factory=dict)
    resource_parameter: str = "resource_ref"


@dataclass(frozen=True, slots=True)
class ActionRequest:
    request_id: str
    action: str
    resource_ref: str
    parameters: dict[str, Any] = field(default_factory=dict)
    tool_name: str | None = None


@dataclass(frozen=True, slots=True)
class ActorRequest:
    objective: str
    context_records: tuple[dict[str, Any], ...] = ()
    capability_descriptions: tuple[dict[str, Any], ...] = ()
    execution_status: str = "ready"
    tools: tuple[ActorTool, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_runtime_input(
        cls,
        runtime_input,
        *,
        tools: list[ActorTool] | tuple[ActorTool, ...] = (),
        metadata: dict[str, Any] | None = None,
    ) -> "ActorRequest":
        return cls(
            objective=runtime_input.objective,
            context_records=tuple(runtime_input.context_records),
            capability_descriptions=tuple(runtime_input.capability_descriptions),
            execution_status=runtime_input.execution_status,
            tools=tuple(tools),
            metadata=dict(metadata or {}),
        )


@dataclass(frozen=True, slots=True)
class ActorResponse:
    text: str | None = None
    action_requests: tuple[ActionRequest, ...] = ()
    finish_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    timing_ms: int | None = None
    provider_metadata: dict[str, Any] = field(default_factory=dict)


class ActorAdapter(Protocol):
    @property
    def profile(self) -> ModelProfile: ...

    def invoke(self, request: ActorRequest) -> ActorResponse: ...


class DeterministicActorAdapter:
    """Scriptable provider-neutral adapter used by runtime tests and deterministic flows."""

    def __init__(
        self,
        profile: ModelProfile,
        responses: list[ActorResponse] | tuple[ActorResponse, ...] | None = None,
        responder: Callable[[ActorRequest], ActorResponse] | None = None,
    ):
        self._profile = profile
        self._responses = list(responses or [])
        self._responder = responder
        self.requests: list[ActorRequest] = []

    @property
    def profile(self) -> ModelProfile:
        return self._profile

    def invoke(self, request: ActorRequest) -> ActorResponse:
        self.requests.append(request)
        if self._responder is not None:
            return self._responder(request)
        if not self._responses:
            return ActorResponse(text="", finish_reason="stop")
        return self._responses.pop(0)


class OpenAICompatibleActorAdapter:
    """Production-capable adapter for OpenAI-compatible chat-completions endpoints.

    Provider-specific message/tool syntax is contained here and normalized into
    Cosmos ActorRequest/ActorResponse structures. API key material is used only
    in the request header and is never returned in provider metadata.
    """

    def __init__(
        self,
        *,
        profile: ModelProfile,
        endpoint: str,
        api_key: str | None = None,
        timeout_seconds: float = 60.0,
        transport: Callable[[dict[str, Any], dict[str, str], float], dict[str, Any]] | None = None,
    ):
        self._profile = profile
        self.endpoint = endpoint.rstrip("/")
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    @property
    def profile(self) -> ModelProfile:
        return self._profile

    def _tool_payload(self, tool: ActorTool) -> dict[str, Any]:
        schema = dict(tool.parameters_schema)
        if "type" not in schema:
            schema = {"type": "object", "properties": schema, "additionalProperties": True}
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": schema,
            },
        }

    def _payload(self, request: ActorRequest) -> dict[str, Any]:
        runtime_payload = {
            "objective": request.objective,
            "context_records": list(request.context_records),
            "capability_descriptions": list(request.capability_descriptions),
            "execution_status": request.execution_status,
            "metadata": request.metadata,
        }
        payload: dict[str, Any] = {
            "model": self.profile.model,
            "messages": [
                {
                    "role": "user",
                    "content": json.dumps(runtime_payload, sort_keys=True),
                }
            ],
        }
        if request.tools:
            payload["tools"] = [self._tool_payload(t) for t in request.tools]
        return payload

    def _send(self, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        if self._transport is not None:
            return self._transport(payload, headers, self.timeout_seconds)
        body = json.dumps(payload).encode()
        req = urllib.request.Request(
            self.endpoint,
            data=body,
            method="POST",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=self.timeout_seconds) as response:
            return json.loads(response.read().decode("utf-8"))

    def invoke(self, request: ActorRequest) -> ActorResponse:
        payload = self._payload(request)
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        started = time.monotonic()
        raw = self._send(payload, headers)
        elapsed = int((time.monotonic() - started) * 1000)

        choices = raw.get("choices") or []
        choice = choices[0] if choices else {}
        message = choice.get("message") or {}
        by_name = {tool.name: tool for tool in request.tools}
        normalized: list[ActionRequest] = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            name = function.get("name")
            spec = by_name.get(name)
            if spec is None:
                raise ValueError(f"provider requested unknown tool: {name}")
            raw_arguments = function.get("arguments") or "{}"
            arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else dict(raw_arguments)
            if spec.resource_parameter not in arguments:
                raise ValueError(
                    f"tool request {name} omitted required resource parameter {spec.resource_parameter}"
                )
            resource_ref = str(arguments.pop(spec.resource_parameter))
            normalized.append(ActionRequest(
                request_id=str(call.get("id") or f"tool:{len(normalized)}"),
                action=spec.action,
                resource_ref=resource_ref,
                parameters=arguments,
                tool_name=name,
            ))

        return ActorResponse(
            text=message.get("content"),
            action_requests=tuple(normalized),
            finish_reason=choice.get("finish_reason"),
            usage=dict(raw.get("usage") or {}),
            timing_ms=elapsed,
            provider_metadata={
                "adapter_id": self.profile.adapter_id,
                "provider": self.profile.provider,
                "model": self.profile.model,
            },
        )


@dataclass(frozen=True, slots=True)
class RoutingRequest:
    modalities: tuple[str, ...] = ("text",)
    required_context_capacity: int = 0
    max_cost_rank: float | None = None
    allowed_adapter_ids: tuple[str, ...] = ()
    excluded_adapter_ids: tuple[str, ...] = ()
    prefer_latency: bool = False
    minimum_reliability: float = 0.0


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    adapter_id: str
    provider: str
    model: str
    score: float
    considered: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "provider": self.provider,
            "model": self.model,
            "score": self.score,
            "considered": list(self.considered),
        }


class ActorRegistry:
    def __init__(self, adapters: list[ActorAdapter] | tuple[ActorAdapter, ...] = ()):
        self._adapters: dict[str, ActorAdapter] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: ActorAdapter) -> None:
        adapter_id = adapter.profile.adapter_id
        if adapter_id in self._adapters:
            raise ValueError(f"duplicate actor adapter: {adapter_id}")
        self._adapters[adapter_id] = adapter

    def get(self, adapter_id: str) -> ActorAdapter:
        try:
            return self._adapters[adapter_id]
        except KeyError as exc:
            raise KeyError(f"unknown actor adapter: {adapter_id}") from exc

    def profiles(self) -> tuple[ModelProfile, ...]:
        return tuple(
            self._adapters[key].profile
            for key in sorted(self._adapters)
        )


class ModelRouter:
    """Deterministic policy-based router. Routing has no authority semantics."""

    def __init__(self, registry: ActorRegistry):
        self.registry = registry

    def select(self, request: RoutingRequest) -> RoutingDecision:
        allowed = set(request.allowed_adapter_ids)
        excluded = set(request.excluded_adapter_ids)
        required_modalities = set(request.modalities)
        considered: list[dict[str, Any]] = []
        eligible: list[tuple[float, ModelProfile]] = []

        for profile in self.registry.profiles():
            reasons: list[str] = []
            if not profile.available:
                reasons.append("unavailable")
            if allowed and profile.adapter_id not in allowed:
                reasons.append("not_allowed_by_routing_policy")
            if profile.adapter_id in excluded:
                reasons.append("excluded")
            if not required_modalities.issubset(set(profile.modalities)):
                reasons.append("modality_mismatch")
            if profile.context_capacity < request.required_context_capacity:
                reasons.append("context_capacity_insufficient")
            if request.max_cost_rank is not None and profile.cost_rank > request.max_cost_rank:
                reasons.append("cost_policy")
            if profile.reliability < request.minimum_reliability:
                reasons.append("reliability_policy")

            score = (
                profile.reliability * 100.0
                - profile.cost_rank * 10.0
                - profile.latency_rank * (8.0 if request.prefer_latency else 3.0)
                + min(profile.context_capacity / 100000.0, 5.0)
            )
            considered.append({
                "adapter_id": profile.adapter_id,
                "eligible": not reasons,
                "reasons": reasons,
                "score": score,
            })
            if not reasons:
                eligible.append((score, profile))

        if not eligible:
            raise LookupError("no actor/model adapter satisfies routing policy")

        eligible.sort(key=lambda item: (-item[0], item[1].adapter_id))
        score, selected = eligible[0]
        return RoutingDecision(
            adapter_id=selected.adapter_id,
            provider=selected.provider,
            model=selected.model,
            score=score,
            considered=tuple(considered),
        )

    def resolve(self, request: RoutingRequest) -> tuple[ActorAdapter, RoutingDecision]:
        decision = self.select(request)
        return self.registry.get(decision.adapter_id), decision
