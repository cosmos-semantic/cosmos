"""Canonical Tripartite Telemetry Event Taxonomy & Correlation Context (OBS-2.1).

Defines the tripartite attribution entities:
- TripartiteComponent: MODEL | HARNESS | COSMOS
- CorrelationContext: Context-propagated correlation scope
- TripartiteEvent: Immutable typed event envelope capturing cross-harness activity
"""
from __future__ import annotations

import contextvars
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from runtime.cosmos_runtime.ids import new_cosmos_id


class TripartiteComponent(str, Enum):
    """The three sovereign participants in the Cosmos computing environment."""
    MODEL = "model"
    HARNESS = "harness"
    COSMOS = "cosmos"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class CorrelationContext:
    """Correlation state binding events to a session, task, turn, and harness."""
    session_id: str
    task_ref: Optional[str] = None
    harness_id: str = "unknown"
    model_id: str = "unknown"
    turn_index: int = 0
    parent_event_id: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CorrelationContext:
        return cls(
            session_id=str(data.get("session_id", "session-unknown")),
            task_ref=data.get("task_ref"),
            harness_id=str(data.get("harness_id", "unknown")),
            model_id=str(data.get("model_id", "unknown")),
            turn_index=int(data.get("turn_index", 0)),
            parent_event_id=data.get("parent_event_id"),
            metadata=dict(data.get("metadata", {})),
        )

    def next_turn(self) -> CorrelationContext:
        return CorrelationContext(
            session_id=self.session_id,
            task_ref=self.task_ref,
            harness_id=self.harness_id,
            model_id=self.model_id,
            turn_index=self.turn_index + 1,
            parent_event_id=self.parent_event_id,
            metadata=dict(self.metadata),
        )



_CORRELATION_VAR: contextvars.ContextVar[Optional[CorrelationContext]] = contextvars.ContextVar(
    "cosmos_telemetry_correlation", default=None
)


class CorrelationScope:
    def __init__(self, context: CorrelationContext):
        self._new_ctx = context
        self._token: Optional[contextvars.Token] = None

    def __enter__(self) -> CorrelationContext:
        self._token = _CORRELATION_VAR.set(self._new_ctx)
        return self._new_ctx

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._token is not None:
            _CORRELATION_VAR.reset(self._token)


def get_current_correlation() -> CorrelationContext:
    ctx = _CORRELATION_VAR.get()
    if ctx is None:
        return CorrelationContext(
            session_id="session-default",
            task_ref=None,
            harness_id="unknown",
            model_id="unknown",
            turn_index=0,
            parent_event_id=None,
        )
    return ctx


def bind_correlation(
    session_id: Optional[str] = None,
    task_ref: Optional[str] = None,
    harness_id: Optional[str] = None,
    model_id: Optional[str] = None,
    turn_index: Optional[int] = None,
    parent_event_id: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> CorrelationScope:
    current = get_current_correlation()
    new_ctx = CorrelationContext(
        session_id=session_id if session_id is not None else current.session_id,
        task_ref=task_ref if task_ref is not None else current.task_ref,
        harness_id=harness_id if harness_id is not None else current.harness_id,
        model_id=model_id if model_id is not None else current.model_id,
        turn_index=turn_index if turn_index is not None else current.turn_index,
        parent_event_id=parent_event_id if parent_event_id is not None else current.parent_event_id,
        metadata={**current.metadata, **(metadata or {})},
    )
    return CorrelationScope(new_ctx)


@dataclass(frozen=True)
class TripartiteEvent:
    event_id: str
    timestamp: str
    component: TripartiteComponent
    category: str
    action: str
    payload: dict[str, Any]
    correlation: dict[str, Any]

    @classmethod
    def create(
        cls,
        component: TripartiteComponent | str,
        category: str,
        action: str,
        payload: Optional[dict[str, Any]] = None,
        correlation: Optional[CorrelationContext | dict[str, Any]] = None,
        event_id: Optional[str] = None,
    ) -> TripartiteEvent:
        comp = TripartiteComponent(component)
        eid = event_id or new_cosmos_id()
        ts = _now()
        pay = dict(payload or {})

        if correlation is None:
            corr_dict = get_current_correlation().to_dict()
        elif isinstance(correlation, CorrelationContext):
            corr_dict = correlation.to_dict()
        else:
            corr_dict = dict(correlation)

        return cls(
            event_id=eid,
            timestamp=ts,
            component=comp,
            category=category,
            action=action,
            payload=pay,
            correlation=corr_dict,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "timestamp": self.timestamp,
            "component": self.component.value,
            "category": self.category,
            "action": self.action,
            "payload": dict(self.payload),
            "correlation": dict(self.correlation),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TripartiteEvent:
        return cls(
            event_id=str(data["event_id"]),
            timestamp=str(data["timestamp"]),
            component=TripartiteComponent(data["component"]),
            category=str(data["category"]),
            action=str(data["action"]),
            payload=dict(data.get("payload", {})),
            correlation=dict(data.get("correlation", {})),
        )
