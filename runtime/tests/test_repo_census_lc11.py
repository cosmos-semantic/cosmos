"""LC1.1 regression guards: the repository-state census is accurate and read-only.

Proves the required adversarial/accuracy matrix for ``tools.cosmos_repo_census``:

* a detached worktree is not reported as a branch;
* a local-only commit is surfaced rather than silently treated as canonical;
* an unmerged remote branch is not labelled merged;
* staged vs unstaged vs untracked are distinguishable;
* a stale serving copy is reported as stale, never rewritten to canonical;
* absent origin / network / serving copy reports UNAVAILABLE rather than "clean";
* rerunning against unchanged repository state yields materially identical census
  facts (and the census mutates nothing).

The census keeps five truth planes distinct — canonical remote, local checkout,
linked worktree, forge/PR, serving copy — and every fact carries its source.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tools import cosmos_repo_census as census


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout.strip()


def make_repo(root: Path, *, with_origin: bool) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC1.1 Tests")
    git(root, "config", "commit.gpgsign", "false")
    (root / "committed.txt").write_text("base\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-m", "base")
    if with_origin:
        bare = root.parent / "origin.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        git(root, "remote", "add", "origin", str(bare))
        git(root, "push", "-u", "origin", "main")
    return root


# Deterministic probe fakes: tests never touch the real forge / serving plane / network.
NO_PRS = lambda: ([], None)  # noqa: E731
NO_SERVING = lambda: {}  # noqa: E731
REACHABLE = lambda root: (True, None)  # noqa: E731


def probe(root: Path, **overrides: Any) -> dict:
    return census.collect(
        root,
        pr_lister=overrides.get("pr_lister", NO_PRS),
        serving_loader=overrides.get("serving_loader", NO_SERVING),
        origin_probe=overrides.get("origin_probe", REACHABLE),
    )


class DetachedWorktreeTests(unittest.TestCase):
    def test_detached_worktree_is_not_reported_as_a_branch(self):
        with tempfile.TemporaryDirectory(prefix="lc11-wt-") as tmp:
            root = make_repo(Path(tmp) / "repo", with_origin=True)
            detached = Path(tmp) / "detached-checkout"
            git(root, "worktree", "add", "--detach", str(detached), "HEAD")
            norm = lambda p: str(p).replace("\\", "/").rstrip("/")  # noqa: E731
            c = probe(root)
            entries = [w for w in c["linked_worktrees"]["worktrees"] if norm(w["path"]) == norm(detached)]
            self.assertEqual(len(entries), 1, "detached worktree must be inventoried")
            self.assertIsNone(entries[0]["branch"], "detached worktree must not report a branch")
            self.assertTrue(entries[0]["detached"])
            branch_names = [b["name"] for b in c["local_checkout"]["local_branches"]["branches"]]
            self.assertNotIn(str(detached), branch_names)
            # The main checkout keeps its branch; only the detached one is branchless.
            main_entries = [w for w in c["linked_worktrees"]["worktrees"] if w["is_main_checkout"]]
            self.assertEqual(main_entries[0]["branch"], "main")


class LocalOnlyCommitTests(unittest.TestCase):
    def test_local_only_commit_is_surfaced_not_treated_as_canonical(self):
        with tempfile.TemporaryDirectory(prefix="lc11-local-") as tmp:
            root = make_repo(Path(tmp) / "repo", with_origin=True)
            (root / "local_only.txt").write_text("unpushed\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-m", "local-only work")
            local_sha = git(root, "rev-parse", "HEAD")
            c = probe(root)
            self.assertIn(local_sha, c["local_only_commits"]["commits"])
            # It is NOT canonical: origin/main does not point at it, and local main leads.
            self.assertNotEqual(c["canonical_remote"]["origin_main_sha"], local_sha)
            self.assertEqual(c["local_checkout"]["local_main_vs_origin_main"], "ahead")


class RemoteBranchClassificationTests(unittest.TestCase):
    def test_unmerged_remote_branch_is_not_labelled_merged(self):
        with tempfile.TemporaryDirectory(prefix="lc11-remote-") as tmp:
            root = make_repo(Path(tmp) / "repo", with_origin=True)
            # origin/feature = base + one commit -> ahead of origin/main, not merged.
            git(root, "checkout", "-b", "feature")
            (root / "feature.py").write_text("x = 1\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-m", "feature work")
            git(root, "push", "origin", "feature")
            # origin/done = exactly origin/main -> merged.
            git(root, "checkout", "main")
            git(root, "checkout", "-b", "done")
            git(root, "push", "origin", "done")
            git(root, "checkout", "main")
            c = probe(root)
            classified = {b["name"]: b for b in c["branch_classification"]["branches"]}
            self.assertIn("feature", classified)
            self.assertIn("done", classified)
            self.assertEqual(classified["feature"]["classification"], "unmerged")
            self.assertIs(classified["feature"]["merged_into_canonical_main"], False)
            self.assertGreater(classified["feature"]["ahead_of_canonical_main"], 0)
            self.assertEqual(classified["done"]["classification"], "merged")


class WorkingTreeClassificationTests(unittest.TestCase):
    def test_staged_vs_unstaged_vs_untracked_are_distinguishable(self):
        with tempfile.TemporaryDirectory(prefix="lc11-wt-state-") as tmp:
            root = make_repo(Path(tmp) / "repo", with_origin=True)
            (root / "staged_new.txt").write_text("staged\n", encoding="utf-8")
            git(root, "add", "staged_new.txt")            # STAGED
            (root / "committed.txt").write_text("modified\n", encoding="utf-8")  # UNSTAGED
            (root / "untracked_new.txt").write_text("untracked\n", encoding="utf-8")  # UNTRACKED
            c = probe(root)
            wt = c["local_checkout"]["working_tree"]
            staged, unstaged, untracked = wt["staged_files"], wt["unstaged_files"], wt["untracked_files"]
            self.assertEqual(staged, ["staged_new.txt"])
            self.assertEqual(unstaged, ["committed.txt"])
            self.assertEqual(untracked, ["untracked_new.txt"])
            # Disjoint: no file appears in more than one bucket.
            self.assertFalse(set(staged) & set(unstaged))
            self.assertFalse(set(staged) & set(untracked))
            self.assertFalse(set(unstaged) & set(untracked))


class ServingCopyTests(unittest.TestCase):
    def test_stale_serving_copy_reported_stale_and_never_rewritten(self):
        with tempfile.TemporaryDirectory(prefix="lc11-serving-") as tmp:
            root = make_repo(Path(tmp) / "repo", with_origin=True)
            base_sha = git(root, "rev-parse", "HEAD")
            # Advance origin/main so the serving commit (base) becomes an ancestor -> stale.
            (root / "advance.txt").write_text("advance\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-m", "advance")
            git(root, "push", "origin", "main")
            origin_main = git(root, "rev-parse", "origin/main")

            state_file = Path(tmp) / "serving-state.json"
            state = {"commit": base_sha, "ref": "origin/main",
                     "worktree": str(root), "project": str(root)}
            state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

            def loader() -> dict[str, Any]:
                return json.loads(state_file.read_text(encoding="utf-8"))

            before = state_file.read_text(encoding="utf-8")
            c = probe(root, serving_loader=loader)
            after = state_file.read_text(encoding="utf-8")

            self.assertEqual(c["serving_copy"]["freshness"], "stale")
            self.assertEqual(c["serving_copy"]["identity"]["state_commit"], base_sha)
            self.assertNotEqual(c["serving_copy"]["identity"]["state_commit"], origin_main)
            # Never rewritten to canonical:
            self.assertEqual(before, after, "census must not mutate the serving state")


class UnobservableTests(unittest.TestCase):
    def test_absent_origin_network_and_serving_report_unavailable_not_clean(self):
        with tempfile.TemporaryDirectory(prefix="lc11-absent-") as tmp:
            # (a) absent origin
            offline = make_repo(Path(tmp) / "no-origin", with_origin=False)
            c = probe(offline)
            remote = c["canonical_remote"]
            self.assertFalse(remote["origin_configured"])
            self.assertEqual(remote["origin_main_sha"]["status"], census.UNAVAILABLE)
            self.assertEqual(c["local_checkout"]["local_main_vs_origin_main"]["status"], census.NOT_OBSERVABLE)
            # (b) origin configured but network unreachable -> not "clean"
            online = make_repo(Path(tmp) / "net-down", with_origin=True)
            c2 = probe(online, origin_probe=lambda root: (False, "network unreachable"))
            self.assertEqual(c2["canonical_remote"]["remote_reachability"], "unreachable")
            # (c) serving copy absent -> UNAVAILABLE, never "clean"/"current"
            c3 = probe(offline, serving_loader=lambda: {})
            self.assertEqual(c3["serving_copy"]["freshness"]["status"], census.UNAVAILABLE)
            # (d) forge absent -> UNAVAILABLE
            c4 = probe(offline, pr_lister=lambda: (None, "gh unavailable"))
            self.assertEqual(c4["forge_pr"]["status"]["status"], census.UNAVAILABLE)
            # Every absence is enumerated explicitly rather than silently omitted.
            self.assertTrue(c4["unobservable"], "unobservable facts must be enumerated")


class DeterminismTests(unittest.TestCase):
    def test_rerun_yields_materially_identical_census_and_mutates_nothing(self):
        with tempfile.TemporaryDirectory(prefix="lc11-deterministic-") as tmp:
            root = make_repo(Path(tmp) / "repo", with_origin=True)
            (root / "staged_new.txt").write_text("staged\n", encoding="utf-8")
            git(root, "add", "staged_new.txt")
            git(root, "checkout", "-b", "side")
            (root / "side.py").write_text("y = 2\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-m", "side work")
            git(root, "checkout", "main")

            status_before = git(root, "status", "--porcelain")
            branches_before = git(root, "for-each-ref", "refs/heads", "--format=%(refname):%(objectname)")
            worktrees_before = git(root, "worktree", "list")

            first = probe(root)
            second = probe(root)

            self.assertEqual(first, second, "identical repository state must yield identical census facts")
            # Read-only: no branch/worktree/working-tree state was mutated.
            self.assertEqual(git(root, "status", "--porcelain"), status_before)
            self.assertEqual(git(root, "for-each-ref", "refs/heads", "--format=%(refname):%(objectname)"), branches_before)
            self.assertEqual(git(root, "worktree", "list"), worktrees_before)


if __name__ == "__main__":
    unittest.main()
