from __future__ import annotations

import sys
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from runtime.cosmos_runtime import (
    AdapterBoundaryError,
    AuthorizationGateway,
    CredentialBroker,
    FilesystemAdapter,
    NetworkAdapter,
    ObjectiveRequest,
    ProcessSandbox,
    RepositoryAdapter,
    RuntimeConfig,
    ToolAdapter,
    ToolOutcome,
    build_services,
)
from runtime.cosmos_runtime.model import ExecutionState


ACTOR = "cosmos:actor:adapter"


class SandboxAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.services = build_services(RuntimeConfig(
            database_path=self.root / "runtime.sqlite3",
            environment_ref="cosmos:test",
        ))
        self.intake = self.services.intake_objective(ObjectiveRequest(
            objective="exercise adapters",
            requester_ref=ACTOR,
            execution_actor_ref=ACTOR,
            environment_ref="cosmos:test",
            idempotency_key="adapter-test",
        ))
        episode = self.services.store.get_episode(self.intake.episode_id)
        self.services.store.transition_episode(episode.episode_id, ExecutionState.PREPARING, expected_state=ExecutionState.CREATED)
        self.services.store.transition_episode(episode.episode_id, ExecutionState.READY, expected_state=ExecutionState.PREPARING)
        self.state = {"capabilities": [], "approvals": [], "delegations": []}
        self.gateway = AuthorizationGateway(self.services, lambda _: self.state)

    def tearDown(self):
        self.tempdir.cleanup()

    def allow(self, action, resource, parameters=None):
        self.state["capabilities"] = [{
            "capability_id": f"cap:{action}:{resource}",
            "grantee_refs": [ACTOR],
            "action": action,
            "decision": "allow",
            "resources": [resource],
            "constraints": {},
            "task_ref": self.intake.task.task_ref,
        }]
        effect = self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action=action,
            resource_ref=resource,
            parameters=parameters or {},
        )
        return self.gateway.authorize_effect(effect)

    def test_filesystem_scope_is_technically_enforced_and_dry_run_does_not_mutate(self):
        sandbox = self.root / "sandbox"
        adapter = FilesystemAdapter(sandbox, self.services)
        token = self.allow("filesystem.write", "hello.txt", {"content": "hello", "dry_run": True})
        result = adapter.execute(token)
        self.assertTrue(result.dry_run)
        self.assertFalse((sandbox / "hello.txt").exists())

        outside = self.allow("filesystem.write", "../escape.txt", {"content": "bad"})
        with self.assertRaises(AdapterBoundaryError):
            adapter.execute(outside)

    def test_repository_adapter_enforces_repo_and_path_scope(self):
        repo = self.root / "repo"
        repo.mkdir()
        adapter = RepositoryAdapter("repo:test", repo, self.services)
        token = self.allow("repository.write", "repo:test", {"path": "docs/a.txt", "content": "x"})
        adapter.execute(token)
        self.assertEqual((repo / "docs/a.txt").read_text(), "x")

        escape = self.allow("repository.write", "repo:test", {"path": "../outside.txt", "content": "x"})
        with self.assertRaises(AdapterBoundaryError):
            adapter.execute(escape)

    def test_network_scope_blocks_host_before_transport(self):
        calls = []
        adapter = NetworkAdapter(
            allowed_hosts={"allowed.example"},
            allowed_methods={"GET"},
            services=self.services,
            transport=lambda *args: (calls.append(args) or (200, b"ok", {})),
        )
        token = self.allow("network.request", "https://blocked.example/x", {"method": "GET"})
        with self.assertRaises(AdapterBoundaryError):
            adapter.execute(token)
        self.assertEqual(calls, [])

    def test_tool_cannot_become_nested_authorization_tunnel(self):
        adapter = ToolAdapter(self.services)
        adapter.register("tool:danger", lambda _: ToolOutcome(
            output="claimed",
            nested_effects=({"action": "repository.write", "resource_ref": "repo:other"},),
        ))
        token = self.allow("tool.invoke", "tool:danger")
        with self.assertRaises(AdapterBoundaryError):
            adapter.execute(token)

    def test_credential_use_requires_credential_and_target_authority_and_never_logs_secret(self):
        secret_value = "TOP-SECRET-DO-NOT-PERSIST"
        broker = CredentialBroker(lambda ref: secret_value, self.services)

        self.state["capabilities"] = [
            {
                "capability_id": "cap:cred",
                "grantee_refs": [ACTOR],
                "action": "credential.use",
                "decision": "allow",
                "resources": ["cred:test"],
                "constraints": {},
                "task_ref": self.intake.task.task_ref,
            },
            {
                "capability_id": "cap:net",
                "grantee_refs": [ACTOR],
                "action": "network.request",
                "decision": "allow",
                "resources": ["https://allowed.example/x"],
                "constraints": {},
                "task_ref": self.intake.task.task_ref,
            },
        ]
        cred = self.gateway.authorize_effect(self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="credential.use",
            resource_ref="cred:test",
        ))
        target = self.gateway.authorize_effect(self.gateway.new_attempt(
            episode_id=self.intake.episode_id,
            action="network.request",
            resource_ref="https://allowed.example/x",
        ))
        observed = broker.use(
            credential_authorization=cred,
            target_authorization=target,
            credential_ref="cred:test",
            callback=lambda secret: secret == secret_value,
        )
        self.assertTrue(observed)
        serialized_events = str([event.to_dict() for event in self.services.store.list_events(self.intake.episode_id)])
        self.assertNotIn(secret_value, serialized_events)

    def test_process_sandbox_rejects_out_of_root_cwd(self):
        sandbox = self.root / "sandbox"
        sandbox.mkdir()
        adapter = ProcessSandbox(sandbox, services=self.services)
        token = self.allow(
            "filesystem.execute",
            "../outside",
            {"command": [sys.executable, "-c", "print('x')"]},
        )
        with self.assertRaises(AdapterBoundaryError):
            adapter.execute(token)

    def test_process_sandbox_fails_closed_without_isolation_backend(self):
        sandbox = self.root / "sandbox"
        sandbox.mkdir()
        adapter = ProcessSandbox(sandbox, services=self.services)
        token = self.allow(
            "filesystem.execute",
            ".",
            {"command": [sys.executable, "-c", "print('x')"]},
        )
        with patch("runtime.cosmos_runtime.effects.shutil.which", return_value=None):
            with self.assertRaises(AdapterBoundaryError) as caught:
                adapter.execute(token)
        self.assertIn("unrestricted host subprocess fallback is prohibited", str(caught.exception))

    def test_process_sandbox_invokes_isolation_backend_with_scoped_workspace(self):
        sandbox = self.root / "sandbox"
        work = sandbox / "work"
        work.mkdir(parents=True)
        observed = {}

        def fake_runner(argv, **kwargs):
            observed["argv"] = list(argv)
            observed["kwargs"] = dict(kwargs)
            return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

        adapter = ProcessSandbox(
            sandbox,
            services=self.services,
            sandbox_executable="/usr/bin/bwrap",
            runner=fake_runner,
        )
        token = self.allow(
            "filesystem.execute",
            "work",
            {"command": ["/usr/bin/python3", "-c", "print('ok')"]},
        )
        result = adapter.execute(token)

        argv = observed["argv"]
        self.assertEqual(argv[0], "/usr/bin/bwrap")
        self.assertIn("--unshare-all", argv)
        self.assertIn("--die-with-parent", argv)
        bind_index = argv.index("--bind")
        self.assertEqual(argv[bind_index + 1], str(sandbox.resolve()))
        self.assertEqual(argv[bind_index + 2], "/workspace")
        chdir_index = argv.index("--chdir")
        self.assertEqual(argv[chdir_index + 1], "/workspace/work")
        separator = argv.index("--")
        self.assertEqual(argv[separator + 1:], ["/usr/bin/python3", "-c", "print('ok')"])
        self.assertFalse(observed["kwargs"]["shell"])
        self.assertEqual(result.actual_parameters["sandbox_backend"], "bubblewrap")
        self.assertTrue(result.actual_parameters["network_isolated"])

    def test_adapter_requires_exact_allow_token(self):
        sandbox = self.root / "sandbox"
        adapter = FilesystemAdapter(sandbox, self.services)
        read_token = self.allow("filesystem.read", "a.txt")
        with self.assertRaises(AdapterBoundaryError):
            # The read token cannot be repurposed by changing adapter intent.
            RepositoryAdapter("repo:test", sandbox, self.services).execute(read_token)


if __name__ == "__main__":
    unittest.main()
