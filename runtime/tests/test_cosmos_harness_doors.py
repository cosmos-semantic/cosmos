"""OpenCode gets the core Cosmos rule from a local, git-excluded instructions file (M5 tool-choice fix)."""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from tools.cosmos_harness_doors import AGENT_RULES_RELATIVE, AGENT_RULES_TEXT, write_codex_config, write_opencode_config


class OpenCodeInstructionsTests(unittest.TestCase):
    def make_project(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="cosmos-harness-doors-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "project"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=120)
        return root

    def test_opencode_loads_the_core_rule_file_and_keeps_existing_instructions(self):
        root = self.make_project()
        (root / "opencode.json").write_text(json.dumps({"instructions": ["AGENTS.md"]}), encoding="utf-8")
        result = write_opencode_config(root, python="python")
        self.assertEqual(result["status"], "written", result)
        config = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(config["instructions"], ["AGENTS.md", AGENT_RULES_RELATIVE])
        self.assertEqual((root / AGENT_RULES_RELATIVE).read_text(encoding="utf-8"), AGENT_RULES_TEXT)
        self.assertIn("cosmos_bind(task, terms)", AGENT_RULES_TEXT)
        self.assertIn("cosmos_remember", AGENT_RULES_TEXT)

    def test_a_second_run_changes_nothing(self):
        root = self.make_project()
        write_opencode_config(root, python="python")
        before = (root / "opencode.json").read_text(encoding="utf-8")
        result = write_opencode_config(root, python="python")
        self.assertEqual(result["status"], "unchanged", result)
        self.assertEqual((root / "opencode.json").read_text(encoding="utf-8"), before)

    def test_the_rules_file_and_config_are_git_excluded(self):
        root = self.make_project()
        write_opencode_config(root, python="python")
        exclude = (root / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()
        self.assertIn(AGENT_RULES_RELATIVE, exclude)
        self.assertIn("opencode.json", exclude)

    def test_write_codex_config_preserves_custom_user_nexus_table_without_duplicate_toml(self):
        root = self.make_project()
        (root / ".codex").mkdir()
        (root / ".codex" / "config.toml").write_text(
            '[mcp_servers.nexus]\ncommand = "my-custom-nexus"\nargs = ["--serve"]\n',
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
            res = write_codex_config(root, python="python")
            self.assertEqual(res["status"], "written", res)
            parsed = tomllib.loads((root / ".codex" / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(parsed["mcp_servers"]["nexus"], {"command": "my-custom-nexus", "args": ["--serve"]})
            self.assertIn("cosmos", parsed["mcp_servers"])
            self.assertEqual(write_codex_config(root, python="python")["status"], "unchanged")


if __name__ == "__main__":
    unittest.main()
