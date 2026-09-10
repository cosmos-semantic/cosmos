from __future__ import annotations

from dataclasses import dataclass

from .config import RuntimeConfig
from .ids import new_runtime_id
from .model import ExecutionEpisode, ExecutionState, RuntimeEvent, utc_now
from .store import SQLiteRuntimeStore


@dataclass(slots=True)
class RuntimeServices:
    config: RuntimeConfig
    store: SQLiteRuntimeStore

    def new_episode(
        self,
        *,
        task_ref: str | None = None,
        actor_ref: str | None = None,
        environment_ref: str | None = None,
        environment_revision: str | None = None,
        metadata: dict | None = None,
    ) -> ExecutionEpisode:
        now = utc_now()
        episode = ExecutionEpisode(
            episode_id=new_runtime_id("run"),
            correlation_id=new_runtime_id("corr"),
            state=ExecutionState.CREATED,
            created_at=now,
            updated_at=now,
            task_ref=task_ref,
            actor_ref=actor_ref,
            environment_ref=environment_ref or self.config.environment_ref,
            environment_revision=environment_revision,
            metadata=metadata or {},
        )
        self.store.create_episode(episode)
        self.store.append_event(RuntimeEvent(
            episode_id=episode.episode_id,
            event_type="runtime.episode.created",
            occurred_at=now,
            correlation_id=episode.correlation_id,
            payload={"state": episode.state.value},
        ))
        return episode

    def intake_objective(self, request):
        from .intake import TaskIntakeService
        return TaskIntakeService(self).intake(request)

    def cancel_task(self, task_ref: str):
        from .intake import TaskIntakeService
        return TaskIntakeService(self).cancel(task_ref)

    def bind_context(self, **kwargs):
        from .context import ContextBindingService
        return ContextBindingService(self).bind(**kwargs)

    def requires_rebind(self, episode_id: str, graph_revision: str) -> bool:
        from .context import ContextBindingService
        return ContextBindingService(self).requires_rebind(episode_id, graph_revision)

    def continuation(self):
        """Autonomous continuation engine (approved detour, spec §5).

        Derives continue/repair/defer/escalate/finish from durable task state.
        Lazy import keeps the runtime import graph unchanged.
        """
        from .continuation import ContinuationEngine
        return ContinuationEngine(self)


def build_services(config: RuntimeConfig | None = None) -> RuntimeServices:
    cfg = config or RuntimeConfig.from_env()
    return RuntimeServices(config=cfg, store=SQLiteRuntimeStore(cfg.database_path))
