from __future__ import annotations

import hashlib
import os
import shutil
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from runtime.cosmos_runtime import (
    AdapterRegistry,
    AuthorizationGateway,
    CheckpointManager,
    ContextBindingService,
    ExecutionEngine,
    LearningMaintenanceBridge,
    RepositoryAdapter,
    RuntimeConfig,
    RuntimeServices,
    build_services,
)
from tools.reference_repository_projection import (
    REPOSITORY_REF,
    RepositoryProjection,
    project_repository,
    repository_revision,
)
from tools.reference_self_hosting import SELF_HOSTING_ENVIRONMENT_ID, repository_root


SHARED_SELF_HOSTING_COMPONENTS = {
    "context_binder": "runtime.cosmos_runtime.ContextBindingService",
    "authorization": "runtime.cosmos_runtime.AuthorizationGateway",
    "execution_engine": "runtime.cosmos_runtime.ExecutionEngine",
    "learning_bridge": "runtime.cosmos_runtime.LearningMaintenanceBridge",
    "checkpoint_manager": "runtime.cosmos_runtime.CheckpointManager",
    "repository_adapter": "runtime.cosmos_runtime.RepositoryAdapter",
}


class StaleProjectionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SynchronizationStatus:
    current: bool
    repository_revision: str
    projected_revision: str
    tracked_worktree_changes: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class SelfHostingEnvironment:
    root: Path
    projection: RepositoryProjection
    shared_components: dict[str, str]

    @property
    def environment_id(self) -> str:
        return self.projection.environment_id

    @property
    def semantic_revision(self) -> str:
        return f"git:{self.projection.repository_revision}:{self.projection.digest}"

    @property
    def repository_resource_root(self) -> Path:
        return self.root

    def synchronization_status(self) -> SynchronizationStatus:
        actual = repository_revision(self.root)
        changed = tracked_worktree_changes(self.root)
        if actual != self.projection.repository_revision:
            return SynchronizationStatus(
                current=False,
                repository_revision=actual,
                projected_revision=self.projection.repository_revision,
                tracked_worktree_changes=changed,
                reason="repository revision differs from projected revision",
            )
        if changed:
            return SynchronizationStatus(
                current=False,
                repository_revision=actual,
                projected_revision=self.projection.repository_revision,
                tracked_worktree_changes=changed,
                reason="tracked working-tree changes are not represented by the committed projection",
            )
        return SynchronizationStatus(
            current=True,
            repository_revision=actual,
            projected_revision=self.projection.repository_revision,
            tracked_worktree_changes=(),
            reason="projection matches clean committed repository state",
        )

    def assert_current(self) -> None:
        status = self.synchronization_status()
        if not status.current:
            raise StaleProjectionError(status.reason)

    def refresh(self) -> "SelfHostingEnvironment":
        changed = tracked_worktree_changes(self.root)
        if changed:
            raise StaleProjectionError(
                "cannot refresh self-hosting projection from uncommitted tracked repository state"
            )
        return build_self_hosting_environment(self.root)



@dataclass(slots=True)
class SelfHostingRuntime:
    """Runnable Phase 9 composition over the actual Cosmos repository.

    This object wires the settled Phase 7 services directly. Self-hosting
    currentness is checked before context binding, authority derivation, and
    every repository effect, so stale repository state cannot bypass the
    existing binder/authorization/execution boundaries.
    """

    environment: SelfHostingEnvironment
    services: RuntimeServices
    authority_state_provider: Callable[[str], dict[str, Any]]
    context_binder: ContextBindingService = field(init=False)
    authorization: AuthorizationGateway = field(init=False)
    repository_adapter: RepositoryAdapter = field(init=False)
    adapters: AdapterRegistry = field(init=False)
    learning_bridge: LearningMaintenanceBridge = field(init=False)
    checkpoint_manager: CheckpointManager = field(init=False)

    def __post_init__(self) -> None:
        self.context_binder = ContextBindingService(self.services)
        self.authorization = AuthorizationGateway(
            self.services,
            self._current_authority_state,
        )
        self.repository_adapter = RepositoryAdapter(
            REPOSITORY_REF,
            self.environment.repository_resource_root,
            services=self.services,
        )
        self.adapters = AdapterRegistry()
        for action in sorted(RepositoryAdapter.ACTIONS):
            self.adapters.register(action, self._execute_repository_effect)
        self.learning_bridge = LearningMaintenanceBridge(self.services)
        self.checkpoint_manager = CheckpointManager(self.services)

    def assert_episode_current(
        self,
        episode_id: str,
        *,
        require_bound_context: bool = False,
    ):
        self.environment.assert_current()
        episode = self.services.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        if episode.environment_ref != self.environment.environment_id:
            raise StaleProjectionError(
                "execution episode belongs to a different environment"
            )
        if episode.environment_revision != self.environment.semantic_revision:
            raise StaleProjectionError(
                "execution episode is bound to a stale self-hosting environment revision"
            )
        if (
            require_bound_context
            and episode.context_revision != self.environment.semantic_revision
        ):
            raise StaleProjectionError(
                "ContextBundle is not current for the live self-hosting environment"
            )
        return episode

    def _current_authority_state(self, episode_id: str) -> dict[str, Any]:
        self.assert_episode_current(episode_id)
        state = self.authority_state_provider(episode_id)
        if not isinstance(state, dict):
            raise TypeError("authority_state_provider must return a dict")
        return state

    def _execute_repository_effect(self, authorized):
        self.assert_episode_current(
            authorized.effect.episode_id,
            require_bound_context=True,
        )
        return self.repository_adapter.execute(authorized)

    def intake_objective(self, request):
        self.environment.assert_current()
        if request.environment_ref != self.environment.environment_id:
            raise ValueError("self-hosting objective must target the live Cosmos environment")
        if request.environment_revision != self.environment.semantic_revision:
            raise StaleProjectionError(
                "self-hosting objective must bind to the current semantic revision"
            )
        result = self.services.intake_objective(request)
        self.assert_episode_current(result.episode_id)
        return result

    def derive_envelope(self, episode_id: str):
        self.assert_episode_current(episode_id)
        return self.authorization.derive_envelope(episode_id)

    def bind_context(
        self,
        *,
        episode_id: str,
        binding_options: dict[str, Any] | None = None,
        capability_descriptions: list[dict[str, Any]] | None = None,
    ):
        self.assert_episode_current(episode_id)
        return self.context_binder.bind(
            episode_id=episode_id,
            graph_records=list(self.environment.projection.graph),
            graph_revision=self.environment.semantic_revision,
            binding_options=binding_options,
            capability_descriptions=capability_descriptions,
        )

    def execution_engine(
        self,
        *,
        actor,
        completion_verifier=None,
        verification_hook=None,
    ) -> ExecutionEngine:
        return ExecutionEngine(
            services=self.services,
            actor=actor,
            authorization=self.authorization,
            adapters=self.adapters,
            completion_verifier=completion_verifier,
            verification_hook=verification_hook,
            controller=self.services.controller(),
        )


    def run(
        self,
        *,
        episode_id: str,
        actor,
        actor_request,
        expected_envelope_digest: str | None = None,
        completion_verifier=None,
        verification_hook=None,
        max_turns: int = 8,
    ):
        self.assert_episode_current(
            episode_id,
            require_bound_context=True,
        )
        engine = self.execution_engine(
            actor=actor,
            completion_verifier=completion_verifier,
            verification_hook=verification_hook,
        )
        return engine.run(
            episode_id=episode_id,
            actor_request=actor_request,
            expected_envelope_digest=expected_envelope_digest,
            max_turns=max_turns,
        )

# W1.02: bounded git children in the self-hosting environment.
GIT_TIMEOUT = 60


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
    )
    return completed.stdout.strip()


def tracked_worktree_changes(root: Path | None = None) -> tuple[str, ...]:
    root = (root or repository_root()).resolve()
    raw = _git(root, "status", "--porcelain", "--untracked-files=no")
    if not raw:
        return ()
    return tuple(sorted(line for line in raw.splitlines() if line.strip()))


@contextmanager
def clean_worktree_environment(base_root: Path | None = None, commit: str = "HEAD"):
    """Isolates a clean worktree at a committed ref to decouple self-hosting tests (AR-4)."""
    base_root = (base_root or repository_root()).resolve()
    temp_dir = tempfile.mkdtemp(prefix="cosmos-worktree-")
    temp_path = Path(temp_dir)
    try:
        subprocess.run(
            ["git", "-C", str(base_root), "worktree", "add", "--detach", str(temp_path), commit],
            check=True,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
        )
        yield temp_path
    finally:
        try:
            # Best-effort cleanup (pre-existing check=False semantics): the
            # child is bounded by W1.02 so a wedged git cannot hang the
            # context-manager exit; a cleanup failure still falls through to
            # the rmtree below and reports no success value to any caller.
            subprocess.run(
                ["git", "-C", str(base_root), "worktree", "remove", "--force", str(temp_path)],
                check=False,
                capture_output=True,
                timeout=GIT_TIMEOUT,
            )
        except Exception:
            pass
        shutil.rmtree(temp_path, ignore_errors=True)


def build_self_hosting_environment(root: Path | None = None) -> SelfHostingEnvironment:
    if root is None and "COSMOS_SELF_HOSTING_WORKTREE_ROOT" in os.environ:
        override_root = Path(os.environ["COSMOS_SELF_HOSTING_WORKTREE_ROOT"])
        if override_root.is_dir() and (override_root / ".git").exists():
            root = override_root
    root = (root or repository_root()).resolve()
    if not (root / ".git").exists():
        raise ValueError("self-hosting environment must be backed by an actual Git repository")
    for required in ("AGENTS.md", "README.md", "docs/ORIGINAL-PLAN.md", "docs/ROADMAP.md"):
        if not (root / required).is_file():
            raise ValueError(f"self-hosting repository is missing required durable source: {required}")
    changed = tracked_worktree_changes(root)
    if changed:
        raise StaleProjectionError(
            "self-hosting environment requires clean committed repository state; "
            "tracked changes must be committed/reverted before projection"
        )
    projection = project_repository(root)
    environment = SelfHostingEnvironment(
        root=root,
        projection=projection,
        shared_components=dict(SHARED_SELF_HOSTING_COMPONENTS),
    )
    environment.assert_current()
    return environment



def connect_self_hosting_runtime(
    environment: SelfHostingEnvironment,
    services: RuntimeServices,
    authority_state_provider: Callable[[str], dict[str, Any]],
) -> SelfHostingRuntime:
    environment.assert_current()
    return SelfHostingRuntime(
        environment=environment,
        services=services,
        authority_state_provider=authority_state_provider,
    )


def build_self_hosting_runtime(
    *,
    database_path: Path | str,
    authority_state_provider: Callable[[str], dict[str, Any]],
    root: Path | None = None,
) -> SelfHostingRuntime:
    environment = build_self_hosting_environment(root)
    services = build_services(RuntimeConfig(
        database_path=Path(database_path),
        environment_ref=environment.environment_id,
    ))
    return connect_self_hosting_runtime(
        environment,
        services,
        authority_state_provider,
    )

def environment_status(root: Path | None = None) -> dict[str, Any]:
    environment = build_self_hosting_environment(root)
    status = environment.synchronization_status()
    return {
        "environment_id": environment.environment_id,
        "semantic_revision": environment.semantic_revision,
        "repository_revision": status.repository_revision,
        "projection_current": status.current,
        "tracked_worktree_changes": list(status.tracked_worktree_changes),
        "repository_resource_root": str(environment.repository_resource_root),
        "shared_components": dict(environment.shared_components),
    }


def main() -> int:
    import json
    print(json.dumps(environment_status(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
