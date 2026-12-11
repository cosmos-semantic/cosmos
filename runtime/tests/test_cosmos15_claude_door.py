from __future__ import annotations

from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.cosmos15_operator import bootstrap_developer_project
from tools.cosmos_claude_door import (
    END_MARKER,
    NAVIGATOR_RELATIVE,
    START_MARKER,
    connect_claude_code,
)
from tools.cosmos_developer_world import CURRENT_RELATIVE, STATE_RELATIVE


class CosmosClaudeDoorTests(unittest.TestCase):
    def make_project(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="cosmos-claude-door-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        (root / "docs").mkdir(parents=True)
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=600)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Test"], check=True, timeout=600)
        subprocess.run(
            ["git", "-C", str(root), "config", "user.email", "cosmos@example.invalid"],
            check=True,
            timeout=600,
        )
        (root / "README.md").write_text("# Sample\n\nFirst project.\n", encoding="utf-8")
        (root / "docs" / "STATUS.md").write_text(
            "# Status\n\n"
            "**Current phase:** Initial work.\n"
            "**Next:** Implement the next project task.\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(root), "add", "."], check=True, timeout=600)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True, timeout=600)
        bootstrap_developer_project(root, name="Sample Project")
        return root

    def test_connect_exposes_current_cosmos_world_without_changing_claude_tools(self):
        root = self.make_project()
        result = connect_claude_code(root)

        self.assertTrue(result["connected"])
        self.assertFalse(result["claude_settings_changed"])
        self.assertFalse(result["claude_permissions_changed"])
        self.assertFalse(result["claude_tools_changed"])
        self.assertEqual(result["current_objective"], "Implement the next project task.")
        self.assertGreater(result["projected_node_count"], 4)

        memory = (root / "CLAUDE.local.md").read_text(encoding="utf-8")
        self.assertIn(START_MARKER, memory)
        self.assertIn(END_MARKER, memory)
        self.assertIn("@cosmos.environment.json", memory)
        self.assertIn(f"@{CURRENT_RELATIVE}", memory)
        self.assertIn("Use all of your normal Claude Code tools", memory)
        self.assertIn("Do not reconstruct the whole project by default", memory)
        self.assertIn(NAVIGATOR_RELATIVE, memory)

        current = (root / CURRENT_RELATIVE).read_text(encoding="utf-8")
        self.assertIn("Implement the next project task.", current)
        self.assertTrue((root / STATE_RELATIVE).is_file())
        self.assertTrue((root / NAVIGATOR_RELATIVE).is_file())

        for relative in (
            "CLAUDE.local.md",
            CURRENT_RELATIVE,
            STATE_RELATIVE,
            NAVIGATOR_RELATIVE,
        ):
            status = subprocess.run(
                ["git", "-C", str(root), "status", "--short", "--", relative],
                check=True,
                capture_output=True,
                text=True,
                timeout=600,
            ).stdout.strip()
            self.assertEqual(status, "")

    def test_connect_preserves_existing_local_claude_memory_and_is_idempotent(self):
        root = self.make_project()
        memory_path = root / "CLAUDE.local.md"
        memory_path.write_text("# My local note\n\nKeep this.\n", encoding="utf-8")

        connect_claude_code(root)
        connect_claude_code(root)

        memory = memory_path.read_text(encoding="utf-8")
        self.assertIn("# My local note", memory)
        self.assertIn("Keep this.", memory)
        self.assertEqual(memory.count(START_MARKER), 1)
        self.assertEqual(memory.count(END_MARKER), 1)

    def test_connect_does_not_flag_a_same_world_user_pin_as_project_shadowing(self):
        root = self.make_project()
        entry = {
            "type": "stdio",
            "command": "python",
            "args": ["-m", "tools.cosmos_mcp_server"],
            "env": {"COSMOS_GRAPH": str(root / ".cosmos" / "graph.json")},
        }

        with mock.patch("tools.cosmos_claude_door.user_scope_cosmos_server", return_value=entry):
            result = connect_claude_code(root)

        self.assertFalse(result["user_scope_cosmos_server_shadows_project"])
        self.assertIsNone(result["claude_shadow_warning"])

    def test_connect_requires_existing_cosmos_world(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-claude-door-empty-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=600)
        with self.assertRaises(FileNotFoundError):
            connect_claude_code(root)


if __name__ == "__main__":
    unittest.main()
