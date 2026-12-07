from __future__ import annotations

import copy
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .ids import new_runtime_id
from .model import ExecutionState, RuntimeEvent, TaskState, TERMINAL_STATES, utc_now


class TransientRuntimeError(RuntimeError):
    pass


class RuntimeTimeout(RuntimeError):
    pass


class IndeterminateEffectError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_seconds: float = 0.0
    max_delay_seconds: float = 1.0
    retryable_exceptions: tuple[type[BaseException], ...] = (TransientRuntimeError,)

    def delay_for(self, attempt: int) -> float:
        return min(self.base_delay_seconds * (2 ** max(attempt - 1, 0)), self.max_delay_seconds)


class RetryController:
    """Bounded retry controller for operations declared safe to retry.

    Effectful operations should use EffectLedger/adapter idempotency instead of
    blindly replaying after an ambiguous failure.
    """

    def __init__(self, policy: RetryPolicy, sleep: Callable[[float], None] = time.sleep):
        if policy.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self.policy = policy
        self.sleep = sleep

    def run(self, operation: Callable[[], Any]) -> Any:
        last: BaseException | None = None
        for attempt in range(1, self.policy.max_attempts + 1):
            try:
                return operation()
            except self.policy.retryable_exceptions as exc:
                last = exc
                if attempt >= self.policy.max_attempts:
                    raise
                delay = self.policy.delay_for(attempt)
                if delay:
                    self.sleep(delay)
        assert last is not None
        raise last


def run_with_timeout(operation: Callable[[], Any], timeout_seconds: float) -> Any:
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(operation)
    try:
        return future.result(timeout=timeout_seconds)
    except FutureTimeoutError as exc:
        future.cancel()
        # Do not wait for a thread that may be blocked in provider code. The
        # operation itself must still use adapter/provider timeouts for effects.
        pool.shutdown(wait=False, cancel_futures=True)
        raise RuntimeTimeout(f"operation exceeded {timeout_seconds} seconds") from exc
    finally:
        if future.done():
            pool.shutdown(wait=True)


@dataclass(frozen=True, slots=True)
class Checkpoint:
    checkpoint_id: str
    episode_id: str
    context_revision: str | None
    capability_revision: str | None
    payload: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ResumeDecision:
    allowed: bool
    requires_rebind: bool
    requires_reauthorization: bool
    reason: str
    checkpoint: Checkpoint | None


class CheckpointManager:
    def __init__(self, services):
        self.services = services
        self.store = services.store

    def save(self, episode_id: str, payload: dict[str, Any] | None = None) -> Checkpoint:
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        checkpoint = Checkpoint(
            checkpoint_id=new_runtime_id("checkpoint"),
            episode_id=episode_id,
            context_revision=episode.context_revision,
            capability_revision=episode.capability_revision,
            payload=copy.deepcopy(payload or {}),
            created_at=utc_now(),
        )
        self.store.save_checkpoint(checkpoint.to_dict())
        self.store.append_event(RuntimeEvent(
            episode_id=episode_id,
            event_type="runtime.checkpoint.saved",
            occurred_at=checkpoint.created_at,
            correlation_id=episode.correlation_id,
            payload=checkpoint.to_dict(),
        ))
        return checkpoint

    def latest(self, episode_id: str) -> Checkpoint | None:
        raw = self.store.get_latest_checkpoint(episode_id)
        return Checkpoint(**raw) if raw else None

    def resume(
        self,
        episode_id: str,
        *,
        current_context_revision: str | None,
        current_capability_revision: str | None,
    ) -> ResumeDecision:
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        if episode.state not in {ExecutionState.SUSPENDED, ExecutionState.RETRY_WAIT}:
            raise ValueError(f"episode is not resumable from {episode.state.value}")
        checkpoint = self.latest(episode_id)
        if checkpoint is None:
            return ResumeDecision(False, True, True, "no durable checkpoint", None)

        rebind = checkpoint.context_revision != current_context_revision
        reauth = checkpoint.capability_revision != current_capability_revision
        if rebind or reauth:
            reasons = []
            if rebind:
                reasons.append("context revision changed")
            if reauth:
                reasons.append("capability revision changed")
            return ResumeDecision(
                allowed=False,
                requires_rebind=rebind,
                requires_reauthorization=reauth,
                reason=", ".join(reasons),
                checkpoint=checkpoint,
            )

        self.store.transition_episode(
            episode_id,
            ExecutionState.READY,
            expected_state=episode.state,
        )
        return ResumeDecision(True, False, False, "checkpoint current", checkpoint)


class EffectLedger:
    """Durable idempotency ledger for externally effectful operations."""

    def __init__(self, services):
        self.services = services
        self.store = services.store

    def execute_once(
        self,
        *,
        episode_id: str,
        idempotency_key: str,
        operation: Callable[[], Any],
    ) -> Any:
        entry = self.store.claim_idempotency(idempotency_key, episode_id)
        if entry["status"] == "completed":
            return entry["result"]
        if not entry["claimed"]:
            raise IndeterminateEffectError(
                f"effect key {idempotency_key!r} is {entry['status']}; reconcile before retry"
            )

        try:
            result = operation()
        except Exception:
            self.store.mark_idempotency_indeterminate(idempotency_key)
            raise
        self.store.complete_idempotency(idempotency_key, result)
        return result


class ExecutionControl:
    def __init__(self, services):
        self.services = services
        self.store = services.store

    def cancel(self, episode_id: str, reason: str = "cancelled") -> None:
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        if episode.state in TERMINAL_STATES:
            return
        task = self.store.get_task(episode.task_ref) if episode.task_ref else None
        if task and task.task_state not in {TaskState.COMPLETED, TaskState.CANCELLED}:
            self.services.cancel_task(task.task_ref)
        self.store.transition_episode(
            episode_id,
            ExecutionState.CANCELLED,
            expected_state=episode.state,
        )
        current = self.store.get_episode(episode_id)
        assert current is not None
        self.store.append_event(RuntimeEvent(
            episode_id=episode_id,
            event_type="runtime.execution.cancelled",
            occurred_at=utc_now(),
            correlation_id=current.correlation_id,
            payload={"reason": reason},
        ))

    def suspend(self, episode_id: str, reason: str = "suspended") -> None:
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        if episode.state not in {
            ExecutionState.PREPARING,
            ExecutionState.READY,
            ExecutionState.RUNNING,
            ExecutionState.WAITING_FOR_APPROVAL,
            ExecutionState.RETRY_WAIT,
        }:
            raise ValueError(f"cannot suspend from {episode.state.value}")
        self.store.transition_episode(
            episode_id,
            ExecutionState.SUSPENDED,
            expected_state=episode.state,
        )
        current = self.store.get_episode(episode_id)
        assert current is not None
        self.store.append_event(RuntimeEvent(
            episode_id=episode_id,
            event_type="runtime.execution.suspended",
            occurred_at=utc_now(),
            correlation_id=current.correlation_id,
            payload={"reason": reason},
        ))


@dataclass(frozen=True, slots=True)
class WorkerContext:
    worker_id: str
    episode_id: str
    task_ref: str
    context_revision: str | None
    capability_revision: str | None
    context_refs: tuple[str, ...] = ()
    capability_refs: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


class ConcurrentWorkerPool:
    """Parallel workers share the durable store but receive isolated execution context."""

    def __init__(self, max_workers: int = 4):
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        self.max_workers = max_workers

    def run(
        self,
        contexts: list[WorkerContext] | tuple[WorkerContext, ...],
        worker: Callable[[WorkerContext], Any],
    ) -> dict[str, Any]:
        ids = [ctx.worker_id for ctx in contexts]
        if len(ids) != len(set(ids)):
            raise ValueError("worker IDs must be unique")

        def isolated(ctx: WorkerContext):
            return worker(copy.deepcopy(ctx))

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {ctx.worker_id: pool.submit(isolated, ctx) for ctx in contexts}
            return {worker_id: futures[worker_id].result() for worker_id in ids}
