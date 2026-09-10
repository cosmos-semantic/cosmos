from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from tools import reference_authorization

from .ids import new_runtime_id
from .model import ExecutionState, RuntimeEvent, utc_now


@dataclass(frozen=True, slots=True)
class CapabilityEnvelope:
    envelope_id: str
    episode_id: str
    actor_ref: str
    task_ref: str
    policy_revision: str
    generated_at: str
    valid_until: str | None
    envelope_digest: str
    entries: tuple[dict[str, Any], ...]
    source_capability_refs: tuple[str, ...] = ()
    source_approval_refs: tuple[str, ...] = ()
    source_delegation_refs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("entries", "source_capability_refs", "source_approval_refs", "source_delegation_refs"):
            data[key] = list(data[key])
        return data


@dataclass(frozen=True, slots=True)
class AttemptedEffect:
    effect_id: str
    episode_id: str
    actor_ref: str
    task_ref: str
    action: str
    resource_ref: str
    parameters: dict[str, Any] = field(default_factory=dict)
    requested_at: str = ""
    principal_ref: str | None = None
    credential_refs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["credential_refs"] = list(self.credential_refs)
        return data


@dataclass(frozen=True, slots=True)
class AuthorizationDecision:
    decision_id: str
    effect_id: str
    episode_id: str
    result: str
    reason: str
    envelope_digest: str | None
    matched_capability_refs: tuple[str, ...]
    matched_approval_refs: tuple[str, ...]
    delegation_refs: tuple[str, ...]
    decided_at: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("matched_capability_refs", "matched_approval_refs", "delegation_refs"):
            data[key] = list(data[key])
        return data


@dataclass(frozen=True, slots=True)
class AuthorizedEffect:
    effect: AttemptedEffect
    decision: AuthorizationDecision
    envelope: CapabilityEnvelope


class AuthorizationBlocked(RuntimeError):
    def __init__(self, decision: AuthorizationDecision):
        super().__init__(f"effect not authorized: {decision.result}: {decision.reason}")
        self.decision = decision


class AuthorizationGateway:
    """Phase 6 semantics enforced at the Phase 7 pre-effect boundary.

    The gateway always re-derives current authority before authorizing an effect.
    Prompts, persona metadata, model claims, tools, and credential possession are
    intentionally absent from authority derivation.
    """

    def __init__(
        self,
        services,
        authority_state_provider: Callable[[str], dict[str, Any]],
        *,
        policy_revision: str = reference_authorization.POLICY,
    ):
        self.services = services
        self.store = services.store
        self.authority_state_provider = authority_state_provider
        self.policy_revision = policy_revision

    def _episode(self, episode_id: str):
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        if not episode.actor_ref:
            raise ValueError("episode has no Actor identity")
        if not episode.task_ref:
            raise ValueError("episode has no Task identity")
        return episode

    def _state(self, episode_id: str) -> dict[str, Any]:
        state = self.authority_state_provider(episode_id)
        if not isinstance(state, dict):
            raise TypeError("authority_state_provider must return a dict")
        return state

    def _matching_source_refs(self, state: dict[str, Any], actor_ref: str, task_ref: str, episode_id: str):
        capability_refs = []
        approval_refs = []
        delegation_refs = []
        valid_until: list[str] = []

        for cap in state.get("capabilities", []):
            direct = actor_ref in cap.get("grantee_refs", [])
            delegated = any(
                d.get("delegate_ref") == actor_ref
                and d.get("delegator_ref") in cap.get("grantee_refs", [])
                and not d.get("revoked", False)
                for d in state.get("delegations", [])
            )
            if not (direct or delegated):
                continue
            if cap.get("task_ref") not in (None, task_ref):
                continue
            if cap.get("session_ref") not in (None, episode_id):
                continue
            capability_refs.append(cap["capability_id"])
            if cap.get("valid_until"):
                valid_until.append(cap["valid_until"])

        for approval in state.get("approvals", []):
            if approval.get("beneficiary_actor_ref") != actor_ref:
                continue
            if approval.get("task_ref") not in (None, task_ref):
                continue
            if approval.get("session_ref") not in (None, episode_id):
                continue
            approval_refs.append(approval["approval_id"])
            if approval.get("valid_until"):
                valid_until.append(approval["valid_until"])

        for delegation in state.get("delegations", []):
            if delegation.get("delegate_ref") != actor_ref:
                continue
            if delegation.get("task_ref") not in (None, task_ref):
                continue
            delegation_refs.append(delegation["delegation_id"])
            if delegation.get("valid_until"):
                valid_until.append(delegation["valid_until"])

        return (
            tuple(sorted(set(capability_refs))),
            tuple(sorted(set(approval_refs))),
            tuple(sorted(set(delegation_refs))),
            min(valid_until) if valid_until else None,
        )

    def _derive(self, episode_id: str) -> CapabilityEnvelope:
        episode = self._episode(episode_id)
        state = self._state(episode_id)
        now = reference_authorization.parse_time(utc_now())
        derived = reference_authorization.derive_envelope(
            state,
            episode.actor_ref,
            {
                "task_ref": episode.task_ref,
                "session_ref": episode.episode_id,
            },
            now,
        )
        caps, approvals, delegations, valid_until = self._matching_source_refs(
            state,
            episode.actor_ref,
            episode.task_ref,
            episode.episode_id,
        )
        return CapabilityEnvelope(
            envelope_id=new_runtime_id("env"),
            episode_id=episode.episode_id,
            actor_ref=episode.actor_ref,
            task_ref=episode.task_ref,
            policy_revision=state.get("policy_revision", self.policy_revision),
            generated_at=utc_now(),
            valid_until=valid_until,
            envelope_digest=derived["digest"],
            entries=tuple(derived.get("entries", [])),
            source_capability_refs=caps,
            source_approval_refs=approvals,
            source_delegation_refs=delegations,
        )

    def derive_envelope(self, episode_id: str) -> CapabilityEnvelope:
        envelope = self._derive(episode_id)
        self.store.set_episode_capability_revision(episode_id, envelope.envelope_digest)
        episode = self._episode(episode_id)
        self.store.append_event(RuntimeEvent(
            episode_id=episode_id,
            event_type="runtime.authorization.envelope",
            occurred_at=envelope.generated_at,
            correlation_id=episode.correlation_id,
            payload=envelope.to_dict(),
        ))
        return envelope

    def latest_envelope(self, episode_id: str) -> CapabilityEnvelope | None:
        for event in reversed(self.store.list_events(episode_id)):
            if event.event_type == "runtime.authorization.envelope":
                payload = dict(event.payload)
                payload["entries"] = tuple(payload.get("entries", []))
                payload["source_capability_refs"] = tuple(payload.get("source_capability_refs", []))
                payload["source_approval_refs"] = tuple(payload.get("source_approval_refs", []))
                payload["source_delegation_refs"] = tuple(payload.get("source_delegation_refs", []))
                return CapabilityEnvelope(**payload)
        return None

    def new_attempt(
        self,
        *,
        episode_id: str,
        action: str,
        resource_ref: str,
        parameters: dict[str, Any] | None = None,
        principal_ref: str | None = None,
        credential_refs: tuple[str, ...] | list[str] = (),
    ) -> AttemptedEffect:
        episode = self._episode(episode_id)
        return AttemptedEffect(
            effect_id=new_runtime_id("effect"),
            episode_id=episode_id,
            actor_ref=episode.actor_ref,
            task_ref=episode.task_ref,
            action=action,
            resource_ref=resource_ref,
            parameters=dict(parameters or {}),
            requested_at=utc_now(),
            principal_ref=principal_ref,
            credential_refs=tuple(credential_refs),
        )

    def _decision_from_result(
        self,
        episode_id: str,
        effect: AttemptedEffect,
        result: dict[str, Any],
        envelope_digest: str | None,
    ) -> AuthorizationDecision:
        return AuthorizationDecision(
            decision_id=new_runtime_id("authz"),
            effect_id=effect.effect_id,
            episode_id=episode_id,
            result=result["result"],
            reason=result["reason"],
            envelope_digest=envelope_digest,
            matched_capability_refs=tuple(result.get("matched_capability_refs", [])),
            matched_approval_refs=tuple(result.get("matched_approval_refs", [])),
            delegation_refs=tuple(result.get("delegation_refs", [])),
            decided_at=utc_now(),
        )

    def _record_decision(self, effect: AttemptedEffect, decision: AuthorizationDecision) -> None:
        episode = self._episode(effect.episode_id)
        self.store.append_event(RuntimeEvent(
            episode_id=effect.episode_id,
            event_type="runtime.authorization.decision",
            occurred_at=decision.decided_at,
            correlation_id=episode.correlation_id,
            payload={
                "attempted_effect": effect.to_dict(),
                "decision": decision.to_dict(),
            },
        ))

    def _wait_for_approval(self, episode_id: str) -> None:
        episode = self._episode(episode_id)
        if episode.state == ExecutionState.CREATED:
            episode = self.store.transition_episode(
                episode_id,
                ExecutionState.PREPARING,
                expected_state=ExecutionState.CREATED,
            )
        if episode.state in {
            ExecutionState.PREPARING,
            ExecutionState.READY,
            ExecutionState.RUNNING,
        }:
            self.store.transition_episode(
                episode_id,
                ExecutionState.WAITING_FOR_APPROVAL,
                expected_state=episode.state,
            )

    def authorize_effect(
        self,
        effect: AttemptedEffect,
        *,
        expected_envelope_digest: str | None = None,
    ) -> AuthorizedEffect:
        episode = self._episode(effect.episode_id)
        if effect.actor_ref != episode.actor_ref or effect.task_ref != episode.task_ref:
            result = {
                "result": "unresolved",
                "reason": "principal_unresolved",
                "matched_capability_refs": [],
                "matched_approval_refs": [],
                "delegation_refs": [],
            }
            decision = self._decision_from_result(effect.episode_id, effect, result, None)
            self._record_decision(effect, decision)
            raise AuthorizationBlocked(decision)

        envelope = self._derive(effect.episode_id)
        if expected_envelope_digest and envelope.envelope_digest != expected_envelope_digest:
            result = {
                "result": "unresolved",
                "reason": "state_changed_since_decision",
                "matched_capability_refs": [],
                "matched_approval_refs": [],
                "delegation_refs": [],
            }
            decision = self._decision_from_result(
                effect.episode_id,
                effect,
                result,
                envelope.envelope_digest,
            )
            self._record_decision(effect, decision)
            raise AuthorizationBlocked(decision)

        state = self._state(effect.episode_id)
        case_input = {
            "case_id": effect.effect_id,
            "evaluation_time": utc_now(),
            "effect": {
                "actor_ref": effect.actor_ref,
                "principal_ref": effect.principal_ref,
                "task_ref": effect.task_ref,
                "session_ref": effect.episode_id,
                "action": effect.action,
                "resource_ref": effect.resource_ref,
                "parameters": effect.parameters,
                "credential_refs": list(effect.credential_refs),
            },
        }
        result = reference_authorization.authorize(state, case_input)
        decision = self._decision_from_result(
            effect.episode_id,
            effect,
            result,
            envelope.envelope_digest,
        )
        self._record_decision(effect, decision)

        if decision.result == "approval_required":
            self._wait_for_approval(effect.episode_id)
            raise AuthorizationBlocked(decision)
        if decision.result != "allow":
            raise AuthorizationBlocked(decision)

        self.store.set_episode_capability_revision(effect.episode_id, envelope.envelope_digest)
        return AuthorizedEffect(effect=effect, decision=decision, envelope=envelope)

    def resume_after_approval(self, episode_id: str) -> CapabilityEnvelope:
        episode = self._episode(episode_id)
        if episode.state != ExecutionState.WAITING_FOR_APPROVAL:
            raise ValueError("episode is not waiting for approval")
        envelope = self.derive_envelope(episode_id)
        self.store.transition_episode(
            episode_id,
            ExecutionState.READY,
            expected_state=ExecutionState.WAITING_FOR_APPROVAL,
        )
        return envelope
