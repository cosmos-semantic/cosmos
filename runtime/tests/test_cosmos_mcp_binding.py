"""Regression guards for P0.3: any MCP harness receives the live World binding.

Before this, only Claude Code sessions (via the SessionStart hook) saw the
current task, obligations and pending decisions; Codex, Cursor, VS Code and
every other MCP client connected to the Cosmos MCP server "blind".
"""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# X-147: unittest discovers this imported class in the gate's already-registered suite.
from runtime.tests.test_cosmos_agent_directory_boundary import AgentDirectoryBoundaryTests
from tools import cosmos_binding
from tools import cosmos_mcp_server as server

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER = REPO_ROOT / "tools" / "cosmos_mcp_server.py"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                   check=True, capture_output=True, text=True, timeout=60)


class McpBindingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-binding-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "project"
        (self.root / "docs").mkdir(parents=True)
        (self.root / "cosmos.environment.json").write_text(json.dumps({"environment_id": "cosmos:environment:developer:sample"}), encoding="utf-8")
        (self.root / "docs" / "TRACKER.md").write_text(
            "# Tracker\n\n<!-- cosmos:current-task: P0.3 Present the World to every harness -->\n"
            "- [~] P0.3 Present the World to every harness\n- [!] W0.11 Protect main\n", encoding="utf-8")
        _git(self.root, "init", "-q")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "init")
        self.nested = self.root / "docs"
        previous = os.getcwd()
        os.chdir(self.nested)
        self.addCleanup(os.chdir, previous)

    def test_initialize_carries_live_binding_as_instructions(self):
        response = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        instructions = response["result"]["instructions"]
        self.assertIn("cosmos:environment:developer:sample", instructions)
        self.assertIn("Current task: P0.3 Present the World to every harness", instructions)
        self.assertEqual(response["result"]["protocolVersion"], "2024-11-05")

    def test_bind_context_tool_is_listed_and_returns_structured_binding(self):
        tools = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        self.assertIn("cosmos_bind_context", {tool["name"] for tool in tools})
        response = server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                          "params": {"name": "cosmos_bind_context", "arguments": {}}})
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertFalse(response["result"]["isError"])
        self.assertTrue(payload["bound"])
        self.assertEqual(Path(payload["project_root"]).resolve(), self.root.resolve())
        self.assertEqual(payload["current_task"], "P0.3 Present the World to every harness")
        self.assertIn("text", payload)

    def _call(self, name, arguments):
        response = server.handle_request({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                          "params": {"name": name, "arguments": arguments}})
        return response["result"]

    def test_default_surface_is_the_core_tools_and_hidden_tools_are_refused(self):
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("COSMOS_MCP_GOVERNANCE", None)
            tools = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
            self.assertEqual({tool["name"] for tool in tools}, set(server.CORE_TOOL_NAMES))
            refused = self._call("cosmos_propose_effect", {"action": "file_write", "target": "docs/x.md"})
            self.assertTrue(refused["isError"])
            self.assertIn("COSMOS_MCP_GOVERNANCE=1", refused["content"][0]["text"])

    def test_governance_flag_exposes_every_tool(self):
        with mock.patch.dict(os.environ, {"COSMOS_MCP_GOVERNANCE": "1"}):
            tools = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
            self.assertEqual({tool["name"] for tool in tools}, {tool["name"] for tool in server.TOOLS})

    def test_bind_context_with_a_task_returns_the_bind_result(self):
        from tools.cosmos15_operator import bootstrap_developer_project
        # Binding needs an attached world (manifest + graph); the fixture only has a manifest, so attach a
        # fresh project and bind from inside it.
        attached = Path(tempfile.mkdtemp(prefix="cosmos-mcp-attached-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(attached, ignore_errors=True))
        (attached / "docs").mkdir()
        (attached / "docs" / "DECISIONS.md").write_text(
            "# Decisions\n\n**Decision:** Webhook events are verified against the signing secret.\n", encoding="utf-8")
        _git(attached, "init", "-q")
        _git(attached, "add", ".")
        _git(attached, "commit", "-q", "-m", "init")
        bootstrap_developer_project(attached)
        os.chdir(attached)
        task = "verify a webhook event"
        bound = json.loads(self._call("cosmos_bind", {"task": task})["content"][0]["text"])
        overview = json.loads(self._call("cosmos_bind_context", {"task": task})["content"][0]["text"])
        self.assertEqual(overview["status"], bound["status"])
        self.assertEqual(overview["items"], bound["items"])
        self.assertNotIn("detail", overview)  # the task answer, not the project overview

    def test_outside_any_project_the_binding_says_so(self):
        outside = Path(self._tmp.name) / "outside"
        outside.mkdir()
        with mock.patch.object(cosmos_binding, "find_project_root", return_value=None):
            result = cosmos_binding.binding()
        self.assertFalse(result["bound"])
        self.assertIn("no Cosmos project found", result["text"])

    def test_binding_failure_is_visible_in_the_handshake(self):
        # The handshake's text is the project-first text (M3.2); a failure in it must show.
        with mock.patch("tools.cosmos_bind.project_text", side_effect=RuntimeError("world exploded")):
            response = server.handle_request({"jsonrpc": "2.0", "id": 4, "method": "initialize", "params": {}})
        self.assertIn("Cosmos binding unavailable (RuntimeError: world exploded)", response["result"]["instructions"])

    def test_instructions_are_bounded(self):
        with mock.patch.object(cosmos_binding, "binding", return_value={"text": "x" * 50000}):
            text = cosmos_binding.instructions()
        self.assertLessEqual(len(text), cosmos_binding.MAX_INSTRUCTIONS_CHARS)
        self.assertIn("call cosmos_bind_context", text)

    def test_product_path_server_launched_from_the_project(self):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH")}
        env["PYTHONIOENCODING"] = "utf-8"
        request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
        completed = subprocess.run([sys.executable, str(SERVER)], input=request, capture_output=True, text=True,
                                   encoding="utf-8", timeout=120, env=env, cwd=str(self.root))
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        response = json.loads(completed.stdout.splitlines()[0])
        self.assertIn("Current task: P0.3 Present the World to every harness", response["result"]["instructions"])


class PlainFolderAutoInitTests(unittest.TestCase):
    """X-025: the MCP server turns a plain, safe project folder into an attached world on first use."""

    def setUp(self):
        from tools import cosmos_attach
        self.attach = cosmos_attach
        temp = tempfile.TemporaryDirectory(prefix="cosmos-autoinit-binding-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.plain = self.base / "plain"
        self.plain.mkdir()
        (self.plain / "README.md").write_text("# plain\n", encoding="utf-8")
        patch = mock.patch.dict(os.environ, {"HOME": str(self.base / "home"), "USERPROFILE": str(self.base / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("COSMOS_GRAPH", None)
        server._inbox = iter([])
        self.addCleanup(lambda: setattr(server, "_inbox", None))
        self.addCleanup(server._forget_client_roots)

    def test_a_plain_folder_gets_a_git_repo_and_an_attaching_world(self):
        with mock.patch.object(server.Path, "cwd", return_value=self.plain):
            root, status, detail, _graph = server.resolve_project(use_roots=False)
        self.assertEqual(root, self.plain.resolve())
        self.assertIn(status, ("attaching", "ready"), detail)
        self.assertTrue((self.plain / ".git").is_dir())
        self.assertEqual(self.attach.wait(self.plain.resolve(), timeout=120), "ready")

    def test_a_dangerous_folder_is_refused_without_a_git_repo(self):
        home = self.base / "home"
        home.mkdir()
        with mock.patch.object(self.attach.subprocess, "run") as run, \
                mock.patch.object(server.Path, "cwd", return_value=home):
            root, status, detail, _graph = server.resolve_project(use_roots=False)
        self.assertIsNone(root)
        self.assertEqual(status, "refused")
        self.assertIn("home folder", detail)
        self.assertFalse((home / ".git").exists())
        run.assert_not_called()  # X-025: refusal happens before any git command, not just before git init


if __name__ == "__main__":
    unittest.main()
