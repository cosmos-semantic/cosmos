from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from tools.reference_self_hosting import repository_root
from tools.reference_self_hosting_environment import (
    StaleProjectionError,
    build_self_hosting_environment,
    clean_worktree_environment,
    tracked_worktree_changes,
)


class AR4SelfHostingDecouplingTests(unittest.TestCase):
    def test_clean_worktree_environment_creates_clean_projection(self):
        root = repository_root()
        with clean_worktree_environment(root) as worktree_path:
            self.assertTrue(worktree_path.is_dir())
            self.assertTrue((worktree_path / ".git").exists())
            self.assertTrue((worktree_path / "AGENTS.md").is_file())
            self.assertEqual(tracked_worktree_changes(worktree_path), ())

            # build_self_hosting_environment against the worktree succeeds cleanly
            env = build_self_hosting_environment(worktree_path)
            self.assertEqual(env.repository_resource_root, worktree_path.resolve())
            status = env.synchronization_status()
            self.assertTrue(status.current)
            self.assertEqual(status.tracked_worktree_changes, ())

    def test_environment_variable_override(self):
        root = repository_root()
        with clean_worktree_environment(root) as worktree_path:
            old = os.environ.get("COSMOS_SELF_HOSTING_WORKTREE_ROOT")
            os.environ["COSMOS_SELF_HOSTING_WORKTREE_ROOT"] = str(worktree_path)
            try:
                env = build_self_hosting_environment()
                self.assertEqual(env.repository_resource_root, worktree_path.resolve())
            finally:
                if old is not None:
                    os.environ["COSMOS_SELF_HOSTING_WORKTREE_ROOT"] = old
                else:
                    os.environ.pop("COSMOS_SELF_HOSTING_WORKTREE_ROOT", None)


if __name__ == "__main__":
    unittest.main()
