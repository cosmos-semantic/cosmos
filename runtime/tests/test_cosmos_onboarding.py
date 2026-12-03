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
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools.cosmos import cmd_init, cmd_status, cmd_validate


def _make_temp_git_repo() -> Path:
    """Create a throwaway Git repo with a README.md for first-read."""
    tmp = Path(tempfile.mkdtemp(prefix="cosmos-p6.01-test-"))
    subprocess.run(["git", "init"], cwd=str(tmp), capture_output=True, check=True, timeout=600)
    subprocess.run(
        ["git", "config", "user.email", "test@cosmos.local"],
        cwd=str(tmp), capture_output=True, check=True,
        timeout=600,
    )
    subprocess.run(
        ["git", "config", "user.name", "Cosmos Test"],
        cwd=str(tmp), capture_output=True, check=True,
        timeout=600,
    )
    (tmp / "README.md").write_text("# Test Project\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(tmp), capture_output=True, check=True, timeout=600)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=str(tmp), capture_output=True, check=True,
        timeout=600,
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

        # No git hooks: cosmos init installs none and leaves core.hooksPath alone (binding does not
        # need hooks, and blocking hooks in user projects are not Cosmos's to install).
        self.assertFalse((self.project / ".githooks").exists(), "cosmos init must not install hooks")
        hooks_path = subprocess.run(["git", "-C", str(self.project), "config", "--local", "--get", "core.hooksPath"],
                                    capture_output=True, text=True).stdout.strip()
        self.assertEqual(hooks_path, "", "cosmos init must not set core.hooksPath")

        # The scripted 1.5 live-read is not part of init (it failed on real projects); the retrieval
        # index, which content matching needs, is.
        db = self.project / ".cosmos" / "runtime.sqlite3"
        self.assertFalse(db.is_file(), "cosmos init must not run the 1.5 scripted live-read")
        self.assertTrue((self.project / ".cosmos" / "retrieval" / "index.sqlite3").is_file(),
                        "cosmos init must build the retrieval index")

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
        self.assertIn("runtime_db_exists", info)
        self.assertIn("hygiene_status", info)
        self.assertIn("status", info["hygiene_status"])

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


class RetireCosmosHooksTests(unittest.TestCase):
    """Re-running cosmos init on a project attached by an older version removes only what Cosmos wrote."""

    def make_project(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="cosmos-retire-hooks-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "project"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=120)
        return root

    def install_old_style(self, root: Path) -> None:
        from tools.cosmos15_operator import _install_githooks
        _install_githooks(root / ".githooks")  # what earlier `cosmos init` wrote, incl. core.hooksPath

    def test_old_cosmos_hooks_are_removed_and_hooks_path_unset_when_nothing_else_remains(self):
        from tools.cosmos_githooks import retire_cosmos_hooks
        root = self.make_project()
        self.install_old_style(root)
        result = retire_cosmos_hooks(root)
        self.assertIn("commit-msg", result["removed"])
        self.assertFalse((root / ".githooks").exists())
        self.assertTrue(result["hooks_path_unset"])
        self.assertEqual(subprocess.run(["git", "-C", str(root), "config", "--local", "--get", "core.hooksPath"],
                                        capture_output=True, text=True).stdout.strip(), "")

    def test_user_hooks_are_kept_and_hooks_path_stays_while_one_remains(self):
        from tools.cosmos_githooks import retire_cosmos_hooks
        root = self.make_project()
        self.install_old_style(root)
        (root / ".githooks" / "my-own-check").write_text("#!/bin/sh\necho user\n", encoding="utf-8")
        result = retire_cosmos_hooks(root)
        self.assertIn("commit-msg", result["removed"])  # Cosmos's blocking hook goes
        self.assertTrue((root / ".githooks" / "my-own-check").is_file())  # the user's hook stays
        self.assertFalse((root / ".githooks" / "pre-commit").exists())
        self.assertFalse(result["hooks_path_unset"])
        self.assertEqual(result["hooks_path_now"], ".githooks")

    def test_a_file_without_the_marker_is_never_removed(self):
        from tools.cosmos_githooks import retire_cosmos_hooks
        root = self.make_project()
        (root / ".githooks").mkdir()
        (root / ".githooks" / "pre-commit").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        result = retire_cosmos_hooks(root)
        self.assertEqual(result["removed"], [])
        self.assertTrue((root / ".githooks" / "pre-commit").is_file())

    def test_committed_cosmos_hooks_are_reported_for_the_owner_to_commit(self):
        from tools.cosmos_githooks import retire_cosmos_hooks
        root = self.make_project()
        (root / ".githooks").mkdir()
        # One Cosmos-marked hook, committed. (The full old set would also install a post-commit hook
        # that starts a background refresh, which holds files open while the test cleans up.)
        (root / ".githooks" / "commit-msg").write_text(
            "#!/bin/sh\n# cosmos-managed: old blocking hook\nexit 0\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", ".githooks"], check=True, timeout=120)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-q", "--no-verify", "-m", "old hooks"], check=True, timeout=120)
        result = retire_cosmos_hooks(root)
        self.assertIn("commit-msg", result["deleted_committed"])
        self.assertFalse((root / ".githooks" / "commit-msg").exists())  # deleted in the working tree
        # Nothing was committed for the owner: the deletion is still unstaged.
        status = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", ".githooks"],
                                capture_output=True, text=True, timeout=120).stdout
        self.assertIn(".githooks/commit-msg", status)
