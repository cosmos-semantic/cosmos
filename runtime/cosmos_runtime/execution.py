from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .actors import ActorAdapter, ActorRequest, ActorResponse
from .authorization import AuthorizationBlocked, AuthorizationGateway, AuthorizedEffect
from .controller import LoopOutcome, ObjectiveLoopController
from .effects import AdapterRegistry, AdapterResult
from .ids import new_runtime_id
from .model import ExecutionState, RESULT_OBSERVED_EVENT, RuntimeErrorInfo, RuntimeEvent, TaskState, utc_now

# LC1.17 — the durable record of objective-level convergence (task ↔ obligation
# agreement actually reached on the live path) and of every disagreement the
# live path refused to let pass silently.
OBJECTIVE_CONVERGED_EVENT = "runtime.objective.converged"
OBJECTIVE_DIVERGENCE_EVENT = "runtime.objective.divergence"


class ExecutionFailure(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    evidence_ref: str
    episode_id: str
    evidence_kind: str
    source_ref: str
    data: dict[str, Any]
    verified: bool
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    artifact_ref: str
    episode_id: str
    source_effect_ref: str
    artifact_kind: str
    location: str
    metadata: dict[str, Any]
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PerformedEffect:
    performed_effect_id: str
    episode_id: str
    attempted_effect_id: str
    authorization_decision_id: str
    actual_action: str
    actual_resource_ref: str
    actual_parameters: dict[str, Any]
    result: str
    started_at: str
    completed_at: str
    evidence_refs: tuple[str, ...] = ()
    artifact_refs: tuple[str, ...] = ()
    high_impact: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["evidence_refs"] = list(self.evidence_refs)
        data["artifact_refs"] = list(self.artifact_refs)
        return data


@dataclass(frozen=True, slots=True)
class CompletionDecision:
    verified: bool
    reason: str
    evidence_refs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExecutionSummary:
    episode_id: str
    task_ref: str
    state: str
    verified_complete: bool
    performed_effect_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    artifact_refs: tuple[str, ...]
    actor_turns: int
    result_summary: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("performed_effect_refs", "evidence_refs", "artifact_refs"):
            data[key] = list(data[key])
        return data


CompletionVerifier = Callable[
    [Any, list[PerformedEffect], list[EvidenceRecord], list[ArtifactRecord]],
    CompletionDecision,
]
VerificationHook = Callable[
    [Any, list[PerformedEffect], list[EvidenceRecord], list[ArtifactRecord]],
    list[EvidenceRecord] | tuple[EvidenceRecord, ...],
]


@dataclass(frozen=True, slots=True)
class PreparedCycle:
    """One real, already-prepared execution episode for the controller's next ACT.

    Supplied lazily by the objective's `prepare` callable so the controller —
    never the caller — decides whether another cycle is needed: intake creates
    the episode, authorization derives the envelope and context binding makes it
    READY, exactly as the live construction sites already do.
    """

    episode_id: str
    actor_request: ActorRequest
    expected_envelope_digest: str | None = None


@dataclass(frozen=True, slots=True)
class SpineCheck:
    """Read-only verdict on a task's obligation link (the LOOP-2 spine)."""

    obligation_ref: str
    present: bool | None   # None = spine not present/readable on this checkout
    state: str | None      # obligation state once present
    detail: str = ""


class ExecutionEngine:
    def __init__(
        self,
        *,
        services,
        actor: ActorAdapter,
        authorization: AuthorizationGateway,
        adapters: AdapterRegistry,
        completion_verifier: CompletionVerifier | None = None,
        verification_hook: VerificationHook | None = None,
        controller: ObjectiveLoopController | None = None,
    ):
        self.services = services
        self.store = services.store
        self.actor = actor
        self.authorization = authorization
        self.adapters = adapters
        self.completion_verifier = completion_verifier
        self.verification_hook = verification_hook
        # LC1.17 — the ObjectiveLoopController is part of the live construction
        # path, not an outside probe: every engine owns the loop that drives its
        # objective path (run_objective), bound to the same services/store.
        self.controller = (
            controller if controller is not None else ObjectiveLoopController(services)
        )

    def _episode(self, episode_id: str):
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        if not episode.task_ref:
            raise ExecutionFailure("episode has no task")
        return episode

    def _event(self, episode_id: str, event_type: str, payload: dict[str, Any]) -> None:
        episode = self._episode(episode_id)
        self.store.append_event(RuntimeEvent(
            episode_id=episode_id,
            event_type=event_type,
            occurred_at=utc_now(),
            correlation_id=episode.correlation_id,
            payload=payload,
        ))

    def _is_high_impact(self, authorized: AuthorizedEffect) -> bool:
        for entry in authorized.envelope.entries:
            if entry.get("action") != authorized.effect.action:
                continue
            if authorized.effect.resource_ref not in entry.get("resources", []):
                continue
            if bool(entry.get("high_impact", False)):
                return True
        return False

    def _record_evidence(
        self,
        episode_id: str,
        source_ref: str,
        evidence: tuple[dict[str, Any], ...],
    ) -> list[EvidenceRecord]:
        records: list[EvidenceRecord] = []
        for item in evidence:
            record = EvidenceRecord(
                evidence_ref=new_runtime_id("evidence"),
                episode_id=episode_id,
                evidence_kind=str(item.get("kind") or "adapter"),
                source_ref=source_ref,
                data=dict(item),
                verified=bool(item.get("verified", True)),
                recorded_at=utc_now(),
            )
            records.append(record)
            self._event(episode_id, "runtime.evidence.recorded", record.to_dict())
        return records

    def _record_artifacts(
        self,
        episode_id: str,
        source_effect_ref: str,
        result: AdapterResult,
    ) -> list[ArtifactRecord]:
        artifacts: list[ArtifactRecord] = []
        output = result.output
        if isinstance(output, dict) and output.get("path"):
            artifact = ArtifactRecord(
                artifact_ref=new_runtime_id("artifact"),
                episode_id=episode_id,
                source_effect_ref=source_effect_ref,
                artifact_kind="file",
                location=str(output["path"]),
                metadata={
                    "actual_action": result.actual_action,
                    "dry_run": result.dry_run,
                    "applied": output.get("applied"),
                },
                recorded_at=utc_now(),
            )
            artifacts.append(artifact)
            self._event(episode_id, "runtime.artifact.recorded", artifact.to_dict())
        return artifacts

    def _reconcile(self, authorized: AuthorizedEffect, result: AdapterResult) -> None:
        effect = authorized.effect
        if result.actual_action != effect.action:
            raise ExecutionFailure(
                f"performed action mismatch: authorized={effect.action} actual={result.actual_action}"
            )
        if result.actual_resource_ref != effect.resource_ref:
            raise ExecutionFailure(
                "performed resource mismatch: "
                f"authorized={effect.resource_ref} actual={result.actual_resource_ref}"
            )
        for key, actual in result.actual_parameters.items():
            if key not in effect.parameters:
                continue
            if effect.parameters[key] != actual:
                raise ExecutionFailure(
                    f"performed parameter mismatch for {key}: "
                    f"authorized={effect.parameters[key]!r} actual={actual!r}"
                )

    def _record_performed(
        self,
        authorized: AuthorizedEffect,
        adapter_result: AdapterResult,
        *,
        started_at: str,
    ) -> tuple[PerformedEffect, list[EvidenceRecord], list[ArtifactRecord]]:
        self._reconcile(authorized, adapter_result)
        evidence = self._record_evidence(
            authorized.effect.episode_id,
            authorized.effect.effect_id,
            adapter_result.evidence,
        )
        artifacts = self._record_artifacts(
            authorized.effect.episode_id,
            authorized.effect.effect_id,
            adapter_result,
        )
        high_impact = self._is_high_impact(authorized)
        outcome = "success"
        if adapter_result.dry_run:
            outcome = "dry_run"
        elif high_impact and not evidence:
            outcome = "evidence_incomplete"

        performed = PerformedEffect(
            performed_effect_id=new_runtime_id("performed"),
            episode_id=authorized.effect.episode_id,
            attempted_effect_id=authorized.effect.effect_id,
            authorization_decision_id=authorized.decision.decision_id,
            actual_action=adapter_result.actual_action,
            actual_resource_ref=adapter_result.actual_resource_ref,
            actual_parameters=dict(adapter_result.actual_parameters),
            result=outcome,
            started_at=started_at,
            completed_at=utc_now(),
            evidence_refs=tuple(x.evidence_ref for x in evidence),
            artifact_refs=tuple(x.artifact_ref for x in artifacts),
            high_impact=high_impact,
        )
        self._event(
            authorized.effect.episode_id,
            "runtime.effect.performed",
            performed.to_dict(),
        )
        return performed, evidence, artifacts

    def _fail(self, episode_id: str, error: Exception, *, category: str = "execution") -> None:
        episode = self._episode(episode_id)
        runtime_error = RuntimeErrorInfo(
            code="runtime.execution_failed",
            message=str(error),
            category=category,
            retryable=False,
        )
        if episode.state not in {
            ExecutionState.FAILED,
            ExecutionState.CANCELLED,
            ExecutionState.COMPLETED,
        }:
            self.store.transition_episode(
                episode_id,
                ExecutionState.FAILED,
                expected_state=episode.state,
                error=runtime_error,
            )
        self._event(episode_id, "runtime.execution.failed", {
            "code": runtime_error.code,
            "message": runtime_error.message,
            "category": runtime_error.category,
        })

    def _summary(
        self,
        episode_id: str,
        *,
        verified_complete: bool,
        effects: list[PerformedEffect],
        evidence: list[EvidenceRecord],
        artifacts: list[ArtifactRecord],
        actor_turns: int,
        result_summary: str,
    ) -> ExecutionSummary:
        episode = self._episode(episode_id)
        summary = ExecutionSummary(
            episode_id=episode_id,
            task_ref=episode.task_ref,
            state=episode.state.value,
            verified_complete=verified_complete,
            performed_effect_refs=tuple(x.performed_effect_id for x in effects),
            evidence_refs=tuple(x.evidence_ref for x in evidence),
            artifact_refs=tuple(x.artifact_ref for x in artifacts),
            actor_turns=actor_turns,
            result_summary=result_summary,
            created_at=utc_now(),
        )
        self._event(episode_id, "runtime.execution.summary", summary.to_dict())
        return summary

    def run(
        self,
        *,
        episode_id: str,
        actor_request: ActorRequest,
        expected_envelope_digest: str | None = None,
        max_turns: int = 8,
    ) -> ExecutionSummary:
        episode = self._episode(episode_id)
        if episode.state != ExecutionState.READY:
            raise ExecutionFailure(
                f"episode must be ready before execution, got {episode.state.value}"
            )
        episode = self.store.transition_episode(
            episode_id,
            ExecutionState.RUNNING,
            expected_state=ExecutionState.READY,
        )
        self.store.set_task_state(episode.task_ref, TaskState.ACTIVE)

        effects: list[PerformedEffect] = []
        evidence: list[EvidenceRecord] = []
        artifacts: list[ArtifactRecord] = []
        tool_results: list[dict[str, Any]] = []
        actor_turns = 0
        final_text = ""

        try:
            for _ in range(max_turns):
                actor_turns += 1
                request = ActorRequest(
                    objective=actor_request.objective,
                    context_records=actor_request.context_records,
                    capability_descriptions=actor_request.capability_descriptions,
                    execution_status="running",
                    tools=actor_request.tools,
                    metadata={
                        **actor_request.metadata,
                        "tool_results": list(tool_results),
                    },
                )
                response: ActorResponse = self.actor.invoke(request)
                final_text = response.text or final_text
                self._event(episode_id, "runtime.actor.response", {
                    "adapter_id": self.actor.profile.adapter_id,
                    "finish_reason": response.finish_reason,
                    "text": (response.text or "")[:4096],
                    "action_requests": [
                        {
                            "request_id": r.request_id,
                            "action": r.action,
                            "resource_ref": r.resource_ref,
                        }
                        for r in response.action_requests
                    ],
                    "usage": response.usage,
                    "timing_ms": response.timing_ms,
                })

                if not response.action_requests:
                    if response.finish_reason in {None, "stop"}:
                        break
                    continue

                for action_request in response.action_requests:
                    attempt = self.authorization.new_attempt(
                        episode_id=episode_id,
                        action=action_request.action,
                        resource_ref=action_request.resource_ref,
                        parameters=action_request.parameters,
                    )
                    try:
                        authorized = self.authorization.authorize_effect(
                            attempt,
                            expected_envelope_digest=expected_envelope_digest,
                        )
                    except AuthorizationBlocked as blocked:
                        tool_results.append({
                            "request_id": action_request.request_id,
                            "status": "authorization_blocked",
                            "result": blocked.decision.result,
                            "reason": blocked.decision.reason,
                        })
                        current = self._episode(episode_id)
                        if current.state == ExecutionState.WAITING_FOR_APPROVAL:
                            return self._summary(
                                episode_id,
                                verified_complete=False,
                                effects=effects,
                                evidence=evidence,
                                artifacts=artifacts,
                                actor_turns=actor_turns,
                                result_summary="waiting for approval",
                            )
                        continue

                    started_at = utc_now()
                    adapter_result = self.adapters.execute(authorized)
                    performed, new_evidence, new_artifacts = self._record_performed(
                        authorized,
                        adapter_result,
                        started_at=started_at,
                    )
                    effects.append(performed)
                    evidence.extend(new_evidence)
                    artifacts.extend(new_artifacts)
                    tool_results.append({
                        "request_id": action_request.request_id,
                        "status": performed.result,
                        "performed_effect_ref": performed.performed_effect_id,
                        "output": adapter_result.output,
                    })

            task = self.store.get_task(episode.task_ref)
            assert task is not None

            if self.verification_hook is not None:
                extra = list(self.verification_hook(task, effects, evidence, artifacts))
                for record in extra:
                    if record.episode_id != episode_id:
                        raise ExecutionFailure("verification evidence belongs to another episode")
                    evidence.append(record)
                    self._event(episode_id, "runtime.evidence.recorded", record.to_dict())

            completion = (
                self.completion_verifier(task, effects, evidence, artifacts)
                if self.completion_verifier is not None
                else CompletionDecision(
                    verified=False,
                    reason="no independent completion verifier configured",
                )
            )

            if any(effect.high_impact and effect.result != "success" for effect in effects):
                completion = CompletionDecision(
                    verified=False,
                    reason="high-impact effect lacks successful post-effect evidence",
                )

            if completion.verified:
                selected_evidence = (
                    list(completion.evidence_refs)
                    if completion.evidence_refs
                    else [record.evidence_ref for record in evidence if record.verified]
                )
                self.store.complete_task(
                    task.task_ref,
                    evidence_refs=selected_evidence,
                    result_summary=final_text or "verified execution completed",
                )
                # Invariant 1 (LOOP-1): observe the result before completing.
                self._event(episode_id, RESULT_OBSERVED_EVENT, {
                    "summary": final_text or "verified execution completed",
                    "evidence_refs": selected_evidence,
                    "verified": True,
                })
                self.store.transition_episode(
                    episode_id,
                    ExecutionState.COMPLETED,
                    expected_state=ExecutionState.RUNNING,
                )
                return self._summary(
                    episode_id,
                    verified_complete=True,
                    effects=effects,
                    evidence=evidence,
                    artifacts=artifacts,
                    actor_turns=actor_turns,
                    result_summary=final_text or "verified execution completed",
                )

            self.store.set_task_state(task.task_ref, TaskState.BLOCKED)
            self.store.transition_episode(
                episode_id,
                ExecutionState.SUSPENDED,
                expected_state=ExecutionState.RUNNING,
            )
            self._event(episode_id, "runtime.completion.unverified", {
                "reason": completion.reason,
                "model_final_text": final_text[:4096],
            })
            return self._summary(
                episode_id,
                verified_complete=False,
                effects=effects,
                evidence=evidence,
                artifacts=artifacts,
                actor_turns=actor_turns,
                result_summary=completion.reason,
            )
        except Exception as exc:
            self._fail(episode_id, exc)
            raise

    # ---- Objective-level path (LC1.17 / LOOP-1 + LOOP-2) ------------------

    def _task_or_raise(self, task_ref: str):
        task = self.store.get_task(task_ref)
        if task is None:
            raise KeyError(f"unknown task: {task_ref}")
        return task

    def check_spine(self, obligation_ref: str) -> SpineCheck:
        """Read-only verdict on the obligation a runtime task executes (LOOP-2).

        Never writes the ledger — the runtime may *read* the spine and refuse a
        broken link, but obligation closure stays with the obligation process.
        The lookup itself is shared with ``RuntimeServices.spine_lookup`` so the
        engine and the intake record the same verdict.
        """
        present, state, detail = self.services.spine_lookup(obligation_ref)
        return SpineCheck(obligation_ref, present, state, detail)

    def _observed_completion(self, task_ref: str) -> tuple[bool, list[str], str]:
        """Invariant 1 at the objective level (DEC-2026-0920-07).

        A COMPLETED runtime task is accepted only when its result was really
        observed: non-empty completion evidence AND a ``runtime.result.observed``
        event on the task's execution episode. Completing without either is a
        claim, not an observation, and claims do not terminate an objective.
        """
        task = self._task_or_raise(task_ref)
        evidence_refs = list(task.completion_evidence_refs or [])
        if not evidence_refs:
            return False, [], "task claims COMPLETED with no completion evidence"
        episode = self.store.get_latest_episode_for_task(task_ref)
        if episode is None:
            return False, evidence_refs, "task claims COMPLETED with no execution episode"
        observed = [
            event for event in self.store.list_events(episode.episode_id)
            if event.event_type == RESULT_OBSERVED_EVENT
        ]
        if not observed:
            return False, evidence_refs, (
                "task claims COMPLETED but no result was observed "
                f"({RESULT_OBSERVED_EVENT} missing on episode {episode.episode_id})"
            )
        return True, evidence_refs, "result observed"

    def _record_objective_event(self, task_ref: str, event_type: str, payload: dict[str, Any]) -> None:
        episode = self.store.get_latest_episode_for_task(task_ref)
        if episode is None:
            return
        self.store.append_event(RuntimeEvent(
            episode_id=episode.episode_id,
            event_type=event_type,
            occurred_at=utc_now(),
            correlation_id=episode.correlation_id,
            payload={"task_ref": task_ref, **payload},
        ))

    def run_objective(
        self,
        *,
        task_ref: str,
        prepare: Callable[[str], PreparedCycle],
        cycle_budget: int | None = None,
        failure_signals: Callable[[str], list[str]] | None = None,
    ) -> LoopOutcome:
        """Drive one real objective to a terminal state through the controller.

        The controller — not the caller, not the model — owns the loop: every
        ACT cycle executes ONE real episode through this engine (authorization,
        adapters, evidence and Invariant 1 all live), and each OBSERVE reads the
        task's durable state. What the objective path guarantees on return:

        * **Evidence-gated completion (Invariant 1).** A COMPLETED task whose
          result was never observed is rejected and surfaced as an honest
          escalation — the loop never reports success on a bare claim.
        * **No drift produced live.** An objective linked to an obligation that
          is absent from the spine is refused *before* any cycle runs.
        * **Convergence is performed, not merely detectable.** Agreement with
          the spine is verified here and recorded durably
          (``OBJECTIVE_CONVERGED_EVENT``); a disagreement is recorded durably
          (``OBJECTIVE_DIVERGENCE_EVENT``) with the evidence reconciliation
          needs, so the live path surfaces it at completion time instead of
          leaving it for a later detector run.
        """
        task = self._task_or_raise(task_ref)
        obligation_ref = (task.metadata or {}).get("obligation_ref")
        spine = self.check_spine(obligation_ref) if obligation_ref else None

        if spine is not None and spine.present is False:
            reason = f"refusing objective: {spine.detail}"
            self._record_objective_event(task_ref, OBJECTIVE_DIVERGENCE_EVENT, {
                "kind": "missing_obligation",
                "obligation_ref": spine.obligation_ref,
                "detail": spine.detail,
            })
            return LoopOutcome(
                decision="escalate", reason=reason, task_ref=task_ref, cycles=0,
                requires_human=True, obligation_ref=spine.obligation_ref,
                divergences=[reason])

        def executor(ref: str) -> None:
            cycle = prepare(ref)
            self.run(
                episode_id=cycle.episode_id,
                actor_request=cycle.actor_request,
                expected_envelope_digest=cycle.expected_envelope_digest,
            )

        outcome = self.controller.run(
            task_ref, executor, failure_signals=failure_signals, cycle_budget=cycle_budget)
        outcome.obligation_ref = obligation_ref
        if spine is not None:
            outcome.spine_state = spine.state
        return self._converge(outcome, spine)

    def _converge(self, outcome: LoopOutcome, spine: SpineCheck | None) -> LoopOutcome:
        """Objective-level evidence gate + task/obligation convergence act."""
        task = self.store.get_task(outcome.task_ref)
        if task is None or task.task_state is not TaskState.COMPLETED:
            return outcome  # nothing terminal was claimed -> nothing to converge

        observed, evidence_refs, detail = self._observed_completion(outcome.task_ref)
        outcome.evidence_refs = evidence_refs
        if not observed:
            reason = f"objective completion rejected (Invariant 1): {detail}"
            outcome.decision = "escalate"
            outcome.requires_human = True
            outcome.reason = reason
            outcome.divergences.append(reason)
            self._record_objective_event(outcome.task_ref, OBJECTIVE_DIVERGENCE_EVENT, {
                "kind": "unobserved_completion",
                "obligation_ref": outcome.obligation_ref,
                "detail": detail,
            })
            return outcome

        if spine is None:
            outcome.converged = True  # unlinked objective: task == its observed evidence
            return outcome

        if spine.state is None:
            outcome.reason = (
                f"{outcome.reason}; completion observed but not spine-verified "
                f"({spine.detail})"
            )
            return outcome  # unverifiable is not verified: never claim convergence

        if spine.state == "OPEN":
            detail = (
                f"runtime task {outcome.task_ref} is COMPLETED with observed evidence "
                f"but obligation {spine.obligation_ref} is still OPEN in the spine"
            )
            outcome.divergences.append(detail)
            outcome.reason = f"{outcome.reason}; {detail}"
            outcome.requires_human = True
            self._record_objective_event(outcome.task_ref, OBJECTIVE_DIVERGENCE_EVENT, {
                "kind": "state_drift",
                "obligation_ref": spine.obligation_ref,
                "spine_state": spine.state,
                "detail": detail,
                "evidence_refs": evidence_refs,
                "result_summary": task.result_summary or "",
            })
            return outcome

        outcome.converged = True
        self._record_objective_event(outcome.task_ref, OBJECTIVE_CONVERGED_EVENT, {
            "obligation_ref": spine.obligation_ref,
            "spine_state": spine.state,
            "evidence_refs": evidence_refs,
            "result_summary": task.result_summary or "",
            "cycles": outcome.cycles,
            "decision": outcome.decision,
        })
        return outcome
