"""Zero-step attach: refusals, the global registration writer, and per-request world resolution."""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_attach, cosmos_mcp_server as server, cosmos_setup


class RefusalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-zero-step-home-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "home"
        self.home.mkdir()
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)

    def test_home_and_user_folders_are_refused(self):
        self.assertIn("home folder", cosmos_attach.refusal_reason(self.home))
        for name in ("Desktop", "Downloads", "Documents"):
            (self.home / name).mkdir()
            self.assertIn(name, cosmos_attach.refusal_reason(self.home / name))

    def test_a_project_inside_the_home_is_allowed(self):
        project = self.home / "work" / "shop"
        project.mkdir(parents=True)
        self.assertIsNone(cosmos_attach.refusal_reason(project))

    def test_folders_inside_git_cosmos_or_node_modules_are_refused(self):
        for inside in (".git/objects", ".cosmos/evidence", "web/node_modules/pkg"):
            self.assertIsNotNone(cosmos_attach.refusal_reason(self.home / "work" / inside), inside)


class SafeAutoInitTests(unittest.TestCase):
    """X-025: a plain project folder gets a git repo and a world; dangerous folders never get a git init."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-safe-init-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        server._inbox = iter([])  # stand in for a connected stdio client
        self.addCleanup(lambda: setattr(server, "_inbox", None))
        self.addCleanup(server._forget_client_roots)
        os.environ.pop("COSMOS_GRAPH", None)

    def test_a_plain_project_folder_is_initialised_and_binds_a_world(self):
        plain = self.base / "plain-project"
        plain.mkdir()
        (plain / "README.md").write_text("# plain\n", encoding="utf-8")
        ok, reason = cosmos_attach.safe_git_init(plain)
        self.assertTrue(ok, reason)
        self.assertTrue((plain / ".git").is_dir())
        ok, reason = cosmos_attach.safe_git_init(plain)  # a second call is a harmless no-op
        self.assertTrue(ok, reason)
        with mock.patch("tools.cosmos_mcp_server.Path.cwd", return_value=plain):
            root, status, detail, _graph = server.resolve_project(use_roots=False)
        self.assertEqual(root, plain.resolve())
        self.assertIn(status, ("attaching", "ready"), detail)
        self.assertEqual(cosmos_attach.wait(plain.resolve(), timeout=120), "ready")

    def test_dangerous_folders_refuse_auto_init_without_running_git(self):
        fake = self.base / "system"
        fake.mkdir()
        targets = {
            "home": self.home,
            "temp-root": Path(tempfile.gettempdir()).resolve(),
            "drive-root": Path(self.home.anchor),
            "windows": fake / "Windows",
            "program-files": fake / "Program Files",
            "program-files-x86": fake / "Program Files (x86)",
            "program-data": fake / "ProgramData",
        }
        env = {"SystemRoot": str(fake / "Windows"),
               "ProgramFiles": str(fake / "Program Files"),
               "ProgramFiles(x86)": str(fake / "Program Files (x86)"),
               "ProgramData": str(fake / "ProgramData")}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(cosmos_attach.subprocess, "run") as run:
            for name, path in targets.items():
                with self.subTest(target=name):
                    ok, reason = cosmos_attach.safe_git_init(path)
                    self.assertFalse(ok, f"{name} was initialised")
                    self.assertTrue(reason, name)
                    self.assertFalse((path / ".git").exists(), f"git init ran in {name}")
            run.assert_not_called()


class SetupWriterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-zero-step-setup-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "home"
        self.home.mkdir()
        self.python = "C:\\Python\\python.exe"

    def test_apply_writes_one_entry_per_tool_and_is_idempotent(self):
        first = cosmos_setup.apply(self.home, self.python)
        self.assertEqual({tool: item["status"] for tool, item in first.items()},
                         {"claude": "written", "opencode": "written", "codex": "written",
                          "watchdog_claude": "written", "watchdog_opencode": "written"})
        claude = json.loads((self.home / ".claude.json").read_text(encoding="utf-8"))
        self.assertEqual(claude["mcpServers"]["cosmos"]["args"], ["-m", "tools.cosmos_mcp_server"])
        self.assertNotIn("env", claude["mcpServers"]["cosmos"])
        second = cosmos_setup.apply(self.home, self.python)
        self.assertEqual({item["status"] for item in second.values()}, {"unchanged"})

    def test_other_entries_survive_and_a_stale_codex_entry_is_replaced(self):
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "keep": 1}),
                                                encoding="utf-8")
        (self.home / ".codex").mkdir()
        (self.home / ".codex" / "config.toml").write_text(
            "model = 'o3'\n\n[mcp_servers.cosmos]\ncommand = '/old/python'\nargs = ['/root/.cosmos/serving/main/x.py']\n"
            "\n[mcp_servers.other]\ncommand = 'y'\n", encoding="utf-8")
        cosmos_setup.apply(self.home, self.python)
        claude = json.loads((self.home / ".claude.json").read_text(encoding="utf-8"))
        self.assertEqual(claude["mcpServers"]["other"], {"command": "x"})
        self.assertEqual(claude["keep"], 1)
        codex = (self.home / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("model = 'o3'", codex)
        self.assertIn("[mcp_servers.other]", codex)
        self.assertNotIn("/old/python", codex)
        self.assertIn(self.python, codex)

    def test_a_change_is_backed_up_first(self):
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
        cosmos_setup.apply(self.home, self.python)
        backups = list(self.home.glob(".claude.json.cosmos-backup-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text(encoding="utf-8")), {"mcpServers": {}})

    def test_remove_takes_out_only_cosmos_entries(self):
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}), encoding="utf-8")
        cosmos_setup.apply(self.home, self.python)
        cosmos_setup.apply(self.home, self.python, remove=True)
        claude = json.loads((self.home / ".claude.json").read_text(encoding="utf-8"))
        self.assertEqual(claude["mcpServers"], {"other": {"command": "x"}})

    def test_an_unparseable_file_is_refused_and_left_alone(self):
        path = self.home / ".claude.json"
        path.write_text("{ not json", encoding="utf-8")
        report = cosmos_setup.apply(self.home, self.python)
        self.assertEqual(report["claude"]["status"], "refused")
        self.assertEqual(path.read_text(encoding="utf-8"), "{ not json")

    def test_utf8_bom_json_configs_are_updated_and_rewritten_without_a_bom(self):
        paths = {
            "claude": self.home / ".claude.json",
            "opencode": self.home / ".config" / "opencode" / "opencode.jsonc",
            "watchdog_claude": self.home / ".claude" / "settings.json",
        }
        payloads = {
            "claude": {"keep": "claude", "mcpServers": {"other": {"command": "x"}}},
            "opencode": {"keep": "opencode", "mcp": {"other": {"type": "local", "command": ["x"]}}},
            "watchdog_claude": {"keep": "hooks", "hooks": {}},
        }
        for name, path in paths.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\xef\xbb\xbf" + json.dumps(payloads[name]).encode("utf-8"))

        report = cosmos_setup.apply(self.home, self.python)
        self.assertEqual({name: report[name]["status"] for name in paths},
                         {"claude": "written", "opencode": "written", "watchdog_claude": "written"})
        for name, path in paths.items():
            with self.subTest(config=name):
                raw = path.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
                self.assertEqual(json.loads(raw.decode("utf-8"))["keep"], payloads[name]["keep"])
        second = cosmos_setup.apply(self.home, self.python)
        self.assertEqual({item["status"] for item in second.values()}, {"unchanged"})

    def test_print_writes_nothing(self):
        cosmos_setup.printable(self.home, self.python)
        self.assertEqual(list(self.home.iterdir()), [])


class PerRequestWorldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-zero-step-world-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.project = self.base / "project"
        self.project.mkdir()
        subprocess.run(["git", "-C", str(self.project), "init", "-q"], check=True, timeout=120)
        (self.project / "README.md").write_text("# p\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.project), "add", "."], check=True, timeout=120)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-q", "-m", "seed"], check=True, timeout=120)
        self.addCleanup(lambda: server._forget_client_roots())
        # These tests stand in for a connected client: the stdio server's attach and refusal rules apply.
        server._inbox = iter([])
        self.addCleanup(lambda: setattr(server, "_inbox", None))
        patch = mock.patch.dict(os.environ, {}, clear=False)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("COSMOS_GRAPH", None)

    def test_a_folder_that_is_not_a_repository_says_to_run_git_init(self):
        plain = self.base / "plain"
        plain.mkdir()
        with mock.patch("tools.cosmos_mcp_server.Path.cwd", return_value=plain):
            root, status, detail, graph = server.resolve_project(use_roots=False, attach=False)
        self.assertIsNone(root)
        self.assertEqual(status, "not_git")
        self.assertIn("git init", server.no_world_error(status, detail)["error"])

    def test_a_git_init_repo_with_no_commit_attaches_and_binds(self):
        """X-002: a brand-new repo with only `git init` gets a world and a bind; no git command may require HEAD."""
        repo = self.base / "empty-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        self.assertEqual(subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", "HEAD"],
                                        capture_output=True).returncode != 0, True, "the fixture has no commit")
        with mock.patch("tools.cosmos_mcp_server.Path.cwd", return_value=repo):
            root, status, _detail, _graph = server.resolve_project(use_roots=False)
        self.assertEqual(root, repo.resolve())
        self.assertIn(status, ("attaching", "ready"))
        self.assertEqual(cosmos_attach.wait(repo.resolve(), timeout=300), "ready")
        server._client_roots = [repo.resolve()]
        server._roots_asked = True
        reply = server._dispatch_request("cosmos_bind", {"task": "add a hover"})
        self.assertIn(reply.get("status"), ("success", "failed_anchor"))

    def test_the_client_root_decides_the_world_not_the_working_directory(self):
        other = self.base / "elsewhere"
        other.mkdir()
        server._client_roots = [self.project.resolve()]
        server._roots_asked = True
        with mock.patch("tools.cosmos_mcp_server.Path.cwd", return_value=other):
            folder = server._request_folder()
        self.assertEqual(folder, self.project.resolve())
        server._forget_client_roots()
        self.assertIsNone(server._client_roots)
        self.assertFalse(server._roots_asked)

    def test_a_pinned_graph_wins_over_roots(self):
        pinned = self.base / "pinned" / ".cosmos"
        pinned.mkdir(parents=True)
        (self.base / "pinned" / "cosmos.environment.json").write_text("{}", encoding="utf-8")
        (pinned / "graph.json").write_text("{}", encoding="utf-8")
        os.environ["COSMOS_GRAPH"] = str(pinned / "graph.json")
        root, status, _detail, _graph = server.resolve_project(use_roots=False, attach=False)
        self.assertEqual(status, "ready")
        self.assertEqual(root, (self.base / "pinned").resolve())

    def test_an_absent_repository_starts_attaching_and_a_manifest_means_ready(self):
        with mock.patch("tools.cosmos_mcp_server.Path.cwd", return_value=self.project):
            root, status, _detail, _graph = server.resolve_project(use_roots=False)
        self.assertEqual(root, self.project.resolve())
        self.assertIn(status, ("attaching", "ready"))
        self.assertEqual(cosmos_attach.wait(self.project.resolve(), timeout=300), "ready")
        self.assertTrue((self.project / "cosmos.environment.json").is_file())
        with mock.patch("tools.cosmos_mcp_server.Path.cwd", return_value=self.project):
            status_after = server.resolve_project(use_roots=False, attach=False)[1]
        self.assertEqual(status_after, "ready")
        self.assertIn("cosmos.environment.json", (self.project / ".git" / "info" / "exclude").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
