"""F-008 (owner directive 2026-10-12): approval carry-over (item 2), the memory-collision union (item 3), the protection
check (item 4) and the proof-change rule (X-007). Real git in temporary repositories; nothing touches the owner's home."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Optional

from tools import cosmos_proc as subprocess

from tools import cosmos_gate_backlog as backlog
from tools import cosmos_gate_carry as carry
from tools import cosmos_gate_protect as protect
from tools import cosmos_gate_union as union

ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.invalid"}
MEMORY = "cosmos-memory.jsonl"


def git(cwd, *args, check=True):
    done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=ENV)
    if check and done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {done.stderr}")
    return done.stdout.strip()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


_REPO_TEMPLATE: tuple[Path, Path] | None = None


def _repo_template() -> tuple[Path, Path]:
    global _REPO_TEMPLATE
    if _REPO_TEMPLATE is not None and _REPO_TEMPLATE[0].is_dir() and _REPO_TEMPLATE[1].is_dir():
        return _REPO_TEMPLATE
    import atexit
    tpl = Path(tempfile.mkdtemp(prefix="cosmos-f008-tpl-"))
    atexit.register(shutil.rmtree, tpl, True)
    origin = tpl / "origin.git"
    work = tpl / "work"
    git(tpl, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tpl, "init", "-q", "-b", "main", str(work))
    git(work, "remote", "add", "origin", "__ORIGIN_PLACEHOLDER__")
    _REPO_TEMPLATE = (origin, work)
    return _REPO_TEMPLATE


class Repo:
    """A bare origin plus a working clone that the tests commit in."""

    def __init__(self, testcase, template: tuple[Path, Path] | None = None):
        temp = tempfile.mkdtemp(prefix="cosmos-f008-")
        testcase.addCleanup(shutil.rmtree, temp, True)
        self.origin = Path(temp) / "origin.git"
        self.work = Path(temp) / "work"
        tpl_origin, tpl_work = template if template is not None else _repo_template()
        shutil.copytree(tpl_origin, self.origin)
        shutil.copytree(tpl_work, self.work)
        cfg = self.work / ".git" / "config"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("__ORIGIN_PLACEHOLDER__", self.origin.as_posix()),
                       encoding="utf-8")

    def commit(self, message: str, files: dict[str, str]) -> str:
        for path, text in files.items():
            write(self.work / path, text)
        git(self.work, "add", "-A")
        git(self.work, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", message)
        return git(self.work, "rev-parse", "HEAD")

    def push(self, branch: str) -> None:
        git(self.work, "push", "-q", "-f", "origin", f"HEAD:refs/heads/{branch}")

    def checkout(self, branch: str, start: Optional[str] = None) -> None:
        """Switch to a local branch; with ``start`` (a commit, or a branch of origin) create or reset it there first."""
        if start is None:
            git(self.work, "checkout", "-q", branch)
        else:
            git(self.work, "checkout", "-q", "-B", branch, start if len(start) == 40 else f"origin/{start}")

    def fetch(self) -> None:
        git(self.work, "fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*")

    def sha(self, ref: str) -> str:
        return git(self.work, "rev-parse", ref)


class _ClassRepo(Repo):
    def __init__(self, directory: str):
        self.origin = Path(directory) / "origin.git"
        self.work = Path(directory) / "work"
        tpl_origin, tpl_work = _repo_template()
        shutil.copytree(tpl_origin, self.origin)
        shutil.copytree(tpl_work, self.work)
        cfg = self.work / ".git" / "config"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("__ORIGIN_PLACEHOLDER__", self.origin.as_posix()),
                       encoding="utf-8")


class CarryOverTests(unittest.TestCase):
    """Item 2: an approval for SHA A covers a head B that only merges main in, with the PR's own changes identical."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-f008-carry-tpl-")
        repo = _ClassRepo(cls._tpl_dir.name)
        cls._base = repo.commit("base", {"src/app.py": "one\n", MEMORY: '{"id": "m1", "kind": "fact"}\n',
                                         "tools/cosmos_gate_x.py": "x = 1\n"})
        repo.push("main")
        repo.checkout("feat", start=cls._base)
        cls._approved = repo.commit("the PR's change", {"tools/cosmos_gate_x.py": "x = 2\n"})
        repo.push("feat")
        repo.checkout("main")
        repo.commit("main moves on", {"src/other.py": "later\n",
                                      MEMORY: '{"id": "m1", "kind": "fact"}\n{"id": "m2", "kind": "lesson"}\n'})
        repo.push("main")
        cls._main = repo.sha("HEAD")
        repo.checkout("feat")
        git(repo.work, "remote", "set-url", "origin", "__ORIGIN_PLACEHOLDER__")
        cls._tpl_pair = (repo.origin, repo.work)

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.repo = Repo(self, template=self._tpl_pair)
        self.base = self._base
        self.approved = self._approved
        self.main = self._main

    def test_the_approval_covers_the_same_head(self):
        ok, evidence = carry.approval_for(self.repo.work, self.approved, self.approved, self.main)
        self.assertTrue(ok)
        self.assertFalse(evidence["carried"])

    def test_a_merge_of_main_that_changes_only_main_carries_the_approval_over(self):
        git(self.repo.work, "merge", "--no-ff", "-q", "-m", "merge main", "main")
        merged = self.repo.sha("HEAD")
        ok, evidence = carry.approval_for(self.repo.work, self.approved, merged, self.main)
        self.assertTrue(ok, evidence)
        self.assertTrue(evidence["carried"])
        self.assertIn("exactly the merge git computes", evidence["basis"])
        self.assertEqual(len(evidence["merged_main"]), 1)

    def test_a_plain_commit_after_the_approval_is_not_covered(self):
        git(self.repo.work, "merge", "--no-ff", "-q", "-m", "merge main", "main")
        self.repo.commit("a new change", {"tools/cosmos_gate_x.py": "x = 3\n"})
        ok, evidence = carry.approval_for(self.repo.work, self.approved, self.repo.sha("HEAD"), self.main)
        self.assertFalse(ok)
        self.assertIn("is not a merge of main", evidence["reason"])

    def test_a_merge_that_also_edits_the_pr_changes_is_not_covered(self):
        # the merge resolves the file by hand: its own diff against main differs from the approved one
        git(self.repo.work, "merge", "--no-commit", "--no-ff", "-q", "main")
        write(self.repo.work / "tools/cosmos_gate_x.py", "x = 2  # edited in the merge\n")
        git(self.repo.work, "add", "-A")
        git(self.repo.work, "commit", "--no-verify", "-q", "-m", "merge main with an edit")
        ok, evidence = carry.approval_for(self.repo.work, self.approved, self.repo.sha("HEAD"), self.main)
        self.assertFalse(ok)
        self.assertIn("is not the merge git computes for its parents", evidence["reason"])

    def test_a_rewritten_history_voids_the_approval(self):
        self.repo.checkout("other", start=self.base)
        unrelated = self.repo.commit("unrelated", {"docs/x.txt": "x\n"})
        ok, evidence = carry.approval_for(self.repo.work, self.approved, unrelated, self.main)
        self.assertFalse(ok)
        self.assertIn("not in this head's history", evidence["reason"])

    def test_no_approval_means_no_carry(self):
        ok, evidence = carry.approval_for(self.repo.work, None, self.approved, self.main)
        self.assertFalse(ok)
        self.assertFalse(evidence["carried"])


class MemoryUnionTests(unittest.TestCase):
    """Item 3: a conflict only in cosmos-memory.jsonl is resolved as an append-only union; any other conflict is reported."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-f008-union-tpl-")
        repo = _ClassRepo(cls._tpl_dir.name)
        cls._base = repo.commit("base", {MEMORY: '{"id": "m1", "kind": "fact"}\n', "src/app.py": "one\n"})
        repo.push("main")
        repo.checkout("feat", start=cls._base)
        repo.commit("the PR appends a memory",
                    {MEMORY: '{"id": "m1", "kind": "fact"}\n{"id": "p1", "kind": "lesson"}\n'})
        cls._head = repo.sha("HEAD")
        repo.push("feat")
        repo.checkout("main")
        repo.commit("main appends a memory too",
                    {MEMORY: '{"id": "m1", "kind": "fact"}\n{"id": "m2", "kind": "lesson"}\n'})
        repo.push("main")
        cls._main = repo.sha("HEAD")
        git(repo.work, "remote", "set-url", "origin", "__ORIGIN_PLACEHOLDER__")
        cls._tpl_pair = (repo.origin, repo.work)

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.repo = Repo(self, template=self._tpl_pair)
        self.base = self._base
        self.head = self._head
        self.main = self._main

    def test_the_union_keeps_every_line_once_by_id(self):
        ours = '{"id": "m1"}\n{"id": "p1"}\n'
        theirs = '{"id": "m1"}\n{"id": "m2"}\n{"id": "p1", "again": true}\n'
        self.assertEqual(union.union_text(ours, theirs), '{"id": "m1"}\n{"id": "p1"}\n{"id": "m2"}\n')

    def test_a_memory_only_conflict_becomes_a_merge_with_both_sides(self):
        result = union.trial_merge(str(self.repo.origin), "feat", self.head, self.main)
        self.assertEqual(result["state"], "memory-union", result)
        pushed = union.push_merge(result, "feat")
        self.assertNotEqual(pushed, self.head)
        self.repo.fetch()
        text = git(self.repo.work, "show", f"origin/feat:{MEMORY}")
        ids = [json.loads(line)["id"] for line in text.splitlines()]
        self.assertEqual(sorted(ids), ["m1", "m2", "p1"])
        parents = git(self.repo.work, "rev-list", "--parents", "-n", "1", "origin/feat").split()
        self.assertIn(self.main, parents[1:], "the PR branch now merges main in")

    def test_a_conflict_in_code_is_reported_and_never_resolved(self):
        self.repo.checkout("feat2", start=self.base)
        self.repo.commit("the PR edits the code", {"src/app.py": "the PR's version\n"})
        pr_head = self.repo.sha("HEAD")
        self.repo.push("feat2")
        self.repo.checkout("main")
        self.repo.commit("main edits the code", {"src/app.py": "main's version\n"})
        self.repo.push("main")
        main_now = self.repo.sha("HEAD")
        result = union.trial_merge(str(self.repo.origin), "feat2", pr_head, main_now)
        self.assertEqual(result["state"], "conflict")
        self.assertEqual(result["files"], ["src/app.py"])
        self.assertEqual(git(self.repo.work, "ls-remote", str(self.repo.origin), "refs/heads/feat2").split()[0],
                         pr_head, "nothing was pushed for the conflict")

    def test_a_clean_merge_needs_no_resolution(self):
        self.repo.checkout("clean", start=self.base)
        self.repo.commit("the PR changes another file", {"src/feature.py": "f\n"})
        self.repo.push("clean")
        result = union.trial_merge(str(self.repo.origin), "clean", self.repo.sha("HEAD"), self.main)
        self.assertEqual(result["state"], "clean")


class ProtectionTests(unittest.TestCase):
    """Item 4: the protection the owner applied, read back by gate:protection on every run."""

    GITHUB_OK = {"required_status_checks": {"strict": False, "contexts": ["cosmos/gate"],
                                            "checks": [{"context": "cosmos/gate", "app_id": None}]},
                 "enforce_admins": {"enabled": True}, "allow_force_pushes": {"enabled": False},
                 "allow_deletions": {"enabled": False}, "required_pull_request_reviews": None, "restrictions": None}

    def test_the_applied_body_is_the_owners_settings(self):
        body = protect.body_for()
        self.assertTrue(body["enforce_admins"])
        self.assertFalse(body["required_status_checks"]["strict"])
        self.assertEqual(body["required_status_checks"]["contexts"], ["cosmos/gate"])
        self.assertFalse(body["allow_force_pushes"])
        self.assertFalse(body["allow_deletions"])

    def test_the_protection_as_the_owner_applied_it_passes(self):
        result = protect.protection_result(self.GITHUB_OK)
        self.assertEqual(result["status"], "pass", result["tail"])

    def test_a_looser_protection_fails_positive_control(self):
        # positive control: each weakening alone must be caught, so the check cannot pass a looser main
        weakenings = {
            "admins can bypass": ("enforce_admins", {"enabled": False}),
            "force pushes allowed": ("allow_force_pushes", {"enabled": True}),
            "deletions allowed": ("allow_deletions", {"enabled": True}),
        }
        for label, (key, value) in weakenings.items():
            raw = json.loads(json.dumps(self.GITHUB_OK))
            raw[key] = value
            result = protect.protection_result(raw)
            self.assertEqual(result["status"], "fail", label)
        raw = json.loads(json.dumps(self.GITHUB_OK))
        raw["required_status_checks"]["contexts"] = []
        raw["required_status_checks"]["checks"] = []
        self.assertIn("cosmos/gate is not a required check", protect.protection_result(raw)["tail"])

    def test_missing_protection_fails(self):
        result = protect.protection_result(None, "HTTP 404: Branch not protected")
        self.assertEqual(result["status"], "fail")
        self.assertIn("could not read main's protection", result["tail"])


class ProofChangeTests(unittest.TestCase):
    """X-007: an item on main keeps its proof unless the owner approves the change for this SHA."""

    BASE = json.dumps({"items": [{"id": "F-1", "kind": "feature", "status": "open", "proof": "scripts/a.py"}]})
    CHANGED = json.dumps({"items": [{"id": "F-1", "kind": "feature", "status": "open", "proof": "scripts/weaker.py"}]})

    def test_an_unapproved_proof_change_fails(self):
        self.assertEqual(backlog.proof_change_result(self.BASE, self.CHANGED, approved=False)["status"], "fail")

    def test_the_owners_approval_for_the_sha_allows_it(self):
        self.assertEqual(backlog.proof_change_result(self.BASE, self.CHANGED, approved=True)["status"], "pass")

    def test_an_unchanged_proof_passes_and_a_new_item_is_not_judged(self):
        self.assertEqual(backlog.proof_change_result(self.BASE, self.BASE, approved=False)["status"], "pass")
        self.assertEqual(backlog.proof_change_result(None, self.CHANGED, approved=False)["status"], "pass")


class ReconstructionTests(unittest.TestCase):
    """The carry-over is a reconstruction: each merge must equal the merge git computes for its parents (the reviewer's
    hole, 2026-10-12: a moved line kept the approval under the old hunk-free comparison)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-f008-recon-tpl-")
        repo = _ClassRepo(cls._tpl_dir.name)
        cls._base = repo.commit("base", {"tools/cosmos_gate_x.py": "one\ntwo\nthree\n",
                                         MEMORY: '{"id": "m1", "kind": "fact"}\n'})
        repo.push("main")
        repo.checkout("feat", start=cls._base)
        cls._approved = repo.commit("the PR's change", {"tools/cosmos_gate_x.py": "ONE\ntwo\nthree\n"})
        repo.push("feat")
        repo.checkout("main")
        repo.commit("main moves on", {"src/other.py": "later\n"})
        repo.push("main")
        cls._main = repo.sha("HEAD")
        repo.checkout("feat")
        git(repo.work, "remote", "set-url", "origin", "__ORIGIN_PLACEHOLDER__")
        cls._tpl_pair = (repo.origin, repo.work)

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.repo = Repo(self, template=self._tpl_pair)
        self.base = self._base
        self.approved = self._approved
        self.main = self._main

    def test_a_merge_that_moves_an_approved_line_within_its_file_is_not_carried(self):
        git(self.repo.work, "merge", "--no-commit", "--no-ff", "-q", "main")
        write(self.repo.work / "tools/cosmos_gate_x.py", "two\nthree\nONE\n")  # the approved line moved
        git(self.repo.work, "add", "-A")
        git(self.repo.work, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "merge main and move the approved line")
        ok, evidence = carry.approval_for(self.repo.work, self.approved, self.repo.sha("HEAD"), self.main)
        self.assertFalse(ok)
        self.assertIn("is not the merge git computes for its parents", evidence["reason"])

    def test_a_plain_merge_of_main_is_carried(self):
        git(self.repo.work, "merge", "--no-ff", "-q", "-m", "merge main", "main")
        ok, evidence = carry.approval_for(self.repo.work, self.approved, self.repo.sha("HEAD"), self.main)
        self.assertTrue(ok, evidence)

    def test_a_memory_only_union_merge_is_carried(self):
        self.repo.checkout("pr", start=self.base)
        self.repo.commit("the PR appends a memory", {MEMORY: '{"id": "m1", "kind": "fact"}\n{"id": "p1"}\n'})
        approved = self.repo.sha("HEAD")
        self.repo.push("pr")
        self.repo.checkout("main")
        self.repo.commit("main appends a memory", {MEMORY: '{"id": "m1", "kind": "fact"}\n{"id": "m2"}\n'})
        self.repo.push("main")
        main_now = self.repo.sha("HEAD")
        result = union.trial_merge(str(self.repo.origin), "pr", approved, main_now)
        self.assertEqual(result["state"], "memory-union", result)
        new_head = union.push_merge(result, "pr")
        self.repo.fetch()
        ok, evidence = carry.approval_for(self.repo.work, approved, new_head, main_now)
        self.assertTrue(ok, evidence)
        self.assertIn("append-only union", evidence["basis"])


if __name__ == "__main__":
    unittest.main()
