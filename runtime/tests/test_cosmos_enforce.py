"""Regression guards for the enforcement dispatcher (spec R4).

cosmos_enforce.py is a thin dispatcher over existing engines, but the
dispatch table itself needs to be tested directly: a check silently missing
from a trigger's list (e.g. the secret scan that was documented as running
"via hygiene deep" but never actually wired in) is exactly the kind of gap
this program exists to catch, and had no test coverage at all before this.
"""
from __future__ import annotations

import tempfile
import unittest
import unittest.mock
from pathlib import Path

from tools import cosmos_enforce as enforce

try:  # unittest discover -s runtime/tests
    from _world_isolation import isolate_world
except ImportError:  # dotted / pytest import
    from runtime.tests._world_isolation import isolate_world


class SecretScanTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-enforce-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def write(self, rel: str, content: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_clean_tree_passes(self):
        self.write("app.py", "def hello():\n    return 'hi'\n")
        ok, name, detail = enforce.check_secret_scan(self.root)
        self.assertTrue(ok)
        self.assertEqual(name, "secret-scan")
        self.assertEqual(detail, "clean")

    def test_hardcoded_secret_fails_closed_with_location(self):
        self.write("config.py", "api_key = 'sk-abcdefghijklmnopqrstuvwx'\n")
        ok, name, detail = enforce.check_secret_scan(self.root)
        self.assertFalse(ok)
        self.assertEqual(name, "secret-scan")
        self.assertIn("config.py:1", detail)


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-enforce-dispatch-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        # check_hygiene(deep=True) constructs a CertificationLedger, whose
        # default ledger_path ignores the repo_root it's given (W1a.05, see
        # runtime/tests/_world_isolation.py) -- without this, running the
        # push trigger here would write real certification data into this
        # checkout's own .cosmos/certifications/ledger.jsonl.
        isolate_world(self, self.root)

    def test_push_trigger_runs_obligation_drift_hygiene_secret_scan_plan_binding_scope_freeze_and_one_active_wave(self):
        result = enforce.dispatch("push", self.root)
        names = {c["name"] for c in result["checks"]}
        self.assertEqual(
            names,
            {"obligation-drift", "hygiene", "secret-scan", "plan-binding", "scope-freeze", "one-active-wave"},
        )

    def test_commit_msg_trigger_requires_work_unit_trailer(self):
        ok = enforce.check_commit_message("fix: something\n\nWork-Unit: my-unit\n")
        self.assertTrue(ok[0])
        missing = enforce.check_commit_message("fix: something\n")
        self.assertFalse(missing[0])

    def test_commit_msg_dispatch_runs_plan_binding_fail_closed_outside_git(self):
        # LC0.4: a non-git root cannot prove staged changes, so the plan gate
        # must fail closed (never a silent pass) while the trailer check still
        # applies its own pre-existing rule.
        result = enforce.dispatch("commit-msg", self.root, message="fix: something\n\nWork-Unit: my-unit\n")
        names = {c["name"] for c in result["checks"]}
        self.assertEqual(names, {"work-unit-trailer", "plan-binding", "scope-freeze", "one-active-wave"})
        plan = next(c for c in result["checks"] if c["name"] == "plan-binding")
        self.assertFalse(plan["ok"])
        self.assertIn("fail-closed", plan["detail"])
        scope = next(c for c in result["checks"] if c["name"] == "scope-freeze")
        self.assertFalse(scope["ok"])
        self.assertIn("fail-closed", scope["detail"])
        wave = next(c for c in result["checks"] if c["name"] == "one-active-wave")
        self.assertFalse(wave["ok"])
        self.assertIn("fail-closed", wave["detail"])
        self.assertFalse(result["ok"])

    def test_unknown_trigger_reports_error_not_a_silent_pass(self):
        result = enforce.dispatch("bogus-trigger", self.root)
        self.assertFalse(result["ok"])
        self.assertIn("error", result)


class ResolvePushRangeTests(unittest.TestCase):
    """Regressions for _resolve_push_range with GitHub Actions event context."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-enforce-range-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        # Create a git repo with an origin remote pointing to a bare repo
        from tools import cosmos_proc as subprocess
        bare = Path(self._tmp.name) / "bare.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "remote", "add", "origin", str(bare)], check=True, capture_output=True)
        # Deterministic repo-local identity: clean GitHub runners configure no
        # global user.name/user.email, so an unconfigured `git commit` exits 128
        # ("Author identity unknown") and fails every test in this fixture.
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "Cosmos CI"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "cosmos-ci@example.invalid"],
                       check=True, capture_output=True)
        # Initial commit on main
        self.root.joinpath("readme.md").write_text("# initial\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-m", "initial"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "push", "-u", "origin", "main"], check=True, capture_output=True)

    def commit(self, files: dict[str, str], msg: str) -> str:
        from tools import cosmos_proc as subprocess
        for rel, content in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True, capture_output=True)
        result = subprocess.run(
            ["git", "-C", str(self.root), "commit", "-m", msg],
            capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        # Extract the actual commit hash by running rev-parse HEAD
        result = subprocess.run(
            ["git", "-C", str(self.root), "rev-parse", "HEAD"],
            capture_output=True, text=True
        )
        return result.stdout.strip()

    def test_local_range_when_no_ci_event_context(self):
        """Local pre-push outside CI falls back to HEAD --not --remotes=origin."""
        commit = self.commit({"app.py": "x = 1\n"}, "local change")
        # Clear CI env to force local range path (no GitHub context)
        import os
        saved_path = os.environ.get("PATH", "")
        with unittest.mock.patch.dict(os.environ, {
            "GITHUB_EVENT_NAME": "",
            "GITHUB_EVENT_BEFORE": "",
            "GITHUB_EVENT_PATH": "",
        }, clear=True):
            os.environ["PATH"] = saved_path
            commits, note = enforce._resolve_push_range(self.root)
        self.assertEqual(commits, [commit])
        self.assertIn("local range", note)

    def test_push_event_missing_before_sha_falls_back_to_local_range_fails_closed(self):
        """Real GitHub push event provides 'before' in event JSON, not env."""
        import os, json
        event_path = Path(self._tmp.name) / "github_event.json"
        # This is an all-zero before (new branch) — should use origin/main
        event_path.write_text(json.dumps({"before": "0" * 40, "ref": "refs/heads/feature"}), encoding="utf-8")
        # Create a new commit so origin/main..HEAD has commits to validate
        self.commit({"app.py": "x = 1\n"}, "new feature work")
        
        clear = {"GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_BEFORE": "", "GITHUB_EVENT_PATH": str(event_path)}
        saved_path = os.environ.get("PATH", "")
        with unittest.mock.patch.dict(os.environ, clear, clear=True):
            os.environ["PATH"] = saved_path
            commits, note = enforce._resolve_push_range(self.root)
        # New branch with all-zero before should use origin/main with new commits
        self.assertIsNotNone(commits, "should fall back to origin/main")
        self.assertIn("origin/main", note)

    def test_push_event_with_malformed_event_path_fails_closed(self):
        """Missing or malformed event path should fail closed."""
        import os
        # Create a new commit so the test has commits to validate
        self.commit({"app.py": "x = 1\n"}, "test commit")
        clear = {"GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_BEFORE": "", "GITHUB_EVENT_PATH": "/nonexistent"}
        saved_path = os.environ.get("PATH", "")
        with unittest.mock.patch.dict(os.environ, clear, clear=True):
            os.environ["PATH"] = saved_path
            commits, note = enforce._resolve_push_range(self.root)
        self.assertIsNone(commits)
        self.assertIn("fail-closed", note)

    def test_push_event_with_invalid_json_fails_closed(self):
        """Malformed JSON in event path should fail closed."""
        import os
        event_path = Path(self._tmp.name) / "bad_event.json"
        event_path.write_text("{not json", encoding="utf-8")
        # Create a new commit so the test has commits to validate
        self.commit({"app.py": "x = 1\n"}, "test commit")
        clear = {"GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_BEFORE": "", "GITHUB_EVENT_PATH": str(event_path)}
        saved_path = os.environ.get("PATH", "")
        with unittest.mock.patch.dict(os.environ, clear, clear=True):
            os.environ["PATH"] = saved_path
            commits, note = enforce._resolve_push_range(self.root)
        self.assertIsNone(commits)
        self.assertIn("fail-closed", note)

    def test_push_event_with_missing_event_path_fails_closed(self):
        """Missing event payload must fail closed — never the local range."""
        import os
        clear = {"GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_BEFORE": "", "GITHUB_EVENT_PATH": ""}
        saved_path = os.environ.get("PATH", "")
        with unittest.mock.patch.dict(os.environ, clear, clear=True):
            os.environ["PATH"] = saved_path
            commits, note = enforce._resolve_push_range(self.root)
        self.assertIsNone(commits)
        self.assertIn("fail-closed", note)
        self.assertNotIn("local range", note)


if __name__ == "__main__":
    unittest.main()
