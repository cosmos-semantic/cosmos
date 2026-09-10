"""Regression tests for the Cosmos 1.6 unified CLI (P6.01).

Exercises the one-command onboarding flow:
  - cosmos init   bootstraps a World around an existing Git repo
  - cosmos status reports World health and activation state
  - cosmos validate validates the environment pack

The `cosmos open` and `cosmos doctor` subcommands are not exercised here
because they launch long-running servers / external processes; they are
covered by smoke_cosmos_onboarding.py and the existing Studio/doctor suites.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools.cosmos import cmd_init, cmd_status, cmd_validate


def _make_temp_git_repo() -> Path:
    """Create a throwaway Git repo with a README.md for first-read."""
    tmp = Path(tempfile.mkdtemp(prefix="cosmos-p6.01-test-"))
    subprocess.run(["git", "init"], cwd=str(tmp), capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@cosmos.local"],
        cwd=str(tmp), capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Cosmos Test"],
        cwd=str(tmp), capture_output=True, check=True,
    )
    (tmp / "README.md").write_text("# Test Project\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(tmp), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=str(tmp), capture_output=True, check=True,
    )
    return tmp


class TestCosmosOnboarding(unittest.TestCase):
    """P6.01: one-command onboarding contract."""

    def setUp(self):
        self.project = _make_temp_git_repo()

    def tearDown(self):
        shutil.rmtree(self.project, ignore_errors=True)

    def test_init_creates_world_and_activates_runtime(self):
        """`cosmos init` creates the manifest, .cosmos dir, githooks, and DB."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_init(self.project)
        self.assertEqual(rc, 0, buf.getvalue())

        # Manifest exists.
        manifest = self.project / "cosmos.environment.json"
        self.assertTrue(manifest.is_file(), "manifest not created")

        # .cosmos directory with graph.json.
        graph = self.project / ".cosmos" / "graph.json"
        self.assertTrue(graph.is_file(), "graph.json not created")

        # Githooks installed.
        hooks_dir = self.project / ".githooks"
        self.assertTrue(hooks_dir.is_dir(), ".githooks not created")
        hook_names = {p.name for p in hooks_dir.iterdir()}
        self.assertIn("post-commit", hook_names)
        self.assertIn("post-checkout", hook_names)
        self.assertIn("post-merge", hook_names)

        # Runtime DB activated by live-read.
        db = self.project / ".cosmos" / "runtime.sqlite3"
        self.assertTrue(db.is_file(), "runtime.sqlite3 not created")

    def test_init_is_idempotent(self):
        """Running `cosmos init` twice does not crash and is a no-op."""
        cmd_init(self.project)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_init(self.project)
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertIn("bootstrap skipped", buf.getvalue())

    def test_status_reports_initialized_world(self):
        """`cosmos status` returns 0 and includes environment metadata."""
        cmd_init(self.project)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_status(self.project)
        self.assertEqual(rc, 0, buf.getvalue())

        import json
        info = json.loads(buf.getvalue())
        self.assertTrue(info["world_initialized"])
        self.assertTrue(info["pack_valid"])
        self.assertIn("environment_id", info)
        self.assertIn("node_count", info)
        self.assertTrue(info["runtime_db_exists"])

    def test_status_fails_gracefully_without_world(self):
        """`cosmos status` returns 1 and prints a hint when no World exists."""
        # Remove the manifest to simulate an uninitialized project.
        (self.project / "cosmos.environment.json").unlink(missing_ok=True)
        shutil.rmtree(self.project / ".cosmos", ignore_errors=True)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_status(self.project)
        self.assertEqual(rc, 1)
        import json
        info = json.loads(buf.getvalue())
        self.assertFalse(info["world_initialized"])
        self.assertIn("hint", info)

    def test_validate_succeeds_after_init(self):
        """`cosmos validate` returns 0 after a successful init."""
        cmd_init(self.project)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_validate(self.project)
        self.assertEqual(rc, 0, buf.getvalue())

        import json
        result = json.loads(buf.getvalue())
        self.assertTrue(result["valid"])
        self.assertIn("environment_id", result)
        self.assertIn("case_ids", result)

    def test_validate_fails_without_manifest(self):
        """`cosmos validate` returns 1 and prints a hint without a manifest."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cmd_validate(self.project)
        self.assertEqual(rc, 1)
        import json
        result = json.loads(buf.getvalue())
        self.assertFalse(result["valid"])
        self.assertIn("hint", result)


if __name__ == "__main__":
    unittest.main()
