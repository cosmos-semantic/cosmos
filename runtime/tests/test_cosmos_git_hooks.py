"""core.hooksPath that disables the repository's hooks (F-020). Runs with core.hooksPath=false in an ISOLATED git config (GIT_CONFIG_GLOBAL
in a temporary folder), never the owner's ~/.gitconfig. Positive controls: false and a missing folder are found and unset; a real
folder is left alone; with hooksPath=false a weakening commit goes through (negative control: the guard never runs); after the fix
the same commit is refused by the installed guard, run by git itself."""
from __future__ import annotations

import ast
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_git_hooks as hooks
from tools import cosmos_proc as proc
from tools import cosmos_wrong_direction as wd

REPO = Path(__file__).resolve().parents[2]


def _folder(prefix):
    folder = Path(tempfile.mkdtemp(prefix=prefix))
    return folder


class HooksPathSettingTests(unittest.TestCase):
    def setUp(self):
        self.home = _folder("cosmos-hooks-config-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.config = self.home / "gitconfig"
        patch = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.config), "GIT_CONFIG_NOSYSTEM": "1"})
        patch.start()
        self.addCleanup(patch.stop)

    def _set(self, value):
        self.config.write_text(f"[core]\n\thooksPath = {value}\n", encoding="utf-8")

    def test_false_is_found_and_unset(self):
        self._set("false")
        self.assertEqual([p["scope"] for p in hooks.broken(None)], ["global"])
        report = hooks.ensure(None)
        self.assertEqual(report["status"], "repaired", report)
        self.assertEqual(hooks.broken(None), [])
        self.assertNotIn("hooksPath", self.config.read_text(encoding="utf-8"))

    def test_a_folder_that_does_not_exist_is_found(self):
        self._set((self.home / "missing-hooks").as_posix())  # git reads backslashes in a config value as escapes
        self.assertEqual(len(hooks.broken(None)), 1)
        self.assertEqual(hooks.ensure(None)["status"], "repaired")

    def test_a_real_folder_is_left_alone(self):
        folder = self.home / "hooks"
        folder.mkdir()
        self._set(str(folder).replace("\\", "/"))
        before = self.config.read_text(encoding="utf-8")
        self.assertEqual(hooks.broken(None), [])
        self.assertEqual(hooks.ensure(None)["status"], "ok")
        self.assertEqual(self.config.read_text(encoding="utf-8"), before)


class CommitGuardWithHooksPathFalseTests(unittest.TestCase):
    """A weakening commit (a required check removed from the gate profile) in a repository with core.hooksPath=false."""

    def setUp(self):
        self.home = _folder("cosmos-hooks-guard-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.config = self.home / "gitconfig"
        self.config.write_text("[core]\n\thooksPath = false\n", encoding="utf-8")
        patch = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.config), "GIT_CONFIG_NOSYSTEM": "1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.profile = (REPO / "tools" / "cosmos_gate_service.py").read_text(encoding="utf-8")

    def _weakening_commit(self):
        repo = _folder("cosmos-hooks-repo-")
        self.addCleanup(shutil.rmtree, repo, True)
        (repo / "tools").mkdir()
        git = lambda *a: proc.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t.invalid", *a],
                                  capture_output=True, text=True, timeout=120)
        git("init", "-q")
        (repo / "tools" / "cosmos_gate_service.py").write_text(self.profile, encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "-m", "seed")
        lines = self.profile.splitlines(keepends=True)
        weak = self.profile
        for node in ast.walk(ast.parse(self.profile)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_test"
                    and node.args and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == "test_cosmos_gate"):
                candidate = "".join(lines[:node.lineno - 1] + lines[node.end_lineno:])
                if candidate != self.profile:
                    weak = candidate
                    break
        self.assertNotEqual(weak, self.profile, "_test('test_cosmos_gate', ...) not found in tools/cosmos_gate_service.py")
        compile(weak, "tools/cosmos_gate_service.py", "exec")
        (repo / "tools" / "cosmos_gate_service.py").write_text(weak, encoding="utf-8")
        git("add", "-A")
        return repo, git

    def test_negative_control_the_guard_never_runs_while_hooks_path_is_false(self):
        repo, git = self._weakening_commit()
        wd.install_hooks(repo)
        commit = git("commit", "-q", "-m", "weaken")
        self.assertEqual(commit.returncode, 0, "with core.hooksPath=false git runs no hook, so the commit goes through")

    def test_after_the_fix_the_installed_guard_refuses_the_weakening_commit(self):
        repo, git = self._weakening_commit()
        wd.install_hooks(repo)
        self.assertEqual(hooks.ensure(repo)["status"], "repaired")
        commit = git("commit", "-q", "-m", "weaken")
        self.assertNotEqual(commit.returncode, 0, "the guard must refuse the commit that removes a required check")
        self.assertIn("test_cosmos_gate", commit.stderr + commit.stdout)


if __name__ == "__main__":
    unittest.main()
