"""The project's .claude/settings.json registers no hook commands (owner decision, Product-First Plan section 1c, item 6: the old
Launch-Convergence hooks block is removed). The scripts in .claude/hooks/ stay in place. Positive control: the six events that
the block registered are gone, and every script they named still exists."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SETTINGS = REPO / ".claude" / "settings.json"
REMOVED_EVENTS = ("SessionStart", "UserPromptSubmit", "SubagentStart", "PreToolUse", "Stop", "SessionEnd")
SCRIPTS = ("session-start.sh", "user-prompt-submit.sh", "subagent-start.sh", "pre-tool-use.sh", "lifecycle.sh")


class SettingsHooksTests(unittest.TestCase):
    def setUp(self):
        self.settings = json.loads(SETTINGS.read_text(encoding="utf-8"))

    def test_the_settings_file_registers_no_hook_commands(self):
        hooks = self.settings.get("hooks", {})
        commands = [h.get("command") for entries in hooks.values() for entry in entries for h in entry.get("hooks", [])]
        self.assertEqual(commands, [], "no hook command may be registered in .claude/settings.json")

    def test_the_six_launch_convergence_events_are_gone(self):
        hooks = self.settings.get("hooks", {})
        for event in REMOVED_EVENTS:
            self.assertNotIn(event, hooks)

    def test_the_hook_scripts_stay_in_place(self):
        for script in SCRIPTS:
            self.assertTrue((REPO / ".claude" / "hooks" / script).is_file(), script)


if __name__ == "__main__":
    unittest.main()
