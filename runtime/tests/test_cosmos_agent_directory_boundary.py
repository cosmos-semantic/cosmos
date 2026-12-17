"""X-147: Cosmos instructions keep agents inside their assigned folder."""
from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]


class AgentDirectoryBoundaryTests(unittest.TestCase):
    def test_agents_overrides_external_native_worktree_guidance(self):
        instructions = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        required_rules = (
            "## Assigned-folder boundary",
            "Work only in the folder assigned to the session",
            "Do not create any directory or worktree outside the assigned folder",
            "Do not move the session or primary working directory outside the assigned folder",
            "using-git-worktrees",
            "Consent to isolation is not consent to leave the assigned folder",
        )
        for rule in required_rules:
            with self.subTest(rule=rule):
                self.assertIn(rule, instructions)

    def test_native_tools_may_not_choose_an_external_destination(self):
        instructions = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("must not be invoked", instructions)
        self.assertIn("chooses its own destination outside the assigned folder", instructions)
        self.assertIn("Any permitted worktree must be inside the assigned folder", instructions)


if __name__ == "__main__":
    unittest.main()
