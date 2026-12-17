"""X-192: Antigravity .agents/hooks.json and cross-harness doorways inherit the Nexus Zero-DOM rule."""
from __future__ import annotations

import json
import os
import shlex
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_proc as subprocess
from tools import cosmos_safety as safety
from tools.cosmos15_operator import bootstrap_developer_project
from tools.cosmos_doorway_validator import MAX_DOORWAY_BYTES, validate_doorway
from tools.cosmos_harness_doors import AGENT_RULES_TEXT, COPILOT_INSTRUCTIONS_TEXT
from tools.cosmos_project_adapters import ADAPTERS, attach_adapter

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUIRED_NEXUS_TOOLS = (
    "graph_query",
    "graph_invoke",
    "chrome_ax_tree",
    "chrome_ax_act",
    "desktop_launch_app",
    "desktop_scrape_window",
    "desktop_ax_act",
    "mobile_ax_act",
)
REQUIRED_RIVAL_MCPS = (
    "browse",
    "playwright",
    "puppeteer",
    "chrome-devtools",
    "browsermcp",
    "browser-use",
)


class NexusDoorwayAndHooksTests(unittest.TestCase):
    def test_agents_hooks_json_matches_antigravity_schema_and_executes_from_agents_cwd(self) -> None:
        hooks_path = REPO_ROOT / ".agents" / "hooks.json"
        self.assertTrue(hooks_path.is_file(), f"missing {hooks_path}")
        hooks = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertNotIn("name", hooks)
        self.assertNotIn("hooks", hooks)
        pre = hooks.get("nexus-zero-dom", {}).get("PreToolUse")
        self.assertIsInstance(pre, list)
        self.assertTrue(pre)
        matcher = pre[0].get("matcher", "")
        for tool in ("run_command", "write_file", "edit_file", "invoke_subagent", "call_mcp_tool"):
            self.assertIn(tool, matcher)
        hook_cmd = pre[0]["hooks"][0]["command"]
        self.assertIn("cosmos_safety.py", hook_cmd)

        argv = shlex.split(hook_cmd, posix=(os.name != "nt"))
        with tempfile.TemporaryDirectory(prefix="cosmos-ag-hook-") as tmp:
            env = dict(os.environ, **{safety.HOME_ENV: tmp})
            deny_payload = {
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": "engagements/EXP-000/scrape.mjs",
                        "Content": "const el = document.querySelector('#x');",
                    },
                }
            }
            denied = subprocess.run(
                argv,
                cwd=str(REPO_ROOT / ".agents"),
                input=json.dumps(deny_payload),
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )
            self.assertEqual(denied.returncode, 0, denied.stderr)
            reply = json.loads(denied.stdout)
            self.assertEqual(reply.get("decision"), "deny", reply)
            for tool in REQUIRED_NEXUS_TOOLS:
                self.assertIn(tool, reply.get("reason", ""))

            allow_payload = {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "awg ax-tree --chrome-port 9222 --url https://example.test"},
                }
            }
            allowed = subprocess.run(
                argv,
                cwd=str(REPO_ROOT / ".agents"),
                input=json.dumps(allow_payload),
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            self.assertEqual(json.loads(allowed.stdout), {})

    def test_canonical_agents_md_carries_nexus_zero_dom_rule(self) -> None:
        text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Nexus", text)
        for tool in REQUIRED_NEXUS_TOOLS:
            self.assertIn(tool, text)
        for rival in REQUIRED_RIVAL_MCPS:
            self.assertIn(rival, text)

    def test_all_named_harness_doorways_inherit_nexus_rule_and_pass_validator(self) -> None:
        for label, text in (("AGENT_RULES_TEXT", AGENT_RULES_TEXT), ("COPILOT_INSTRUCTIONS_TEXT", COPILOT_INSTRUCTIONS_TEXT)):
            for tool in REQUIRED_NEXUS_TOOLS:
                self.assertIn(tool, text, label)
            for rival in REQUIRED_RIVAL_MCPS:
                self.assertIn(rival, text, label)

        with tempfile.TemporaryDirectory(prefix="cosmos-nexus-doorways-") as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True, timeout=60)
            subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True, timeout=60)
            (root / "README.md").write_text("# Proj\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=60)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True, timeout=60)
            bootstrap_developer_project(root, name="Proj")

            for adapter_name in ("antigravity", "claude-code", "codex-cli", "cursor", "gemini-cli", "opencode", "agents-md", "zed"):
                res = attach_adapter(adapter_name, root)
                self.assertTrue(res["connected"], adapter_name)
                body = Path(res["target_file"]).read_text(encoding="utf-8")
                for tool in REQUIRED_NEXUS_TOOLS:
                    self.assertIn(tool, body, adapter_name)
                for rival in REQUIRED_RIVAL_MCPS:
                    self.assertIn(rival, body, adapter_name)
                report = validate_doorway(ADAPTERS[adapter_name], root)
                self.assertTrue(report["valid"], f"{adapter_name}: {report['errors']}")
                self.assertLessEqual(report["size_bytes"], MAX_DOORWAY_BYTES, adapter_name)


if __name__ == "__main__":
    unittest.main()
