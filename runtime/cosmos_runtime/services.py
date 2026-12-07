from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import RuntimeConfig
from .ids import new_runtime_id
from .model import ExecutionEpisode, ExecutionState, RuntimeEvent, utc_now
from .store import SQLiteRuntimeStore

# LC1.33 G3 / LP3 handoff row "Objective convergence": the commissioned
# auto-trigger firing record for a convergence verdict computed on the real
# objective path. Appended to the gitignored
# `.cosmos/triggers/objective-convergence.jsonl`.
CONVERGENCE_TRIGGER_CAPABILITY = "objective-convergence"
CONVERGENCE_TRIGGER_KIND = "runtime:objective-convergence"
CONVERGENCE_INTAKE_SOURCE = "runtime/cosmos_runtime/services.py intake_objective"


@dataclass(slots=True)
class RuntimeServices:
    config: RuntimeConfig
    store: SQLiteRuntimeStore

    def close(self) -> None:
        """Release the store. The services must not be used after this."""
        self.store.close()

    def __enter__(self) -> "RuntimeServices":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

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

    def project_root(self) -> Path | None:
        """Project root owning this runtime store, when it has one.

        The obligation spine lives at ``<root>/governance/obligations`` and the
        commissioned firing records at ``<root>/.cosmos/triggers``; a store
        created outside a Cosmos checkout has neither.
        """
        try:
            database_path = Path(self.config.database_path).resolve()
        except Exception:  # noqa: BLE001 - no config, no root
            return None
        return database_path.parent.parent if database_path.parent.name == ".cosmos" else None

    def spine_lookup(self, obligation_ref: str) -> tuple[bool | None, str | None, str]:
        """Read-only obligation-spine lookup (LOOP-2). Returns (present, state, detail).

        ``present`` is tri-state: True/False once the ledger was read, None when
        the spine is absent or unreadable on this checkout. The runtime never
        writes the ledger — obligation closure belongs to the obligation process.
        """
        root = self.project_root()
        if root is None or not (root / "governance" / "obligations" / "sources.json").is_file():
            return None, None, "obligation spine not present on this checkout"
        try:
            from tools.cosmos_obligations import load_registry
            registry = load_registry(root)
        except Exception as exc:  # noqa: BLE001 - reported, never raised into the path
            return None, None, f"obligation spine unreadable ({type(exc).__name__}: {exc})"
        obligation = registry.get(obligation_ref)
        if obligation is None:
            return False, None, "linked obligation absent from the ledger"
        return True, obligation.state, ""

    def intake_objective(self, request):
        from .intake import TaskIntakeService
        result = TaskIntakeService(self).intake(request)
        self._fire_intake_convergence(result)
        return result

    def _fire_intake_convergence(self, result) -> None:
        """LC1.33 G3 ("Objective convergence"): record the convergence verdict
        the real intake just computed — the moment a runtime task is bound to
        (or deliberately left off) the obligation spine.

        Best-effort by contract: a record that cannot be written never raises
        into intake, and governance state is never touched.
        """
        try:
            root = self.project_root()
            if root is None:
                return
            task = result.task
            obligation_ref = (task.metadata or {}).get("obligation_ref")
            if not obligation_ref:
                # No spine claim: the checker reports no divergence for it.
                verdict, spine, ref = "converged", "unlinked", None
            else:
                present, state, detail = self.spine_lookup(obligation_ref)
                ref = obligation_ref
                if present is True:
                    verdict, spine = "converged", f"resolved:{state}"
                elif present is False:
                    verdict, spine = "not-converged", "missing"
                else:
                    verdict, spine = "not-converged", f"unverified:{detail}"
            from tools.cosmos_session_start import record_trigger
            record_trigger(
                root, CONVERGENCE_TRIGGER_CAPABILITY, CONVERGENCE_TRIGGER_KIND, verdict,
                source=CONVERGENCE_INTAKE_SOURCE,
                detail={
                    "objective_id": task.task_ref,
                    "verdict": verdict,
                    "obligation_ref": ref,
                    "spine": spine,
                    "created": bool(result.created),
                },
            )
        except Exception:  # noqa: BLE001 - the firing record is a side effect only
            return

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

    def controller(self, *, cycle_budget: int | None = None):
        """Objective Loop Controller (LOOP-1, DEC-2026-0920-07).

        Harness-owned loop that drives the continuation engine to a terminal
        verdict — Cosmos owns whether the objective is still open, not the model.
        This is the factory the live construction sites use: the controller
        passed into ``ExecutionEngine`` (LC1.17) is created here so it shares
        this store and services — the controller then drives the engine's
        objective path (``ExecutionEngine.run_objective``).
        Lazy import keeps the runtime import graph unchanged.
        """
        from .controller import DEFAULT_CYCLE_BUDGET, ObjectiveLoopController
        return ObjectiveLoopController(
            self, cycle_budget=cycle_budget if cycle_budget is not None else DEFAULT_CYCLE_BUDGET)


def build_services(config: RuntimeConfig | None = None) -> RuntimeServices:
    cfg = config or RuntimeConfig.from_env()
    return RuntimeServices(config=cfg, store=SQLiteRuntimeStore(cfg.database_path))
