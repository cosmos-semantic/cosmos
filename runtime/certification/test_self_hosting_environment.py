from __future__ import annotations

import shutil
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from runtime.cosmos_runtime import (
    ActionRequest,
    ActorRequest,
    ActorResponse,
    AuthorizationGateway,
    CheckpointManager,
    CompletionDecision,
    ContextBindingService,
    DeterministicActorAdapter,
    ExecutionEngine,
    LearningMaintenanceBridge,
    ModelProfile,
    ObjectiveRequest,
    RepositoryAdapter,
)
from tools.reference_repository_projection import REPOSITORY_REF
from tools.reference_self_hosting import SELF_HOSTING_ENVIRONMENT_ID, repository_root
from tools.reference_self_hosting_environment import (
    SHARED_SELF_HOSTING_COMPONENTS,
    SelfHostingEnvironment,
    StaleProjectionError,
    build_self_hosting_environment,
    build_self_hosting_runtime,
    tracked_worktree_changes,
)


ACTOR = "cosmos:actor:p9.03"


def read_authority_state(_episode_id: str) -> dict:
    return {
        "capabilities": [{
            "capability_id": "cap:p9.03:repository-read",
            "grantee_refs": [ACTOR],
            "action": "repository.read",
            "decision": "allow",
            "resources": [REPOSITORY_REF],
            "constraints": {},
        }],
        "approvals": [],
        "delegations": [],
    }


class SelfHostingEnvironmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = repository_root()
        cls.environment = build_self_hosting_environment()

    def test_actual_repository_is_the_environment_resource_root(self):
        self.assertEqual(self.environment.environment_id, SELF_HOSTING_ENVIRONMENT_ID)
        self.assertEqual(self.environment.repository_resource_root, self.root.resolve())
        self.assertFalse((self.root / "fixtures" / "self_hosting").exists())

    def test_projection_is_bound_to_current_clean_git_revision(self):
        status = self.environment.synchronization_status()
        self.assertTrue(status.current, status)
        self.assertEqual(status.repository_revision, status.projected_revision)
        self.assertEqual(status.tracked_worktree_changes, ())
        self.assertTrue(self.environment.semantic_revision.startswith("git:"))

    def test_same_phase7_components_are_declared_for_self_hosting(self):
        self.assertEqual(
            self.environment.shared_components,
            SHARED_SELF_HOSTING_COMPONENTS,
        )
        self.assertEqual(
            self.environment.shared_components["context_binder"],
            "runtime.cosmos_runtime.ContextBindingService",
        )
        self.assertEqual(
            self.environment.shared_components["authorization"],
            "runtime.cosmos_runtime.AuthorizationGateway",
        )
        self.assertEqual(
            self.environment.shared_components["execution_engine"],
            "runtime.cosmos_runtime.ExecutionEngine",
        )


    def test_shared_runtime_is_actually_wired_and_executes_repository_read(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-p9-runtime-") as temp:
            runtime = build_self_hosting_runtime(
                database_path=Path(temp) / "runtime.sqlite3",
                authority_state_provider=read_authority_state,
            )
            self.assertIsInstance(runtime.context_binder, ContextBindingService)
            self.assertIsInstance(runtime.authorization, AuthorizationGateway)
            self.assertIsInstance(runtime.repository_adapter, RepositoryAdapter)
            self.assertIsInstance(runtime.learning_bridge, LearningMaintenanceBridge)
            self.assertIsInstance(runtime.checkpoint_manager, CheckpointManager)

            intake = runtime.intake_objective(ObjectiveRequest(
                objective="Read the Cosmos repository README through the shared runtime",
                requester_ref=ACTOR,
                execution_actor_ref=ACTOR,
                environment_ref=runtime.environment.environment_id,
                environment_revision=runtime.environment.semantic_revision,
                scope_refs=[REPOSITORY_REF],
                completion_criteria=["README repository read is evidenced"],
                evidence_criteria=["repository.read adapter evidence"],
                idempotency_key="p9.03:shared-runtime-read",
            ))
            envelope = runtime.derive_envelope(intake.episode_id)
            runtime_input = runtime.bind_context(
                episode_id=intake.episode_id,
                capability_descriptions=list(envelope.entries),
            )

            actor = DeterministicActorAdapter(
                ModelProfile(
                    adapter_id="p9.03-deterministic",
                    provider="test",
                    model="test",
                ),
                responses=[
                    ActorResponse(
                        action_requests=(
                            ActionRequest(
                                "p9.03-read",
                                "repository.read",
                                REPOSITORY_REF,
                                {"path": "README.md"},
                                "repository_read",
                            ),
                        ),
                        finish_reason="tool_calls",
                    ),
                    ActorResponse(text="done", finish_reason="stop"),
                ],
            )

            def completion(_task, effects, evidence, _artifacts):
                refs = tuple(item.evidence_ref for item in evidence if item.verified)
                return CompletionDecision(
                    bool(effects) and bool(refs),
                    "repository read has performed-effect and adapter evidence",
                    refs,
                )

            engine = runtime.execution_engine(
                actor=actor,
                completion_verifier=completion,
            )
            self.assertIsInstance(engine, ExecutionEngine)
            summary = runtime.run(
                episode_id=intake.episode_id,
                actor=actor,
                actor_request=ActorRequest.from_runtime_input(runtime_input),
                expected_envelope_digest=envelope.envelope_digest,
                completion_verifier=completion,
            )
            self.assertTrue(summary.verified_complete)
            events = runtime.services.store.list_events(intake.episode_id)
            self.assertTrue(
                any(event.event_type == "runtime.effect.performed" for event in events)
            )

    def test_revision_mismatch_fails_closed(self):
        stale_projection = replace(
            self.environment.projection,
            repository_revision="0" * 40,
        )
        stale = SelfHostingEnvironment(
            root=self.root.resolve(),
            projection=stale_projection,
            shared_components=dict(SHARED_SELF_HOSTING_COMPONENTS),
        )
        with self.assertRaises(StaleProjectionError):
            stale.assert_current()

    def test_uncommitted_tracked_change_fails_closed_and_cannot_refresh(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-p9-environment-") as temp:
            clone = Path(temp) / "Cosmos"
            subprocess.run(
                ["git", "clone", "--quiet", "--no-hardlinks", str(self.root), str(clone)],
                check=True,
                timeout=600,
            )
            head = subprocess.run(
                ["git", "-C", str(self.root), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True,
                timeout=600,
            ).stdout.strip()
            subprocess.run(["git", "-C", str(clone), "checkout", "--quiet", head], check=True, timeout=600)
            clean = build_self_hosting_environment(clone)
            self.assertTrue(clean.synchronization_status().current)

            readme = clone / "README.md"
            readme.write_text(readme.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            self.assertTrue(tracked_worktree_changes(clone))
            self.assertFalse(clean.synchronization_status().current)
            with self.assertRaises(StaleProjectionError):
                clean.assert_current()
            with self.assertRaises(StaleProjectionError):
                clean.refresh()

    def test_stale_state_gates_binding_authority_and_repository_effect(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-p9-gates-") as temp:
            clone = Path(temp) / "Cosmos"
            subprocess.run(
                ["git", "clone", "--quiet", "--no-hardlinks", str(self.root), str(clone)],
                check=True,
                timeout=600,
            )
            head = subprocess.run(
                ["git", "-C", str(self.root), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True,
                timeout=600,
            ).stdout.strip()
            subprocess.run(["git", "-C", str(clone), "checkout", "--quiet", head], check=True, timeout=600)

            runtime = build_self_hosting_runtime(
                root=clone,
                database_path=Path(temp) / "runtime.sqlite3",
                authority_state_provider=read_authority_state,
            )
            intake = runtime.intake_objective(ObjectiveRequest(
                objective="Prove stale self-hosting execution fails closed",
                requester_ref=ACTOR,
                execution_actor_ref=ACTOR,
                environment_ref=runtime.environment.environment_id,
                environment_revision=runtime.environment.semantic_revision,
                scope_refs=[REPOSITORY_REF],
                idempotency_key="p9.03:stale-runtime-gates",
            ))
            envelope = runtime.derive_envelope(intake.episode_id)
            runtime_input = runtime.bind_context(
                episode_id=intake.episode_id,
                capability_descriptions=list(envelope.entries),
            )
            attempt = runtime.authorization.new_attempt(
                episode_id=intake.episode_id,
                action="repository.read",
                resource_ref=REPOSITORY_REF,
                parameters={"path": "README.md"},
            )
            authorized = runtime.authorization.authorize_effect(
                attempt,
                expected_envelope_digest=envelope.envelope_digest,
            )

            readme = clone / "README.md"
            readme.write_text(readme.read_text(encoding="utf-8") + "\n", encoding="utf-8")

            with self.assertRaises(StaleProjectionError):
                runtime.bind_context(episode_id=intake.episode_id)
            with self.assertRaises(StaleProjectionError):
                runtime.derive_envelope(intake.episode_id)
            with self.assertRaises(StaleProjectionError):
                runtime.run(
                    episode_id=intake.episode_id,
                    actor=DeterministicActorAdapter(
                        ModelProfile(
                            adapter_id="p9.03-stale",
                            provider="test",
                            model="test",
                        ),
                        responses=[ActorResponse(text="must not run", finish_reason="stop")],
                    ),
                    actor_request=ActorRequest.from_runtime_input(runtime_input),
                    expected_envelope_digest=envelope.envelope_digest,
                )
            with self.assertRaises(StaleProjectionError):
                runtime.adapters.execute(authorized)

    def test_clean_new_commit_refreshes_to_new_semantic_revision(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-p9-refresh-") as temp:
            clone = Path(temp) / "Cosmos"
            subprocess.run(
                ["git", "clone", "--quiet", "--no-hardlinks", str(self.root), str(clone)],
                check=True,
                timeout=600,
            )
            head = subprocess.run(
                ["git", "-C", str(self.root), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True,
                timeout=600,
            ).stdout.strip()
            subprocess.run(["git", "-C", str(clone), "checkout", "--quiet", head], check=True, timeout=600)
            environment = build_self_hosting_environment(clone)
            original_revision = environment.semantic_revision

            subprocess.run(["git", "-C", str(clone), "config", "user.name", "Cosmos Test"], check=True, timeout=600)
            subprocess.run(["git", "-C", str(clone), "config", "user.email", "cosmos@example.invalid"], check=True, timeout=600)
            readme = clone / "README.md"
            readme.write_text(
                readme.read_text(encoding="utf-8") + "\n<!-- p9.03 refresh probe -->\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(clone), "add", "README.md"], check=True, timeout=600)
            subprocess.run(
                ["git", "-C", str(clone), "commit", "--quiet", "-m", "P9.03 refresh probe"],
                check=True,
                timeout=600,
            )

            self.assertFalse(environment.synchronization_status().current)
            refreshed = environment.refresh()
            self.assertTrue(refreshed.synchronization_status().current)
            self.assertNotEqual(refreshed.semantic_revision, original_revision)
            self.assertEqual(
                refreshed.projection.repository_revision,
                subprocess.run(
                    ["git", "-C", str(clone), "rev-parse", "HEAD"],
                    check=True, capture_output=True, text=True,
                    timeout=600,
                ).stdout.strip(),
            )

    def test_clean_refresh_is_deterministic(self):
        refreshed = self.environment.refresh()
        self.assertEqual(refreshed.projection.digest, self.environment.projection.digest)
        self.assertEqual(refreshed.semantic_revision, self.environment.semantic_revision)


if __name__ == "__main__":
    unittest.main()
