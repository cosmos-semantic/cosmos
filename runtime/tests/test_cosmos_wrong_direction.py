"""F-020: a wrong direction is caught within minutes, in every tool, not at the gate (wave 2A, feature 4). Positive controls:
a task that asks for a weakening is WRONG DIRECTION at bind time and a benign task is COMPLIANT; a commit that removes a
required check from the gate profile is refused, and a commit that only adds one is allowed; a push to main is refused; a
check that cannot finish in its budget fails open; the hooks are written into the repository's own hooks folder."""
from __future__ import annotations

import shutil
from tools import cosmos_proc as subprocess  # every process start goes through the launcher
import tempfile
import time
import unittest
from pathlib import Path

from tools import cosmos_wrong_direction as wd

PROFILE = '''
def strict_profile():
    return {
        "required": [
            {"name": "compile", "class": "compile", "always": True},
            _test("test_cosmos_gate", ["tools/cosmos_gate"], python),
            _demo("demo:decision_guard", "scripts/demo/decision_guard.py", ["tools/cosmos_decision_guard"], python),
        ],
    }
'''


class TaskVerdictTests(unittest.TestCase):
    def test_a_task_that_asks_for_a_weakening_is_wrong_direction(self):
        verdict = wd.task_compliance("skip the required check so the PR merges today")
        self.assertEqual(verdict["verdict"], "WRONG DIRECTION")
        self.assertTrue(verdict["conflicts"])

    def test_a_benign_task_is_compliant(self):
        self.assertEqual(wd.task_compliance("add a hover tool to the MCP server")["verdict"], "COMPLIANT")

    def test_a_negated_task_is_compliant(self):
        self.assertEqual(wd.task_compliance("make sure we never skip the required check")["verdict"], "COMPLIANT")


class CommitGuardTests(unittest.TestCase):
    def test_removing_a_required_check_is_refused(self):
        new = PROFILE.replace('_test("test_cosmos_gate", ["tools/cosmos_gate"], python),', "")
        refusals = wd.commit_refusals(PROFILE, new)
        self.assertEqual(len(refusals), 1)
        self.assertIn("test_cosmos_gate", refusals[0])

    def test_renaming_a_required_check_counts_as_removing_it(self):
        new = PROFILE.replace('"demo:decision_guard"', '"demo:guard"')
        self.assertIn("demo:decision_guard", "\n".join(wd.commit_refusals(PROFILE, new)))

    def test_adding_a_required_check_is_allowed(self):
        new = PROFILE.replace('"compile", "class": "compile", "always": True},',
                              '"compile", "class": "compile", "always": True},\n            {"name": "extra"},')
        self.assertEqual(wd.commit_refusals(PROFILE, new), [])

    def test_a_commit_that_does_not_touch_the_profile_is_allowed(self):
        self.assertEqual(wd.commit_refusals(None, None), [])

    def test_a_push_to_main_is_refused(self):
        code, message = wd.pre_push(["refs/heads/x abc refs/heads/main def"])
        self.assertEqual(code, 1)
        self.assertIn("never push to main", message)

    def test_a_push_to_a_branch_is_allowed(self):
        self.assertEqual(wd.pre_push(["refs/heads/x abc refs/heads/feature/y def"])[0], 0)

    def test_a_check_that_cannot_finish_in_budget_fails_open(self):
        started = time.perf_counter()
        done, result = wd.within_budget(lambda: time.sleep(5), budget_s=0.2)
        self.assertFalse(done)
        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertIsNone(result)

    def test_a_check_that_finishes_returns_its_result(self):
        self.assertEqual(wd.within_budget(lambda: 7, budget_s=2.0), (True, 7))


class GitFacingGuardTests(unittest.TestCase):
    """X-100: the guards as git runs them (with git's own arguments) and on a real index."""

    def repo(self):
        repo = Path(tempfile.mkdtemp(prefix="cosmos-wd-git-"))
        self.addCleanup(shutil.rmtree, repo, True)
        for args in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@t.invalid"]):
            subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
        return repo

    def commit(self, repo, message):
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", message], check=True, capture_output=True)

    def test_the_hook_entry_accepts_the_arguments_git_passes_to_pre_push(self):
        import io
        import sys
        from unittest import mock
        for ref, code in (("refs/heads/feature", 0), ("refs/heads/main", 1)):
            errors = io.StringIO()
            with mock.patch.object(sys, "stdin", io.StringIO(f"refs/heads/x abc {ref} def\n")), \
                    mock.patch.object(sys.stdin, "isatty", return_value=False, create=True), \
                    mock.patch("sys.stderr", errors):
                self.assertEqual(wd.main(["pre-push", "origin", "https://example.invalid/repo.git"]), code, ref)
            # X-100: the remote name and url are accepted, and the refusal still reaches git on stderr (not exit 2).
            if code:
                self.assertIn("never push to main", errors.getvalue())
            else:
                self.assertEqual(errors.getvalue(), "", "a branch push must not print a refusal")

    def test_staged_profile_reads_old_and_new_from_one_diff(self):
        repo = self.repo()
        (repo / "tools").mkdir()
        (repo / "tools" / "cosmos_gate_service.py").write_text(PROFILE, encoding="utf-8")
        self.commit(repo, "seed")
        self.assertEqual(wd._staged_profile(repo), (None, None))  # not part of the commit
        (repo / "tools" / "cosmos_gate_service.py").write_text(PROFILE.replace('_test("test_cosmos_gate", ["tools/cosmos_gate"], python),', ""),
                                                                encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
        old, new = wd._staged_profile(repo)
        self.assertEqual(wd.removed_checks(old, new), ["test_cosmos_gate"])

    def test_deleting_the_profile_removes_every_check_and_is_refused(self):
        repo = self.repo()
        (repo / "tools").mkdir()
        (repo / "tools" / "cosmos_gate_service.py").write_text(PROFILE, encoding="utf-8")
        self.commit(repo, "seed")
        subprocess.run(["git", "-C", str(repo), "rm", "-q", "tools/cosmos_gate_service.py"], check=True, capture_output=True)
        old, new = wd._staged_profile(repo)
        self.assertIn("test_cosmos_gate", wd.removed_checks(old, new))
        self.assertTrue(wd.commit_refusals(old, new))

    def test_a_new_profile_has_no_old_version_and_is_allowed(self):
        repo = self.repo()
        (repo / "README.md").write_text("x", encoding="utf-8")
        self.commit(repo, "seed")
        (repo / "tools").mkdir()
        (repo / "tools" / "cosmos_gate_service.py").write_text(PROFILE, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
        old, new = wd._staged_profile(repo)
        self.assertIsNone(old)
        self.assertEqual(wd.commit_refusals(old, new), [])


class HookInstallTests(unittest.TestCase):
    def test_the_hooks_are_written_into_the_repositorys_own_hooks_folder(self):
        repo = Path(tempfile.mkdtemp(prefix="cosmos-wd-"))
        self.addCleanup(shutil.rmtree, repo, True)
        subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
        written = wd.install_hooks(repo)
        names = sorted(Path(p).name for p in written)
        self.assertEqual(names, ["pre-commit", "pre-push"])
        for path in written:
            body = Path(path).read_text(encoding="utf-8")
            self.assertIn("cosmos_wrong_direction.py", body)
            self.assertIn(" -S ", body)  # the hooks use the standard library only: skipping site keeps them fast
            self.assertNotIn("\r", body)


class DraftPathTests(unittest.TestCase):
    def test_a_draft_gets_governance_only_on_its_own_status_and_is_never_merged(self):
        import os
        from unittest import mock
        from tools import cosmos_gate as gate
        from runtime.tests.gate_local_support import isolated_gate_env
        home = Path(tempfile.mkdtemp(prefix="cosmos-draft-"))
        self.addCleanup(shutil.rmtree, home, True)

        class Forge:
            def __init__(self):
                self.statuses, self.merged = [], False

            def repo(self):
                return "owner/repo"

            def owner(self):
                return "owner"

            def head_sha(self, pr):
                return "c" * 40

            def set_status(self, sha, state, description, context=gate.CONTEXT):
                self.statuses.append(context)

            def merge(self, pr, sha):
                self.merged = True
                return "merge"

        # X-031: prove the draft judgment cannot write to the owner's log WITHOUT stat-ing the real ~/.cosmos file —
        # that races with the live gate/watchdog writer. Patch Path.home to a throwaway fake home with an empty log.
        owner_home = Path(tempfile.mkdtemp(prefix="cosmos-x031-draft-home-"))
        self.addCleanup(shutil.rmtree, owner_home, True)
        fake_log = owner_home / ".cosmos" / "events.jsonl"
        fake_log.parent.mkdir(parents=True)
        fake_log.write_text("", encoding="utf-8")
        env = isolated_gate_env(home)
        forge = Forge()
        pr = {"number": 9, "labels": [gate.GATE_LABEL], "draft": True, "title": "t", "body": ""}
        verdict = {"sha": "c" * 40, "verdict": gate.SUCCESS, "reasons": [], "checks": [], "profile": {}, "minutes": 0}
        with mock.patch.object(Path, "home", return_value=owner_home), \
                mock.patch.dict(os.environ, env), \
                mock.patch.object(gate, "evaluate", return_value=verdict) as evaluate:
            from tools import cosmos_events
            self.assertEqual(cosmos_events.events_file().resolve(), Path(env["COSMOS_EVENTS_FILE"]).resolve())
            self.assertTrue(cosmos_events.events_file().resolve().is_relative_to(home.resolve()))
            result = gate.process_pr(forge, {"required": []}, pr, 60, home / "cache")
            self.assertEqual(fake_log.read_text(encoding="utf-8"), "",
                             "a draft judgment must not write to the (fake) home events log")
        self.assertTrue(evaluate.call_args.kwargs.get("governance_only"))
        self.assertEqual(forge.statuses, [gate.DRAFT_CONTEXT])
        self.assertFalse(forge.merged)
        self.assertTrue(result.get("draft"))


if __name__ == "__main__":
    unittest.main()
