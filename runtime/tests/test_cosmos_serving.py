"""Regression guards for the serving plane (W0.5.18, decision D29).

Live sessions must run merged `main` from a serving worktree, never the
development checkout; a serving copy that fails health checks must never be
activated, and every configuration change must be backed up.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_serving as serving

GOOD_SERVER = '''import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "stub", "version": "1"}}
    else:
        result = {"tools": [{"name": "cosmos_query"}]}
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
'''
BROKEN_SERVER = "raise SystemExit('broken build')\n"
SESSION_START = '''import json, pathlib, sys
args = sys.argv[1:]
if args and args[0] == "brief":
    print("== Cosmos session binding (stub) ==")
elif args and args[0] == "install":
    p = pathlib.Path(args[1]) / ".claude" / "settings.local.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(p.read_text()) if p.exists() else {}
    data.setdefault("hooks", {})["SessionStart"] = [{"hooks": [{"type": "command", "command": sys.executable + " " + __file__}]}]
    p.write_text(json.dumps(data))
'''
NOOP_INSTALL = "import sys\n"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True, timeout=60).stdout.strip()


class ServingPlaneTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-serving-")
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.home = base / "home"
        self.origin = base / "origin.git"
        self.project = base / "project"
        git(base, "init", "-q", "--bare", str(self.origin))
        git(base, "clone", "-q", str(self.origin), str(self.project))
        git(self.project, "checkout", "-q", "-b", "main")
        self.commit_tools(GOOD_SERVER, "good")
        git(self.project, "push", "-q", "origin", "main")
        git(self.project, "checkout", "-q", "-b", "dev-branch")  # the development checkout is on another branch
        (self.home / ".codex").mkdir(parents=True)
        self.claude_json = self.home / ".claude.json"
        self.claude_json.write_text(json.dumps({"mcpServers": {"cosmos": {"command": "py", "args": ["dev/checkout/server.py"]}},
                                                "projects": {str(self.project).replace("\\", "/"): {"allowedTools": []}},
                                                "theme": "dark"}), encoding="utf-8")
        self.codex = self.home / ".codex" / "config.toml"
        self.codex.write_text('model = "x"\n\n[mcp_servers.cosmos]\nargs = ["old.py"]\ncommand = "py"\n\n[plugins.a]\nenabled = true\n', encoding="utf-8")

    def commit_tools(self, server_source: str, message: str) -> str:
        tools = self.project / "tools"
        tools.mkdir(exist_ok=True)
        (tools / "cosmos_mcp_server.py").write_text(server_source, encoding="utf-8")
        (tools / "cosmos_session_start.py").write_text(SESSION_START, encoding="utf-8")
        (tools / "cosmos_session_lifecycle.py").write_text(NOOP_INSTALL, encoding="utf-8")
        (tools / "cosmos_guard.py").write_text(NOOP_INSTALL, encoding="utf-8")
        git(self.project, "add", "-A")
        git(self.project, "commit", "-q", "-m", message)
        return git(self.project, "rev-parse", "HEAD")

    def install(self):
        return serving.install(self.project, ref="origin/main", home=self.home, claude_json=self.claude_json, codex_toml=self.codex)

    def test_install_serves_main_not_the_development_branch(self):
        git(self.project, "commit", "-q", "--allow-empty", "-m", "unreviewed dev work")
        state = self.install()
        worktree = Path(state["worktree"])
        self.assertEqual(git(worktree, "rev-parse", "HEAD"), git(self.project, "rev-parse", "origin/main"))
        self.assertNotEqual(state["commit"], git(self.project, "rev-parse", "HEAD"))
        self.assertTrue(state["health"]["ok"])
        self.assertEqual(git(self.project, "rev-parse", "--abbrev-ref", "HEAD"), "dev-branch")  # checkout untouched

    def test_install_repoints_mcp_configs_and_hooks_with_backups(self):
        state = self.install()
        server = str(Path(state["worktree"]) / "tools" / "cosmos_mcp_server.py")
        data = json.loads(self.claude_json.read_text(encoding="utf-8"))
        self.assertEqual(data["mcpServers"]["cosmos"]["args"], [server])
        self.assertEqual(data["theme"], "dark")  # unrelated settings preserved
        project_entry = next(v for k, v in data["projects"].items() if k.lower() == str(self.project).replace("\\", "/").lower())
        self.assertEqual(project_entry["mcpServers"]["cosmos"]["args"], [server])
        self.assertEqual(project_entry["allowedTools"], [])
        toml = self.codex.read_text(encoding="utf-8")
        self.assertIn(server.replace("\\", "\\\\"), toml)
        self.assertNotIn("old.py", toml)
        self.assertIn("[plugins.a]", toml)
        settings = json.loads((self.project / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
        self.assertIn(str(Path(state["worktree"])), settings["hooks"]["SessionStart"][0]["hooks"][0]["command"])
        manifest = json.loads((Path(state["backup"]) / "manifest.json").read_text(encoding="utf-8"))
        backed_up = Path(state["backup"]) / manifest[str(self.claude_json)]
        self.assertIn("dev/checkout/server.py", backed_up.read_text(encoding="utf-8"))

    def test_unhealthy_main_is_never_activated(self):
        self.commit_tools(BROKEN_SERVER, "broken")
        git(self.project, "push", "-q", "origin", "dev-branch:main")
        before = self.claude_json.read_text(encoding="utf-8")
        with self.assertRaises(serving.ServingError):
            self.install()
        self.assertEqual(self.claude_json.read_text(encoding="utf-8"), before)
        self.assertEqual(serving.load_state(self.home), {})

    def test_update_moves_to_new_main_and_rolls_back_broken_builds(self):
        first = self.install()["commit"]
        git(self.project, "checkout", "-q", "main")
        good = self.commit_tools(GOOD_SERVER + "# v2\n", "good v2")
        git(self.project, "push", "-q", "origin", "main")
        result = serving.update(self.project, home=self.home)
        self.assertEqual((result["updated"], result["commit"]), (True, good))
        broken = self.commit_tools(BROKEN_SERVER, "broken v3")
        git(self.project, "push", "-q", "origin", "main")
        result = serving.update(self.project, home=self.home)
        self.assertTrue(result["rolled_back"])
        self.assertEqual(result["attempted"], broken)
        worktree = Path(serving.load_state(self.home)["worktree"])
        self.assertEqual(git(worktree, "rev-parse", "HEAD"), good)
        self.assertEqual(serving.update(self.project, home=self.home)["rolled_back"], True)  # still refuses
        state = serving.rollback(self.project, home=self.home)
        self.assertEqual(state["commit"], first)

    def test_modified_serving_worktree_is_not_overwritten(self):
        state = self.install()
        (Path(state["worktree"]) / "tools" / "cosmos_mcp_server.py").write_text("# tampered\n", encoding="utf-8")
        with self.assertRaises(serving.ServingError):
            serving.ensure_worktree(self.project, Path(state["worktree"]), state["commit"])

    def test_events_are_recorded(self):
        self.install()
        events = (serving.serving_home(self.home) / "events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(events[-1])["action"], "install")


if __name__ == "__main__":
    unittest.main()
