from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

try:
    from enum import StrEnum
except ImportError:
    from enum import Enum

    class StrEnum(str, Enum):
        pass



class ExecutionState(StrEnum):
    CREATED = "created"
    PREPARING = "preparing"
    READY = "ready"
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    RETRY_WAIT = "retry_wait"
    SUSPENDED = "suspended"
    FAILED = "failed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class TaskState(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    # Autonomous-continuation states (spec §6): meaningful outcomes the
    # continuation engine uses to decide what is actionable next.
    FAILED = "failed"
    VERIFICATION_REQUIRED = "verification_required"
    VERIFICATION_FAILED = "verification_failed"
    REPAIRING = "repairing"
    DEFERRED = "deferred"
    HUMAN_REQUIRED = "human_required"


# Task-level terminal states. FAILED is intentionally NOT included: failed work
# may be repairable within authorized intent (Execution Protocol §11 Class B),
# subject to the bounded non-progress protection in the continuation engine.
TASK_TERMINAL_STATES = {
    TaskState.COMPLETED,
    TaskState.CANCELLED,
}


TERMINAL_STATES = {
    ExecutionState.FAILED,
    ExecutionState.CANCELLED,
    ExecutionState.COMPLETED,
}


ALLOWED_TRANSITIONS: dict[ExecutionState, set[ExecutionState]] = {
    ExecutionState.CREATED: {
        ExecutionState.PREPARING,
        ExecutionState.CANCELLED,
        ExecutionState.FAILED,
    },
    ExecutionState.PREPARING: {
        ExecutionState.READY,
        ExecutionState.WAITING_FOR_APPROVAL,
        ExecutionState.SUSPENDED,
        ExecutionState.CANCELLED,
        ExecutionState.FAILED,
    },
    ExecutionState.READY: {
        ExecutionState.RUNNING,
        ExecutionState.WAITING_FOR_APPROVAL,
        ExecutionState.SUSPENDED,
        ExecutionState.CANCELLED,
        ExecutionState.FAILED,
    },
    ExecutionState.RUNNING: {
        ExecutionState.WAITING_FOR_APPROVAL,
        ExecutionState.RETRY_WAIT,
        ExecutionState.SUSPENDED,
        ExecutionState.CANCELLED,
        ExecutionState.FAILED,
        ExecutionState.COMPLETED,
    },
    ExecutionState.WAITING_FOR_APPROVAL: {
        ExecutionState.READY,
        ExecutionState.RUNNING,
        ExecutionState.SUSPENDED,
        ExecutionState.CANCELLED,
        ExecutionState.FAILED,
    },
    ExecutionState.RETRY_WAIT: {
        ExecutionState.READY,
        ExecutionState.RUNNING,
        ExecutionState.SUSPENDED,
        ExecutionState.CANCELLED,
        ExecutionState.FAILED,
    },
    ExecutionState.SUSPENDED: {
        ExecutionState.PREPARING,
        ExecutionState.READY,
        ExecutionState.CANCELLED,
        ExecutionState.FAILED,
    },
    ExecutionState.FAILED: set(),
    ExecutionState.CANCELLED: set(),
    ExecutionState.COMPLETED: set(),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Canonical event type recording that an episode's result was observed (Invariant
# 1, LOOP-1 / DEC-2026-0920-07). An episode may not transition to COMPLETED
# without at least one such event: "no meaningful action is complete until its
# result has been observed."
RESULT_OBSERVED_EVENT = "runtime.result.observed"


@dataclass(slots=True)
class RuntimeErrorInfo:
    code: str
    message: str
    category: str = "runtime"
    retryable: bool = False
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RuntimeEvent:
    episode_id: str
    event_type: str
    occurred_at: str
    correlation_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ExecutionEpisode:
    episode_id: str
    correlation_id: str
    state: ExecutionState
    created_at: str
    updated_at: str
    task_ref: str | None = None
    actor_ref: str | None = None
    environment_ref: str | None = None
    environment_revision: str | None = None
    context_revision: str | None = None
    capability_revision: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    last_error: RuntimeErrorInfo | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["state"] = self.state.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExecutionEpisode":
        copied = dict(data)
        copied["state"] = ExecutionState(copied["state"])
        if copied.get("last_error") is not None and not isinstance(copied["last_error"], RuntimeErrorInfo):
            copied["last_error"] = RuntimeErrorInfo(**copied["last_error"])
        return cls(**copied)


@dataclass(slots=True)
class TaskRecord:
    task_ref: str
    objective: str
    task_state: TaskState
    completion_evidence_refs: list[str]
    requested_by_ref: str
    environment_ref: str
    scope_refs: list[str]
    idempotency_key: str
    created_at: str
    updated_at: str
    completion_criteria: list[str] = field(default_factory=list)
    evidence_criteria: list[str] = field(default_factory=list)
    result_summary: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    # Authorized dependency edges (spec §7, §24, §25): task refs that must be
    # completed-and-verified before this task becomes actionable. Continuation
    # unlocks dependent work only through this field — it does not manufacture
    # scope (spec §14–§15).
    depends_on: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["task_state"] = self.task_state.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskRecord":
        copied = dict(data)
        copied["task_state"] = TaskState(copied["task_state"])
        return cls(**copied)


@dataclass(slots=True)
class ExecutionPackage:
    package_id: str
    task_ref: str
    objective: str
    requester_ref: str
    environment_ref: str
    created_at: str
    status: str
    execution_actor_ref: str | None = None
    environment_revision: str | None = None
    scope_refs: list[str] = field(default_factory=list)
    modality_hints: list[str] = field(default_factory=list)
    tool_hints: list[str] = field(default_factory=list)
    completion_criteria: list[str] = field(default_factory=list)
    evidence_criteria: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_transition(current: ExecutionState, target: ExecutionState) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise ValueError(f"illegal runtime transition: {current.value} -> {target.value}")
