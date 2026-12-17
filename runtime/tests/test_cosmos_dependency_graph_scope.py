"""Regression guard: hygiene dependency graph scans only git-visible sources (rule R-0).

2026-09-17: pre-commit hygiene took ~10.5 minutes because the dependency graph walked every
directory on disk, including other git worktrees under .claude/worktrees and ignored trees.
Slow gates push people and agents toward `--no-verify`, which defeats enforcement.
"""

from __future__ import annotations

from tools import cosmos_proc as subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tools.cosmos_dependency_graph import RepositoryDependencyGraph


class DependencyGraphScopeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-depgraph-scope-")
        self.root = Path(self._tmp.name)
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        (self.root / "pkg").mkdir()
        (self.root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "pkg" / "a.py").write_text("from pkg import b\n", encoding="utf-8")
        (self.root / "pkg" / "b.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("ignored_tree/\n", encoding="utf-8")
        (self.root / "ignored_tree").mkdir()
        (self.root / "ignored_tree" / "huge.py").write_text("import pkg.b\n", encoding="utf-8")
        worktree = self.root / ".claude" / "worktrees" / "agent-x" / "pkg"
        worktree.mkdir(parents=True)
        (worktree / "c.py").write_text("from pkg import b\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "pkg", ".gitignore"], check=True)
        (self.root / "pkg" / "untracked.py").write_text("from pkg import a\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_ignored_and_worktree_trees_are_not_scanned(self):
        graph = RepositoryDependencyGraph(repo_root=self.root)
        files = set(graph._candidate_files())
        self.assertIn("pkg/a.py", files)
        self.assertIn("pkg/untracked.py", files)  # untracked but not ignored is still a source
        self.assertNotIn("ignored_tree/huge.py", files)
        self.assertFalse(any(f.startswith(".claude/") for f in files))
        indexed = set(graph.forward_graph) | set(graph.reverse_graph)
        self.assertFalse(any("ignored_tree" in f or ".claude" in f for f in indexed))

    def test_non_git_directory_falls_back_to_filtered_walk(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-depgraph-nogit-") as tmp:
            root = Path(tmp)
            (root / "m.py").write_text("import os\n", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "x.js").write_text("require('y')\n", encoding="utf-8")
            files = set(RepositoryDependencyGraph(repo_root=root)._candidate_files())
            self.assertIn("m.py", files)
            self.assertFalse(any("node_modules" in f for f in files))

    def test_build_is_fast_on_small_repo(self):
        start = time.perf_counter()
        RepositoryDependencyGraph(repo_root=self.root)
        self.assertLess(time.perf_counter() - start, 10)


if __name__ == "__main__":
    unittest.main()
