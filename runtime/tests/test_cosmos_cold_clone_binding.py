"""Regression tests: a cold clone must self-bind, not start blind.

A fresh clone of a Cosmos-attached repository has no ``cosmos.environment.json``
or ``.cosmos/graph.json`` (both git-ignored, D29). The SessionStart background
refresh spawns ``cosmos_developer_world.py <root> current``; before the
``ensure_attached`` self-heal that call died with ``FileNotFoundError`` and left
every cold session UNBOUND -- an agent blind on the very repository Cosmos exists
to keep it oriented in.

Every test uses a throwaway Git repository; nothing reads the host's real .cosmos.
"""
from __future__ import annotations

import io
import json
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from tools import cosmos_developer_world as nav
from tools.cosmos_developer_world import (
    GRAPH_RELATIVE,
    MANIFEST_NAME,
    ensure_attached,
    refresh_project_world,
)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


class ColdCloneBindingTests(unittest.TestCase):
    def make_unattached_repo(self) -> Path:
        """A git repo with content but NO Cosmos manifest/graph (a cold clone)."""
        temp = tempfile.TemporaryDirectory(prefix="cosmos-cold-clone-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        root.mkdir(parents=True)
        _git(root, "init", "-q")
        _git(root, "config", "user.name", "Cosmos Test")
        _git(root, "config", "user.email", "cosmos@example.invalid")
        _git(root, "config", "core.autocrlf", "false")
        (root / "app.py").write_text("READY = True\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-q", "-m", "initial")
        return root

    def test_cold_repo_starts_unattached(self):
        root = self.make_unattached_repo()
        self.assertFalse((root / MANIFEST_NAME).is_file())
        self.assertFalse((root / GRAPH_RELATIVE).is_file())

    def test_refresh_project_world_stays_strict_on_unattached(self):
        """The library contract is unchanged: it refuses an unattached project."""
        root = self.make_unattached_repo()
        with self.assertRaises(FileNotFoundError):
            refresh_project_world(root)

    def test_ensure_attached_bootstraps_cold_clone(self):
        root = self.make_unattached_repo()
        returned = ensure_attached(root)
        self.assertEqual(returned.resolve(), root.resolve())
        self.assertTrue((root / MANIFEST_NAME).is_file())
        self.assertTrue((root / GRAPH_RELATIVE).is_file())
        # And now the previously-strict projection succeeds.
        result = refresh_project_world(root)
        self.assertIn("environment_id", result)

    def test_ensure_attached_is_idempotent(self):
        root = self.make_unattached_repo()
        ensure_attached(root)
        manifest = (root / MANIFEST_NAME).read_text(encoding="utf-8")
        # A second call must not re-bootstrap or fail; the manifest is preserved.
        ensure_attached(root)
        self.assertEqual((root / MANIFEST_NAME).read_text(encoding="utf-8"), manifest)

    def test_ensure_attached_requires_git_repo(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-cold-clone-nongit-")
        self.addCleanup(temp.cleanup)
        with self.assertRaises(ValueError):
            ensure_attached(Path(temp.name))

    def test_navigator_current_cli_self_binds(self):
        """The exact SessionStart spawn (`... <root> current`) now self-binds."""
        root = self.make_unattached_repo()
        argv = ["cosmos-developer-world", str(root), "current"]
        with mock.patch.object(sys, "argv", argv):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = nav.main()
        self.assertEqual(rc, 0)
        self.assertTrue((root / MANIFEST_NAME).is_file())
        self.assertTrue((root / GRAPH_RELATIVE).is_file())
        payload = json.loads(buf.getvalue())
        self.assertIn("environment_id", payload)


if __name__ == "__main__":
    unittest.main()
