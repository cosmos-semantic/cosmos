from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from .adaptive_reasoning import RiskClassifier
from .ids import new_cosmos_id, new_runtime_id
from .model import ExecutionPackage, TaskRecord, TaskState, RuntimeEvent, utc_now


@dataclass(slots=True)
class ObjectiveRequest:
    objective: str
    requester_ref: str
    environment_ref: str
    environment_revision: str | None = None
    scope_refs: list[str] = field(default_factory=list)
    execution_actor_ref: str | None = None
    modality_hints: list[str] = field(default_factory=list)
    tool_hints: list[str] = field(default_factory=list)
    completion_criteria: list[str] = field(default_factory=list)
    evidence_criteria: list[str] = field(default_factory=list)
    idempotency_key: str | None = None
    metadata: dict = field(default_factory=dict)
    # LOOP-2 / DEC-2026-0920-08: the obligation this objective executes. When set,
    # intake auto-links the runtime task to the obligation spine so "what to do"
    # and "what is done" cannot silently diverge (convergence checker keys on it).
    obligation_ref: str | None = None
    # Authorized dependency edges: this task becomes actionable only after every
    # referenced task is completed-and-verified (spec §7, §24). Deferred to
    # intake time so continuation can compute unlock without manufacturing scope.
    depends_on: list[str] = field(default_factory=list)


@dataclass(slots=True)
class IntakeResult:
    task: TaskRecord
    package: ExecutionPackage
    episode_id: str
    created: bool


class TaskIntakeService:
    def __init__(self, services):
        self.services = services
        self.store = services.store

    def _key_for(self, request: ObjectiveRequest) -> str:
        if request.idempotency_key:
            return request.idempotency_key
        payload = {
            "objective": " ".join(request.objective.split()),
            "requester_ref": request.requester_ref,
            "environment_ref": request.environment_ref,
            "scope_refs": sorted(set(request.scope_refs)),
        }
        return "objective:" + hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def intake(self, request: ObjectiveRequest) -> IntakeResult:
        objective = request.objective.strip()
        if not objective:
            raise ValueError("objective must be non-empty")
        if not request.requester_ref:
            raise ValueError("requester_ref is required")
        if not request.environment_ref:
            raise ValueError("environment_ref is required")

        key = self._key_for(request)
        existing = self.store.get_task_by_idempotency_key(key)
        if existing is not None:
            package = self.store.get_execution_package_for_task(existing.task_ref)
            episode = self.store.get_latest_episode_for_task(existing.task_ref)
            if package is None or episode is None:
                raise RuntimeError("durable intake state is incomplete")
            return IntakeResult(existing, package, episode.episode_id, False)

        now = utc_now()
        risk_breakdown = RiskClassifier.classify(
            objective=objective,
            scope_refs=request.scope_refs,
            completion_criteria=request.completion_criteria,
            metadata=request.metadata,
        )
        task_meta = dict(request.metadata)
        task_meta["deliberation_tier"] = int(risk_breakdown.assigned_tier)
        task_meta["total_risk"] = risk_breakdown.total_risk
        if request.obligation_ref:  # LOOP-2: auto-link to the obligation spine at intake
            task_meta["obligation_ref"] = request.obligation_ref

        task = TaskRecord(
            task_ref=new_cosmos_id(),
            objective=objective,
            task_state=TaskState.PENDING,
            completion_evidence_refs=[],
            requested_by_ref=request.requester_ref,
            environment_ref=request.environment_ref,
            scope_refs=sorted(set(request.scope_refs)),
            idempotency_key=key,
            created_at=now,
            updated_at=now,
            completion_criteria=list(request.completion_criteria),
            evidence_criteria=list(request.evidence_criteria),
            metadata=task_meta,
            depends_on=sorted(set(request.depends_on)),
        )
        self.store.create_task(task)

        package_meta = dict(request.metadata)
        package_meta["deliberation"] = risk_breakdown.to_dict()
        package_meta["deliberation_tier"] = int(risk_breakdown.assigned_tier)

        package = ExecutionPackage(
            package_id=new_runtime_id("pkg"),
            task_ref=task.task_ref,
            objective=objective,
            requester_ref=request.requester_ref,
            execution_actor_ref=request.execution_actor_ref,
            environment_ref=request.environment_ref,
            environment_revision=request.environment_revision,
            scope_refs=list(task.scope_refs),
            modality_hints=sorted(set(request.modality_hints)),
            tool_hints=sorted(set(request.tool_hints)),
            completion_criteria=list(request.completion_criteria),
            evidence_criteria=list(request.evidence_criteria),
            created_at=now,
            status="active",
            metadata=package_meta,
        )
        self.store.create_execution_package(package)

        episode = self.services.new_episode(
            task_ref=task.task_ref,
            actor_ref=request.execution_actor_ref,
            environment_ref=request.environment_ref,
            environment_revision=request.environment_revision,
            metadata={"execution_package_id": package.package_id},
        )
        self.store.append_event(RuntimeEvent(
            episode_id=episode.episode_id,
            event_type="runtime.task.intake",
            occurred_at=now,
            correlation_id=episode.correlation_id,
            payload={
                "task_ref": task.task_ref,
                "package_id": package.package_id,
                "requester_ref": request.requester_ref,
                "environment_ref": request.environment_ref,
                "scope_refs": task.scope_refs,
                "idempotency_key": key,
                "obligation_ref": request.obligation_ref,
                "deliberation_tier": int(risk_breakdown.assigned_tier),
                "deliberation_budget": risk_breakdown.budget.to_dict(),
            },
        ))
        return IntakeResult(task, package, episode.episode_id, True)

    def cancel(self, task_ref: str) -> TaskRecord:
        task = self.store.get_task(task_ref)
        if task is None:
            raise KeyError(f"unknown task: {task_ref}")
        if task.task_state == TaskState.CANCELLED:
            return task
        if task.task_state == TaskState.COMPLETED:
            raise ValueError("completed task cannot be cancelled")
        updated = self.store.set_task_state(task_ref, TaskState.CANCELLED)
        self.store.set_execution_package_status(task_ref, "cancelled")
        return updated
