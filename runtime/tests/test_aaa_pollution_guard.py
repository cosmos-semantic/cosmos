"""Installs and proves the repository ``.cosmos`` pollution guard (W1a.05).

This module is named ``test_aaa_*`` so that ``unittest discover -s
runtime/tests`` imports it first. Discovery imports every module before any
test runs, so importing it here takes the baseline fingerprint of the real
``<repo>/.cosmos`` before the suite executes. See ``_pollution_guard.py``.

The proof tests below only ever write inside temporary directories that
stand in for the repository root.
"""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

try:  # unittest discover -s runtime/tests (start dir on sys.path)
    import _pollution_guard as guard_module
except ImportError:  # dotted / pytest import
    from runtime.tests import _pollution_guard as guard_module

guard_module.install()


class PollutionGuardProofTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-pollution-guard-")
        self.fake_repo = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_guard_is_installed_for_this_process(self) -> None:
        if not guard_module.enabled():
            self.skipTest("COSMOS_TEST_POLLUTION_GUARD disabled by environment")
        installed = getattr(unittest.TestResult, guard_module._MARKER, None)
        self.assertIsNotNone(installed)
        self.assertEqual(
            installed.repo_root.resolve(),
            Path(__file__).resolve().parents[2],
        )

    def test_clean_tree_reports_nothing(self) -> None:
        (self.fake_repo / ".cosmos" / "evidence").mkdir(parents=True)
        (self.fake_repo / ".cosmos" / "graph.json").write_text("{}", encoding="utf-8")
        guard = guard_module.PollutionGuard(self.fake_repo)
        self.assertIsNone(guard.report())
        result = unittest.TestResult()
        self.assertFalse(guard.check_result(result))
        self.assertTrue(result.wasSuccessful())

    def test_detects_deliberate_lease_write(self) -> None:
        (self.fake_repo / ".cosmos").mkdir()
        guard = guard_module.PollutionGuard(self.fake_repo)
        leases = self.fake_repo / ".cosmos" / "context-leases"
        leases.mkdir()
        (leases / "lease-cl-test.json").write_text("{}", encoding="utf-8")

        diff = guard.diff()
        self.assertIn("context-leases", diff["added"])
        self.assertIn("context-leases/lease-cl-test.json", diff["added"])

        result = unittest.TestResult()
        self.assertTrue(guard.check_result(result))
        self.assertFalse(result.wasSuccessful())
        self.assertIn("TEST POLLUTION", result.errors[0][1])
        self.assertIn("context-leases/lease-cl-test.json", result.errors[0][1])

    def test_detects_creation_of_missing_dot_cosmos(self) -> None:
        guard = guard_module.PollutionGuard(self.fake_repo)
        (self.fake_repo / ".cosmos" / "evidence").mkdir(parents=True)
        self.assertIn(".cosmos", guard.report() or "")
        self.assertIn("evidence", guard.diff()["added"])

    def test_detects_modified_and_removed_files(self) -> None:
        cosmos = self.fake_repo / ".cosmos"
        cosmos.mkdir()
        ledger = cosmos / "ledger.jsonl"
        ledger.write_text("a\n", encoding="utf-8")
        doomed = cosmos / "CURRENT.md"
        doomed.write_text("x", encoding="utf-8")
        guard = guard_module.PollutionGuard(self.fake_repo)
        ledger.write_text("a\nb\n", encoding="utf-8")
        doomed.unlink()
        diff = guard.diff()
        self.assertEqual(diff["changed"], ["ledger.jsonl"])
        self.assertEqual(diff["removed"], ["CURRENT.md"])

    def test_live_owned_prefix_directory_creation_is_not_pollution(self) -> None:
        """LC1.16 LP13 (receipt chk-bc6b67899d7fa4574483): in a FRESH checkout
        the first live-owned trigger/health append CREATES the prefix directory.
        The prefix DIRECTORY key must be as live-owned as its contents —
        otherwise `added: ['triggers']` fails an honest run (the exact shard
        false positive this regression guards). Non-live subtrees must still
        fire (proved by test_detects_creation_of_missing_dot_cosmos)."""
        guard = guard_module.PollutionGuard(self.fake_repo)
        (self.fake_repo / ".cosmos" / "triggers").mkdir(parents=True)
        (self.fake_repo / ".cosmos" / "triggers" / "capability.jsonl").write_text(
            "{}\n", encoding="utf-8")
        (self.fake_repo / ".cosmos" / "health").mkdir()
        (self.fake_repo / ".cosmos" / "health" / "refresh-log.jsonl").write_text(
            "{}\n", encoding="utf-8")
        self.assertIsNone(guard.report(),
                          "live-owned triggers//health/ subtrees are documented as "
                          "live-writer state and must never trip the guard")
        result = unittest.TestResult()
        self.assertFalse(guard.check_result(result))
        self.assertTrue(result.wasSuccessful())
        # the documented scope is EXACT: a non-live subtree still fires
        (self.fake_repo / ".cosmos" / "evidence").mkdir()
        (self.fake_repo / ".cosmos" / "evidence" / "probe.json").write_text(
            "{}", encoding="utf-8")
        diff = guard.diff()
        self.assertIn("evidence", diff["added"])
        self.assertIn("evidence/probe.json", diff["added"])

    def test_text_runner_fails_run_when_polluted(self) -> None:
        """End to end: the stopTestRun hook turns a green run red."""
        (self.fake_repo / ".cosmos").mkdir()
        guard = guard_module.PollutionGuard(self.fake_repo)
        fake_repo = self.fake_repo

        class Polluter(unittest.TestCase):
            def test_writes_world(self) -> None:
                (fake_repo / ".cosmos" / "override-ledger.jsonl").write_text(
                    "{}", encoding="utf-8"
                )

        class GuardedResult(unittest.TextTestResult):
            def stopTestRun(self) -> None:
                super().stopTestRun()
                guard.check_result(self)

        stream = io.StringIO()
        runner = unittest.TextTestRunner(stream=stream, resultclass=GuardedResult, verbosity=0)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Polluter)
        result = runner.run(suite)
        self.assertEqual(result.testsRun, 1)
        self.assertFalse(result.wasSuccessful())
        output = stream.getvalue()
        self.assertIn("TEST POLLUTION", output)
        self.assertIn("override-ledger.jsonl", output)


class EnvironmentLeakGuardProofTests(unittest.TestCase):
    """R-0 guard: a test that leaks COSMOS_* env or cwd fails itself and cannot affect later tests."""

    def setUp(self) -> None:
        if not guard_module.install_env_guard():
            self.skipTest("COSMOS_TEST_ENV_GUARD disabled by environment")

    def run_inner(self, case_class) -> unittest.TestResult:
        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(case_class).run(result)
        return result

    def test_leaked_cosmos_variable_fails_the_leaking_test_and_is_restored(self) -> None:
        import os

        key = "COSMOS_TEST_ENV_GUARD_PROBE"
        self.assertNotIn(key, os.environ)

        class Leaker(unittest.TestCase):
            def test_leaks(self) -> None:
                os.environ[key] = "leaked"

        result = self.run_inner(Leaker)
        self.assertEqual(len(result.errors), 1)
        self.assertIn(f"{key} was set and not removed", result.errors[0][1])
        self.assertIn("Leaker", str(result.errors[0][0]))
        self.assertNotIn(key, os.environ)

    def test_changed_variable_and_cwd_are_restored(self) -> None:
        import os

        key = "COSMOS_STUDIO_EFFECT_LOG"
        original_cwd = os.getcwd()
        with unittest.mock.patch.dict(os.environ, {key: "original"}):
            tmp = self._tmp_dir()

            class Leaker(unittest.TestCase):
                def test_leaks(self) -> None:
                    os.environ[key] = "somewhere-else"
                    os.chdir(tmp)

            result = self.run_inner(Leaker)
            self.assertEqual(os.environ[key], "original")
        self.assertEqual(os.getcwd(), original_cwd)
        message = result.errors[0][1]
        self.assertIn(f"{key} was changed and not restored", message)
        self.assertIn("working directory changed", message)

    def test_restoring_tests_are_not_flagged(self) -> None:
        import os

        class Tidy(unittest.TestCase):
            def test_restores(self) -> None:
                with unittest.mock.patch.dict(os.environ, {"COSMOS_TIDY": "1"}):
                    pass
                previous = os.getcwd()
                self.addCleanup(os.chdir, previous)
                os.chdir(Path(previous).anchor)

        result = self.run_inner(Tidy)
        self.assertEqual(result.errors, [])
        self.assertTrue(result.wasSuccessful())

    def _tmp_dir(self) -> str:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-env-guard-")
        self.addCleanup(tmp.cleanup)
        return tmp.name


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
