"""F-015 (the gate is fast): the input fingerprint, parallel required checks, and the re-use of passing results
(tools/cosmos_gate_fast.py and cosmos_gate.run_checks). Temporary repositories and gate homes only."""
from __future__ import annotations

import os
import ast
import hashlib
import json
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from runtime.tests.gate_local_support import LocalGate, TRUST_FILE, run_git, isolated_gate_env
from tools import cosmos_gate as gate
from tools import cosmos_gate_fast as fast
from tools import cosmos_gate_service as service
from tools import cosmos_proc as subprocess
from tools import owner_requeue as requeue
from tools import cosmos_scorecard as scorecard

ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t.invalid"}
SLEEP_ONE_SECOND = [sys.executable, "-c", "import time; time.sleep(1)"]


class RuntimeCohortTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cosmos-gate-cohort-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.file = self.root / "measurements.jsonl"
        self.context = {"origin": scorecard.REAL_GATE_ORIGIN, "engine_sha256": "a" * 64,
                        "profile_sha256": "b" * 64, "interpreter_sha256": "c" * 64, "runtime_sha": "d" * 40}

    def attempt(self, minutes, *, verdict="success", reused=False, status="pass", context=None, **changes):
        return {"pr": 7, "sha": "e" * 40, "minutes": minutes, "verdict": verdict,
                "runtime_context": self.context if context is None else context,
                "checks": [{"kind": "required", "class": "test", "status": status,
                            "tail": "re-used: actual prior pass" if reused else "real output"}], **changes}

    def append(self, result):
        return scorecard.record_gate_attempt(result, file=self.file)

    def summary(self, context=None):
        return scorecard.gate_minutes_cohort_summary(scorecard.load(self.file), context or self.context)

    def test_an_old_76_minute_engine_remains_in_history_without_poisoning_the_new_cohort(self):
        evidence = self.root / "evidence"
        evidence.mkdir()
        (evidence / "old.md").write_text("Minutes: 76\n", encoding="utf-8")
        self.append(self.attempt(76, context={**self.context, "engine_sha256": "f" * 64}))
        self.append(self.attempt(3))
        self.append(self.attempt(2, reused=True))
        self.assertFalse(scorecard.gate_minutes_summary(evidence)["meets_targets"])
        summary = self.summary()
        self.assertEqual((summary["runs"], summary["worst"], summary["other_cohort_runs"]), (2, 3, 1))
        self.assertTrue(summary["meets_targets"])
        self.assertEqual(scorecard.load(self.file)[0]["value"], 76)

    def test_failed_cold_and_warm_attempts_of_the_same_head_are_both_append_only(self):
        self.append(self.attempt(11, verdict="failure", status="fail"))
        original = self.file.read_bytes()
        self.append(self.attempt(2, reused=True))
        self.assertTrue(self.file.read_bytes().startswith(original))
        summary = self.summary()
        self.assertEqual((summary["runs"], summary["worst"], summary["failed_attempts"]), (2, 11, 1))
        self.assertEqual((summary["no_pass_reuse_attempts"], summary["with_pass_reuse_attempts"]), (1, 1))
        self.assertFalse(summary["meets_targets"], "the failed cold attempt cannot disappear behind the warm run")

    def test_demo_legacy_and_other_profile_metrics_do_not_credit_the_cohort(self):
        scorecard.record("gate_minutes_per_pr", 0.1, file=self.file, note="old demo")
        scorecard.record("gate_minutes_per_pr", 0.1, file=self.file,
                         context={**self.context, "origin": "local-demo"})
        self.append(self.attempt(1, context={**self.context, "profile_sha256": "f" * 64}))
        summary = self.summary()
        self.assertEqual((summary["runs"], summary["unattributed_or_demo_runs"], summary["other_cohort_runs"]), (0, 2, 1))

    def test_zero_refusals_and_non_judgments_are_not_duration_measurements(self):
        for changes in ({"refused": True}, {"dry_run": True}, {"governance_only": True}, {"owned": "lessons"}):
            self.assertIsNone(self.append(self.attempt(1, **changes)))
        self.assertIsNone(self.append(self.attempt(0)))
        self.assertIsNone(self.append(self.attempt(1, context={"origin": "local-demo"})))
        self.assertFalse(self.file.exists())

    def test_a_cohort_with_only_interrupted_judgments_is_shown(self):
        # the PR #398 review finding: an attempt that started and never ended is persisted, so the scorecard's cohort lines
        # must show it before the first measured completion, not report that no attempt exists
        attempt = scorecard.begin_gate_attempt(self.context, pr=7, sha="e" * 40, file=self.file)
        self.assertTrue(attempt)
        self.assertEqual(self.summary()["incomplete_attempts"], 1)
        lines = scorecard.gate_cohort_lines(scorecard.load(self.file), self.context["engine_sha256"],
                                            self.context["profile_sha256"])
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(f"runtime cohort {scorecard.gate_cohort_key(self.context)[:12]}"), lines)
        self.assertIn("incomplete 1", lines[0])
        self.assertNotIn(": meets the targets", lines[0], "an interrupted judgment can never meet the targets")

    def test_attempts_of_another_engine_or_a_demo_do_not_open_a_cohort(self):
        scorecard.begin_gate_attempt({**self.context, "engine_sha256": "f" * 64}, pr=7, sha="e" * 40, file=self.file)
        scorecard.begin_gate_attempt({**self.context, "origin": "local-demo"}, pr=7, sha="e" * 40, file=self.file)
        lines = scorecard.gate_cohort_lines(scorecard.load(self.file), self.context["engine_sha256"],
                                            self.context["profile_sha256"])
        self.assertEqual(lines, ["runtime cohort: no attributed real gate attempt for the installed engine/profile yet"])

    def test_a_fast_incomplete_attempt_does_not_meet_the_targets(self):
        self.append(self.attempt(1, verdict="failure", status="not-run"))
        summary = self.summary()
        self.assertEqual(summary["incomplete_attempts"], 1)
        self.assertFalse(summary["meets_targets"])

    def test_profile_or_interpreter_change_is_a_different_cohort_but_commit_provenance_is_retained(self):
        key = scorecard.gate_cohort_key(self.context)
        self.assertNotEqual(key, scorecard.gate_cohort_key({**self.context, "profile_sha256": "f" * 64}))
        self.assertNotEqual(key, scorecard.gate_cohort_key({**self.context, "interpreter_sha256": "f" * 64}))
        self.assertEqual(key, scorecard.gate_cohort_key({**self.context, "runtime_sha": "f" * 40}))
        self.append(self.attempt(3))
        self.append(self.attempt(2, context={**self.context, "runtime_sha": "f" * 40}))
        self.assertEqual(self.summary()["runtime_shas"], ["d" * 40, "f" * 40])

    def test_engine_identity_tracks_imported_judging_code_without_splitting_on_bookkeeping(self):
        wt = Worktree(self)
        (wt.root / "tools").mkdir()
        (wt.root / "tools/cosmos_gate.py").write_text("from . import helper\n", encoding="utf-8")
        (wt.root / "tools/helper.py").write_text("VALUE = 1\n", encoding="utf-8")
        git(wt.root, "add", "tools")
        git(wt.root, "commit", "-qm", "engine")
        before = scorecard.gate_engine_identity(wt.root)
        self.assertIsNotNone(before)
        wt.edit("docs/note.md", "bookkeeping only\n")
        self.assertEqual(before, scorecard.gate_engine_identity(wt.root))
        wt.edit("tools/helper.py", "VALUE = 2\n")
        self.assertNotEqual(before, scorecard.gate_engine_identity(wt.root))

    def test_unknown_engine_inputs_are_unattributed(self):
        with mock.patch.object(fast, "tree_entries", return_value=None):
            self.assertIsNone(scorecard.gate_engine_identity(self.root))

    def test_github_without_an_existing_exact_runtime_cannot_stamp_a_real_measurement(self):
        from tools import cosmos_gate_runtime as runtime
        forge = object.__new__(gate.GitHubForge)  # no connection, credentials or forge calls
        checkout = self.root / "checkout"
        checkout.mkdir()
        missing = self.root / "missing-runtime"
        for code, installed, head in ((checkout, missing, "d" * 40),
                                      (missing, missing, "d" * 40),
                                      (checkout, checkout, None)):
            with self.subTest(code=code, installed=installed, head=head), \
                    mock.patch.object(runtime, "is_runtime", return_value=True), \
                    mock.patch.object(runtime, "code_root", return_value=code), \
                    mock.patch.object(runtime, "runtime_root", return_value=installed), \
                    mock.patch.object(runtime, "head_of", return_value=head), \
                    mock.patch.object(scorecard, "gate_runtime_context") as stamp:
                self.assertIsNone(gate.measurement_runtime_context(forge, "b" * 64))
                stamp.assert_not_called()
        with mock.patch.object(runtime, "code_root", return_value=checkout), \
                mock.patch.object(runtime, "runtime_root", return_value=checkout), \
                mock.patch.object(runtime, "head_of", return_value="d" * 40), \
                mock.patch.object(scorecard, "gate_runtime_context", return_value=self.context) as stamp:
            context = gate.measurement_runtime_context(forge, "b" * 64)
        self.assertEqual(context["origin"], scorecard.REAL_GATE_ORIGIN)
        stamp.assert_called_once_with(checkout.resolve(), "b" * 64, "d" * 40)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env={**os.environ, **ENV},
                          check=True).stdout.strip()


_WORKTREE_TEMPLATE: Path | None = None


def _worktree_template() -> Path:
    global _WORKTREE_TEMPLATE
    if _WORKTREE_TEMPLATE is not None and _WORKTREE_TEMPLATE.is_dir():
        return _WORKTREE_TEMPLATE
    import atexit
    tpl = Path(tempfile.mkdtemp(prefix="cosmos-fast-tpl-"))
    atexit.register(shutil.rmtree, tpl, True)
    root = tpl / "wt"
    root.mkdir()
    git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "note.md").write_text("one\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "seed")
    _WORKTREE_TEMPLATE = root
    return root


class Worktree:
    def __init__(self, testcase):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-fast-"))
        testcase.addCleanup(shutil.rmtree, temp, True)
        self.root = temp / "wt"
        shutil.copytree(_worktree_template(), self.root)
        self.cache = temp / "cache.git"
        self.gate_home = temp / "gate-home"

    def edit(self, path, text):
        (self.root / path).write_text(text, encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", f"edit {path}")


class FixtureEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-fixture-editor-tpl-")
        root = Path(cls._tpl_dir.name)
        cls._tpl_wt = root / "wt"
        shutil.copytree(_worktree_template(), cls._tpl_wt)
        git(cls._tpl_wt, "branch", "-M", "main")
        (cls._tpl_wt / "tools").mkdir()
        (cls._tpl_wt / "tools/cosmos_gate.py").write_text("VALUE = 1\n", encoding="utf-8")
        (cls._tpl_wt / "tools/proof.py").write_text("assert True\n", encoding="utf-8")
        git(cls._tpl_wt, "add", ".")
        git(cls._tpl_wt, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "complete proof files")
        cls._tpl_origin = root / "origin.git"
        git(cls._tpl_wt, "clone", "-q", "--bare", str(cls._tpl_wt), str(cls._tpl_origin))
        cls._tpl_base = git(cls._tpl_wt, "rev-parse", "HEAD")
        cls._tpl_full = root / "full"
        git(cls._tpl_wt, "clone", "-q", str(cls._tpl_origin), str(cls._tpl_full))
        git(cls._tpl_full, "checkout", "-qb", "same-edit", cls._tpl_base)
        (cls._tpl_full / "docs/new.txt").write_text("same feature change\n", encoding="utf-8")
        git(cls._tpl_full, "add", ".")
        subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "same editor change"],
            cwd=str(cls._tpl_full), check=True, capture_output=True, text=True,
            env={**os.environ, **ENV, "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
                 "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"},
        )
        cls._tpl_full_edit = {
            "sha": git(cls._tpl_full, "rev-parse", "HEAD"),
            "tree": git(cls._tpl_full, "rev-parse", "HEAD^{tree}"),
            "diff": git(cls._tpl_full, "diff", "--name-status", cls._tpl_base, "HEAD"),
            "refs": git(cls._tpl_full, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes/origin"),
        }
        cls._tpl_full_cand = root / "full-candidate"
        git(cls._tpl_wt, "init", "-q", str(cls._tpl_full_cand))
        git(cls._tpl_full_cand, "fetch", "-q", "--no-tags", str(cls._tpl_full), cls._tpl_full_edit["sha"])
        git(cls._tpl_full_cand, "checkout", "-q", "--detach", cls._tpl_full_edit["sha"])
        names = git(cls._tpl_full_cand, "ls-tree", "-r", "--name-only", cls._tpl_full_edit["sha"]).splitlines()
        compile((cls._tpl_full_cand / "tools/cosmos_gate.py").read_bytes(), "tools/cosmos_gate.py", "exec")
        cls._tpl_full_files = {name: hashlib.sha256((cls._tpl_full_cand / name).read_bytes()).hexdigest() for name in names}

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-fixture-ed-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.wt = Worktree.__new__(Worktree)
        self.wt.root = temp / "wt"
        shutil.copytree(self._tpl_wt, self.wt.root)
        self.wt.cache = temp / "cache.git"
        self.wt.gate_home = temp / "gate-home"
        self.origin = temp / "origin.git"
        shutil.copytree(self._tpl_origin, self.origin)
        self.base = self._tpl_base
        source_path = Path(__file__).resolve().parents[2] / "scripts/demo/g_gate_run.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "clone_editor")
        self.code = compile(ast.Module(body=[function], type_ignores=[]), str(source_path), "exec")
        dates = mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
                                           "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"})
        dates.start()
        self.addCleanup(dates.stop)

    def clone(self, directory, touched, *, sparse_error=None):
        calls = []

        def command(args, cwd=None):
            calls.append(list(args))
            if args[:2] == ["sparse-checkout", "set"] and sparse_error:
                if sparse_error == "after-apply":
                    git(cwd or self.wt.root, *args)
                raise subprocess.CalledProcessError(129, args, stderr="controlled unsupported/failed sparse checkout")
            return git(cwd or self.wt.root, *args)

        scope = {"Path": Path, "ORIGIN": self.origin, "git": command, "subprocess": subprocess}
        exec(self.code, scope)
        scope["clone_editor"](directory, touched)
        return calls

    def commit_edit(self, directory):
        git(directory, "checkout", "-qb", "same-edit", self.base)
        (directory / "docs/new.txt").write_text("same feature change\n", encoding="utf-8")
        git(directory, "add", ".")  # the actual demo's command, with sparse files still in the committed tree
        git(directory, "commit", "--no-verify", "-qm", "same editor change")
        return {"sha": git(directory, "rev-parse", "HEAD"),
                "tree": git(directory, "rev-parse", "HEAD^{tree}"),
                "diff": git(directory, "diff", "--name-status", self.base, "HEAD"),
                "refs": git(directory, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes/origin")}

    def candidate_files(self, editor, sha, name):
        candidate = self.wt.root.parent / name
        git(self.wt.root, "init", "-q", str(candidate))
        git(candidate, "fetch", "-q", "--no-tags", str(editor), sha)
        git(candidate, "checkout", "-q", "--detach", sha)
        names = git(candidate, "ls-tree", "-r", "--name-only", sha).splitlines()
        command = ("import json,hashlib; from pathlib import Path; "
                   "compile(Path('tools/cosmos_gate.py').read_bytes(),'tools/cosmos_gate.py','exec'); "
                   "print(json.dumps({name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in "
                   + repr(names) + "}))")
        done = subprocess.run([sys.executable, "-B", "-c", command], cwd=candidate,
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        files = json.loads(done.stdout)
        self.assertIn("tools/cosmos_gate.py", files)
        self.assertIn("tools/proof.py", files)
        return files

    def test_sparse_editor_preserves_commit_refs_and_full_candidate_bytes(self):
        original_refs = git(self.origin, "for-each-ref", "--format=%(refname) %(objectname)")
        sparse = self.wt.root.parent / "sparse"
        calls = self.clone(sparse, ["docs/new.txt"])
        self.assertIn("--no-checkout", calls[0])
        before, after = self._tpl_full_edit, self.commit_edit(sparse)
        self.assertEqual(before, after)
        self.assertEqual(self._tpl_full_files,
                         self.candidate_files(sparse, after["sha"], "sparse-candidate"))
        self.assertEqual(original_refs, git(self.origin, "for-each-ref", "--format=%(refname) %(objectname)"))

    def test_main_moves_on_preserves_the_tree_without_a_followup_checkout(self):
        source_path = Path(__file__).resolve().parents[2] / "scripts/demo/g_gate_run.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in {"write", "clone_editor", "main_moves_on"}]
        scope = {"Path": Path, "ORIGIN": self.origin, "W": self.wt.root.parent,
                 "git": lambda args, cwd=None: git(cwd or self.wt.root, *args),
                 "subprocess": subprocess, "time": time}
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(source_path), "exec"), scope)

        reference = self.wt.root.parent / "full-main-editor"
        git(self.wt.root, "clone", "-q", str(self.origin), str(reference))
        path = "docs/main-progress.txt"
        (reference / path).write_text("first\nsecond\n", encoding="utf-8")
        git(reference, "add", ".")
        git(reference, "commit", "--no-verify", "-qm", "reference main advance")
        expected_tree = git(reference, "rev-parse", "HEAD^{tree}")

        with mock.patch.object(time, "time_ns", side_effect=[1, 2]):
            scope["main_moves_on"](path, "first\n", "first main advance")
            scope["main_moves_on"](path, "second\n", "append main advance", append=True)

        actual_diff = git(self.origin, "diff", "--name-status", self.base, "main")
        self.assertEqual(actual_diff, "A\tdocs/main-progress.txt")
        self.assertEqual(git(self.origin, "rev-parse", "main^{tree}"), expected_tree)
        self.assertEqual(git(self.origin, "show", "main:" + path), "first\nsecond")

    def test_tools_edits_keep_the_full_editor_for_the_x008_runtime_probe(self):
        for index, path in enumerate(("tools/cosmos_gate.py", "tools\\proof.py", "tools")):
            directory = self.wt.root.parent / f"tools-edit-{index}"
            calls = self.clone(directory, [path])
            self.assertEqual(len(calls), 1)
            self.assertNotIn("--no-checkout", calls[0])
            self.assertTrue((directory / "tools/cosmos_gate.py").is_file())

    def test_unsupported_or_partially_applied_sparse_checkout_restores_full_editor(self):
        expected = self._tpl_full_edit
        for fault in ("unsupported", "after-apply"):
            with self.subTest(fault=fault):
                fallback = self.wt.root.parent / fault
                self.clone(fallback, ["docs/new.txt"], sparse_error=fault)
                self.assertTrue((fallback / "tools/cosmos_gate.py").is_file())
                actual = self.commit_edit(fallback)
                self.assertEqual(expected, actual)


class ObjectCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-obj-cache-tpl-")
        root = Path(cls._tpl_dir.name)
        cls._tpl_wt = root / "wt"
        shutil.copytree(_worktree_template(), cls._tpl_wt)
        git(cls._tpl_wt, "branch", "-M", "main")
        git(cls._tpl_wt, "checkout", "-qb", "candidate")
        (cls._tpl_wt / "src/a.py").write_text("VALUE = 7\n", encoding="utf-8")
        git(cls._tpl_wt, "add", "-A")
        git(cls._tpl_wt, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "edit src/a.py")
        cls._tpl_origin = root / "origin.git"
        git(cls._tpl_wt, "clone", "-q", "--bare", str(cls._tpl_wt), str(cls._tpl_origin))

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def fixture(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-obj-cache-"))
        self.addCleanup(shutil.rmtree, temp, True)
        wt = Worktree.__new__(Worktree)
        wt.root = temp / "wt"
        shutil.copytree(self._tpl_wt, wt.root)
        wt.cache = temp / "cache.git"
        wt.gate_home = temp / "gate-home"
        origin = temp / "origin.git"
        shutil.copytree(self._tpl_origin, origin)
        records = temp / "records.json"
        return wt, origin, gate.LocalForge(origin, records)

    def assert_checked_bytes(self, cache, sha, home):
        work = cache.parent / (cache.name + "-checked")
        git(cache, "worktree", "add", "-q", "--detach", str(work), sha)
        try:
            self.assertEqual((work / "src/a.py").read_text(encoding="utf-8"), "VALUE = 7\n")
            checked_bytes = (work / "src/a.py").read_bytes()
            spec = step("compile:actual-bytes", [sys.executable, "-c",
                        "from pathlib import Path; assert Path('src/a.py').read_bytes() == " + repr(checked_bytes)],
                        cls="compile", always=True)
            profile = {"required": [spec], "holdout": None, "real_projects": []}
            with mock.patch.dict(os.environ, isolated_gate_env(home)):
                results = gate.run_checks(profile, [spec], work, time.time() + 30, cache)
            self.assertTrue(all(row["status"] == "pass" for row in results), results)
            self.assertFalse(results[0]["tail"].startswith("re-used"), "both layouts execute the actual check")
            # Built-in specifications live beside the cache; the candidate is
            # still the checked worktree, with no private holdout involved.
            result = gate.run_builtin("unit-empty", "required", {"cases": []}, work, time.time() + 30, cache)
            self.assertEqual(result["status"], "skipped", result)
            return checked_bytes
        finally:
            git(cache, "worktree", "remove", "--force", str(work))

    def test_local_object_cache_matches_full_clone_and_checks_a_separate_worktree(self):
        wt, origin, forge = self.fixture()
        pr = {"number": 7, "head_ref": "candidate"}
        sha = forge.fetch(pr, wt.cache)
        self.assertFalse((wt.cache / "src/a.py").exists(), "an object cache must not check out a duplicate candidate")
        reference = wt.root.parent / "ordinary-clone"
        git(wt.root, "clone", "-q", str(origin), str(reference))
        checked_copies = []
        for cache in (wt.cache, reference):
            self.assertEqual(git(cache, "rev-parse", f"{sha}^{{tree}}"), git(wt.root, "rev-parse", "HEAD^{tree}"))
            self.assertEqual(gate._file_at(cache, sha, "src/a.py"), "VALUE = 7\n")
            self.assertEqual(gate._merge_base(cache, forge.base_sha(), sha), forge.base_sha())
            self.assertEqual(gate.carry.approval_for(cache, sha, sha, forge.base_sha())[0], True)
            checked_copies.append(self.assert_checked_bytes(cache, sha, wt.root.parent / (cache.name + "-home")))
        self.assertEqual(checked_copies[0], checked_copies[1], "Git's checkout conversion must stay byte-identical")
        # A warm refresh fetches a genuinely new candidate, without populating
        # the cache working directory or freezing a previous head.
        wt.edit("src/a.py", "VALUE = 8\n")
        git(wt.root, "push", "-q", str(origin), "HEAD:refs/heads/candidate")
        updated = forge.fetch(pr, wt.cache)
        self.assertNotEqual(updated, sha)
        self.assertEqual(gate._file_at(wt.cache, updated, "src/a.py"), "VALUE = 8\n")
        self.assertFalse((wt.cache / "src/a.py").exists())

    def test_github_object_cache_uses_the_exact_fetched_pr_ref(self):
        wt, origin, _forge = self.fixture()
        expected = git(wt.root, "rev-parse", "HEAD")
        git(origin, "update-ref", "refs/pull/7/head", expected)
        forge = gate.GitHubForge("owner/fixture")
        original_git = gate._git
        requests = []

        def local_transport(args, **kwargs):
            requests.append(list(args))
            # Substitute only the network transport; actual clone/fetch/ref
            # resolution and detached checkout all run against a real remote.
            if args[0] == "clone":
                args = [str(origin) if part == "https://github.com/owner/fixture.git" else part for part in args]
            return original_git(args, **kwargs)

        with mock.patch.object(gate, "_git", side_effect=local_transport):
            sha = forge.fetch({"number": 7}, wt.cache)
        self.assertEqual(sha, expected)
        self.assertIn("--no-checkout", requests[0])
        self.assertFalse((wt.cache / "src/a.py").exists())
        self.assert_checked_bytes(wt.cache, sha, wt.gate_home)


class BatchRuleReadTests(unittest.TestCase):
    def test_real_blobs_match_individual_reads_at_each_revision_in_one_process(self):
        wt = Worktree(self)
        (wt.root / "empty.txt").write_bytes(b"")
        (wt.root / "windows.txt").write_bytes(b"first\r\nsecond\rthird\n")
        (wt.root / "bytes.txt").write_bytes(b"header\n" + b"0123456789" * 20 + b"\n")
        git(wt.root, "add", "-A")
        git(wt.root, "commit", "--no-verify", "-qm", "rule contents")
        old = git(wt.root, "rev-parse", "HEAD")
        wt.edit("docs/note.md", "the newer rule\n")
        new = git(wt.root, "rev-parse", "HEAD")
        paths = ("docs/note.md", "empty.txt", "windows.txt", "bytes.txt", "missing.json")
        original = subprocess.run
        for revision in (old, new):
            expected = {path: gate._file_at(wt.root, revision, path) for path in paths}
            with self.subTest(revision=revision), mock.patch.object(subprocess, "run", wraps=original) as calls:
                self.assertEqual(gate._files_at(wt.root, revision, paths), expected)
            self.assertEqual(calls.call_count, 1, "all rule blobs must use one process at this revision")
            self.assertIn("cat-file", calls.call_args.args[0])

    def test_unicode_blob_sizes_are_byte_counts(self):
        content = "Lesson: caf\u00e9\r\n".encode("utf-8")
        payload = b"a" * 40 + b" blob " + str(len(content)).encode() + b"\n" + content + b"\n"
        done = subprocess.CompletedProcess([], 0, payload, b"")
        with mock.patch.object(subprocess, "run", return_value=done), \
                mock.patch.object(gate.sys, "flags", mock.Mock(utf8_mode=1)), \
                mock.patch.object(gate, "_file_at") as fallback:
            self.assertEqual(gate._files_at(Path("unused"), "b" * 40, ("rule.md",)),
                             {"rule.md": "Lesson: caf\u00e9\n"})
        fallback.assert_not_called()

    def test_failed_or_malformed_batch_falls_back_for_every_file(self):
        paths = ("one.md", "two.md")
        for done in (subprocess.CompletedProcess([], 1, b"", b"failed"),
                     subprocess.CompletedProcess([], 0, b"a" * 40 + b" blob 5\ncut", b""),
                     subprocess.CompletedProcess([], 0, b"a" * 40 + b" tree 0\n\n", b""),
                     subprocess.CompletedProcess([], 0, b"wrong header\n", b"")):
            with self.subTest(output=done.stdout), mock.patch.object(subprocess, "run", return_value=done), \
                    mock.patch.object(gate, "_file_at", side_effect=["required rule", None]) as fallback:
                self.assertEqual(gate._files_at(Path("unused"), "b" * 40, paths),
                                 {"one.md": "required rule", "two.md": None})
            self.assertEqual(fallback.call_count, 2)

    def test_no_paths_starts_no_process(self):
        with mock.patch.object(subprocess, "run") as calls:
            self.assertEqual(gate._files_at(Path("unused"), "b" * 40, ()), {})
        calls.assert_not_called()

    def test_a_line_separator_in_a_path_uses_the_existing_single_argument_read(self):
        with mock.patch.object(subprocess, "run") as calls, \
                mock.patch.object(gate, "_file_at", return_value="rule") as fallback:
            self.assertEqual(gate._files_at(Path("unused"), "b" * 40, ("one\ntwo",)), {"one\ntwo": "rule"})
        calls.assert_not_called()
        fallback.assert_called_once_with(Path("unused"), "b" * 40, "one\ntwo")


@unittest.skipUnless(os.name == "nt", "the installer is Windows PowerShell")
class OfflineInstallerArgumentsTests(unittest.TestCase):
    def test_actual_installer_preserves_source_and_verification_with_offline_arguments(self):
        # Invoke the actual installer, substituting only its Python command with
        # a deterministic shell function. No package, setup or service is installed.
        driver = r'''
param([string]$Installer, [string]$Root)
$ErrorActionPreference = 'Stop'
$global:Calls = [Collections.Generic.List[object]]::new()
function Invoke-TestPython {
    $global:LASTEXITCODE = 0
    if (($args -join ' ') -like '*version_info*') { return '3.12' }
    if (($args -join ' ') -like '*sys.prefix != sys.base_prefix*') { return 'True' }
    [void]$global:Calls.Add(@($args))
}
$env:COSMOS_PYTHON = 'Invoke-TestPython'
$env:COSMOS_SKIP_SETUP = '1'
$env:COSMOS_INSTALL_SPEC = Join-Path $Root 'source'
New-Item -ItemType Directory -Path $env:COSMOS_INSTALL_SPEC | Out-Null
Set-Content (Join-Path $env:COSMOS_INSTALL_SPEC 'pyproject.toml') 'name = "cosmos-platform"'
$wheelhouse = Join-Path $Root 'public-wheels'
New-Item -ItemType Directory -Path $wheelhouse | Out-Null
$results = @()
foreach ($condition in @('normal', 'offline', 'missing')) {
    $global:Calls.Clear()
    Remove-Item Env:COSMOS_INSTALL_WHEELHOUSE -ErrorAction SilentlyContinue
    if ($condition -eq 'offline') { $env:COSMOS_INSTALL_WHEELHOUSE = $wheelhouse }
    if ($condition -eq 'missing') { $env:COSMOS_INSTALL_WHEELHOUSE = Join-Path $Root 'absent' }
    $ok = $false
    try { & $Installer; $ok = $true } catch { }
    $pip = @($global:Calls | Where-Object { $_.Count -gt 2 -and $_[0] -eq '-m' -and $_[1] -eq 'pip' })
    $verification = @($global:Calls | Where-Object { ($_ -join ' ') -eq '-c import tools.cosmos' })
    $help = @($global:Calls | Where-Object { ($_ -join ' ') -eq '-m tools.cosmos --help' })
    $results += @{ condition=$condition; ok=$ok; pip=$pip; verified=($verification.Count -eq 1); help=($help.Count -eq 1) }
}
ConvertTo-Json -InputObject $results -Depth 8 -Compress
'''
        with tempfile.TemporaryDirectory(prefix="cosmos-offline-installer-") as directory:
            root = Path(directory)
            script = root / "control.ps1"
            script.write_text(driver, encoding="utf-8")
            installer = Path(__file__).resolve().parents[2] / "install.ps1"
            powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            done = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                   "-File", str(script), str(installer), str(root)], cwd=root, capture_output=True,
                                  text=True, timeout=30, env={**os.environ, "COSMOS_SKIP_SETUP": "1"})
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            normal, offline, missing = json.loads(done.stdout.splitlines()[-1])
            # Windows PowerShell 5.1 serializes an array emitted by a pipeline
            # with its intrinsic value/Count wrapper. Keep comparing argv itself.
            for case in (normal, offline, missing):
                case["pip"] = [args.get("value", args) if isinstance(args, dict) else args for args in case["pip"]]
            for case in (normal, offline):
                self.assertTrue(case["ok"], case)
                self.assertTrue(case["verified"] and case["help"], case)
                self.assertEqual(len(case["pip"]), 1, case)
            self.assertNotIn("--no-index", normal["pip"][0])
            self.assertIn("--no-index", offline["pip"][0])
            self.assertIn("--find-links", offline["pip"][0])
            self.assertIn("--no-build-isolation", offline["pip"][0])
            self.assertEqual(offline["pip"][0][-1], str(root / "source"))
            self.assertFalse(missing["ok"], missing)
            self.assertEqual(missing["pip"], [])


def step(name, argv, when=None, cls="test", always=False):
    spec = {"name": name, "kind": "required", "class": cls, "argv": argv}
    if when is not None:
        spec["when_changed"] = when
    if always:
        spec["always"] = True
    return spec


class FingerprintTests(unittest.TestCase):
    ENTRIES = [("src/a.py", "b1"), ("docs/note.md", "b2")]
    GATE = [["cosmos_gate.py", "g1"]]
    PROFILE = "p1"

    def key(self, spec, entries=None, gate_code=None, profile="p1"):
        return fast.fingerprint(spec, entries or self.ENTRIES, gate_code or self.GATE, profile)

    def test_a_change_under_the_path_filter_changes_the_key(self):
        spec = step("t", ["x"], when=["src/"])
        self.assertNotEqual(self.key(spec), self.key(spec, [("src/a.py", "b9"), ("docs/note.md", "b2")]))

    def test_a_change_outside_the_path_filter_keeps_the_key(self):
        spec = step("t", ["x"], when=["src/"])
        self.assertEqual(self.key(spec), self.key(spec, [("src/a.py", "b1"), ("docs/note.md", "b9")]))

    def test_an_always_check_is_keyed_on_the_whole_tree(self):
        spec = step("t", ["x"], always=True)
        self.assertNotEqual(self.key(spec), self.key(spec, [("src/a.py", "b1"), ("docs/note.md", "b9")]))

    def test_the_gates_own_code_and_the_profile_are_inputs_too(self):
        spec = step("t", ["x"], when=["src/"])
        self.assertNotEqual(self.key(spec), self.key(spec, gate_code=[["cosmos_gate.py", "g2"]]))
        self.assertNotEqual(self.key(spec), self.key(spec, profile="p2"))

    def test_the_command_is_an_input(self):
        self.assertNotEqual(self.key(step("t", ["x"], when=["src/"])), self.key(step("t", ["y"], when=["src/"])))


class DeclaredInputsTests(unittest.TestCase):
    """F-015 PR A: a step that declares its inputs (declared_inputs) is keyed on those files, not on the whole tree.
    Directory entries end with "/" and match on a path boundary; everything else in the key stays as it was."""
    REPO_ROOT = Path(__file__).resolve().parents[2]
    GATE = [["cosmos_gate.py", "g1"]]
    DECLARED = ["tools/", "runtime/", "pyproject.toml", "install.ps1", "scripts/demo/demo_common.ps1",
                "scripts/demo/m3_bind.ps1"]
    ENTRIES = [("tools/a.py", "t1"), ("runtime/b.py", "r1"), ("pyproject.toml", "p1"), ("install.ps1", "i1"),
               ("scripts/demo/demo_common.ps1", "d1"), ("scripts/demo/m3_bind.ps1", "m1"), ("docs/note.md", "n1")]
    DEMO_NAMES = ("demo:m2_attach", "demo:m3_bind", "demo:m4_remember", "demo:m5z_autodetect -NoModel",
                  "demo:w_watchdog -NoModel")
    COMMON = ["tools/", "runtime/", "spec/", "schemas/", "catalogs/", "pyproject.toml", "README.md", "LICENSE",
              "MANIFEST.in", "install.ps1", "install.sh", "scripts/demo/demo_common.ps1"]
    HELPERS = {"demo:m2_attach": ["scripts/demo/m2_mcp_client.py"], "demo:m3_bind": ["scripts/demo/m2_mcp_client.py"],
               "demo:m4_remember": ["scripts/demo/m2_mcp_client.py"],
               "demo:m5z_autodetect -NoModel": ["scripts/demo/m5z_client.py", "scripts/demo/m5z_report.ps1"],
               "demo:w_watchdog -NoModel": []}
    # named by a demo but not read: w_watchdog only prints this path (the scorecard record goes through the CLI, outside
    # the repository, and the repo-write guard refuses any write into the repository)
    NOT_READ = {"scorecard/runs.jsonl"}

    def demo(self, declared=None, name="demo:m3_bind"):
        spec = step(name, ["powershell.exe", "-File", "scripts/demo/m3_bind.ps1"], cls="demo", always=True)
        if declared is not None:
            spec["declared_inputs"] = declared
        return spec

    def key(self, spec, entries=None, gate=None, profile="p1"):
        return fast.fingerprint(spec, self.ENTRIES if entries is None else entries, gate or self.GATE, profile,
                                interpreter={"fixture": 1})

    @staticmethod
    def with_blob(entries, path, blob):
        return [(p, blob if p == path else b) for p, b in entries]

    @staticmethod
    def covered(path, declared):
        return any(path == entry or (entry.endswith("/") and path.startswith(entry)) for entry in declared)

    @staticmethod
    def own_script(spec):
        return next(p for p in spec["argv"] if str(p).startswith("scripts/demo/"))

    def test_a_docs_only_change_keeps_a_declared_input_demo_key(self):
        spec = self.demo(self.DECLARED)
        self.assertEqual(self.key(spec), self.key(spec, self.with_blob(self.ENTRIES, "docs/note.md", "n2")))

    def test_a_change_to_each_declared_input_changes_the_key(self):
        spec = self.demo(self.DECLARED)
        for path in ("tools/a.py", "runtime/b.py", "pyproject.toml", "install.ps1", "scripts/demo/demo_common.ps1",
                     "scripts/demo/m3_bind.ps1"):
            with self.subTest(path=path):
                self.assertNotEqual(self.key(spec), self.key(spec, self.with_blob(self.ENTRIES, path, "changed")))

    def test_a_change_to_the_demos_own_script_changes_the_key_even_when_not_declared(self):
        spec = self.demo(["tools/", "runtime/"])
        changed = self.with_blob(self.ENTRIES, "scripts/demo/m3_bind.ps1", "changed")
        self.assertNotEqual(self.key(spec), self.key(spec, changed))

    def test_an_always_check_without_declared_inputs_keys_the_whole_tree(self):
        changed = self.with_blob(self.ENTRIES, "docs/note.md", "n2")
        for declared in (None, []):
            with self.subTest(declared=declared):
                spec = self.demo(declared)
                self.assertNotEqual(self.key(spec), self.key(spec, changed))

    def test_a_declared_directory_matches_on_a_path_boundary(self):
        entries = [("tools/a.py", "t1"), ("tools_old/a.py", "o1"), ("pyproject.toml", "p1"),
                   ("pyproject.toml.bak", "b1")]
        spec = self.demo(["tools/", "pyproject.toml"])
        base = self.key(spec, entries)
        self.assertEqual(base, self.key(spec, self.with_blob(entries, "tools_old/a.py", "o2")))
        self.assertEqual(base, self.key(spec, self.with_blob(entries, "pyproject.toml.bak", "b2")))
        self.assertNotEqual(base, self.key(spec, self.with_blob(entries, "tools/a.py", "t2")))

    def test_the_gate_code_and_the_profile_stay_in_a_declared_key(self):
        spec = self.demo(self.DECLARED)
        self.assertNotEqual(self.key(spec), self.key(spec, gate=[["cosmos_gate.py", "g2"]]))
        self.assertNotEqual(self.key(spec), self.key(spec, profile="p2"))

    def test_every_repository_file_a_demo_references_is_declared(self):
        steps = {s["name"]: s for s in service.strict_profile()["required"]}
        for name in self.DEMO_NAMES:
            with self.subTest(demo=name):
                spec = steps[name]
                own = self.own_script(spec)
                source = (self.REPO_ROOT / own).read_text(encoding="utf-8")
                refs = {own}
                refs |= {"scripts/demo/" + m for m in re.findall(r'Join-Path \$PSScriptRoot "([^"]+)"', source)}
                refs |= set(re.findall(r'Join-Path \$Repo "([^"]+)"', source))
                refs = {r.replace("\\", "/") for r in refs if ".." not in r} - self.NOT_READ
                declared = spec.get("declared_inputs") or []
                self.assertEqual(sorted(r for r in refs if not self.covered(r, declared)), [])

    def test_the_strict_profile_declares_inputs_for_the_five_demos(self):
        profile = service.strict_profile()
        steps = {s["name"]: s for s in profile["required"]}
        for name in self.DEMO_NAMES:
            with self.subTest(demo=name):
                spec = steps[name]
                declared = spec.get("declared_inputs") or []
                expected = self.COMMON + self.HELPERS[name] + [self.own_script(spec)]
                self.assertEqual([p for p in expected if p not in declared], [])
        # M2, M3, M4 stay always required; m5z and w_watchdog are now path-filtered (when_changed + declared_inputs)
        for name in ("demo:m2_attach", "demo:m3_bind", "demo:m4_remember"):
            self.assertTrue(steps[name].get("always"), name)
        for name in ("demo:m5z_autodetect -NoModel", "demo:w_watchdog -NoModel"):
            self.assertFalse(steps[name].get("always"), name)
            self.assertTrue(steps[name].get("when_changed"), name)
        self.assertEqual([p for p in gate.profile_problems(profile) if "not always required" in p], [])
        for name in gate.MANDATORY_DEMOS:
            self.assertTrue(steps[name].get("always"), name)

    def test_the_m2_realistic_clone_pin_is_a_commit_in_this_checkout(self):
        source = (self.REPO_ROOT / "scripts/demo/m2_attach.ps1").read_text(encoding="utf-8")
        match = re.search(r'\$RealisticPin\s*=\s*"([0-9a-f]{40})"', source)
        self.assertIsNotNone(match, "m2_attach.ps1 names the realistic-clone pin as a 40-hex constant")
        self.assertIn("cat-file -e", source)
        done = subprocess.run(["git", "-C", str(self.REPO_ROOT), "merge-base", "--is-ancestor", match.group(1), "HEAD"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, f"the pin {match.group(1)} is not in the history of HEAD")


class ExclusiveTests(unittest.TestCase):
    def test_powershell_demos_run_in_the_parallel_pool_not_exclusive(self):
        """F-015 Phase 1: only the popup check is exclusive. The PowerShell demos share the two-layer venv and run in the
        bounded pool, so they must not be flagged exclusive (deliverable 4)."""
        self.assertFalse(fast.exclusive({"class": "demo", "argv": ["powershell.exe", "-File", "scripts/demo/m2_attach.ps1"]}))
        self.assertFalse(fast.exclusive({"class": "demo", "argv": ["powershell.exe", "-File", "scripts/demo/w_watchdog.ps1"]}))
        self.assertTrue(fast.demo_install({"class": "demo", "argv": ["powershell.exe", "-File", "scripts/demo/x.ps1"]}))

    def test_the_popup_check_stays_exclusive(self):
        self.assertTrue(fast.exclusive({"class": "popup", "argv": [sys.executable, "-m", "tools.cosmos_popup_check"]}))
        self.assertTrue(fast.exclusive({"class": "popup", "argv": ["powershell.exe", "-File", "scripts/demo/popup.ps1"]}))

    def test_tests_and_python_checks_run_in_the_parallel_pool(self):
        self.assertFalse(fast.exclusive({"class": "test", "argv": [sys.executable, "-m", "unittest", "runtime.tests.x"]}))
        self.assertFalse(fast.exclusive({"class": "demo", "argv": [sys.executable, "scripts/demo/g_gate_run.py"]}))


class ParallelAndReuseTests(unittest.TestCase):
    # each check stamps its own start and end around a ~0.5 s sleep, so overlap is measured from the checks' own clocks
    # rather than from a wall-clock ratio, which machine load distorts
    PROOF = ("import pathlib, sys, time\n"
             "out, name = pathlib.Path(sys.argv[1]), sys.argv[2]\n"
             "out.mkdir(parents=True, exist_ok=True)\n"
             "(out / (name + '.start')).write_text(repr(time.time()))\n"
             "time.sleep(0.5)\n"
             "(out / (name + '.end')).write_text(repr(time.time()))\n")

    def run_steps(self, wt, steps):
        profile = {"required": steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        with mock.patch.dict(os.environ, isolated_gate_env(wt.gate_home)):
            return gate.run_checks(profile, steps, wt.root, time.time() + 300, wt.cache)

    def test_the_default_is_serial_and_measured(self):
        self.assertEqual(fast.PARALLEL, 4, "parallel is now the measured default; the exclusive lane is still serial")

    def proof_steps(self, directory):
        return [step(f"s{i}", [sys.executable, "-c", self.PROOF, str(directory), f"s{i}"], when=["src/"])
                for i in range(4)]

    @staticmethod
    def intervals(directory):
        """(start, end) of every check, read from the timestamps the checks themselves wrote."""
        directory = Path(directory)
        found = []
        for start in sorted(directory.glob("*.start")):
            end = directory / f"{start.stem}.end"
            found.append((float(start.read_text(encoding="utf-8")), float(end.read_text(encoding="utf-8"))))
        return sorted(found)

    @staticmethod
    def overlapping(intervals):
        return any(max(first[0], second[0]) < min(first[1], second[1])
                   for index, first in enumerate(intervals) for second in intervals[index + 1:])

    def test_independent_checks_run_in_parallel_when_enabled(self):
        temporary = tempfile.TemporaryDirectory(prefix="cosmos-parallel-proof-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)

        serial_wt = Worktree(self)
        with mock.patch.object(fast, "PARALLEL", 1):
            serial = self.run_steps(serial_wt, self.proof_steps(root / "serial"))
        serial_intervals = self.intervals(root / "serial")
        self.assertEqual(len(serial_intervals), 4)
        checked = [r for r in serial if r["name"].startswith("s")]
        self.assertEqual([r["name"] for r in checked], ["s0", "s1", "s2", "s3"], "profile order kept (serial)")
        self.assertTrue(all(r["status"] == "pass" for r in checked), serial)
        self.assertFalse(self.overlapping(serial_intervals),
                         f"serial checks overlapped: {serial_intervals}")

        parallel_wt = Worktree(self)
        with mock.patch.object(fast, "PARALLEL", 4):
            results = self.run_steps(parallel_wt, self.proof_steps(root / "parallel"))
        parallel_intervals = self.intervals(root / "parallel")
        self.assertEqual(len(parallel_intervals), 4)
        checked = [r for r in results if r["name"].startswith("s")]
        self.assertEqual([r["name"] for r in checked], ["s0", "s1", "s2", "s3"], "profile order kept (parallel)")
        self.assertTrue(all(r["status"] == "pass" for r in checked), results)
        self.assertTrue(self.overlapping(parallel_intervals),
                        f"four 1 s checks did not overlap under PARALLEL=4: {parallel_intervals}")

    def test_a_passing_result_is_re_used_when_its_inputs_are_identical(self):
        wt = Worktree(self)
        steps = [step("s", [sys.executable, "-c", "pass"], when=["src/"])]
        first = self.run_steps(wt, steps)
        self.assertEqual(first[0]["status"], "pass")
        self.assertFalse(first[0]["tail"].startswith("re-used"))
        second = self.run_steps(wt, steps)
        self.assertEqual(second[0]["status"], "pass")
        self.assertTrue(second[0]["tail"].startswith("re-used"), second[0]["tail"])
        self.assertLess(second[0]["seconds"], 0.5)

    def test_a_change_under_the_filter_runs_the_check_again(self):
        wt = Worktree(self)
        steps = [step("s", [sys.executable, "-c", "pass"], when=["src/"])]
        self.run_steps(wt, steps)
        wt.edit("src/a.py", "A = 2\n")
        again = self.run_steps(wt, steps)
        self.assertFalse(again[0]["tail"].startswith("re-used"), "an input changed: the check ran")

    def test_a_failing_result_is_never_re_used(self):
        wt = Worktree(self)
        steps = [step("f", [sys.executable, "-c", "import sys; sys.exit(3)"], when=["src/"])]
        self.run_steps(wt, steps)
        second = self.run_steps(wt, steps)
        self.assertEqual(second[0]["status"], "fail")
        self.assertFalse(second[0]["tail"].startswith("re-used"))

    def test_the_popup_check_is_never_re_used(self):
        wt = Worktree(self)
        steps = [step("popup", [sys.executable, "-c", "pass"], when=["src/"], cls="popup")]
        self.run_steps(wt, steps)
        second = self.run_steps(wt, steps)
        self.assertFalse(second[0]["tail"].startswith("re-used"))


class ExternalDependencyReuseTests(unittest.TestCase):
    """A check that imports a module from outside tracked source (an installed package, a folder on PYTHONPATH, an
    untracked file) depends on bytes the reuse key does not name. A pass for it is never re-used: after that module
    changes, the next judgment must run the check and see what it does now. A check whose imports are all tracked files
    or the standard library still re-uses its pass (the positive control)."""

    def setUp(self):
        self.wt = Worktree(self)
        self.outside = self.wt.root.parent / "outside-tracked-source"  # never part of the tree's entries
        self.outside.mkdir()
        self.dependency = self.outside / "cosmos_disposable_dependency.py"
        self.dependency.write_text("OK = True\n", encoding="utf-8")

    def run_steps(self, steps):
        profile = {"required": steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        with mock.patch.dict(os.environ, isolated_gate_env(self.wt.gate_home, PYTHONPATH=str(self.outside))):
            return gate.run_checks(profile, steps, self.wt.root, time.time() + 300, self.wt.cache)

    def test_a_changed_dependency_outside_tracked_source_is_observed_by_the_next_judgment(self):
        self.wt.edit("checks_uses_dependency.py", "import sys\nimport cosmos_disposable_dependency as dependency\n"
                                                  "sys.exit(0 if dependency.OK else 1)\n")
        steps = [step("uses-dependency", [sys.executable, "checks_uses_dependency.py"], when=["src/"])]
        first = self.run_steps(steps)[0]
        self.assertEqual(first["status"], "pass", first["tail"])
        self.dependency.write_text("OK = False\n", encoding="utf-8")  # fresh execution now fails
        second = self.run_steps(steps)[0]
        self.assertFalse(second["tail"].startswith("re-used"), "a pass was re-used over a changed dependency")
        self.assertEqual(second["status"], "fail")

    def test_an_untracked_submodule_of_a_tracked_package_is_observed_by_the_next_judgment(self):
        (self.wt.root / "deppkg").mkdir()
        (self.wt.root / "deppkg" / "__init__.py").write_text("", encoding="utf-8")
        self.wt.edit("checks_uses_package.py", "import sys\nfrom deppkg import sub\nsys.exit(0 if sub.OK else 1)\n")
        submodule = self.wt.root / "deppkg" / "sub.py"  # on disk inside the tracked package, never added to git
        submodule.write_text("OK = True\n", encoding="utf-8")
        steps = [step("uses-package", [sys.executable, "checks_uses_package.py"], when=["src/"])]
        first = self.run_steps(steps)[0]
        self.assertEqual(first["status"], "pass", first["tail"])
        submodule.write_text("OK = False\n", encoding="utf-8")  # fresh execution now fails
        second = self.run_steps(steps)[0]
        self.assertFalse(second["tail"].startswith("re-used"), "a pass was re-used over a changed untracked submodule")
        self.assertEqual(second["status"], "fail")

    def test_a_check_with_only_tracked_and_standard_imports_still_re_uses_its_pass(self):
        (self.wt.root / "checkpkg").mkdir()
        (self.wt.root / "checkpkg" / "__init__.py").write_text("NAME = 1\n", encoding="utf-8")
        (self.wt.root / "checkpkg" / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
        self.wt.edit("checkpkg/main.py", "import json\nimport sys\nfrom checkpkg import NAME, helper\n"
                                         "sys.exit(0 if json.loads('1') == helper.VALUE == NAME else 1)\n")
        steps = [{**step("tracked-only", [sys.executable, "-m", "checkpkg.main"], when=["src/"]),
                  "module": "checkpkg/main.py"}]
        self.assertEqual(self.run_steps(steps)[0]["status"], "pass")
        again = self.run_steps(steps)[0]
        self.assertTrue(again["tail"].startswith("re-used"), again["tail"])


class _HoldoutCommand:
    """The gate's process module with one change: the holdout parent's command line is replaced by ``script``. Every other
    launch (git, the checks) is the real one."""

    def __init__(self, script, wait_for=None, budget_after_start=None):
        self.script = script
        self.wait_for = wait_for
        self.budget_after_start = budget_after_start
        self.clock_started = None

    def _is_holdout(self, argv):
        return any("tools.cosmos_gate_holdout" in str(a) for a in argv)

    def _swap(self, argv):
        return [sys.executable, "-c", self.script] if self._is_holdout(argv) else argv

    def run(self, argv, *args, **kwargs):
        if self.wait_for is None or not self._is_holdout(argv):
            return subprocess.run(self._swap(argv), *args, **kwargs)
        real_communicate = subprocess.Popen.communicate
        outer = self

        def communicate_after_start(proc_self, input=None, timeout=None):
            wait_deadline = time.time() + 25.0
            while not outer.wait_for.is_file() and proc_self.poll() is None and time.time() < wait_deadline:
                time.sleep(0.02)
            outer.clock_started = time.time()
            budget = outer.budget_after_start if outer.budget_after_start is not None else timeout
            return real_communicate(proc_self, input=input, timeout=budget)

        with mock.patch.object(subprocess.Popen, "communicate", communicate_after_start):
            return subprocess.run(self._swap(argv), *args, **kwargs)

    def Popen(self, argv, *args, **kwargs):
        return subprocess.Popen(self._swap(argv), *args, **kwargs)

    def __getattr__(self, name):
        return getattr(subprocess, name)


class BuiltinDeadlineTests(unittest.TestCase):
    """The holdout and real-project checks are required checks with a deadline like any other: budget gone before launch
    is a required check not run (never silently left out), expiry during execution is a required failure with the
    partial evidence kept and the parent's process stopped, and completion within budget passes."""

    def setUp(self):
        self.wt = Worktree(self)
        self.cases = self.wt.root.parent / "cases.json"
        self.cases.write_text("[]", encoding="utf-8")
        self.pid_file = self.wt.root.parent / "holdout.pid"

    def run_checks(self, script, seconds_left, real_projects=(), cmd=None):
        profile = {"required": [], "holdout": {"cases_file": str(self.cases)}, "real_projects": list(real_projects)}
        runner = cmd or _HoldoutCommand(script)
        with mock.patch.dict(os.environ, isolated_gate_env(self.wt.gate_home)), \
                mock.patch.object(gate, "subprocess", runner):
            return {r["name"]: r for r in gate.run_checks(profile, [], self.wt.root, time.time() + seconds_left,
                                                         self.wt.cache)}

    def test_budget_used_up_before_launch_is_a_required_check_not_run(self):
        results = self.run_checks("raise SystemExit(0)", -1, real_projects=[{"name": "p", "path": "x", "task": "t"}])
        for name in ("holdout", "real-projects"):
            self.assertIn(name, results, f"{name} was left out instead of reported")
            self.assertEqual((results[name]["kind"], results[name]["status"]), ("required", "not-run"))
        self.assertEqual(gate.verdict_of(list(results.values()), [])[0], gate.FAILURE)

    def test_expiry_during_execution_is_a_required_failure_with_partial_evidence(self):
        script = "\n".join(["import os, sys, time", f"open({str(self.pid_file)!r}, 'w').write(str(os.getpid()))",
                             "print('partial evidence: case one copied', flush=True)", "time.sleep(30)"])
        started = time.time()
        results = self.run_checks(script, 1.2)
        self.assertLess(time.time() - started, 30, "the budget did not stop the holdout parent")
        held = results["holdout"]
        self.assertEqual((held["kind"], held["status"]), ("required", "timeout"))
        self.assertIn("partial evidence: case one copied", held["tail"])
        self.assertFalse(subprocess.is_alive(int(self.pid_file.read_text())), "the holdout parent kept running")
        self.assertEqual(gate.verdict_of(list(results.values()), [])[0], gate.FAILURE)

    def test_expiry_stops_the_binder_child_the_parent_started(self):
        # The parent starts a binder child that shares its output pipe and would write a sentinel after the budget. The
        # timeout must come back without waiting for that child, and the child must never write the sentinel.
        child_pid_file = self.wt.root.parent / "binder.pid"
        ready_file = self.wt.root.parent / "binder-ready.txt"
        sentinel = self.wt.root.parent / "binder-sentinel.txt"
        binder = "\n".join(["import os, time", f"open({str(child_pid_file)!r}, 'w').write(str(os.getpid()))",
                            "time.sleep(2.5)", f"open({str(sentinel)!r}, 'w').write('the binder outlived the check')"])
        script = "\n".join(["import os, sys, time", "from tools import cosmos_proc",
                            f"open({str(self.pid_file)!r}, 'w').write(str(os.getpid()))",
                            f"cosmos_proc.Popen([sys.executable, '-c', {binder!r}])",
                            f"deadline = time.time() + 20\nwhile not os.path.isfile({str(child_pid_file)!r}) and time.time() < deadline:\n    time.sleep(0.02)",
                            "print('partial evidence: binder started', flush=True)",
                            f"open({str(ready_file)!r}, 'w').write('ready')",
                            "time.sleep(30)"])
        bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        cmd = _HoldoutCommand(script, wait_for=ready_file, budget_after_start=1.0)
        results = self.run_checks(script, 30, cmd=cmd)
        started = cmd.clock_started
        self.assertIsNotNone(started, "the binder child never signaled start")
        self.assertLess(time.time() - started, 4.5, "the timeout waited for the binder child instead of stopping it")
        held = results["holdout"]
        self.assertEqual((held["kind"], held["status"]), ("required", "timeout"))
        self.assertIn("partial evidence: binder started", held["tail"])
        self.assertFalse(subprocess.is_alive(int(self.pid_file.read_text())), "the holdout parent kept running")
        self.assertTrue(child_pid_file.is_file(), "the parent never started its binder child")
        self.assertFalse(subprocess.is_alive(int(child_pid_file.read_text())), "the binder child kept running")
        time.sleep(max(0.0, started + 3.2 - time.time()))  # past the moment the binder would have written
        self.assertFalse(sentinel.exists(), "the binder child outlived the check and wrote its sentinel")
        self.assertIsNone(bystander.poll(), "a process the check does not own was stopped")
        self.assertEqual(gate.verdict_of(list(results.values()), [])[0], gate.FAILURE)

    def test_completion_within_budget_passes(self):
        script = "import json\nprint(json.dumps({'ran': 1, 'passed': 1, 'failed': 0, 'blocked': 0, 'skipped': 0}))\n"
        held = self.run_checks(script, 120)["holdout"]
        self.assertEqual((held["kind"], held["status"]), ("required", "pass"), held["tail"])


class ScorecardLoadResilienceTests(unittest.TestCase):
    """Bad JSONL evidence is neither a crash nor permission to certify from the valid rows that remain."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cosmos-gate-scorecard-load-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.file = self.root / "runs.jsonl"
        self.context = {"origin": scorecard.REAL_GATE_ORIGIN, "engine_sha256": "a" * 64,
                        "profile_sha256": "b" * 64, "interpreter_sha256": "c" * 64, "runtime_sha": "d" * 40,
                        "required_complete": True, "verdict": "success", "pass_reused": 0}

    def write_measured_run(self):
        self.file.write_bytes(b"")
        scorecard.record("gate_minutes_per_pr", 3, file=self.file, milestone="F-015", context=self.context)

    def assert_certification_blocked(self, runs, diagnostics):
        summary = scorecard.gate_minutes_cohort_summary(runs, self.context, evidence_diagnostics=diagnostics)
        self.assertEqual(summary["runs"], 1)
        self.assertEqual(summary["evidence_errors"], len(diagnostics))
        self.assertGreater(summary["evidence_errors"], 0)
        self.assertFalse(summary["meets_targets"], "partial history can never certify the timing targets")
        lines = scorecard.gate_cohort_lines(runs, self.context["engine_sha256"], self.context["profile_sha256"],
                                            evidence_diagnostics=diagnostics)
        self.assertIn("target certification blocked", "\n".join(lines))

    def test_scorecard_load_skips_corrupt_jsonl_line(self):
        scorecard.record("gate_minutes_per_pr", 3, file=self.file)  # this first line will be corrupted
        scorecard.record("right_context_hit_rate", 76, file=self.file, milestone="M3")
        scorecard.record("right_context_hit_rate", 88, file=self.file, milestone="M4")
        lines = self.file.read_text(encoding="utf-8").splitlines(keepends=True)
        lines[0] = "+" + lines[0]  # stray leading '+' on line 1, exactly like the live host file defect
        self.file.write_text("".join(lines), encoding="utf-8")
        before = self.file.read_bytes()

        diagnostics = []
        runs = scorecard.load(self.file, diagnostics=diagnostics)

        self.assertEqual(len(runs), 2, "both valid runs survive; only the corrupt line is skipped")
        self.assertEqual([r["value"] for r in runs], [76, 88])
        self.assertEqual([r["metric"] for r in runs], ["right_context_hit_rate"] * 2)
        self.assertEqual(len(diagnostics), 1)
        self.assertIn("line 1", diagnostics[0])
        text = scorecard.trend_text(self.file)
        self.assertIn("right-context hit rate", text)
        self.assertIn("2 run(s)", text)
        self.assertIn("target certification blocked", text)
        self.assertIn("line 1", text)
        self.assertEqual(self.file.read_bytes(), before, "reading leaves the host file untouched")

    def test_corrupt_rows_are_diagnosed_and_block_target_certification(self):
        for label, corrupt_line in (("stray plus", b'+{"not":"json"}\n'), ("invalid UTF-8", b"\xff\xfe\n"),
                                    ("oversized integer", b'{"value": ' + b"9" * 5000 + b"}\n")):
            with self.subTest(label=label):
                self.write_measured_run()
                with self.file.open("ab") as handle:
                    handle.write(corrupt_line)
                before = self.file.read_bytes()
                diagnostics = []

                runs = scorecard.load(self.file, diagnostics=diagnostics)

                self.assertEqual(len(runs), 1, "the valid measured run survives its corrupt companion")
                self.assertEqual(runs[0]["value"], 3.0)
                self.assertEqual(len(diagnostics), 1, diagnostics)
                self.assertIn("line 2", diagnostics[0])
                self.assert_certification_blocked(runs, diagnostics)
                self.assertEqual(self.file.read_bytes(), before, "diagnosis never rewrites the host evidence")

    def test_non_utf8_jsonl_rows_are_diagnosed_and_block_target_certification(self):
        valid = {"schema": scorecard.SCHEMA, "at": "2026-11-28T00:00:00Z", "metric": "gate_minutes_per_pr",
                 "value": 3, "context": self.context}
        for encoding in ("utf-16", "utf-32"):
            with self.subTest(encoding=encoding):
                self.write_measured_run()
                with self.file.open("ab") as handle:
                    handle.write(json.dumps(valid).encode(encoding))  # a complete row, with no trailing newline
                before = self.file.read_bytes()
                diagnostics = []

                runs = scorecard.load(self.file, diagnostics=diagnostics)

                self.assertEqual(len(runs), 1, "only the UTF-8 JSONL row is valid evidence")
                self.assertEqual(len(diagnostics), 1, diagnostics)
                self.assertIn("line 2: invalid UTF-8", diagnostics[0])
                self.assert_certification_blocked(runs, diagnostics)
                self.assertEqual(self.file.read_bytes(), before, "diagnosis never rewrites the host evidence")

    def test_non_finite_numeric_rows_are_diagnosed_and_block_target_certification(self):
        valid = {"schema": scorecard.SCHEMA, "at": "2026-11-28T00:00:00Z", "metric": "gate_minutes_per_pr",
                 "value": 3, "context": self.context}
        for literal in ("NaN", "Infinity", "-Infinity", "1e9999"):
            with self.subTest(literal=literal):
                self.write_measured_run()
                invalid = json.dumps(valid).replace('"value": 3', f'"value": {literal}')
                with self.file.open("a", encoding="utf-8") as handle:
                    handle.write(invalid + "\n")
                before = self.file.read_bytes()
                diagnostics = []

                runs = scorecard.load(self.file, diagnostics=diagnostics)

                self.assertEqual(len(runs), 1, "a non-finite measurement is not valid evidence")
                self.assertEqual(len(diagnostics), 1, diagnostics)
                self.assertIn("line 2", diagnostics[0])
                self.assertIn("value must be finite", diagnostics[0])
                self.assert_certification_blocked(runs, diagnostics)
                self.assertEqual(self.file.read_bytes(), before, "diagnosis never rewrites the host evidence")

    def test_schema_invalid_rows_survive_display_but_block_target_certification(self):
        valid = {"schema": scorecard.SCHEMA, "at": "2026-11-28T00:00:00Z", "metric": "gate_minutes_per_pr",
                 "value": 3, "context": self.context}
        invalid_rows = (
            ("empty object", {}),
            ("JSON list", []),
            ("wrong schema", {**valid, "schema": "other/1"}),
            ("missing metric", {key: value for key, value in valid.items() if key != "metric"}),
            ("list metric", {**valid, "metric": []}),
            ("object metric", {**valid, "metric": {}}),
            ("missing value", {key: value for key, value in valid.items() if key != "value"}),
            ("missing timestamp", {key: value for key, value in valid.items() if key != "at"}),
            ("non-object context", {**valid, "context": None}),
        )
        for label, invalid in invalid_rows:
            with self.subTest(label=label):
                self.write_measured_run()
                with self.file.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(invalid) + "\n")
                diagnostics = []

                runs = scorecard.load(self.file, diagnostics=diagnostics)

                self.assertEqual(len(runs), 1, "only the schema-invalid row is withheld")
                self.assertEqual(len(diagnostics), 1, diagnostics)
                self.assertIn("line 2", diagnostics[0])
                text = scorecard.trend_text(self.file)
                self.assertIn("target certification blocked", text)
                self.assertIn("line 2", text)
                self.assert_certification_blocked(runs, diagnostics)


class IncompleteAttemptTests(unittest.TestCase):
    """A real judgment that raises after it started is an attempt: it stays in the scorecard as a failed, incomplete
    observation, so a cohort can never meet its targets because the attempts that broke were left out. Earlier failed,
    cold/warm and incomplete observations are kept as they were."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cosmos-gate-attempt-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.file = self.root / "measurements.jsonl"
        self.context = {"origin": scorecard.REAL_GATE_ORIGIN, "engine_sha256": "a" * 64,
                        "profile_sha256": "b" * 64, "interpreter_sha256": "c" * 64, "runtime_sha": "d" * 40}
        self.gate_home = self.root / "gate-home"

    def judged(self, minutes):
        return {"pr": 7, "sha": "e" * 40, "minutes": minutes, "verdict": "success", "runtime_context": self.context,
                "checks": [{"kind": "required", "class": "test", "status": "pass", "tail": "real output"}]}

    def test_an_evaluation_exception_after_judgment_starts_is_kept_and_blocks_a_successful_cohort(self):
        scorecard.record_gate_attempt(self.judged(3), file=self.file)  # an earlier, complete, successful attempt
        before = self.file.read_bytes()
        forge = mock.Mock()
        forge.repo.return_value = "owner/repo"
        forge.head_sha.return_value = "f" * 40
        pr = {"number": 8, "labels": [gate.GATE_LABEL], "head_ref": "pr/8"}
        with mock.patch.dict(os.environ, isolated_gate_env(self.gate_home)), \
                mock.patch.object(scorecard, "default_file", return_value=self.file), \
                mock.patch.object(gate, "measurement_runtime_context", return_value=self.context), \
                mock.patch.object(gate, "evaluate", side_effect=RuntimeError("the judgment broke after it started")):
            with self.assertRaises(RuntimeError):
                gate.process_pr(forge, {"required": []}, pr, 600, self.root / "cache")
        forge.set_status.assert_called_with("f" * 40, "pending", mock.ANY)  # the judgment had started
        self.assertTrue(self.file.read_bytes().startswith(before), "earlier observations are kept as they were")
        runs = scorecard.load(self.file)
        self.assertGreater(len(runs), 1, "the attempt that raised is in the scorecard")
        broken = runs[-1]["context"]
        self.assertEqual((broken["pr"], broken["candidate_sha"]), (8, "f" * 40))
        starts = [r for r in runs if r.get("event") == "start"]
        self.assertEqual([s["context"].get("attempt") for s in starts], [broken.get("attempt")],
                         "the error is recorded against the attempt that was persisted before evaluation")
        self.assertNotEqual(broken["verdict"], "success")
        self.assertFalse(broken["required_complete"])
        summary = scorecard.gate_minutes_cohort_summary(runs, self.context)
        self.assertGreaterEqual(summary["failed_attempts"] + summary.get("unknown_duration_attempts", 0), 1)
        self.assertFalse(summary["meets_targets"], "a broken attempt cannot hide behind a fast success")

    def test_an_abruptly_terminated_judging_process_leaves_an_incomplete_attempt(self):
        scorecard.record_gate_attempt(self.judged(3), file=self.file)  # an earlier, complete, successful attempt
        before = self.file.read_bytes()
        started = self.root / "judging.started"
        repo = Path(gate.__file__).resolve().parents[1]
        code = "\n".join([
            "import json, sys, time",
            "from pathlib import Path",
            "from unittest import mock",
            "sys.path.insert(0, sys.argv[1])",
            "from tools import cosmos_gate as gate",
            "def stall(*a, **k):",
            "    Path(sys.argv[3]).write_text('judging')",
            "    time.sleep(120)",
            "forge = mock.Mock()",
            "forge.repo.return_value = 'owner/repo'",
            "forge.head_sha.return_value = 'f' * 40",
            "pr = {'number': 9, 'labels': [gate.GATE_LABEL], 'head_ref': 'pr/9'}",
            "context = json.loads(sys.argv[2])",
            "with mock.patch.object(gate, 'measurement_runtime_context', return_value=context):",
            "    with mock.patch.object(gate, 'evaluate', side_effect=stall):",
            "        gate.process_pr(forge, {'required': []}, pr, 600, Path(sys.argv[4]))",
        ])
        env = dict(os.environ, **isolated_gate_env(self.gate_home, COSMOS_SCORECARD_FILE=str(self.file)))
        child = subprocess.Popen([sys.executable, "-B", "-c", code, str(repo), json.dumps(self.context), str(started),
                                  str(self.root / "cache")], cwd=str(repo), env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 60
            while not started.exists():
                self.assertIsNone(child.poll(), "the disposable judging process ended before it judged")
                self.assertLess(time.time(), deadline, "the disposable judging process never started judging")
                time.sleep(0.05)
        finally:
            subprocess.kill_tree(child.pid)  # abrupt termination: no exception handler or finally block runs in it
            child.communicate(timeout=60)
        self.assertTrue(self.file.read_bytes().startswith(before), "earlier observations are kept as they were")
        summary = scorecard.gate_minutes_cohort_summary(scorecard.load(self.file), self.context)
        self.assertEqual(summary.get("unmatched_starts"), 1, "the judgment that was killed is recorded as started")
        self.assertFalse(summary["meets_targets"], "a killed judgment cannot disappear behind an earlier success")

    def test_an_unknown_elapsed_time_is_recorded_as_unknown_not_invented(self):
        for minutes in (0.0, float("nan"), -1.0):
            with self.subTest(minutes=minutes):
                scorecard.record_gate_interruption(self.context, pr=8, sha="f" * 40, minutes=minutes, error="boom",
                                                   file=self.file)
        runs = scorecard.load(self.file)
        self.assertEqual(len(runs), 3)
        for run in runs:
            self.assertNotEqual(run.get("value"), 0.01, "a duration was manufactured")
            self.assertTrue((run.get("context") or {}).get("duration_unknown"), run)
        summary = scorecard.gate_minutes_cohort_summary(runs, self.context)
        self.assertEqual(summary.get("unknown_duration_attempts"), 3)
        self.assertFalse(summary.get("meets_targets"))


class _Worker:
    """A restricted worker as the vault loads one: run_candidate dispatches the check (here: records it and passes)."""

    def __init__(self):
        self.calls = []

    def run_candidate(self, argv, **kwargs):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "restricted child ran\n", "")


class TrustContextReuseTests(unittest.TestCase):
    """A pass is evidence only in the trust context that produced it: the effective authority that judged (token SID and
    elevation), the dispatch (the restricted worker by path and bytes, or the unprotected path), the installation wiring
    and the rules home. A pass from one context is never re-used in another; the same context still re-uses (the
    positive control). Every patch here is an interface the gate already consulted before this correction, so on the
    old code the same patches show the wrong re-use itself."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._shared_dir = tempfile.TemporaryDirectory(prefix="cosmos-trust-tpl-")
        cls._shared_wt = Path(cls._shared_dir.name) / "wt"
        shutil.copytree(_worktree_template(), cls._shared_wt)

    @classmethod
    def tearDownClass(cls):
        cls._shared_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-trust-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.wt = Worktree.__new__(Worktree)
        self.wt.root = self._shared_wt
        self.wt.cache = temp / "cache.git"
        self.wt.gate_home = temp / "gate-home"
        self._run_temp = temp
        self.steps = [step("s", [sys.executable, "-c", "pass"], when=["src/"])]
        self.protected = temp / "protected"
        self.protected.mkdir()
        self.worker_file = self.protected / "cosmos_vault_worker.py"
        self.worker_file.write_text("REVIEWED = 1\n", encoding="utf-8")
        self.none = {"path": None, "module": None, "why": "no restricted worker is installed (test)"}

    def run_steps(self, worker=None, extra_env=None):
        """One round. ``worker`` installs a restricted worker the way the vault resolves one (path and module)."""
        profile = {"required": self.steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        found = self.none if worker is None else {"path": self.worker_file, "module": worker, "why": None}
        env = {**isolated_gate_env(self.wt.gate_home), **(extra_env or {})}
        if worker is not None:
            env["COSMOS_VAULT_PROTECTED_ROOT"] = str(self.protected)
        workspace = Path(tempfile.mkdtemp(prefix="job-", dir=self._run_temp))
        with mock.patch.dict(os.environ, env), mock.patch.object(gate.vault, "worker_module", return_value=found):
            return gate.run_checks(profile, self.steps, self.wt.root, time.time() + 300, self.wt.cache,
                                   workspace=workspace)[0]

    def assert_ran(self, result):
        self.assertEqual(result["status"], "pass", result["tail"])
        self.assertFalse(result["tail"].startswith("re-used"), "a pass from another trust context was re-used")

    def assert_reused(self, result):
        self.assertTrue(result["tail"].startswith("re-used"), result["tail"])

    def trust_context(self, extra_env=None):
        """The trust-context hash under this test's isolated gate home plus ``extra_env`` (no round runs)."""
        env = {**isolated_gate_env(self.wt.gate_home), **(extra_env or {})}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(gate.vault, "worker_module", return_value=self.none):
            return gate.reuse_trust_context()

    def test_the_same_trust_context_re_uses_the_pass(self):
        self.assert_ran(self.run_steps())
        self.assert_reused(self.run_steps())

    def test_two_consecutive_calls_keep_the_same_trust_context_hash(self):
        env = isolated_gate_env(self.wt.gate_home)
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(gate.vault, "worker_module", return_value=self.none):
            self.assertEqual(gate.reuse_trust_context(), gate.reuse_trust_context())

    def test_a_changed_system_executable_list_runs_the_check_again(self):
        # candidate_command() resolves powershell.exe by matching exactly one entry: a changed list changes what runs
        other = {"COSMOS_VAULT_SYSTEM_EXECUTABLES": str(self.protected / "powershell.exe")}
        self.run_steps()
        self.assert_ran(self.run_steps(extra_env=other))

    def test_changing_what_executes_or_where_it_is_read_changes_the_hash(self):
        # every security-relevant host field is in the key: the interpreter and executables, the dependency folders, and
        # where the accepted baseline lives
        place = self.wt.root.parent / "trust-context-place"
        place.mkdir(exist_ok=True)
        changes = {
            "COSMOS_VAULT_SYSTEM_EXECUTABLES": str(place / "powershell.exe"),
            "COSMOS_VAULT_DEPENDENCIES": str(place / "deps"),
            "COSMOS_HOLDOUT_PYTHON": str(place / "holdout-python.exe"),
            "COSMOS_VAULT_ACCEPTED_HOME": str(place / "accepted"),
        }
        baseline = self.trust_context()
        for variable, value in changes.items():
            with self.subTest(variable=variable):
                self.assertNotEqual(baseline, self.trust_context({variable: value}))

    def test_path_representation_of_the_same_location_keeps_the_hash(self):
        tools_dir = self.wt.root.parent / "Trusted-Tools"
        tools_dir.mkdir(exist_ok=True)
        accepted = self.wt.root.parent / "Accepted-Alt"
        accepted.mkdir(exist_ok=True)
        first = {"COSMOS_VAULT_SYSTEM_EXECUTABLES": os.pathsep.join([str(tools_dir / "powershell.exe"),
                                                                     str(tools_dir / "python.exe")]),
                 "COSMOS_VAULT_DEPENDENCIES": os.pathsep.join([str(tools_dir), str(accepted)]),
                 "COSMOS_HOLDOUT_PYTHON": str(tools_dir / "python.exe"),
                 "COSMOS_VAULT_ACCEPTED_HOME": str(accepted)}
        # the same locations spelled differently: list order and a ".." segment
        variant = {"COSMOS_VAULT_SYSTEM_EXECUTABLES": os.pathsep.join([str(tools_dir / "python.exe"),
                                                                       str(tools_dir / "powershell.exe")]),
                   "COSMOS_VAULT_DEPENDENCIES": os.pathsep.join([str(accepted / "sub" / ".."), str(tools_dir)]),
                   "COSMOS_HOLDOUT_PYTHON": str(tools_dir / "sub" / ".." / "python.exe"),
                   "COSMOS_VAULT_ACCEPTED_HOME": str(accepted / "sub" / "..")}
        self.assertEqual(self.trust_context(first), self.trust_context(variant))

        if os.name == "nt":
            def lower_parents(path_text):
                path = Path(path_text)
                return str(Path(str(path.parent).lower()) / path.name)  # the file name is never recased

            cased = {name: os.pathsep.join(lower_parents(part) for part in value.split(os.pathsep))
                     for name, value in first.items()}
            self.assertEqual(self.trust_context(first), self.trust_context(cased),
                             "path case is not a different trust context")

    def test_an_unrestricted_pass_is_not_re_used_once_dispatch_is_restricted(self):
        self.assert_ran(self.run_steps())
        worker = _Worker()
        self.assert_ran(self.run_steps(worker))
        self.assertEqual(len(worker.calls), 1, "the check must run through the restricted worker")
        self.assert_reused(self.run_steps(worker))  # restricted re-uses its own pass
        self.assertEqual(len(worker.calls), 1)

    def test_a_restricted_pass_is_not_re_used_on_the_unrestricted_path(self):
        worker = _Worker()
        self.assert_ran(self.run_steps(worker))
        self.assertEqual(len(worker.calls), 1)
        self.assert_ran(self.run_steps())

    def test_changed_worker_bytes_under_restricted_dispatch_run_the_check_again(self):
        worker = _Worker()
        self.run_steps(worker)
        self.worker_file.write_text("REVIEWED = 2\n", encoding="utf-8")  # same path, other reviewed bytes
        self.assert_ran(self.run_steps(worker))
        self.assertEqual(len(worker.calls), 2)

    @unittest.skipUnless(os.name == "nt", "Windows token identity")
    def test_another_sid_behind_the_same_account_name_runs_the_check_again(self):
        from tools import cosmos_vault_acl as acl
        self.run_steps()
        with mock.patch.object(acl, "current_user_sid", return_value="S-1-5-21-1-2-3-1001"),                 mock.patch.object(acl, "process_account", return_value=acl.process_account()):
            self.assert_ran(self.run_steps())

    @unittest.skipUnless(os.name == "nt", "Windows token identity")
    def test_a_full_token_of_the_same_account_runs_the_check_again(self):
        from tools import cosmos_vault_acl as acl
        self.run_steps()
        with mock.patch.object(acl, "elevation", return_value={"elevated": True, "type": "full", "linked_token": True}):
            self.assert_ran(self.run_steps())

    @unittest.skipUnless(os.name == "nt", "Windows token identity")
    def test_an_unreadable_token_re_uses_nothing_and_still_runs_the_check(self):
        from tools import cosmos_vault_acl as acl
        self.run_steps()
        with mock.patch.object(acl, "current_user_sid", side_effect=OSError("OpenProcessToken failed")):
            self.assert_ran(self.run_steps())

    def test_changed_installation_wiring_runs_the_check_again(self):
        self.run_steps()
        self.assert_ran(self.run_steps(extra_env={"COSMOS_VAULT_SERVICE_SID": "S-1-5-80-1-2-3-4-5"}))

    def test_another_rules_home_runs_the_check_again(self):
        self.run_steps()
        with mock.patch.object(gate, "rules_home", return_value=self.wt.root.parent / "vault-rules"):
            self.assert_ran(self.run_steps())


class _CopyRecordingWorker:
    """A restricted worker that records the copy each check was handed and leaves a file in it (the guard then fails
    that check, as it must for a check that changed its tree)."""

    def __init__(self):
        self.cwds, self.listings = [], []

    def run_candidate(self, argv, **kwargs):
        cwd = Path(kwargs["cwd"])
        self.cwds.append(cwd)
        self.listings.append(sorted(p.relative_to(cwd).as_posix() for p in cwd.rglob("*")
                                    if p.is_file() and ".git" not in p.relative_to(cwd).parts))
        (cwd / f"left-by-check-{len(self.cwds)}.txt").write_text("written inside one check's copy\n", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "restricted child ran\n", "")


class RestrictedCopyTests(unittest.TestCase):
    """B (restricted path): the candidate tree is validated and copied once per round into a gate-private template, and
    every restricted check still runs in its own fresh copy of it. Nothing one check writes reaches the template or
    another check; a refused copy fails every check that needed one; the unrestricted path makes no copy at all."""

    def setUp(self):
        self.wt = Worktree(self)
        self.steps = [step(f"s{i}", [sys.executable, "-c", "pass"], when=["src/"]) for i in range(3)]
        self.protected = self.wt.root.parent / "protected"
        self.protected.mkdir()
        (self.protected / "cosmos_vault_worker.py").write_text("REVIEWED = 1\n", encoding="utf-8")
        self.workspace = Path(tempfile.mkdtemp(prefix="job-", dir=self.wt.root.parent))

    def run_steps(self, worker):
        profile = {"required": self.steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        found = ({"path": None, "module": None, "why": "no restricted worker (test)"} if worker is None else
                 {"path": self.protected / "cosmos_vault_worker.py", "module": worker, "why": None})
        env = {**isolated_gate_env(self.wt.gate_home), "COSMOS_VAULT_PROTECTED_ROOT": str(self.protected)}
        with mock.patch.dict(os.environ, env), mock.patch.object(gate.vault, "worker_module", return_value=found):
            return {r["name"]: r for r in gate.run_checks(profile, self.steps, self.wt.root, time.time() + 300,
                                                          self.wt.cache, workspace=self.workspace, allow_reuse=False)}

    def tracked(self):
        return sorted(git(self.wt.root, "ls-files").splitlines())

    def test_each_restricted_check_gets_its_own_copy_of_one_validated_template(self):
        from tools import cosmos_gate_holdout as holdout
        worker = _CopyRecordingWorker()
        with mock.patch.object(holdout, "safe_copy_tree", wraps=holdout.safe_copy_tree) as validated:
            results = self.run_steps(worker)
        self.assertEqual(validated.call_count, 1, "the candidate tree is validated and read once per round")
        self.assertEqual(Path(validated.call_args.args[0]), self.wt.root)
        self.assertEqual(len(set(worker.cwds)), 3, "every check has its own copy")
        for listing in worker.listings:
            self.assertEqual(listing, self.tracked(), "a copy holds exactly the candidate's files, and nothing a "
                                                      "previous check left in its own copy")
        template = Path(validated.call_args.args[1])
        self.assertNotIn(template, worker.cwds, "no check runs in the template")
        self.assertFalse(list(template.glob("left-by-check-*")), "a check's write reached the template")
        self.assertEqual([results[f"s{i}"]["status"] for i in range(3)], ["fail"] * 3,
                         "each check changed its own copy, and the guard on that copy says so")

    def test_a_refused_candidate_copy_fails_every_restricted_check(self):
        from tools import cosmos_gate_holdout as holdout
        worker = _CopyRecordingWorker()
        with mock.patch.object(holdout, "safe_copy_tree", return_value=["src/a.py (replaced while copied)"]):
            results = self.run_steps(worker)
        for name in ("s0", "s1", "s2"):
            self.assertEqual(results[name]["status"], "fail")
            self.assertIn("candidate copy refused", results[name]["tail"])
        self.assertEqual(worker.cwds, [], "no candidate ran without its validated copy")

    def test_the_unrestricted_path_makes_no_copy(self):
        from tools import cosmos_gate_holdout as holdout
        with mock.patch.object(holdout, "safe_copy_tree", wraps=holdout.safe_copy_tree) as validated:
            results = self.run_steps(None)
        self.assertEqual(validated.call_count, 0)
        self.assertTrue(all(results[f"s{i}"]["status"] == "pass" for i in range(3)))


class OwnCodeTests(unittest.TestCase):
    """X-040: a reused pass can never stand in for test code that did not run. The key covers the check's own code (its
    module, the files its command names, and what those import from the tree), the interpreter and the command."""
    ENTRIES = [("src/a.py", "b1"), ("tests/test_x.py", "t1"), ("tests/helper.py", "h1"), ("tests/__init__.py", "i1"),
               ("docs/n.md", "d1")]
    GATE = [["cosmos_gate.py", "g1"]]

    def key(self, spec, entries, worktree=None):
        return fast.fingerprint(spec, entries, self.GATE, "p1", worktree)

    def with_blob(self, path, blob):
        return [(p, blob if p == path else b) for p, b in self.ENTRIES]

    def test_a_changed_test_module_changes_the_key_even_outside_the_path_filter(self):
        spec = {**step("test:x", ["py", "-m", "unittest", "tests.test_x"], when=["src/"]), "module": "tests/test_x.py"}
        self.assertNotEqual(self.key(spec, self.ENTRIES), self.key(spec, self.with_blob("tests/test_x.py", "t2")))

    def test_a_changed_script_named_on_the_command_line_changes_the_key(self):
        entries = self.ENTRIES + [("scripts/demo/d.py", "s1")]
        spec = step("demo:d", ["py", "scripts/demo/d.py"], when=["src/"])
        changed = [(p, "s2" if p == "scripts/demo/d.py" else b) for p, b in entries]
        self.assertNotEqual(self.key(spec, entries), self.key(spec, changed))

    def test_an_unrelated_file_outside_the_filter_still_keeps_the_key(self):
        spec = {**step("test:x", ["py", "-m", "unittest", "tests.test_x"], when=["src/"]), "module": "tests/test_x.py"}
        self.assertEqual(self.key(spec, self.ENTRIES), self.key(spec, self.with_blob("docs/n.md", "d2")))

    def test_a_different_interpreter_changes_the_key(self):
        spec = step("t", ["x"], when=["src/"])
        one = fast.fingerprint(spec, self.ENTRIES, self.GATE, "p1", interpreter={"version": "3.12.0"})
        two = fast.fingerprint(spec, self.ENTRIES, self.GATE, "p1", interpreter={"version": "3.14.0"})
        self.assertNotEqual(one, two)
        with mock.patch.object(fast.sys, "version", "an unrelated gate runtime"):
            self.assertEqual(one, fast.fingerprint(spec, self.ENTRIES, self.GATE, "p1",
                                                  interpreter={"version": "3.12.0"}))

    def test_what_the_test_module_imports_from_the_tree_is_an_input(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-owncode-"))
        self.addCleanup(shutil.rmtree, temp, True)
        (temp / "tests").mkdir()
        (temp / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (temp / "tests" / "test_x.py").write_text("import os\nfrom tests import helper\n", encoding="utf-8")
        (temp / "tests" / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
        spec = {**step("test:x", ["py", "-m", "unittest", "tests.test_x"], when=["src/"]), "module": "tests/test_x.py"}
        self.assertEqual(sorted(fast.imported_files("tests/test_x.py", temp, dict(self.ENTRIES))),
                         ["tests/__init__.py", "tests/helper.py", "tests/test_x.py"])
        self.assertNotEqual(self.key(spec, self.ENTRIES, temp), self.key(spec, self.with_blob("tests/helper.py", "h2"), temp))


class RelativeOwnCodeTests(unittest.TestCase):
    def fixture(self, statement):
        temporary = tempfile.TemporaryDirectory(prefix="cosmos-relative-inputs-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        files = {"pkg/__init__.py": "", "pkg/checks/__init__.py": "", "pkg/shared/__init__.py": "",
                 "pkg/checks/test_entry.py": statement + "\n", "pkg/checks/helper.py": "VALUE = 1\n",
                 "pkg/helper.py": "VALUE = 1\n", "pkg/shared/helper.py": "VALUE = 1\n"}
        for name, text in files.items():
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
        entries = [(name, hashlib.sha256(text.encode()).hexdigest()) for name, text in files.items()]
        return root, entries

    def test_relative_import_forms_and_package_initializers_are_check_inputs(self):
        for statement, helper in (("from . import helper", "pkg/checks/helper.py"),
                                  ("from .helper import VALUE", "pkg/checks/helper.py"),
                                  ("from .. import helper", "pkg/helper.py"),
                                  ("from ..shared import helper", "pkg/shared/helper.py")):
            with self.subTest(statement=statement):
                root, entries = self.fixture(statement)
                found = fast.imported_files("pkg/checks/test_entry.py", root, dict(entries))
                self.assertIn(helper, found)
                self.assertIn("pkg/__init__.py", found)
                self.assertIn("pkg/checks/__init__.py", found)
                spec = {**step("test:relative", [sys.executable, "-m", "pkg.checks.test_entry"], when=["src/"]),
                        "module": "pkg/checks/test_entry.py"}
                changed = [(p, "changed" if p == helper else b) for p, b in entries]
                self.assertNotEqual(fast.fingerprint(spec, entries, [], "profile", root, interpreter={"fixture": 1}),
                                    fast.fingerprint(spec, changed, [], "profile", root, interpreter={"fixture": 1}))

    def test_entry_package_initializer_is_an_input_even_without_an_explicit_import(self):
        root, entries = self.fixture("assert True")
        found = fast.imported_files("pkg/checks/test_entry.py", root, dict(entries))
        self.assertIn("pkg/__init__.py", found)
        self.assertIn("pkg/checks/__init__.py", found)


class OwnCodeReuseTests(unittest.TestCase):
    """X-040 end to end through run_checks: edit the test module, and the gate runs it again."""

    def run_steps(self, wt, steps):
        profile = {"required": steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        with mock.patch.dict(os.environ, isolated_gate_env(wt.gate_home)):
            return gate.run_checks(profile, steps, wt.root, time.time() + 300, wt.cache)

    def test_dotted_unittest_target_is_own_code(self):
        """A `-m unittest a.b.C` target keys the pass on the module that runs, without touching profile.json."""
        from tools import cosmos_gate_service as service
        offline = next(s for s in service.strict_profile()["required"]
                       if s["name"] == "demo:vault_bundle_offline")
        entries = [("runtime/tests/test_cosmos_vault.py", "b1"), ("tools/cosmos_gate_service.py", "b2")]
        names = {path for path, _blob in fast.own_code(offline, entries, None)}
        self.assertIn("runtime/tests/test_cosmos_vault.py", names)
        changed = [("runtime/tests/test_cosmos_vault.py", "b9"), ("tools/cosmos_gate_service.py", "b2")]
        self.assertNotEqual(fast.fingerprint(offline, entries, [], "profile"),
                            fast.fingerprint(offline, changed, [], "profile"))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-own-code-tpl-")
        cls._tpl_wt = Path(cls._tpl_dir.name) / "wt"
        shutil.copytree(_worktree_template(), cls._tpl_wt)
        # like the repository's own .gitignore: a later commit (wt.edit adds everything) never carries the bytecode an
        # earlier judgment compiled into the next head
        (cls._tpl_wt / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
        (cls._tpl_wt / "tests").mkdir()
        (cls._tpl_wt / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (cls._tpl_wt / "tests" / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
        (cls._tpl_wt / "tests" / "test_x.py").write_text("from tests import helper\nassert helper.VALUE == 1\n",
                                                          encoding="utf-8")
        git(cls._tpl_wt, "add", "-A")
        git(cls._tpl_wt, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "tests")

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def make(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-own-code-"))
        self.addCleanup(shutil.rmtree, temp, True)
        wt = Worktree.__new__(Worktree)
        wt.root = temp / "wt"
        shutil.copytree(self._tpl_wt, wt.root)
        wt.cache = temp / "cache.git"
        wt.gate_home = temp / "gate-home"
        spec = {**step("test:x", [sys.executable, "-m", "tests.test_x"], when=["src/"]), "module": "tests/test_x.py"}
        return wt, [spec]

    def test_a_pass_is_re_used_while_the_test_code_is_unchanged(self):
        wt, steps = self.make()
        self.assertEqual(self.run_steps(wt, steps)[0]["status"], "pass")
        wt.edit("docs/note.md", "two\n")  # outside the filter and not the check's code
        self.assertTrue(self.run_steps(wt, steps)[0]["tail"].startswith("re-used"))

    def edit_for_a_new_judgment(self, wt, path, text):
        """The next head, judged as the gate judges every head: in a fresh checkout (evaluate() makes a new job workspace
        and candidate_repository() a new clone each time), so no bytecode survives from the previous judgment.

        The edit keeps the byte length and the source timestamp Python validates cached bytecode by. Before this
        correction the fixture had no .gitignore, so wt.edit committed the first judgment's __pycache__ into the next head,
        and the child ran that stale .pyc and passed: a fresh execution, not a re-used pass. The gate saw exactly that on
        PR #410 at 6c00114, when the edit landed in the same second. Its service runs with bytecode writing on
        (PYTHONDONTWRITEBYTECODE unset)."""
        target = wt.root / path
        before = target.stat()
        wt.edit(path, text)
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))  # the worst case, made deterministic
        git(wt.root, "clean", "-fdxq")  # a judgment's tree is a fresh checkout: untracked bytecode is gone

    def test_an_edited_test_module_outside_the_path_filter_runs_again_and_its_failure_is_seen(self):
        wt, steps = self.make()
        self.assertEqual(self.run_steps(wt, steps)[0]["status"], "pass")
        self.edit_for_a_new_judgment(wt, "tests/test_x.py",
                                     "from tests import helper\nassert helper.VALUE == 2\n")  # the test now fails
        again = self.run_steps(wt, steps)[0]
        self.assertEqual(again["status"], "fail", "the old pass must not stand in for the changed test code")

    def test_an_edited_helper_the_test_imports_runs_the_test_again(self):
        wt, steps = self.make()
        self.run_steps(wt, steps)
        self.edit_for_a_new_judgment(wt, "tests/helper.py", "VALUE = 5\n")
        self.assertEqual(self.run_steps(wt, steps)[0]["status"], "fail")


class OfflineDemoInputTests(unittest.TestCase):
    """Execute the actual public-input probe embedded in the PowerShell helper."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cosmos-offline-inputs-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manifest = self.root / "cosmos-vault-proof.json"
        helper = Path(__file__).resolve().parents[2] / "scripts/demo/demo_common.ps1"
        self.source = helper.read_text(encoding="utf-8").split("$offlineProbe = @'\n", 1)[1].split("\n'@", 1)[0]

    def probe(self, *, wheels=(), error=None):
        bundle = mock.Mock()
        bundle.proof_inputs.return_value = {"wheels": list(wheels)}
        bundle.proof_inputs.side_effect = error
        with mock.patch.object(sys, "base_prefix", str(self.root)), \
                mock.patch.dict(sys.modules, {"tools.cosmos_vault_bundle": bundle}), \
                mock.patch("builtins.print") as output:
            exec(compile(self.source, "demo_common.ps1:offlineProbe", "exec"), {})
        return json.loads(output.call_args.args[0]), bundle.proof_inputs

    def test_unprotected_runtime_keeps_the_original_online_path(self):
        result, validate = self.probe()
        self.assertIsNone(result)
        validate.assert_not_called()

    def test_reviewed_backend_and_dependencies_stay_in_the_public_wheelhouse(self):
        self.manifest.write_text("{}", encoding="utf-8")
        wheels = [self.root / "proof-inputs" / name for name in
                  ("pip-26.whl", "setuptools-84.whl", "wheel-0.whl", "packaging-26.whl", "jsonschema-4.whl")]
        result, validate = self.probe(wheels=wheels)
        validate.assert_called_once_with(self.manifest)
        self.assertEqual(result["manifest"], str(self.manifest))
        self.assertEqual(result["wheelhouse"], str(self.root / "proof-inputs"))
        self.assertEqual(result["backend"], [str(path) for path in wheels[:4]])

    def test_protected_installation_with_missing_public_manifest_cannot_go_online(self):
        (self.root / "cosmos-install.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing its declared public proof inputs"):
            self.probe()

    def test_invalid_or_incomplete_declared_inputs_cannot_fall_back_to_online(self):
        self.manifest.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            self.probe(error=ValueError("hash mismatch"))
        with self.assertRaisesRegex(ValueError, "one public wheelhouse"):
            self.probe(wheels=[self.root / "a/setuptools-84.whl", self.root / "b/pip-26.whl"])
        with self.assertRaisesRegex(ValueError, "backend is missing"):
            self.probe(wheels=[self.root / "proof-inputs/pip-26.whl"])


class SharedDemoVenvTests(unittest.TestCase):
    """F-015 (the install is cached): the PowerShell demos of one tree share one installed venv, and only that tree's."""

    def test_the_key_follows_the_tree_and_the_interpreter(self):
        entries = [("tools/a.py", "b1"), ("install.ps1", "i1")]
        interpreter = {"python": {"executable": "python312", "version": "3.12"}}
        self.assertEqual(fast.venv_key(entries, interpreter), fast.venv_key(list(entries), interpreter))
        self.assertNotEqual(fast.venv_key(entries, interpreter),
                            fast.venv_key([("tools/a.py", "b2"), ("install.ps1", "i1")], interpreter))
        self.assertNotEqual(fast.venv_key(entries, interpreter), fast.venv_key(entries, {"python": {"version": "other"}}))
        self.assertIsNone(fast.venv_key(entries), "an unknown interpreter cannot share an installed venv")

    def test_public_build_input_changes_invalidate_the_installed_venv(self):
        entries = [("install.ps1", "same-tree")]
        interpreter = {"python": {"executable": "same-python", "version": "3.14"}}
        original = fast.venv_key(entries, interpreter, public_inputs="reviewed-wheel-digest-a")
        self.assertEqual(original, fast.venv_key(entries, interpreter, public_inputs="reviewed-wheel-digest-a"))
        self.assertNotEqual(original, fast.venv_key(entries, interpreter, public_inputs="reviewed-wheel-digest-b"))
        self.assertNotEqual(original, fast.venv_key(entries, interpreter))

    def test_venv_key_fails_closed_when_install_inputs_match_nothing(self):
        """A non-Cosmos tree must never share a venv keyed on an empty tree (F-015)."""
        interpreter = {"python": {"version": "3.12"}}
        entries = [("src/app.py", "b1"), ("docs/note.md", "b2")]
        self.assertIsNone(fast.venv_key(entries, interpreter, install_inputs=["tools/", "runtime/"]))
        self.assertIsNotNone(fast.venv_key(entries, interpreter, install_inputs=["src/"]))

    def _demo_venv_key(self, wt, steps):
        seen = {}

        def fake_run_step(step, cwd, timeout_s, workspace=None, env=None):
            seen[step["name"]] = env
            return {"name": step["name"], "kind": step["kind"], "status": "pass", "seconds": 0.0, "tail": ""}

        nonce = time.time_ns()
        profile = {"required": steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        with mock.patch.dict(os.environ, isolated_gate_env(wt.gate_home.parent / f"gate-{nonce}")), \
                mock.patch.object(gate, "run_step", fake_run_step), \
                mock.patch.object(fast, "command_identity", return_value={"python": {"executable": "python312",
                                                                                      "version": "3.12",
                                                                                      "base_prefix": str(wt.root)}}):
            gate.run_checks(profile, steps, wt.root, time.time() + 300, wt.cache.parent / f"cache-{nonce}")
        return seen[steps[0]["name"]][fast.VENV_KEY_ENV]

    def test_non_cosmos_src_changes_change_the_venv_key(self):
        """Two non-Cosmos heads differing in src/app.py must not collide on one shared venv (F-015)."""
        steps = [step("demo:ps", ["powershell.exe", "-File", "scripts/demo/x.ps1"], when=["src/"], cls="demo")]
        wt = Worktree(self)
        first = self._demo_venv_key(wt, steps)
        wt.edit("src/a.py", "A = 2\n")
        self.assertNotEqual(first, self._demo_venv_key(wt, steps))

    def test_declared_inputs_scope_the_venv_key(self):
        """When every demo declares inputs, a docs-only change reuses the venv and a packaged change does not."""
        steps = [step("demo:ps", ["powershell.exe", "-File", "scripts/demo/x.ps1"], when=["src/", "docs/"], cls="demo")]
        steps[0]["declared_inputs"] = ["src/"]
        wt = Worktree(self)
        first = self._demo_venv_key(wt, steps)
        wt.edit("docs/note.md", "two\n")
        self.assertEqual(first, self._demo_venv_key(wt, steps))
        wt.edit("src/a.py", "A = 3\n")
        self.assertNotEqual(first, self._demo_venv_key(wt, steps))

    def test_only_the_powershell_demos_get_the_cache_environment(self):
        wt = Worktree(self)
        seen = {}

        def fake_run_step(step, cwd, timeout_s, workspace=None, env=None):  # main's dispatch signature
            seen[step["name"]] = env
            return {"name": step["name"], "kind": step["kind"], "status": "pass", "seconds": 0.0, "tail": ""}

        steps = [step("demo:ps", ["powershell.exe", "-File", "scripts/demo/x.ps1"], when=["src/"], cls="demo"),
                 step("test:py", [sys.executable, "-c", "pass"], when=["src/"])]
        profile = {"required": steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        with mock.patch.dict(os.environ, isolated_gate_env(wt.gate_home)), \
                mock.patch.object(gate, "run_step", fake_run_step), \
                mock.patch.object(fast, "command_identity", return_value={"python": {"executable": "python312",
                                                                                      "base_prefix": str(wt.root)}}):
            gate.run_checks(profile, steps, wt.root, time.time() + 300, wt.cache)
        self.assertEqual(set(seen["demo:ps"]), {fast.VENV_CACHE_ENV, fast.VENV_KEY_ENV, fast.VENV_PYTHON_ENV})
        self.assertTrue(seen["demo:ps"][fast.VENV_CACHE_ENV].startswith(str(wt.gate_home)))
        self.assertEqual(seen["demo:ps"][fast.VENV_PYTHON_ENV], "python312")
        self.assertIsNone(seen["test:py"])

    def test_two_powershell_demos_run_in_the_pool_together(self):
        """F-015 Phase 1: two .ps1 demos are not exclusive, so both run in the bounded pool and both receive the demo
        venv environment (deliverable 4, parallel .ps1 demo safety test)."""
        wt = Worktree(self)
        seen = {}
        ran = []

        def fake_run_step(step, cwd, timeout_s, workspace=None, env=None):
            ran.append(step["name"])
            seen[step["name"]] = env
            return {"name": step["name"], "kind": step["kind"], "status": "pass", "seconds": 0.0, "tail": ""}

        steps = [step("demo:one", ["powershell.exe", "-File", "scripts/demo/one.ps1"], when=["src/"], cls="demo"),
                 step("demo:two", ["powershell.exe", "-File", "scripts/demo/two.ps1"], when=["src/"], cls="demo")]
        profile = {"required": steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        with mock.patch.dict(os.environ, isolated_gate_env(wt.gate_home)), \
                mock.patch.object(gate, "run_step", fake_run_step), \
                mock.patch.object(fast, "command_identity", return_value={"python": {"executable": "python312",
                                                                                      "base_prefix": str(wt.root)}}):
            results = gate.run_checks(profile, steps, wt.root, time.time() + 300, wt.cache)
        names = {r["name"] for r in results}
        self.assertIn("demo:one", names)
        self.assertIn("demo:two", names)
        self.assertEqual(sorted(ran), ["demo:one", "demo:two"], "both demos ran, not serialized into the exclusive lane")
        for name in ("demo:one", "demo:two"):
            self.assertIsNotNone(seen[name], f"{name} received the demo venv environment")
            self.assertEqual(set(seen[name]), {fast.VENV_CACHE_ENV, fast.VENV_KEY_ENV, fast.VENV_PYTHON_ENV})

    def test_every_required_powershell_demo_uses_the_shared_venv_helper(self):
        repo = Path(__file__).resolve().parents[2]
        for name in ("m2_attach", "m3_bind", "m4_remember", "m5z_autodetect", "w_watchdog"):
            text = (repo / "scripts" / "demo" / f"{name}.ps1").read_text(encoding="utf-8")
            self.assertIn("Use-DemoVenv", text, name)
            self.assertIn("install.ps1 installs this repo into the venv", text, name)  # the install is still reported
        common = (repo / "scripts" / "demo" / "demo_common.ps1").read_text(encoding="utf-8")
        self.assertIn("SUCCESSFULLY INSTALLED AND VERIFIED", common)  # a cache entry is written only after a verified install


class DemoCacheEligibilityTests(unittest.TestCase):
    """External installation bytes must be checked even when an old pass/venv exists."""

    def run_case(self, *, marker=None, declaration=None, unknown_prefix=False, hit=True):
        with tempfile.TemporaryDirectory(prefix="cosmos-demo-cache-inputs-") as directory:
            root = Path(directory)
            runtime = root / "runtime"
            runtime.mkdir()
            if marker:
                (runtime / marker).write_text("{}", encoding="utf-8")
            python = {"executable": "fixture-python", "base_prefix": str(runtime)}
            if unknown_prefix:
                python.pop("base_prefix")
            specs = [step("demo:ps", ["powershell.exe", "-File", "fixture.ps1"], when=["src/"], cls="demo")]
            profile = {"required": specs, "holdout": None, "real_projects": []}
            with mock.patch.dict(os.environ, isolated_gate_env(root / "gate", **(declaration or {})), clear=True), \
                    mock.patch.object(fast, "tree_entries", return_value=[("src/a.py", "same")]), \
                    mock.patch.object(fast, "gate_hashes", return_value=[]), \
                    mock.patch.object(fast, "command_identity", return_value={"python": python}), \
                    mock.patch.object(fast, "lookup", return_value={"sha": "old-pass"} if hit else None) as lookup, \
                    mock.patch.object(fast, "remember") as remember, \
                    mock.patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "head", "")), \
                    mock.patch.object(gate, "write_guard", return_value={"name": "repo-write-guard", "status": "pass"}), \
                    mock.patch.object(gate, "run_step", return_value={"name": "demo:ps", "status": "pass", "seconds": 1,
                                                                     "tail": "fresh"}) as run:
                results = gate.run_checks(profile, specs, root, time.time() + 30, root / "cache")
                return {"check": results[0], "lookups": lookup.call_count, "runs": run.call_count,
                        "saved": remember.call_count,
                        "env": run.call_args.kwargs.get("env") if run.call_count else None}

    def test_an_ordinary_runtime_retains_pass_and_venv_reuse(self):
        reused = self.run_case()
        self.assertEqual((reused["lookups"], reused["runs"]), (1, 0))
        self.assertTrue(reused["check"]["tail"].startswith("re-used"))
        fresh = self.run_case(hit=False)
        self.assertEqual((fresh["runs"], fresh["saved"]), (1, 1))
        self.assertEqual(set(fresh["env"]), {fast.VENV_CACHE_ENV, fast.VENV_KEY_ENV, fast.VENV_PYTHON_ENV})

    def test_public_or_installed_markers_cannot_use_an_old_pass_or_shared_venv(self):
        for marker in ("cosmos-vault-proof.json", "cosmos-install.json"):
            with self.subTest(marker=marker):
                result = self.run_case(marker=marker)
                self.assertEqual((result["lookups"], result["runs"], result["saved"]), (0, 1, 0))
                self.assertTrue(result["check"]["tail"].startswith("fresh"), result["check"]["tail"])
                self.assertIsNone(result["env"])

    def test_declared_external_or_unknown_runtime_inputs_run_fresh(self):
        conditions = [{"declaration": {name: "declared"}} for name in
                      ("COSMOS_VAULT_REQUIRED_PROTOCOL", "COSMOS_VAULT_PROOF_INPUTS", "COSMOS_VAULT_PROOF_INPUTS_SHA256")]
        conditions.append({"unknown_prefix": True})
        for condition in conditions:
            with self.subTest(condition=condition):
                result = self.run_case(**condition)
                self.assertEqual((result["lookups"], result["runs"], result["saved"]), (0, 1, 0))
                self.assertIsNone(result["env"])


class DemoPublicInputReuseTests(unittest.TestCase):
    """The trusted gate's validated public-input digest is part of the demo pass and shared-venv identity: a demo pass is
    re-used only under the same validated digest and the same demo interpreter, the validation runs every round before any
    hit, and a protected (offline) interpreter never gets the shared venv (demo_common.ps1 keeps one venv per check)."""

    def run_case(self, *, digest=("digest-a", True), declared=True, manifest=None, python_extra=None, hit=True):
        with tempfile.TemporaryDirectory(prefix="cosmos-demo-public-inputs-") as directory:
            root = Path(directory)
            runtime = root / "runtime"
            runtime.mkdir()
            if manifest is not None:
                (runtime / "cosmos-vault-proof.json").write_text("{}", encoding="utf-8")
            python = {"executable": "fixture-python", "base_prefix": str(runtime), **(python_extra or {})}
            specs = [step("demo:ps", ["powershell.exe", "-File", "fixture.ps1"], when=["src/"], cls="demo")]
            profile = {"required": specs, "holdout": None, "real_projects": []}
            env = isolated_gate_env(root / "gate")
            if declared:
                env["COSMOS_VAULT_PROOF_INPUTS"] = str(root / "declared.json")
            validations = []

            def prefix_manifest(path, expected=None):
                validations.append(path)
                if manifest is None or manifest is False:
                    raise ValueError("unknown public proof-input manifest")
                return {"manifest_sha256": manifest}

            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(fast, "tree_entries", return_value=[("src/a.py", "same")]), \
                    mock.patch.object(fast, "gate_hashes", return_value=[]), \
                    mock.patch.object(gate, "public_input_identity", return_value=digest), \
                    mock.patch("tools.cosmos_vault_bundle.proof_inputs", side_effect=prefix_manifest), \
                    mock.patch.object(fast, "command_identity", return_value={"python": python}), \
                    mock.patch.object(fast, "lookup", return_value={"sha": "old-pass"} if hit else None) as lookup, \
                    mock.patch.object(fast, "remember") as remember, \
                    mock.patch.object(gate.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "head", "")), \
                    mock.patch.object(gate, "write_guard", return_value={"name": "repo-write-guard", "status": "pass"}), \
                    mock.patch.object(gate, "run_step", return_value={"name": "demo:ps", "status": "pass", "seconds": 1,
                                                                     "tail": "fresh"}) as run:
                results = gate.run_checks(profile, specs, root, time.time() + 30, root / "cache")
                return {"check": results[0], "lookups": lookup.call_count, "runs": run.call_count,
                        "saved": remember.call_count, "keys": [c.args[1] for c in lookup.call_args_list],
                        "env": run.call_args.kwargs.get("env") if run.call_count else None,
                        "validations": len(validations)}

    def test_a_validated_declared_digest_re_uses_the_demo_pass(self):
        reused = self.run_case()
        self.assertEqual((reused["lookups"], reused["runs"]), (1, 0))
        self.assertTrue(reused["check"]["tail"].startswith("re-used"))

    def test_the_validated_digest_keys_the_shared_venv(self):
        fresh = self.run_case(hit=False)
        self.assertEqual((fresh["runs"], fresh["saved"]), (1, 1))
        self.assertEqual(set(fresh["env"]), {fast.VENV_CACHE_ENV, fast.VENV_KEY_ENV, fast.VENV_PYTHON_ENV})
        other = self.run_case(digest=("digest-b", True), hit=False)
        self.assertNotEqual(fresh["env"][fast.VENV_KEY_ENV], other["env"][fast.VENV_KEY_ENV],
                            "a venv installed under other public inputs was offered")

    def test_another_validated_digest_is_another_demo_pass(self):
        self.assertNotEqual(self.run_case()["keys"], self.run_case(digest=("digest-b", True))["keys"])

    def test_another_demo_interpreter_is_another_demo_pass(self):
        self.assertNotEqual(self.run_case()["keys"], self.run_case(python_extra={"sha256": "other-python"})["keys"],
                            "a demo pass crossed the demo interpreter boundary")

    def test_an_invalid_or_partial_declaration_runs_fresh_without_the_shared_venv(self):
        for digest in (("invalid-public-inputs:ValueError", False), ("", True)):
            with self.subTest(digest=digest):
                result = self.run_case(digest=digest)
                self.assertEqual((result["lookups"], result["runs"], result["saved"]), (0, 1, 0))
                self.assertIsNone(result["env"])

    def test_a_valid_protected_prefix_manifest_re_uses_the_pass_but_never_shares_a_venv(self):
        reused = self.run_case(declared=False, manifest="m" * 64)
        self.assertEqual((reused["lookups"], reused["runs"]), (1, 0))
        self.assertGreaterEqual(reused["validations"], 1, "the prefix manifest is validated before any hit")
        fresh = self.run_case(declared=False, manifest="m" * 64, hit=False)
        self.assertEqual(fresh["runs"], 1)
        self.assertIsNone(fresh["env"], "a protected interpreter keeps one venv per check")
        self.assertNotEqual(reused["keys"], self.run_case(declared=False, manifest="n" * 64)["keys"])

    def test_an_invalid_protected_prefix_manifest_runs_fresh(self):
        result = self.run_case(declared=False, manifest=False)
        self.assertEqual((result["lookups"], result["runs"], result["saved"]), (0, 1, 0))
        self.assertIsNone(result["env"])


def _record_line(base: Path, relative: str) -> str:
    data = (base / relative).read_bytes()
    import base64
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{relative},sha256={digest},{len(data)}"


def build_distribution(site: Path, version: str = "1.0", files: dict | None = None, name: str = "cosmosfakedep",
                       record: bool = True, extra_record: tuple = ()) -> Path:
    """An installed distribution the way pip leaves one: the package, its dist-info (METADATA) and a RECORD of its files."""
    site.mkdir(parents=True, exist_ok=True)
    files = files if files is not None else {f"{name}/__init__.py": f"from {name}.core import OK\n",
                                             f"{name}/core.py": "OK = True\n"}
    for relative, text in files.items():
        (site / relative).parent.mkdir(parents=True, exist_ok=True)
        (site / relative).write_text(text, encoding="utf-8")
    import compileall
    compileall.compile_dir(str(site / name), quiet=1)  # pip leaves compiled modules too; a check never rewrites them
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8")
    if record:
        lines = [_record_line(site, relative) for relative in files] + [_record_line(site, f"{info.name}/METADATA")]
        lines += list(extra_record) + [f"{info.name}/RECORD,,"]
        (info / "RECORD").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return info


def changed_later(path: Path, text: str) -> None:
    """A change made after installation: new bytes and a later modification time. (A rewrite within the same second as
    the installed compiled copy would let the interpreter load that copy, which is not what a real change does.)"""
    before = path.stat().st_mtime
    path.write_text(text, encoding="utf-8")
    os.utime(path, (before + 10, before + 10))


class DependencyIdentityReuseTests(unittest.TestCase):
    """B (F-015): a check that imports an installed distribution re-uses its pass only while the check's own interpreter
    resolves the same imports to the same distributions, versions and file bytes. Each relevant change, and every missing,
    ambiguous or unidentifiable input, runs the check fresh. Every round goes through the real dispatch (run_checks to
    run_step) and the real interpreter probe."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-dep-id-tpl-")
        root = Path(cls._tpl_dir.name)
        cls._tpl_wt = root / "wt"
        shutil.copytree(_worktree_template(), cls._tpl_wt)
        (cls._tpl_wt / "checks_uses_dist.py").write_text(
            "import sys\nimport cosmosfakedep\nsys.exit(0 if cosmosfakedep.OK else 1)\n", encoding="utf-8")
        git(cls._tpl_wt, "add", "-A")
        git(cls._tpl_wt, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "edit checks_uses_dist.py")
        cls._tpl_site = root / "site"
        cls._tpl_info_name = build_distribution(cls._tpl_site).name

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-dep-id-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.wt = Worktree.__new__(Worktree)
        self.wt.root = temp / "wt"
        shutil.copytree(self._tpl_wt, self.wt.root)
        self.wt.cache = temp / "cache.git"
        self.wt.gate_home = temp / "gate-home"
        self.site = temp / "site"
        shutil.copytree(self._tpl_site, self.site)
        self.info = self.site / self._tpl_info_name
        self.steps = [step("uses-dist", [sys.executable, "checks_uses_dist.py"], when=["src/"])]
        self.pythonpath = [self.site]

    def run_once(self, profile_extra=None, extra_env=None):
        profile = {"required": self.steps, "holdout": None, "real_projects": [], "budget_seconds": 600,
                   **(profile_extra or {})}
        env = {**isolated_gate_env(self.wt.gate_home),
               "PYTHONPATH": os.pathsep.join(str(p) for p in self.pythonpath), **(extra_env or {})}
        with mock.patch.dict(os.environ, env):
            return gate.run_checks(profile, self.steps, self.wt.root, time.time() + 300, self.wt.cache)[0]

    def assert_fresh(self, result, status="pass"):
        self.assertFalse(result["tail"].startswith("re-used"), "a pass was re-used over a changed or unknown input")
        self.assertEqual(result["status"], status, result["tail"])

    def assert_reused(self, result):
        self.assertTrue(result["tail"].startswith("re-used"), result["tail"])

    def test_unchanged_dependency_inputs_re_use_the_pass(self):
        self.assert_fresh(self.run_once())
        self.assert_reused(self.run_once())
        self.assert_reused(self.run_once())

    def test_a_new_version_runs_fresh(self):
        self.run_once()
        (self.info / "METADATA").write_text("Metadata-Version: 2.1\nName: cosmosfakedep\nVersion: 1.1\n",
                                            encoding="utf-8")
        self.assert_fresh(self.run_once())

    def test_changed_file_contents_without_a_version_change_run_fresh(self):
        self.run_once()
        core = self.site / "cosmosfakedep" / "core.py"
        core.write_text("OK = False\n", encoding="utf-8")  # RECORD and version untouched: only the bytes say so
        self.assert_fresh(self.run_once(), status="fail")

    def test_an_added_file_runs_fresh(self):
        self.run_once()
        (self.site / "cosmosfakedep" / "plugin.py").write_text("X = 1\n", encoding="utf-8")  # not in RECORD
        self.assert_fresh(self.run_once())

    def test_a_same_length_change_to_a_dynamically_imported_module_runs_fresh_and_fails(self):
        # the recorded control: the module is reached only through importlib, its change keeps the length, the version
        # and the RECORD; the next judgment must run the check and observe the failure
        build_distribution(self.site, files={
            "cosmosfakedep/__init__.py": "import importlib\nOK = importlib.import_module('cosmosfakedep.hidden').VALUE is True\n",
            "cosmosfakedep/hidden.py": "VALUE = True\n"})
        self.assert_fresh(self.run_once())
        hidden = self.site / "cosmosfakedep" / "hidden.py"
        changed_later(hidden, "VALUE = None\n")  # same length; version and RECORD untouched
        self.assert_fresh(self.run_once(), status="fail")

    def other_distribution(self):
        """A second installed distribution the first one loads only by a name computed at run time."""
        build_distribution(self.site, name="cosmosotherdep", files={"cosmosotherdep/__init__.py": "VALUE = True\n"})
        return self.site / "cosmosotherdep" / "__init__.py"

    def test_an_aliased_import_function_into_another_distribution_runs_fresh_and_fails(self):
        other = self.other_distribution()
        build_distribution(self.site, files={"cosmosfakedep/__init__.py":
                                             "from importlib import import_module as load\n"
                                             "OK = load('cosmosotherdep').VALUE is True\n"})
        self.assert_fresh(self.run_once())
        changed_later(other, "VALUE = None\n")  # same length, same version and RECORD
        self.assert_fresh(self.run_once(), status="fail")

    def test_an_import_function_held_in_a_variable_runs_fresh_and_fails(self):
        other = self.other_distribution()
        build_distribution(self.site, files={"cosmosfakedep/__init__.py":
                                             "import importlib\nloader = importlib.import_module\n"
                                             "OK = loader('cosmosotherdep').VALUE is True\n"})
        self.assert_fresh(self.run_once())
        changed_later(other, "VALUE = None\n")
        self.assert_fresh(self.run_once(), status="fail")

    def test_a_reached_native_extension_runs_fresh_every_time(self):
        # a compiled module can import whatever it likes, by names no source shows: its imports are not modelled
        import importlib.machinery
        import importlib.util
        native = next(spec.origin for spec in (importlib.util.find_spec(n) for n in ("select", "_socket", "_ctypes"))
                      if spec and spec.origin and spec.origin.endswith(tuple(importlib.machinery.EXTENSION_SUFFIXES)))
        (self.site / "cosmosfakedep").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(native, self.site / "cosmosfakedep" / Path(native).name)  # a real compiled module, copied
        build_distribution(self.site, files={"cosmosfakedep/__init__.py":
                                             f"from cosmosfakedep import {Path(native).name.split('.')[0]} as _native\n"
                                             "OK = True\n"}, extra_record=(
            _record_line(self.site, f"cosmosfakedep/{Path(native).name}"),))
        self.assert_fresh(self.run_once())
        self.assert_fresh(self.run_once())

    @unittest.skipUnless(os.name == "nt", "a byte-range lock that other processes cannot read through")
    def test_an_unreadable_file_of_a_reached_distribution_runs_fresh(self):
        import msvcrt
        build_distribution(self.site, files={"cosmosfakedep/__init__.py": "from cosmosfakedep.core import OK\n",
                                             "cosmosfakedep/core.py": "OK = True\n",
                                             "cosmosfakedep/data.txt": "alpha\n"})
        handle = open(self.site / "cosmosfakedep" / "data.txt", "r+b")
        self.addCleanup(handle.close)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 64)  # other processes cannot read these bytes now
        self.assert_fresh(self.run_once())
        handle.seek(0)
        handle.write(b"omega\n")  # its content changes while it stays unreadable to the probe
        handle.flush()
        self.assert_fresh(self.run_once())
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 64)

    def test_a_malformed_record_runs_fresh_every_time(self):
        (self.info / "RECORD").write_bytes(b"cosmosfakedep/__init__.py,\xff\xfe,1\n")
        self.assert_fresh(self.run_once())
        self.assert_fresh(self.run_once())

    def test_a_same_length_change_to_an_unreached_module_runs_fresh(self):
        build_distribution(self.site, files={"cosmosfakedep/__init__.py": "from cosmosfakedep.core import OK\n",
                                             "cosmosfakedep/core.py": "OK = True\n",
                                             "cosmosfakedep/unused.py": "U = 1\n"})
        self.assert_fresh(self.run_once())
        self.assert_reused(self.run_once())
        changed_later(self.site / "cosmosfakedep" / "unused.py", "U = 2\n")  # same length
        self.assert_fresh(self.run_once())

    def test_a_removed_file_runs_fresh(self):
        build_distribution(self.site, files={"cosmosfakedep/__init__.py": "from cosmosfakedep.core import OK\n",
                                             "cosmosfakedep/core.py": "OK = True\n",
                                             "cosmosfakedep/unused.py": "U = 1\n"})
        self.run_once()
        (self.site / "cosmosfakedep" / "unused.py").unlink()
        self.assert_fresh(self.run_once())

    def test_changed_import_resolution_runs_fresh(self):
        self.run_once()
        self.assert_reused(self.run_once())
        earlier = self.wt.root.parent / "site-earlier"
        shutil.copytree(self._tpl_site, earlier)  # identical bytes and version, resolved from another location first
        self.pythonpath = [earlier, self.site]
        self.assert_fresh(self.run_once())

    def test_a_shadowing_module_in_the_tree_runs_fresh(self):
        self.run_once()
        (self.wt.root / "cosmosfakedep.py").write_text("OK = True\n", encoding="utf-8")  # untracked, would win
        self.assert_fresh(self.run_once())

    def test_another_interpreter_identity_runs_fresh(self):
        self.run_once()
        real = fast.command_identity
        with mock.patch.object(fast, "command_identity", side_effect=lambda argv: {**real(argv), "other": True}):
            self.assert_fresh(self.run_once())

    def test_changed_source_runs_fresh(self):
        self.run_once()
        self.wt.edit("checks_uses_dist.py", "import sys\nimport cosmosfakedep\nsys.exit(0 if cosmosfakedep.OK else 2)\n")
        self.assert_fresh(self.run_once())

    def test_another_profile_runs_fresh(self):
        self.run_once()
        self.assert_fresh(self.run_once(profile_extra={"budget_seconds": 601}))

    @unittest.skipUnless(os.name == "nt", "Windows token identity")
    def test_another_authority_runs_fresh(self):
        from tools import cosmos_vault_acl as acl
        self.run_once()
        with mock.patch.object(acl, "current_user_sid", return_value="S-1-5-21-1-2-3-1001"):
            self.assert_fresh(self.run_once())

    def test_another_public_artifact_digest_runs_fresh(self):
        with mock.patch.object(gate, "public_input_identity", return_value=("artifact-a", True)):
            self.run_once()
            self.assert_reused(self.run_once())
        with mock.patch.object(gate, "public_input_identity", return_value=("artifact-b", True)):
            self.assert_fresh(self.run_once())
        with mock.patch.object(gate, "public_input_identity", return_value=("invalid-public-inputs:OSError", False)):
            self.assert_fresh(self.run_once())

    def test_restricted_dispatch_runs_dependency_checks_fresh_through_the_worker(self):
        protected = self.wt.root.parent / "protected"
        protected.mkdir()
        (protected / "cosmos_vault_worker.py").write_text("REVIEWED = 1\n", encoding="utf-8")
        worker = _Worker()
        found = {"path": protected / "cosmos_vault_worker.py", "module": worker, "why": None}
        workspace = Path(tempfile.mkdtemp(prefix="job-", dir=self.wt.root.parent))
        profile = {"required": self.steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        env = {**isolated_gate_env(self.wt.gate_home), "COSMOS_VAULT_PROTECTED_ROOT": str(protected),
               "PYTHONPATH": str(self.site)}
        for _ in range(2):
            with mock.patch.dict(os.environ, env), mock.patch.object(gate.vault, "worker_module", return_value=found):
                result = gate.run_checks(profile, self.steps, self.wt.root, time.time() + 300, self.wt.cache,
                                         workspace=workspace)[0]
            self.assert_fresh(result)
        self.assertEqual(len(worker.calls), 2, "the worker's import environment is not probed: both rounds ran")

    def test_a_distribution_without_a_record_runs_fresh_every_time(self):
        (self.info / "RECORD").unlink()
        self.assert_fresh(self.run_once())
        self.assert_fresh(self.run_once())

    def test_a_distribution_without_a_name_runs_fresh_every_time(self):
        (self.info / "METADATA").write_text("Metadata-Version: 2.1\nVersion: 1.0\n", encoding="utf-8")
        self.assert_fresh(self.run_once())
        self.assert_fresh(self.run_once())

    def test_a_missing_direct_dependency_runs_fresh_every_time(self):
        self.wt.edit("checks_uses_dist.py", "import sys\ntry:\n    import cosmos_not_installed_anywhere\nexcept ImportError:\n"
                                            "    pass\nimport cosmosfakedep\nsys.exit(0 if cosmosfakedep.OK else 1)\n")
        self.assert_fresh(self.run_once())
        self.assert_fresh(self.run_once())

    def test_a_module_outside_any_distribution_runs_fresh_every_time(self):
        loose = self.wt.root.parent / "loose"
        loose.mkdir()
        (loose / "cosmos_loose_module.py").write_text("OK = True\n", encoding="utf-8")
        self.pythonpath = [self.site, loose]
        self.wt.edit("checks_uses_dist.py", "import sys\nimport cosmos_loose_module\nimport cosmosfakedep\n"
                                            "sys.exit(0 if cosmosfakedep.OK and cosmos_loose_module.OK else 1)\n")
        self.assert_fresh(self.run_once())
        self.assert_fresh(self.run_once())

    def test_a_failed_probe_runs_fresh(self):
        self.run_once()
        with mock.patch.object(fast, "dependency_identity", return_value=None, create=True):
            self.assert_fresh(self.run_once())

    def test_the_timeout_cleanup_control_is_unchanged_for_dependency_checks(self):
        self.wt.edit("checks_uses_dist.py", "import time\nimport cosmosfakedep\ntime.sleep(15)\n")
        self.steps = [{**self.steps[0], "timeout_s": 1}]
        started = time.time()
        result = self.run_once()
        self.assertEqual(result["status"], "timeout")
        self.assertLess(time.time() - started, 25)
        self.assert_fresh(self.run_once(), status="timeout")


class CommandIdentityTests(unittest.TestCase):
    def test_actual_python_target_and_bytes_not_gate_version_identify_the_command(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-interpreter-id-") as directory:
            target = Path(directory) / "python.exe"
            target.write_bytes(b"version one")
            reply = json.dumps({"executable": str(target), "version": "3.12 target", "base_prefix": directory,
                                "implementation": "cpython", "cache_tag": "cpython-312"})
            with mock.patch.object(fast.shutil, "which", return_value=str(target)), \
                    mock.patch.object(fast.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, reply, "")) as run, \
                    mock.patch.object(fast.sys, "version", "3.14 unrelated gate"):
                first = fast.command_identity([str(target), "candidate.py"])
                self.assertEqual(first["python"]["version"], "3.12 target")
                self.assertNotIn("psmodulepath_sha256", first)
                self.assertNotIn("candidate.py", run.call_args.args[0])
                self.assertEqual(run.call_args.kwargs["timeout"], 5)
                target.write_bytes(b"version two")
                second = fast.command_identity([str(target), "candidate.py"])
            self.assertNotEqual(first, second, "replacing the interpreter at the same path invalidates reuse")

    def test_the_launcher_probe_selects_the_same_312_target_as_demo_creation(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-launcher-id-") as directory:
            launcher, target = Path(directory) / "py.exe", Path(directory) / "python.exe"
            launcher.write_bytes(b"launcher")
            target.write_bytes(b"python")
            reply = json.dumps({"executable": str(target), "version": "3.12", "base_prefix": directory,
                                "implementation": "cpython"})
            with mock.patch.object(fast.shutil, "which", return_value=str(launcher)), \
                    mock.patch.object(fast.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, reply, "")) as run:
                identity = fast.command_identity(["py", "-3.12"])
            self.assertEqual(run.call_args.args[0][1:4], ["-3.12", "-I", "-S"])
            self.assertEqual(identity["python"]["executable"], str(target.resolve()))

    def test_unknown_or_failed_identity_is_not_a_reusable_interpreter(self):
        with mock.patch.object(fast.shutil, "which", return_value=None):
            self.assertIsNone(fast.command_identity(["missing-python"]))
        with tempfile.TemporaryDirectory(prefix="cosmos-failed-id-") as directory:
            target = Path(directory) / "python.exe"
            target.write_bytes(b"python")
            with mock.patch.object(fast.shutil, "which", return_value=str(target)), \
                    mock.patch.object(fast.subprocess, "run", side_effect=subprocess.TimeoutExpired("probe", 5)):
                self.assertIsNone(fast.command_identity([str(target)]))

    def test_effective_powershell_module_path_invalidates_same_command_and_profile(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-shell-id-") as directory:
            shell = Path(directory) / "powershell.exe"
            shell.write_bytes(b"same Windows PowerShell executable")
            desktop = hashlib.sha256(b"reviewed Desktop modules").hexdigest()
            core_first = hashlib.sha256(b"Core modules first;Desktop modules").hexdigest()
            replies = [subprocess.CompletedProcess([], 0, "5.1\n" + value + "\n", "")
                       for value in (desktop, desktop, core_first)]
            argv = [str(shell), "-NoProfile", "-File", "scripts/demo/m2_attach.ps1"]
            spec = step("demo:m2_attach", argv, cls="demo", always=True)
            with mock.patch.object(fast.shutil, "which", return_value=str(shell)), \
                    mock.patch.object(fast.subprocess, "run", side_effect=replies) as run:
                identities = [fast.command_identity(argv) for _ in replies]
            keys = [fast.fingerprint(spec, [("script.ps1", "same bytes")], [], "same profile",
                                     interpreter=identity) for identity in identities]
            self.assertEqual(keys[0], keys[1], "identical effective module paths retain reuse")
            self.assertNotEqual(keys[0], keys[2], "changed module resolution must execute the check again")
            self.assertEqual(identities[0]["psmodulepath_sha256"], desktop)
            probe = run.call_args.args[0][-1]
            self.assertIn("$env:PSModulePath", probe)
            self.assertNotIn("Get-FileHash", probe)
            self.assertNotIn("ConvertTo-Json", probe)
            self.assertNotIn("reviewed Desktop modules", json.dumps(identities))

    def test_incomplete_powershell_identity_disables_reuse(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-shell-invalid-id-") as directory:
            shell = Path(directory) / "pwsh.exe"
            shell.write_bytes(b"shell")
            for response in ("5.1\n", "5.1\nnot-a-hash\n", "5.1\n" + "a" * 64 + "\nnoise"):
                with self.subTest(response=response), \
                        mock.patch.object(fast.shutil, "which", return_value=str(shell)), \
                        mock.patch.object(fast.subprocess, "run",
                                          return_value=subprocess.CompletedProcess([], 0, response, "")):
                    self.assertIsNone(fast.command_identity([str(shell)]))


class CacheMissSafetyTests(unittest.TestCase):
    def run_with(self, identity, *, broken_fingerprint=False):
        with tempfile.TemporaryDirectory(prefix="cosmos-cache-miss-") as directory:
            root = Path(directory)
            specs = [step("one", ["python", "-c", "pass"]), step("two", ["python", "-c", "pass"])]
            profile = {"required": specs, "holdout": None, "real_projects": []}
            with mock.patch.dict(os.environ, isolated_gate_env(root / "gate")), \
                    mock.patch.object(fast, "tree_entries", return_value=[("tools/code.py", "blob")]), \
                    mock.patch.object(fast, "gate_hashes", return_value=[]), \
                    mock.patch.object(fast, "command_identity", return_value=identity) as identify, \
                    mock.patch.object(fast, "lookup", return_value=None) as lookup, \
                    mock.patch.object(fast, "remember"), \
                    mock.patch.object(gate.subprocess, "run", side_effect=lambda argv, **_k:
                                      subprocess.CompletedProcess(argv, 0, "head" if "rev-parse" in argv else "", "")), \
                    mock.patch.object(gate, "run_step", side_effect=lambda s, *_a, **_k:
                                      {"name": s["name"], "kind": "required", "status": "pass", "seconds": 1, "tail": "fresh"}) as run:
                if broken_fingerprint:
                    with mock.patch.object(fast, "fingerprint", side_effect=ValueError("bad metadata")):
                        results = gate.run_checks(profile, specs, root, time.time() + 30, root / "cache")
                else:
                    results = gate.run_checks(profile, specs, root, time.time() + 30, root / "cache")
                self.assertEqual([row["status"] for row in results if row["name"] in ("one", "two")], ["pass", "pass"])
                self.assertTrue(all(row["status"] == "pass" for row in results), results)
                self.assertEqual(run.call_count, 2, "metadata failure runs each required check; it never skips it")
                self.assertEqual(identify.call_count, 1, "one actual interpreter probe per round, not per check")
                return lookup.call_count

    def test_an_unknown_identity_disables_pass_reuse(self):
        self.assertEqual(self.run_with(None), 0)

    def test_fingerprint_construction_failure_runs_the_checks_fresh(self):
        self.assertEqual(self.run_with({"python": {"version": "3.12"}}, broken_fingerprint=True), 0)


class HeavyJobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-heavy-repo-tpl-")
        cls._tpl_repo = Path(cls._tpl_dir.name) / "repo"
        cls._tpl_repo.mkdir()
        git(cls._tpl_repo, "init", "-q")
        (cls._tpl_repo / "a.txt").write_text("a\n", encoding="utf-8")
        git(cls._tpl_repo, "add", "-A")
        git(cls._tpl_repo, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "seed")

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        # a self-check runs inside a heavy job and sets HEAVY_ENV for its children: these tests start from a machine with no
        # job holding the lock (the nested-job test sets HEAVY_ENV itself)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(fast.HEAVY_ENV, None)
        temp = Path(tempfile.mkdtemp(prefix="cosmos-heavy-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.home = temp / "home"
        self.flag = temp / "flag"

    def _repo(self):
        root = Path(tempfile.mkdtemp(prefix="cosmos-rerun-"))
        self.addCleanup(shutil.rmtree, root, True)
        dest = root / "repo"
        shutil.copytree(self._tpl_repo, dest)
        return dest

    def test_a_second_process_waits_for_the_machines_heavy_job(self):
        holder = ("import sys, time; from pathlib import Path; from tools import cosmos_gate_fast as f; "
                  "ctx = f.heavy_job('holder', Path(sys.argv[1])); ctx.__enter__(); print('held', flush=True); "
                  "time.sleep(1.0); ctx.__exit__(None, None, None)")
        child = subprocess.Popen([sys.executable, "-c", holder, str(self.home)], stdout=subprocess.PIPE, text=True,
                                 env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])})
        self.addCleanup(lambda: (child.wait(30), child.stdout.close()))
        self.assertEqual(child.stdout.readline().strip(), "held")
        with fast.heavy_job("second", self.home) as info:
            self.assertGreater(info["waited_s"], 0.3, "the second job waited for the first; it did not run alongside it")
        child.wait(timeout=30)

    def test_a_nested_job_does_not_take_the_lock_again(self):
        with mock.patch.dict(os.environ, {fast.HEAVY_ENV: "parent"}):
            with fast.heavy_job("child", self.home) as info:
                self.assertEqual(info["waited_s"], 0.0)

    def test_a_timed_out_check_is_not_re_run_and_its_timeout_stands(self):
        # wave 2A (F-018): the first run sleeps past its timeout and leaves a flag; a re-run would find the flag and pass, so
        # this test fails if the gate ever re-runs a timeout: the timeout must stand while the job holds the machine
        code = (f"import os, time; p = {str(self.flag)!r}\n"
                "if os.path.exists(p): raise SystemExit(0)\n"
                "open(p, 'w').close(); time.sleep(3)")
        steps = [{"name": "slow-once", "kind": "required", "class": "test", "argv": [sys.executable, "-c", code],
                  "timeout_s": 1}]
        root = self._repo()
        with mock.patch.dict(os.environ, {**isolated_gate_env(self.home), fast.HEAVY_ENV: "test"}):
            results = gate.run_checks({"required": steps, "holdout": None, "real_projects": []}, steps, root,
                                      time.time() + 300, root.parent / "cache-rerun.git")
        slow = next(r for r in results if r["name"] == "slow-once")
        self.assertEqual(slow["status"], "timeout", slow["tail"])
        self.assertFalse(slow["tail"].startswith("infrastructure"), slow["tail"])

    def test_without_the_machines_job_a_timeout_is_not_re_run(self):
        steps = [{"name": "slow", "kind": "required", "class": "test",
                  "argv": [sys.executable, "-c", "import time; time.sleep(3)"], "timeout_s": 1}]
        root = self._repo()
        env = {k: v for k, v in os.environ.items() if k != fast.HEAVY_ENV}
        env.update(isolated_gate_env(self.home))
        with mock.patch.dict(os.environ, env, clear=True):
            results = gate.run_checks({"required": steps, "holdout": None, "real_projects": []}, steps, root,
                                      time.time() + 300, root.parent / "cache-norerun.git")
        slow = next(r for r in results if r["name"] == "slow")
        self.assertEqual(slow["status"], "timeout")
        self.assertFalse(slow["tail"].startswith("infrastructure"))


class GateRunSectionReuseTests(unittest.TestCase):
    """X-124 (cards a71ecbc679d1 and e0b437459213, option A): demo:g_gate_run reuses unchanged sections only inside a
    real gate run bound to the gate's trust context, keeps local runs in a separate store (reuse-local), covers
    tools/cosmos.py and its transitive imports in each section's when_changed inputs, and reports fast.remember errors."""

    def test_section_reuse_is_bound_to_gate_trust_context_and_covers_cosmos_transitive_imports(self):
        from runtime.tests.test_cosmos_gate import ProfileTrustTests
        suite = ProfileTrustTests("test_gate_run_demo_reuses_unchanged_sections_and_keeps_2400s_timeout")
        suite.test_gate_run_demo_reuses_unchanged_sections_and_keeps_2400s_timeout()


class GateRunLessonReaderTests(unittest.TestCase):
    """X-131: demo:g_gate_run reads the lessons branch without assuming section_core ran in this process. Section reuse may
    skip core, so main has no memory file and the probe PR replaces the lessons branch with one that has no memory file."""

    def reader(self, origin: Path):
        """The demo's own gate_lessons(), extracted, with the demo's git helper bound to a scratch origin."""
        source = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "g_gate_run.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        section = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                       and node.name == "section_x008_and_lessons")
        helper = next(node for node in ast.walk(section) if isinstance(node, ast.FunctionDef)
                      and node.name == "gate_lessons")
        scope = {"json": json, "gate": gate, "ORIGIN": origin, "proc": subprocess,
                 "git": lambda args, cwd=None: subprocess.run(
                     ["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", *args], cwd=cwd,
                     capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL).stdout.strip()}
        exec(compile(ast.Module(body=[helper], type_ignores=[]), str(source), "exec"), scope)
        return scope["gate_lessons"]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-lesson-reader-tpl-")
        work = Path(cls._tpl_dir.name) / "work"
        work.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True, env=ENV)
        (work / "a.txt").write_text("a\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(work), "add", "."], check=True, env=ENV)
        subprocess.run(["git", "-C", str(work), "-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "seed"],
                       check=True, env=ENV)
        cls._tpl_origin = Path(cls._tpl_dir.name) / "origin.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(work), str(cls._tpl_origin)], check=True, env=ENV)

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def scratch_origin(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="cosmos-lesson-reader-")
        self.addCleanup(temp.cleanup)
        origin = Path(temp.name) / "origin.git"
        shutil.copytree(self._tpl_origin, origin)
        return origin

    def test_a_lessons_ref_without_a_memory_file_reads_as_no_lessons(self):
        origin = self.scratch_origin()
        gate.LESSON_BRANCH  # the demo's own constant
        subprocess.run(["git", "--git-dir", str(origin), "update-ref",
                        f"refs/heads/{gate.LESSON_BRANCH}", "refs/heads/main"], check=True, env=ENV)
        # the probe PR force-pushes the lessons branch from main: no cosmos-memory.jsonl on it
        self.assertEqual(self.reader(origin)(), [])

    def test_an_absent_lessons_ref_reads_as_no_lessons(self):
        self.assertEqual(self.reader(self.scratch_origin())(), [])

    def test_a_lessons_file_still_yields_its_lesson_rows(self):
        origin = self.scratch_origin()
        work = Path(origin).parent / "edit"
        subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, env=ENV)
        subprocess.run(["git", "-C", str(work), "checkout", "-qb", gate.LESSON_BRANCH], check=True, env=ENV)
        row = {"id": "m1", "kind": "lesson", "op": "add", "statement": "A labelled PR was refused: no capability claimed"}
        (work / "cosmos-memory.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(work), "add", "."], check=True, env=ENV)
        subprocess.run(["git", "-C", str(work), "commit", "--no-verify", "-qm", "lesson"], check=True, env=ENV)
        subprocess.run(["git", "-C", str(work), "push", "-q", "origin", gate.LESSON_BRANCH], check=True, env=ENV)
        self.assertEqual([r["id"] for r in self.reader(origin)()], ["m1"])


class StateWriteTests(LocalGate):
    """X-013 / H-20: the gate's state is written under a lock, so a re-queue or another process's verdict is never lost, and a
    reader never sees half a file. Real processes, a real temporary gate home."""

    def test_concurrent_processes_never_lose_an_update(self):
        code = ("import sys\nfrom tools import cosmos_gate as gate\n"
                "for i in range(25):\n"
                "    gate.state_update(lambda state, i=i: state.__setitem__(f'worker{sys.argv[1]}-{i}', {'sha': str(i)}))\n")
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
        children = [subprocess.Popen([sys.executable, "-c", code, str(n)], env=env, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True) for n in range(4)]
        for child in children:
            output = child.communicate(timeout=240)[0]
            self.assertEqual(child.returncode, 0, output)
        self.assertEqual(len(self.state()), 100, "4 processes wrote 25 verdicts each: none was overwritten")

    def test_a_reader_never_sees_half_a_state_file(self):
        stop = threading.Event()
        failures = []

        def writer():
            number = 0
            while not stop.is_set():
                number += 1
                gate.state_update(lambda state, n=number: state.__setitem__("k", {"sha": "x" * 4000, "n": n}))

        thread = threading.Thread(target=writer)
        thread.start()
        try:
            for _ in range(150):
                try:
                    gate.state_load()
                except Exception as exc:  # a reader must not fail: not a half-written file, not a Windows sharing violation
                    failures.append(f"{type(exc).__name__}: {exc}")
        finally:
            stop.set()
            thread.join(timeout=30)
        self.assertEqual(failures, [])

    def test_a_second_writer_waits_for_the_lock_instead_of_overwriting(self):
        with fast.exclusive_file(self.gate_home / "state.lock"):
            started = time.time()
            with self.assertRaises(TimeoutError):
                with fast.exclusive_file(self.gate_home / "state.lock", wait_s=0.3):
                    pass
            self.assertGreaterEqual(time.time() - started, 0.25, "the second writer waited, it did not go ahead")


class RequeueTests(LocalGate):
    """H-20: a gate round re-judges a re-queued PR by itself; nobody edits state.json by hand."""

    def requeue_cli(self, number):
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}
        done = subprocess.run([sys.executable, "-m", "tools.cosmos_gate", "requeue", str(number), "--forge", "local",
                               "--origin", str(self.origin), "--records", str(self.records)],
                              cwd=str(Path(__file__).resolve().parents[2]), env=env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout.strip().splitlines()[-1])

    def test_a_requeued_pr_is_judged_again_by_the_next_round(self):
        self.open_pr(20, "feature/requeue", {TRUST_FILE: "X = 1\n"})
        self.assertFalse(self.round()[20].get("skipped"))
        self.assertTrue(self.round()[20].get("skipped"), "judged once: skipped")
        removed = self.requeue_cli(20)["requeued"]["removed"]
        self.assertEqual(removed, [f"{self.forge.repo()}#20"])
        self.assertFalse(self.round()[20].get("skipped"), "re-queued: the next round judges the same head again")

    def test_a_requeue_keeps_the_verdicts_of_other_prs(self):
        self.open_pr(21, "feature/one", {TRUST_FILE: "X = 1\n"})
        self.open_pr(22, "feature/two", {"tools/cosmos_gate_other.py": "Y = 1\n"})
        self.round()
        gate.state_requeue(self.forge.repo(), 21)
        self.assertEqual(sorted(self.state()), [f"{self.forge.repo()}#22"])

    def test_a_requeue_refuses_while_a_round_holds_the_heavy_lock(self):
        """X-169: state.json is watched by home-write-guard, so a requeue must never write it mid-round. The requeue
        takes the machine's heavy lock without waiting and refuses with a clear error instead of racing the round."""
        repo = self.forge.repo()
        gate.state_update(lambda s: s.update({f"{repo}#28": {"sha": "aaa", "verdict": "success"},
                                              f"draft:{repo}#28": {"sha": "aaa", "verdict": "success"}}))
        before = self.state()
        holder = ("import sys, time; from pathlib import Path; from tools import cosmos_gate_fast as f; "
                  "ctx = f.heavy_job('round', Path(sys.argv[1])); ctx.__enter__(); print('held', flush=True); "
                  "time.sleep(2.0); ctx.__exit__(None, None, None)")
        # X-169: strip COSMOS_GATE_HEAVY from the holder. When the gate runs this suite inside its own heavy job that
        # variable is set, and heavy_job's child pass-through would make the holder skip taking the lock it must hold.
        holder_env = {key: value for key, value in os.environ.items() if key != fast.HEAVY_ENV}
        holder_env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        child = subprocess.Popen([sys.executable, "-c", holder, str(self.gate_home)], stdout=subprocess.PIPE, text=True,
                                 env=holder_env)
        self.addCleanup(lambda: (child.wait(30), child.stdout.close()))
        self.assertEqual(child.stdout.readline().strip(), "held")
        with mock.patch.dict(os.environ):
            os.environ.pop(fast.HEAVY_ENV, None)  # the requeue runs outside any heavy job: it must take the lock itself
            with self.assertRaises(RuntimeError) as caught:
                gate.state_requeue(repo, 28)
        self.assertIn("heavy job", str(caught.exception).lower())
        self.assertEqual(self.state(), before, "a refused requeue left state.json untouched")
        child.wait(timeout=30)
        self.assertEqual(gate.state_requeue(repo, 28), [f"{repo}#28", f"draft:{repo}#28"])

    def test_requeue_clears_both_full_and_draft_records_together(self):
        repo = self.forge.repo()
        gate.state_update(lambda s: s.update({
            f"{repo}#26": {"sha": "aaa", "verdict": "failure"},
            f"draft:{repo}#26": {"sha": "aaa", "verdict": "success"},
            f"{repo}#27": {"sha": "bbb", "verdict": "success"},
        }))
        removed = gate.state_requeue(repo, 26)
        self.assertEqual(removed, [f"{repo}#26", f"draft:{repo}#26"])
        self.assertEqual(sorted(self.state()), [f"{repo}#27"])

    def test_one_prs_error_does_not_stop_the_others_and_is_retried_by_itself(self):
        self.open_pr(23, "feature/bad", {TRUST_FILE: "X = 1\n"})
        self.open_pr(24, "feature/good", {"tools/cosmos_gate_other.py": "Y = 1\n"})
        real = self.forge.fetch

        def fetch(pr, cache):
            if pr["number"] == 23:
                raise RuntimeError("git fetch failed: ! [rejected] (non-fast-forward)")
            return real(pr, cache)
        with mock.patch.object(self.forge, "fetch", fetch):
            first = self.round()
        self.assertIn("non-fast-forward", first[23]["error"])
        self.assertIn("verdict", first[24], "the other PR was judged in the same round")
        self.assertNotIn(f"{self.forge.repo()}#23", self.state(), "an error records no verdict")
        self.assertFalse(self.round()[23].get("skipped"), "no hand re-queue: the next round judges it")

    def test_a_pr_judged_good_but_not_merged_because_it_changed_is_judged_again(self):
        self.open_pr(25, "feature/changed", {TRUST_FILE: "X = 1\n"})
        pr = self.forge.open_prs()[0]
        sha = self.forge.head_sha(pr)
        good = {"schema": gate.SCHEMA_RESULT, "pr": 25, "title": "t", "sha": sha, "changed": [TRUST_FILE], "refused": False,
                "approved": False, "approval": {}, "owned": None, "dry_run": False, "verdict": gate.SUCCESS, "reasons": [],
                "checks": [], "minutes": 0.0, "ledger": {}, "override": {},
                "profile": {"sha256": "p", "approved": True, "problems": []}}
        cache = self.temp / "cache.git"
        with mock.patch.object(gate, "evaluate", return_value=dict(good)) as judged, \
                mock.patch.object(gate.union, "trial_merge", return_value={"state": "clean"}), \
                mock.patch.object(gate, "changed_during_judging", return_value="its claim (body) changed"):
            result = gate.process_pr(self.forge, self.profile, pr, 60, cache)
            self.assertIn("not merged", result["not_merged"])
            self.assertNotIn(f"{self.forge.repo()}#25", self.state(), "not merged: no verdict recorded, so it is not stuck")
            gate.process_pr(self.forge, self.profile, pr, 60, cache)
            self.assertEqual(judged.call_count, 2, "the next round judged the same head again")


class OwnerRequeueTests(unittest.TestCase):
    """X-013: the owner's recovery (tools/owner_requeue.py) refuses to run without the gate's locks, and a failed write
    or a failed validation leaves the gate's state untouched. A throwaway gate home only."""

    REPO = requeue.REPO

    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(fast.HEAVY_ENV, None)
        temp = Path(tempfile.mkdtemp(prefix="cosmos-requeue-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.home = temp / "home"
        self.home.mkdir()
        self.path = self.home / "state.json"
        self.original = json.dumps({f"{self.REPO}#390": {"sha": "390aaa", "verdict": "failure"},
                                    f"{self.REPO}#392": {"sha": "392aaa", "verdict": "failure"},
                                    f"{self.REPO}#394": {"sha": "394aaa", "verdict": "failure"},
                                    f"{self.REPO}#395": {"sha": "395aaa", "verdict": "failure"},
                                    f"draft:{self.REPO}#398": {"sha": "d398", "verdict": "success"}}, indent=1)
        self.path.write_text(self.original, encoding="utf-8")

    def state_text(self):
        return self.path.read_text(encoding="utf-8")

    def temporary_files(self):
        return list(self.home.glob(f"{requeue.STATE_FILE}.*.tmp"))

    def test_a_heavy_job_refuses_the_recovery(self):
        with mock.patch.dict(os.environ, {fast.HEAVY_ENV: "gate service round"}):
            with self.assertRaises(requeue.Refusal) as refusal:
                requeue.requeue(self.home, self.REPO, [392], wait_s=1.0, persistent="")
        self.assertIn("heavy-job lock", str(refusal.exception))
        self.assertEqual(self.state_text(), self.original, "a refused recovery does not touch the state")

    def test_a_busy_machine_refuses_the_recovery(self):
        with fast.exclusive_file(self.home / requeue.HEAVY_LOCK):
            with self.assertRaises(requeue.Refusal) as refusal:
                requeue.requeue(self.home, self.REPO, [392], wait_s=0.5, persistent="")
        self.assertIn("busy", str(refusal.exception))
        self.assertEqual(self.state_text(), self.original, "a refused recovery does not touch the state")

    def test_a_failed_temporary_write_leaves_the_state_untouched(self):
        def failing_write(_path, _payload):
            raise OSError("the temporary file could not be written")
        with self.assertRaises(OSError):
            requeue.requeue(self.home, self.REPO, [392], wait_s=1.0, write=failing_write, persistent="")
        self.assertEqual(self.state_text(), self.original, "a failed write leaves the original state")
        self.assertEqual(self.temporary_files(), [], "a failed write leaves no temporary file behind")

    def test_a_failed_validation_leaves_the_state_untouched(self):
        def invalid_write(target, _payload):
            target.write_text("{ this is not the state", encoding="utf-8")
        with self.assertRaises(ValueError):
            requeue.requeue(self.home, self.REPO, [392], wait_s=1.0, write=invalid_write, persistent="")
        self.assertEqual(self.state_text(), self.original, "a failed validation leaves the original state")
        self.assertEqual(self.temporary_files(), [], "a failed validation leaves no temporary file behind")

    def test_three_records_are_requeued_and_the_others_are_kept(self):
        report = requeue.requeue(self.home, self.REPO, [392, 394, 395], wait_s=1.0, persistent="")
        self.assertEqual(report["requeued"]["removed"], [f"{self.REPO}#392", f"{self.REPO}#394", f"{self.REPO}#395"])
        after = json.loads(self.state_text())
        self.assertEqual(sorted(after), [f"{self.REPO}#390", f"draft:{self.REPO}#398"], "the other records are kept")
        backup = Path(report["backup"])
        self.assertTrue(backup.is_file(), "the state the recovery replaced is kept as a backup")
        self.assertEqual(backup.read_text(encoding="utf-8"), self.original)

    def test_a_fourth_record_is_refused(self):
        with self.assertRaises(requeue.Refusal) as refusal:
            requeue.requeue(self.home, self.REPO, [392, 394, 395, 397], wait_s=1.0, persistent="")
        self.assertIn("at most", str(refusal.exception))
        self.assertEqual(self.state_text(), self.original, "a refused recovery does not touch the state")

    def test_the_gate_home_is_confirmed_against_the_installed_service(self):
        other = self.home.parent / "other-home"
        other.mkdir()
        with self.assertRaises(requeue.Refusal) as refusal:
            requeue.requeue(self.home, self.REPO, [392], wait_s=1.0, persistent=str(other))
        self.assertIn("installed service", str(refusal.exception))
        self.assertEqual(self.state_text(), self.original, "a refused recovery does not touch the state")


class ForcedFetchTests(LocalGate):
    """X-013: a force-pushed or rebased PR is fetched, and git's real reason is kept when a fetch fails."""

    def ref(self, name, sha):
        run_git(self.origin, "update-ref", name, sha)

    def test_the_forced_refspec_fetches_a_rewritten_pr_and_the_plain_one_is_rejected(self):
        first = self.commit_to("feature/a", {"README.md": "first\n"})
        self.ref("refs/pull/7/head", first)
        cache = self.temp / "cache"
        run_git(self.temp, "init", "-q", "--bare", str(cache))
        gate._git(gate.pr_fetch_args(7, str(self.origin)), cwd=cache)
        self.assertEqual(gate._git(["rev-parse", "refs/gate/pr-7"], cwd=cache), first)
        rewritten = self.commit_to("feature/b", {"README.md": "rewritten, not a descendant of the first\n"})
        self.ref("refs/pull/7/head", rewritten)  # the PR was force-pushed: the new head does not contain the old one
        with self.assertRaises(RuntimeError) as plain:
            gate._git(["fetch", str(self.origin), "pull/7/head:refs/gate/pr-7"], cwd=cache)
        self.assertIn("non-fast-forward", str(plain.exception), "git's real reason is reported, not only a helper's noise")
        gate._git(gate.pr_fetch_args(7, str(self.origin)), cwd=cache)
        self.assertEqual(gate._git(["rev-parse", "refs/gate/pr-7"], cwd=cache), rewritten)


class Wave2GateSpeedupTests(unittest.TestCase):
    """F-015 Wave 2 (First PR): zero-weakening speedups for holdout candidate template caching and retrieval
    index SQLite postings batching."""

    def test_holdout_main_shares_one_validated_template_with_per_case_isolation(self):
        import contextlib
        import io
        from tools import cosmos_gate_holdout as holdout

        with tempfile.TemporaryDirectory(prefix="cosmos-wave2-holdout-") as td:
            root = Path(td)
            cand = root / "cand"
            (cand / "tools").mkdir(parents=True)
            (cand / "tools" / "sentinel.txt").write_text("original", encoding="utf-8")
            proj = root / "proj"
            (proj / ".cosmos").mkdir(parents=True)
            (proj / "README.md").write_text("# proj\n", encoding="utf-8")
            (proj / "cosmos.environment.json").write_text(
                json.dumps({"environment_id": "cosmos:env:test", "environment_kind": "developer"}),
                encoding="utf-8",
            )
            (proj / ".cosmos" / "graph.json").write_text("[]", encoding="utf-8")
            run_git(root, "init", "-q", "-b", "main", str(proj))
            run_git(proj, "add", ".")
            run_git(proj, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "seed")

            cases_file = root / "cases.json"
            cases_file.write_text(json.dumps({
                "candidate_root": str(cand),
                "cases": [
                    {"id": "c1", "kind": "binding", "project": str(proj), "task": "first", "expect": ["ok"]},
                    {"id": "c2", "kind": "binding", "project": str(proj), "task": "second", "expect": ["ok"]},
                ],
            }), encoding="utf-8")

            seen = []
            copy_calls = 0
            orig_copy = holdout.copy_candidate

            def spy_copy(r, d):
                nonlocal copy_calls
                copy_calls += 1
                return orig_copy(r, d)

            def fake_bind(candidate, project_copy, task, python, workspace, timeout, *, protected_root=None, dependency_dirs=None):
                sentinel = candidate / "tools" / "sentinel.txt"
                seen.append((os.path.normpath(str(candidate)), sentinel.read_text(encoding="utf-8")))
                sentinel.write_text(f"mutated-by-{task}", encoding="utf-8")
                return {"items": [{"ref": "r1", "statement": "ok", "source": "a"}]}

            out = io.StringIO()
            with mock.patch.object(holdout, "copy_candidate", side_effect=spy_copy), \
                 mock.patch.object(holdout, "bind_worker", return_value=(fake_bind, "")), \
                 mock.patch.object(holdout, "child_limits", return_value=(10.0, root, [])), \
                 mock.patch.object(holdout, "child_python", return_value=sys.executable), \
                 contextlib.redirect_stdout(out):
                rc = holdout.main(["holdout", str(cases_file)])
            self.assertEqual(rc, 0)
            self.assertEqual(copy_calls, 1, "validated candidate template should be copied once per run")
            self.assertEqual(len(seen), 2)
            self.assertNotEqual(seen[0][0], seen[1][0], "each case must receive an isolated candidate directory")
            self.assertEqual([b for _, b in seen], ["original", "original"])
            summary = json.loads(out.getvalue().strip().splitlines()[-1])
            self.assertEqual((summary["ran"], summary["passed"], summary["failed"]), (2, 2, 0))

            # Refused candidate fails every case without launching a worker.
            out_fail = io.StringIO()
            with mock.patch.object(holdout, "copy_candidate", return_value=(None, "link refused before copying")), \
                 mock.patch.object(holdout, "bind_worker", return_value=(fake_bind, "")), \
                 mock.patch.object(holdout, "child_limits", return_value=(10.0, root, [])), \
                 mock.patch.object(holdout, "child_python", return_value=sys.executable), \
                 contextlib.redirect_stdout(out_fail):
                rc_fail = holdout.main(["holdout", str(cases_file)])
            self.assertEqual(rc_fail, 1)
            fail_summary = json.loads(out_fail.getvalue().strip().splitlines()[-1])
            self.assertEqual((fail_summary["ran"], fail_summary["passed"], fail_summary["failed"]), (2, 0, 2))

    def test_retrieval_build_index_batches_postings_and_preserves_delete_journal(self):
        import sqlite3
        from tools.cosmos_retrieval import index as rindex

        with tempfile.TemporaryDirectory(prefix="cosmos-wave2-ret-") as td:
            root = Path(td)
            run_git(root, "init", "-q", "-b", "main", str(root))
            for i in range(12):
                tokens = " ".join(f"tok_{i}_{j}" for j in range(250))
                (root / f"f{i}.py").write_text(f"def fn_{i}():\n    return '{tokens}'\n", encoding="utf-8")
            run_git(root, "add", ".")
            run_git(root, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "seed retrieval")
            built = rindex.build_index(root, full=True)
            self.assertGreaterEqual(built["indexed_files"], 12)
            hits = rindex.search(root, "tok_7_123")
            self.assertTrue(any(h["path"] == "f7.py" for h in hits["results"]), hits)
            db_path = rindex.index_path_for(root)
            conn = sqlite3.connect(str(db_path))
            try:
                journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                postings_count = conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(str(journal_mode).lower(), "delete")
            self.assertGreater(postings_count, 2000)


class Phase1SchedulingAndPrewarmTests(unittest.TestCase):
    """F-015 Phase 1 fixes: exact cold-cache LPT priors, non-blocking prewarm scheduling, dynamic pyproject deps,
    and selective packaging staging."""

    def test_default_durations_use_exact_profile_step_names(self):
        tasks = [
            ("compile", lambda: None),
            ("test:test_cosmos_no_raw_process_start", lambda: None),
            ("test:test_cosmos_gate", lambda: None),
            ("test:test_cosmos_gate_fast", lambda: None),
            ("demo:w_watchdog -NoModel", lambda: None),
            ("demo:m2_attach", lambda: None),
            ("demo:next", lambda: None),
            ("demo:g_gate_run", lambda: None),
            ("real-projects", lambda: None),
            ("holdout", lambda: None),
        ]
        names = [name for name, _ in fast.schedule_tasks(tasks, known={})]
        tail_cutoff = min(names.index("test:test_cosmos_no_raw_process_start"), names.index("compile"))
        for heavy in (
            "demo:g_gate_run",
            "test:test_cosmos_gate_fast",
            "test:test_cosmos_gate",
            "demo:next",
            "holdout",
            "real-projects",
            "demo:m2_attach",
            "demo:w_watchdog -NoModel",
        ):
            self.assertLess(names.index(heavy), tail_cutoff, f"{heavy} should outrank short/default steps: {names}")

    def test_non_demo_checks_start_at_t0_while_prewarm_runs(self):
        wt = Worktree(self)
        (wt.root / "scripts" / "demo").mkdir(parents=True, exist_ok=True)
        (wt.root / "tools").mkdir(parents=True, exist_ok=True)
        (wt.root / "scripts" / "demo" / "demo_common.ps1").write_text("# common\n", encoding="utf-8")
        (wt.root / "install.ps1").write_text("# install\n", encoding="utf-8")
        wt.edit("tools/x.py", "X = 1\n")

        non_demo_started = threading.Event()
        prewarm_finished = threading.Event()
        events: list[str] = []

        def fake_prewarm(worktree, demo_env, workspace, timeout_s=900.0):
            events.append("prewarm_start")
            self.assertTrue(non_demo_started.wait(timeout=5.0), "non-demo check stayed blocked waiting for prewarm")
            prewarm_finished.set()
            events.append("prewarm_end")
            return {"status": "pass", "seconds": 0.1, "tail": "prewarmed"}

        def fake_run_step(s, cwd, timeout_s, workspace=None, env=None):
            if fast.demo_install(s):
                self.assertTrue(prewarm_finished.is_set(), f"{s['name']} ran before prewarm finished")
                events.append(f"step:{s['name']}")
            else:
                events.append(f"step:{s['name']}")
                non_demo_started.set()
            return {"name": s["name"], "kind": s["kind"], "status": "pass", "seconds": 0.01, "tail": "ok"}

        steps = [
            step("test:test_cosmos_no_raw_process_start", [sys.executable, "-c", "pass"], always=True),
            step("demo:m2_attach", ["powershell.exe", "-File", "scripts/demo/m2_attach.ps1"], cls="demo", always=True),
            step("demo:w_watchdog -NoModel", ["powershell.exe", "-File", "scripts/demo/w_watchdog.ps1", "-NoModel"],
                 cls="demo", always=True),
        ]
        profile = {"required": steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        with mock.patch.dict(os.environ, isolated_gate_env(wt.gate_home)), \
                mock.patch.object(fast, "prewarm_demo_venv", side_effect=fake_prewarm), \
                mock.patch.object(gate, "run_step", side_effect=fake_run_step), \
                mock.patch.object(fast, "command_identity", return_value={"python": {"executable": "python312",
                                                                                      "base_prefix": str(wt.root)}}):
            results = gate.run_checks(profile, steps, wt.root, time.time() + 30, wt.cache)
        by_name = {r["name"]: r for r in results}
        self.assertEqual(by_name["test:test_cosmos_no_raw_process_start"]["status"], "pass")
        self.assertEqual(by_name["demo:m2_attach"]["status"], "pass")
        self.assertEqual(by_name["demo:w_watchdog -NoModel"]["status"], "pass")
        self.assertLess(events.index("step:test:test_cosmos_no_raw_process_start"), events.index("prewarm_end"))
        self.assertGreater(events.index("step:demo:m2_attach"), events.index("prewarm_end"))
        self.assertGreater(events.index("step:demo:w_watchdog -NoModel"), events.index("prewarm_end"))

    def test_latency_sensitive_checks_run_in_quiet_tail_after_pool_not_exclusive(self):
        wt = Worktree(self)
        (wt.root / "tools").mkdir(parents=True, exist_ok=True)
        wt.edit("tools/x.py", "X = 1\n")
        events: list[str] = []
        pool_finished = threading.Event()

        def fake_run_step(s, cwd, timeout_s, workspace=None, env=None):
            if s["name"] in ("test:worker_a", "test:worker_b"):
                events.append(f"pool:{s['name']}")
                if "pool:test:worker_a" in events and "pool:test:worker_b" in events:
                    pool_finished.set()
            elif s["name"] in ("demo:wave2a_wrong_direction", "demo:w_watchdog -NoModel"):
                self.assertTrue(pool_finished.is_set(), f"{s['name']} started before pool finished: {events}")
                events.append(f"tail:{s['name']}")
            else:
                events.append(f"last:{s['name']}")
            return {"name": s["name"], "kind": s["kind"], "status": "pass", "seconds": 0.01, "tail": "ok"}

        steps = [
            step("demo:wave2a_wrong_direction", [sys.executable, "scripts/demo/wave2a_wrong_direction.py"],
                 cls="demo", always=True),
            step("demo:w_watchdog -NoModel", ["powershell.exe", "-File", "scripts/demo/w_watchdog.ps1", "-NoModel"],
                 cls="demo", always=True),
            step("test:worker_a", [sys.executable, "-c", "pass"], always=True),
            step("test:worker_b", [sys.executable, "-c", "pass"], always=True),
            step("popup-check", [sys.executable, "-c", "pass"], cls="popup", always=True),
        ]
        self.assertFalse(fast.exclusive(steps[0]))
        self.assertFalse(fast.exclusive(steps[1]))
        self.assertTrue(gate._is_latency_sensitive_step(steps[0]))
        self.assertTrue(gate._is_latency_sensitive_step(steps[1]))
        self.assertFalse(gate._is_latency_sensitive_step(steps[2]))

        sample_zero = {"outside_pct": 0.0, "top": [], "cores": 4, "window_s": 0.5}
        wait_stub = {"quiet": True, "waited_s": 0.0, "samples": 1, "last": sample_zero,
                     "peak": sample_zero, "quiet_pct": 15.0}
        profile = {"required": steps, "holdout": None, "real_projects": [], "budget_seconds": 600}
        with mock.patch.dict(os.environ, isolated_gate_env(wt.gate_home)), \
                mock.patch.object(gate, "run_step", side_effect=fake_run_step), \
                mock.patch.object(gate.load, "wait_for_quiet", return_value=wait_stub) as mock_wait:
            results = gate.run_checks(profile, steps, wt.root, time.time() + 30, wt.cache)
        self.assertEqual(mock_wait.call_count, 2)
        self.assertEqual([r["status"] for r in results if r["name"] != "repo-write-guard" and r["name"] != "home-write-guard"],
                         ["pass"] * 5)
        self.assertEqual(events[-1], "last:popup-check")
        self.assertLess(max(events.index("pool:test:worker_a"), events.index("pool:test:worker_b")),
                        min(events.index("tail:demo:wave2a_wrong_direction"), events.index("tail:demo:w_watchdog -NoModel")))

    def test_pyproject_base_requirements_and_selective_staging_and_prune(self):
        wt = Worktree(self)
        (wt.root / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools>=61.0"]\n\n'
            '[project]\nname = "cosmos-platform"\ndependencies = ["customdep>=1.2", "tomli>=2.0.0; python_version<\\"3.11\\""]\n',
            encoding="utf-8",
        )
        wt.edit("pyproject.toml", (wt.root / "pyproject.toml").read_text(encoding="utf-8"))
        wt.edit("README.md", "# test\n")
        wt.edit("install.ps1", "# inst\n")
        for folder in ("tools", "runtime", "fixtures"):
            (wt.root / folder).mkdir(parents=True, exist_ok=True)
        wt.edit("tools/mod.py", "OK = True\n")
        wt.edit("runtime/core.py", "CORE = True\n")
        wt.edit("docs/big.md", "docs\n")
        wt.edit("fixtures/data.json", "{}\n")
        (wt.root / ".cosmos").mkdir(exist_ok=True)
        (wt.root / ".cosmos" / "cache.db").write_text("untracked", encoding="utf-8")

        reqs = fast._pyproject_base_requirements(wt.root / "pyproject.toml")
        self.assertEqual(reqs, ["setuptools>=61.0", "customdep>=1.2", 'tomli>=2.0.0; python_version<"3.11"'])

        staged = wt.root.parent / "staged"
        count = fast._stage_packaging_tree(wt.root, staged)
        self.assertGreaterEqual(count, 5)
        self.assertTrue((staged / "tools" / "mod.py").is_file())
        self.assertTrue((staged / "runtime" / "core.py").is_file())
        self.assertFalse((staged / "docs").exists())
        self.assertFalse((staged / "fixtures").exists())
        self.assertFalse((staged / ".cosmos").exists())

        cache = wt.root.parent / "demo-cache"
        base = cache / "basekey"
        base.mkdir(parents=True)
        (base / "base-ready.json").write_text("{}", encoding="utf-8")
        os.utime(base, (1000, 1000))
        for idx in range(5):
            pr = cache / f"pr{idx}"
            pr.mkdir()
            (pr / "installed.json").write_text("{}", encoding="utf-8")
            os.utime(pr, (2000 + idx * 10, 2000 + idx * 10))
        fast._prune_pr_cache(cache, keep=3, base_key="basekey")
        remaining = {p.name for p in cache.iterdir()}
        self.assertEqual(remaining, {"basekey", "pr2", "pr3", "pr4"})


class Phase1PreflightTests(unittest.TestCase):
    """F-015 Phase 1 preflight preserves all pure metadata/governance failures without running checks."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-p1-preflight-tpl-")
        root = Path(cls._tpl_dir.name)
        cls._tpl_origin = root / "origin.git"
        dev = root / "dev"
        git(root, "init", "-q", "--bare", "-b", "main", str(cls._tpl_origin))
        git(root, "clone", "-q", str(cls._tpl_origin), str(dev))
        git(dev, "checkout", "-q", "-B", "main")
        (dev / "docs" / "plans").mkdir(parents=True)
        (dev / "src").mkdir(parents=True)
        (dev / "docs" / "backlog.json").write_text(
            json.dumps({"items": [{"id": "F-1", "kind": "feature", "status": "open", "proof": "compile"}]}),
            encoding="utf-8",
        )
        (dev / "docs" / "handover.json").write_text(
            json.dumps({"duties": [{"id": "H-01", "duty": "d", "held_by": "a", "taken_over_by": "c",
                                    "backlog": "F-1", "status": "held"}]}),
            encoding="utf-8",
        )
        (dev / "docs" / "plans" / "2026-10-10-PRODUCT-FIRST-PLAN.md").write_text("# plan\n", encoding="utf-8")
        (dev / "src" / "app.py").write_text("X = 1\n", encoding="utf-8")
        git(dev, "add", "-A")
        git(dev, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "base")
        git(dev, "push", "-q", "-u", "origin", "main")
        git(dev, "remote", "set-url", "origin", "__ORIGIN_PLACEHOLDER__")
        cls._tpl_dev = dev

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def _setup_repo(self):
        temporary = tempfile.TemporaryDirectory(prefix="cosmos-phase1-preflight-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        origin = root / "origin.git"
        dev = root / "dev"
        shutil.copytree(self._tpl_origin, origin)
        shutil.copytree(self._tpl_dev, dev)
        git(dev, "remote", "set-url", "origin", str(origin))

        gate_home = root / "gate-home"
        records = root / "records.json"
        cache = root / "cache"
        records.write_text(
            json.dumps({"owner": "owner-user", "prs": [], "statuses": {}, "comments": [], "merged": []}),
            encoding="utf-8",
        )
        forge = gate.LocalForge(origin, records)
        profile = {"strict": False, "advisory": [], "holdout": None, "real_projects": [], "budget_seconds": 600,
                   "required": [{"name": "compile", "class": "compile", "always": True,
                                 "argv": [sys.executable, "-c", "pass"]},
                                {"name": "test:unit", "class": "test", "always": True,
                                 "argv": [sys.executable, "-c", "pass"]}]}
        env = {**isolated_gate_env(gate_home, events=root / "events.jsonl"),
               "COSMOS_VAULT_HOME": "", "COSMOS_VAULT_REQUIRED_PROTOCOL": "", "COSMOS_VAULT_INSTALL": "",
               "COSMOS_VAULT_PROTECTED_ROOT": "", "COSMOS_VAULT_ACCEPTED_HOME": "",
               "COSMOS_VAULT_SERVICE_SID": "", "COSMOS_VAULT_DEPENDENCIES": ""}
        return origin, dev, forge, profile, cache, records, env

    def test_deleting_handover_ledger_fails_fast_with_scope_and_ledger_results(self):
        origin, dev, forge, profile, cache, records, env = self._setup_repo()
        git(dev, "checkout", "-q", "-B", "pr/delete-ledger", "main")
        git(dev, "rm", "-q", "docs/handover.json")
        git(dev, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "delete handover ledger")
        git(dev, "push", "-q", "origin", "pr/delete-ledger")
        pr = {"number": 29, "title": "delete ledger", "state": "open", "author": "owner-user",
              "head_ref": "pr/delete-ledger", "base_ref": "main",
              "head_repo": str(origin), "base_repo": str(origin),
              "body": "Backlog: F-1\nNow possible: test.\nProof: compile\nCode-features: docs/handover.json"}
        data = json.loads(records.read_text(encoding="utf-8"))
        data["prs"].append(pr)
        records.write_text(json.dumps(data), encoding="utf-8")

        with mock.patch.dict(os.environ, env), \
                mock.patch.object(gate, "run_checks", side_effect=AssertionError("preflight should skip run_checks")):
            gate.approve_profile(str(origin), gate.profile_hash(profile), "owner-user", content=profile)
            started = time.perf_counter()
            result = gate.evaluate(forge, profile, pr, 600.0, cache)
            elapsed = time.perf_counter() - started

        self.assertEqual(result["verdict"], gate.FAILURE)
        self.assertLess(elapsed, 5.0)
        by_name = {c["name"]: c for c in result["checks"]}
        self.assertIn("gate:scope", by_name)
        self.assertEqual(by_name["gate:scope"]["status"], "fail")
        self.assertIn("gate:handover-ledger", by_name)
        self.assertEqual(by_name["gate:handover-ledger"]["status"], "fail")
        self.assertIn("may not be removed", by_name["gate:handover-ledger"]["tail"])

    def test_undeclared_file_in_pr_body_fails_fast_in_preflight_under_5s(self):
        origin, dev, forge, profile, cache, records, env = self._setup_repo()
        git(dev, "checkout", "-q", "-B", "pr/undeclared", "main")
        (dev / "src" / "app.py").write_text("X = 2\n", encoding="utf-8")
        git(dev, "add", "src/app.py")
        git(dev, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-q", "-m", "edit without category")
        git(dev, "push", "-q", "origin", "pr/undeclared")
        pr = {"number": 30, "title": "missing category", "state": "open", "author": "owner-user",
              "head_ref": "pr/undeclared", "base_ref": "main",
              "head_repo": str(origin), "base_repo": str(origin),
              "body": "Backlog: F-1\nNow possible: test.\nProof: compile"}
        data = json.loads(records.read_text(encoding="utf-8"))
        data["prs"].append(pr)
        records.write_text(json.dumps(data), encoding="utf-8")

        with mock.patch.dict(os.environ, env), \
                mock.patch.object(gate, "run_checks", side_effect=AssertionError("preflight should skip run_checks")):
            gate.approve_profile(str(origin), gate.profile_hash(profile), "owner-user", content=profile)
            started = time.perf_counter()
            result = gate.evaluate(forge, profile, pr, 600.0, cache)
            elapsed = time.perf_counter() - started

        self.assertEqual(result["verdict"], gate.FAILURE)
        self.assertLess(elapsed, 5.0)
        self.assertIn("gate:categories", (result.get("preflight") or {}).get("failed", []))


class Phase2HoldoutCacheTests(unittest.TestCase):
    """F-015 Phase 2: fail-closed reuse caching for holdout/real-projects, single-case copy, and optional skip."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._tpl_dir = tempfile.TemporaryDirectory(prefix="cosmos-p2-hc-tpl-")
        root = Path(cls._tpl_dir.name)
        cls._tpl_wt = root / "wt"
        (cls._tpl_wt / "tools").mkdir(parents=True)
        (cls._tpl_wt / "tools" / "__init__.py").write_text("", encoding="utf-8")
        (cls._tpl_wt / "tools" / "cosmos_bind.py").write_text(
            "import json\nfrom pathlib import Path\n\n"
            "def bind(project, task):\n"
            "    mem = Path(project) / 'cosmos-memory.jsonl'\n"
            "    items = [json.loads(x) for x in mem.read_text(encoding='utf-8').splitlines() if x.strip()]\n"
            "    return {'items': items}\n",
            encoding="utf-8",
        )
        git(root, "init", "-q", "-b", "main", str(cls._tpl_wt))
        git(cls._tpl_wt, "add", "-A")
        git(cls._tpl_wt, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "seed candidate")

        cls._tpl_proj = root / "project"
        (cls._tpl_proj / ".cosmos" / "runtime").mkdir(parents=True)
        (cls._tpl_proj / "README.md").write_text("# proj\n", encoding="utf-8")
        (cls._tpl_proj / "cosmos.environment.json").write_text('{"world": "fixture"}\n', encoding="utf-8")
        (cls._tpl_proj / "cosmos-memory.jsonl").write_text('{"ref": "r1", "statement": "alpha policy"}\n', encoding="utf-8")
        (cls._tpl_proj / ".cosmos" / "runtime" / "graph.json").write_text('{"nodes": ["n1"]}\n', encoding="utf-8")
        git(root, "init", "-q", "-b", "main", str(cls._tpl_proj))
        git(cls._tpl_proj, "add", "README.md", "cosmos.environment.json", "cosmos-memory.jsonl")
        git(cls._tpl_proj, "-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "seed project")

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()
        super().tearDownClass()

    def _fixture(self):
        from tools import cosmos_vault as vault

        temporary = tempfile.TemporaryDirectory(prefix="cosmos-phase2-holdout-cache-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        wt = root / "wt"
        shutil.copytree(self._tpl_wt, wt)
        proj = root / "project"
        shutil.copytree(self._tpl_proj, proj)

        gate_home = root / "gate-home"
        cases_file = gate_home / "holdout" / "cases.json"
        cases_file.parent.mkdir(parents=True, exist_ok=True)
        cases = [{"id": "c1", "kind": "binding", "project": str(proj), "task": "check policy", "expect": ["alpha policy"]}]
        cases_file.write_text(json.dumps(cases), encoding="utf-8")

        env = {
            **isolated_gate_env(gate_home, events=root / "events.jsonl"),
            "COSMOS_VAULT_HOME": "",
            "COSMOS_VAULT_REQUIRED_PROTOCOL": "",
            "COSMOS_VAULT_INSTALL": "",
            "COSMOS_VAULT_PROTECTED_ROOT": "",
            "COSMOS_VAULT_ACCEPTED_HOME": "",
            "COSMOS_VAULT_SERVICE_SID": "",
            "COSMOS_VAULT_DEPENDENCIES": "",
        }
        vault._worker_cache.clear()
        self.addCleanup(vault._worker_cache.clear)
        cache = root / "cache.git"
        return root, wt, proj, cases_file, gate_home, env, cache

    @staticmethod
    def _link(target: Path, link: Path, testcase: unittest.TestCase) -> None:
        try:
            os.symlink(target, link, target_is_directory=target.is_dir())
        except OSError:
            if not target.is_dir():
                testcase.skipTest("machine cannot create file symlinks")
            done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                  capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                testcase.skipTest("machine cannot create symlinks or junctions")

    def test_holdout_and_real_projects_hit_miss_and_refuse_links(self):
        root, wt, proj, cases_file, _home, env, cache = self._fixture()
        profile = {
            "strict": True,
            "required": [],
            "holdout": {"cases_file": str(cases_file)},
            "real_projects": [{"name": "real-1", "optional": False, "path": str(proj),
                               "task": "check policy", "expect": ["alpha policy"]}],
            "budget_seconds": 600,
        }

        with mock.patch.dict(os.environ, env):
            first = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(first["holdout"]["status"], "pass", first["holdout"])
            self.assertEqual(first["holdout"]["cache"], "MISS")
            self.assertEqual(first["real-projects"]["status"], "pass", first["real-projects"])
            self.assertEqual(first["real-projects"]["cache"], "MISS")

            # (a) Unchanged inputs -> cache HIT without spawning holdout subprocess.
            with mock.patch.object(gate, "run_builtin", side_effect=AssertionError("expected cache HIT")):
                second = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(second["holdout"]["status"], "pass")
            self.assertEqual(second["holdout"]["cache"], "HIT")
            self.assertTrue(second["holdout"]["tail"].startswith("re-used:"))
            self.assertEqual(second["real-projects"]["status"], "pass")
            self.assertEqual(second["real-projects"]["cache"], "HIT")
            self.assertTrue(second["real-projects"]["tail"].startswith("re-used:"))

            # (b) Candidate tools/ change -> MISS and broken binder fails cleanly (never cached).
            (wt / "tools" / "cosmos_bind.py").write_text(
                "def bind(project, task):\n    return {'items': [{'ref': 'x', 'statement': 'wrong'}]}\n",
                encoding="utf-8",
            )
            git(wt, "add", "tools/cosmos_bind.py")
            git(wt, "commit", "--no-verify", "-qm", "break binder")
            third = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(third["holdout"]["status"], "fail")
            self.assertEqual(third["holdout"]["cache"], "MISS")
            self.assertEqual(third["real-projects"]["status"], "fail")
            self.assertEqual(third["real-projects"]["cache"], "MISS")

            # Failures are never remembered: same broken head misses and fails again; revert -> hits original pass.
            fourth = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(fourth["holdout"]["status"], "fail")
            git(wt, "checkout", "-q", "HEAD~1")
            with mock.patch.object(gate, "run_builtin", side_effect=AssertionError("valid pass should still HIT")):
                reverted = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(reverted["holdout"]["cache"], "HIT")

            # (c) Target project .cosmos/ and cases_file changes -> MISS.
            (proj / ".cosmos" / "runtime" / "graph.json").write_text('{"nodes": ["n2"]}\n', encoding="utf-8")
            calls = []
            orig_builtin = gate.run_builtin

            def spy_builtin(*a, **kw):
                calls.append(a[0])
                return orig_builtin(*a, **kw)

            with mock.patch.object(gate, "run_builtin", side_effect=spy_builtin):
                after_cosmos = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(sorted(calls), ["holdout", "real-projects"])
            self.assertEqual(after_cosmos["holdout"]["cache"], "MISS")
            self.assertEqual(after_cosmos["real-projects"]["cache"], "MISS")

            cases_file.write_text(json.dumps([
                {"id": "c1-edited", "kind": "binding", "project": str(proj), "task": "check policy",
                 "expect": ["alpha policy"]}
            ]), encoding="utf-8")
            calls.clear()
            with mock.patch.object(gate, "run_builtin", side_effect=spy_builtin):
                after_cases = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(calls, ["holdout"])
            self.assertEqual(after_cases["holdout"]["cache"], "MISS")
            self.assertEqual(after_cases["real-projects"]["cache"], "HIT")

            # Editing a tracked file in the project root also invalidates BOTH holdout and real-projects.
            (proj / "README.md").write_text("# proj updated\n", encoding="utf-8")
            calls.clear()
            with mock.patch.object(gate, "run_builtin", side_effect=spy_builtin):
                after_tracked = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(sorted(calls), ["holdout", "real-projects"])
            self.assertEqual(after_tracked["holdout"]["status"], "pass", after_tracked["holdout"])
            self.assertEqual(after_tracked["holdout"]["cache"], "MISS")
            self.assertEqual(after_tracked["real-projects"]["status"], "pass", after_tracked["real-projects"])
            self.assertEqual(after_tracked["real-projects"]["cache"], "MISS")

            # (d) Symlink/reparse refusal is NEVER bypassed by a cached pass (project link AND candidate link).
            canary = root / "private-canary"
            canary.mkdir()
            (canary / "secret.txt").write_text("CANARY-SECRET\n", encoding="utf-8")
            target_dir = proj / ".cosmos" / "runtime"
            shutil.rmtree(target_dir)
            self._link(canary, target_dir, self)
            linked_proj = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(linked_proj["holdout"]["status"], "fail", linked_proj["holdout"])
            self.assertNotEqual(linked_proj["holdout"]["cache"], "HIT")
            self.assertEqual(linked_proj["real-projects"]["status"], "fail", linked_proj["real-projects"])
            self.assertNotEqual(linked_proj["real-projects"]["cache"], "HIT")

            # Restore project dir so project passes again, then plant link in candidate tools/.
            if hasattr(target_dir, "is_junction") and target_dir.is_junction() or target_dir.is_symlink():
                target_dir.unlink()
            else:
                shutil.rmtree(target_dir, ignore_errors=True)
            target_dir.mkdir(parents=True)
            (target_dir / "graph.json").write_text('{"nodes": ["n2"]}\n', encoding="utf-8")
            clean_again = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(clean_again["holdout"]["cache"], "HIT")
            cand_link = wt / "tools" / "escaped"
            self._link(canary, cand_link, self)
            self.addCleanup(lambda: cand_link.unlink() if cand_link.is_symlink() or cand_link.exists() else None)
            linked_cand = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 180, cache)}
            self.assertEqual(linked_cand["holdout"]["status"], "fail")
            self.assertIn("refused before copying", linked_cand["holdout"]["tail"])
            self.assertNotEqual(linked_cand["holdout"]["cache"], "HIT")

    def test_single_case_skips_template_copy_and_optional_absent_real_projects_skips_subprocess(self):
        import contextlib
        import io
        from tools import cosmos_gate_holdout as holdout

        root, wt, proj, cases_file, _home, env, cache = self._fixture()
        seen_dests = []
        orig_copy = holdout.copy_candidate

        def spy_copy(r, d):
            seen_dests.append(Path(d).name)
            return orig_copy(r, d)

        out = io.StringIO()
        single_spec = root / "single-spec.json"
        single_spec.write_text(json.dumps({
            "candidate_root": str(wt),
            "cases": json.loads(cases_file.read_text(encoding="utf-8")),
        }), encoding="utf-8")
        with mock.patch.object(holdout, "copy_candidate", side_effect=spy_copy), \
                mock.patch.object(holdout, "bind_worker", return_value=(holdout.bind_in_process, "")), \
                mock.patch.dict(os.environ, env), \
                contextlib.redirect_stdout(out):
            rc = holdout.main(["holdout", str(single_spec)])
        self.assertEqual(rc, 0, out.getvalue())
        self.assertEqual(seen_dests, ["candidate"], f"1-case run created template copy unexpectedly: {seen_dests}")

        # Optional absent real-projects skip cleanly without subprocess spawn, while expired deadline still returns not-run.
        absent = root / "not-present"
        profile = {"strict": False, "required": [], "holdout": None,
                   "real_projects": [{"name": "opt-1", "optional": True, "path": str(absent),
                                      "task": "unused", "expect": ["x"]}],
                   "budget_seconds": 600}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(gate, "run_builtin", side_effect=AssertionError("expected optional fast skip")):
            skipped = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() + 60, cache)}
        self.assertEqual(skipped["real-projects"]["status"], "skipped")
        self.assertIn("optional project is not present", skipped["real-projects"]["tail"])
        expired = {r["name"]: r for r in gate.run_checks(profile, [], wt, time.time() - 1, cache)}
        self.assertEqual(expired["real-projects"]["status"], "not-run")

    def test_bounded_cache_eviction_and_symbolic_ref_safety(self):
        # LRU eviction preserves most-recently-used keys and distinguishes stored None from _CACHE_MISSING.
        d: dict[str, Any] = {}
        fast._bounded_put(d, "a", None, 2)
        fast._bounded_put(d, "b", 2, 2)
        self.assertIsNone(fast._bounded_get(d, "a"))  # promotes "a" to MRU
        fast._bounded_put(d, "c", 3, 2)               # evicts "b", keeps "a" and "c"
        self.assertEqual(set(d), {"a", "c"})
        self.assertIs(fast._bounded_get(d, "b"), fast._CACHE_MISSING)

        # commit_tree_entries never caches symbolic refs like "HEAD" when commits move HEAD.
        wt = Worktree(self)
        (wt.root / "tools").mkdir(parents=True, exist_ok=True)
        wt.edit("tools/one.py", "ONE = 1\n")
        first = fast.commit_tree_entries(wt.root, "HEAD")
        self.assertIsNotNone(first)
        self.assertIn("tools/one.py", [p for p, _ in first])
        wt.edit("tools/two.py", "TWO = 2\n")
        second = fast.commit_tree_entries(wt.root, "HEAD")
        self.assertIsNotNone(second)
        self.assertIn("tools/two.py", [p for p, _ in second])

        # store_clean_tools_digest refuses digests whose path set differs from tracked tools/ entries.
        entries = [("tools/a.py", "1" * 40), ("tools/b.py", "2" * 40)]
        fast.store_clean_tools_digest(entries, [["a.py", "x"], ["untracked.py", "y"]])
        self.assertIsNone(fast.lookup_clean_tools_digest(entries))
        fast.store_clean_tools_digest(entries, [["a.py", "x"], ["b.py", "y"]])
        self.assertEqual(fast.lookup_clean_tools_digest(entries), [["a.py", "x"], ["b.py", "y"]])


if __name__ == "__main__":
    unittest.main()
