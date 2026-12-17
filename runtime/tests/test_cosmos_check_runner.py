"""Adversarial tests for the Cosmos isolated check runner (D27-C, W0.5.11a).

Every test builds a throwaway git repository in a temporary directory; nothing
touches the real project or its .cosmos/ state.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tools import cosmos_check_runner as runner

PASSING_TEST = """
import unittest

class T(unittest.TestCase):
    def test_ok(self):
        self.assertTrue(True)
"""

FAILING_TEST = """
import unittest

class T(unittest.TestCase):
    def test_ok(self):
        self.assertTrue(True)

    def test_broken(self):
        self.assertEqual(1, 2)
"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _policy(checks: list[dict], profile: str = "standard") -> dict:
    return {"schema": runner.POLICY_SCHEMA, "profiles": {profile: {"checks": checks}}}


def _unittest_check(check_id: str = "suite", timeout: int = 120) -> dict:
    return {
        "id": check_id,
        "argv": ["{python}", "-m", "unittest", "discover", "-s", "tests", "-v"],
        "parser": "unittest",
        "timeout_seconds": timeout,
        "required": True,
    }


class CheckRunnerTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-check-runner-test-")
        self.repo = Path(self._tmp.name) / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.email", "test@example.invalid")
        _git(self.repo, "config", "user.name", "Test")
        _git(self.repo, "config", "core.autocrlf", "false")
        (self.repo / ".gitignore").write_text(".cosmos/\n", encoding="utf-8")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "tests" / "test_sample.py").write_text(PASSING_TEST, encoding="utf-8")
        self.write_policy([_unittest_check()])
        self.commit("initial")
        self.receipts = Path(self._tmp.name) / "receipts"

    def tearDown(self):
        subprocess.run(["git", "-C", str(self.repo), "worktree", "prune"], capture_output=True)
        self._tmp.cleanup()

    def write_policy(self, checks: list[dict]) -> None:
        path = self.repo / runner.POLICY_RELATIVE_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_policy(checks)), encoding="utf-8")

    def commit(self, message: str) -> str:
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", message)
        return _git(self.repo, "rev-parse", "HEAD")

    def run_checks(self, **kwargs) -> dict:
        kwargs.setdefault("receipts_dir", self.receipts)
        return runner.run_checks(self.repo, **kwargs)


class SnapshotTests(CheckRunnerTestBase):
    def test_clean_worktree_snapshot_is_head(self):
        head = _git(self.repo, "rev-parse", "HEAD")
        snap = runner.snapshot_target(self.repo)
        self.assertEqual(snap.commit, head)
        self.assertFalse(snap.includes_uncommitted)

    def test_dirty_worktree_snapshot_captures_uncommitted_without_touching_operator_state(self):
        head = _git(self.repo, "rev-parse", "HEAD")
        (self.repo / "tests" / "test_sample.py").write_text(FAILING_TEST, encoding="utf-8")
        (self.repo / "untracked.txt").write_text("new", encoding="utf-8")
        status_before = _git(self.repo, "status", "--porcelain")
        snap = runner.snapshot_target(self.repo)
        self.assertTrue(snap.includes_uncommitted)
        self.assertNotEqual(snap.commit, head)
        self.assertIn("untracked.txt", _git(self.repo, "ls-tree", "-r", "--name-only", snap.commit))
        # Operator's HEAD, index and working tree status are unchanged.
        self.assertEqual(_git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual(_git(self.repo, "status", "--porcelain"), status_before)

    def test_gitignored_state_is_not_snapshotted(self):
        (self.repo / ".cosmos").mkdir()
        (self.repo / ".cosmos" / "secret-state.json").write_text("{}", encoding="utf-8")
        (self.repo / "tracked-change.txt").write_text("x", encoding="utf-8")
        snap = runner.snapshot_target(self.repo)
        files = _git(self.repo, "ls-tree", "-r", "--name-only", snap.commit)
        self.assertNotIn(".cosmos/secret-state.json", files)


class VerdictTests(CheckRunnerTestBase):
    def test_passing_suite_passes_and_worktree_is_removed(self):
        receipt = self.run_checks()
        self.assertEqual(receipt["verdict"], runner.PASS)
        self.assertEqual(receipt["checks"][0]["tests_run"], 1)
        worktrees = _git(self.repo, "worktree", "list")
        self.assertEqual(len(worktrees.splitlines()), 1, worktrees)

    def test_uncommitted_failing_change_fails(self):
        (self.repo / "tests" / "test_sample.py").write_text(FAILING_TEST, encoding="utf-8")
        receipt = self.run_checks()
        self.assertEqual(receipt["verdict"], runner.FAIL)
        self.assertTrue(receipt["target"]["includes_uncommitted"])
        self.assertEqual(receipt["checks"][0]["failures"], 1)
        self.assertEqual(len(receipt["checks"][0]["failing_tests"]), 1)
        self.assertIn("test_broken", receipt["checks"][0]["failing_tests"][0])

    def test_head_target_ignores_uncommitted_change(self):
        (self.repo / "tests" / "test_sample.py").write_text(FAILING_TEST, encoding="utf-8")
        receipt = self.run_checks(target="HEAD")
        self.assertEqual(receipt["verdict"], runner.PASS)
        self.assertFalse(receipt["target"]["includes_uncommitted"])

    def test_zero_tests_is_unknown_not_pass(self):
        (self.repo / "tests" / "test_sample.py").unlink()
        self.commit("remove tests")
        receipt = self.run_checks()
        self.assertEqual(receipt["verdict"], runner.UNKNOWN)

    def test_timeout_is_unknown(self):
        self.write_policy([{
            "id": "slow", "argv": ["{python}", "-c", "import time; time.sleep(30)"],
            "parser": "exit-code", "timeout_seconds": 2, "required": True,
        }])
        self.commit("slow policy")
        receipt = self.run_checks()
        self.assertEqual(receipt["verdict"], runner.UNKNOWN)
        self.assertTrue(receipt["checks"][0]["timed_out"])

    def test_unparseable_output_is_unknown(self):
        self.write_policy([{
            "id": "liar", "argv": ["{python}", "-c", "print('all tests passed, trust me')"],
            "parser": "unittest", "timeout_seconds": 60, "required": True,
        }])
        self.commit("liar policy")
        receipt = self.run_checks()
        self.assertEqual(receipt["verdict"], runner.UNKNOWN)

    def test_launch_failure_is_unknown(self):
        self.write_policy([{
            "id": "missing", "argv": ["definitely-not-a-real-binary-cosmos"],
            "parser": "exit-code", "timeout_seconds": 60, "required": True,
        }])
        self.commit("missing binary")
        receipt = self.run_checks()
        self.assertEqual(receipt["verdict"], runner.UNKNOWN)

    def test_policy_is_read_from_snapshot_not_live_file_override(self):
        # Weakening the policy only in an uncommitted edit is still part of the snapshot
        # and therefore recorded (digest changes), never silently ignored.
        committed = self.run_checks(target="HEAD")
        self.write_policy([{
            "id": "noop", "argv": ["{python}", "-c", "pass"], "parser": "exit-code",
            "timeout_seconds": 60, "required": True,
        }])
        weakened = self.run_checks()
        self.assertNotEqual(committed["policy"]["digest"], weakened["policy"]["digest"])
        self.assertTrue(weakened["target"]["includes_uncommitted"])

    def test_check_touching_real_cosmos_state_is_not_pass(self):
        state_file = (self.repo / ".cosmos" / "polluted.txt").resolve()
        (self.repo / ".cosmos").mkdir(exist_ok=True)
        self.write_policy([{
            "id": "polluter",
            "argv": ["{python}", "-c", f"open({str(state_file)!r}, 'w').write('x')"],
            "parser": "exit-code", "timeout_seconds": 60, "required": True,
        }])
        self.commit("polluter")
        receipt = self.run_checks()
        self.assertEqual(receipt["verdict"], runner.UNKNOWN)
        self.assertEqual(receipt["state_guard"]["changed_count"], 1)

    def _live_owned_paths(self) -> list[Path]:
        cosmos = self.repo / ".cosmos"
        (cosmos / "sessions").mkdir(parents=True, exist_ok=True)
        paths = []
        for rel in sorted(runner.LIVE_OWNED_PATHS):
            path = cosmos / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}", encoding="utf-8")
            paths.append(path.resolve())
        return paths

    def test_live_owned_session_writes_do_not_pollute(self):
        # Receipt chk-1d433ed21c46e235729b (final regression round 2): the
        # continuity hook, the binding plugin and git-hook status files are
        # written by live-session machinery OUTSIDE the isolated worktree, so
        # they must not turn an otherwise-clean run into isolation-not-proven.
        # Receipt chk-96de3cdd0431ab5ad041 (round 3) extends that to the
        # live/foreign adapter-health refresh — pin it so it cannot regress.
        self.assertIn("adapter-health.json", runner.LIVE_OWNED_PATHS)
        live_paths = self._live_owned_paths()
        writes = "; ".join(f"open({str(path)!r}, 'w').write('live')" for path in live_paths)
        self.write_policy([{
            "id": "live-writer",
            "argv": ["{python}", "-c", writes],
            "parser": "exit-code", "timeout_seconds": 60, "required": True,
        }])
        self.commit("live writer")
        receipt = self.run_checks()
        self.assertEqual(receipt["state_guard"]["changed_count"], 0)
        self.assertEqual(receipt["state_guard"]["changed_paths"], [])
        self.assertEqual(receipt["verdict"], runner.PASS)

    def test_live_owned_exclusion_does_not_weaken_the_guard(self):
        # The same run also writes a path nobody owns: it must still be
        # reported, still set changed_count, and still fail closed — and the
        # live-owned paths must not appear in the report.
        live_paths = self._live_owned_paths()
        other = (self.repo / ".cosmos" / "polluted.txt").resolve()
        writes = "; ".join(f"open({str(path)!r}, 'w').write('live')" for path in live_paths)
        self.write_policy([{
            "id": "mixed-writer",
            "argv": ["{python}", "-c", f"{writes}; open({str(other)!r}, 'w').write('x')"],
            "parser": "exit-code", "timeout_seconds": 60, "required": True,
        }])
        self.commit("mixed writer")
        receipt = self.run_checks()
        self.assertEqual(receipt["state_guard"]["changed_paths"], ["polluted.txt"])
        self.assertEqual(receipt["state_guard"]["changed_count"], 1)
        self.assertEqual(receipt["verdict"], runner.UNKNOWN)
        # Explicit: the round-3 adapter-health write is excluded, like the rest.
        self.assertNotIn("adapter-health.json", receipt["state_guard"]["changed_paths"])
        for rel in runner.LIVE_OWNED_PATHS:
            self.assertNotIn(rel, receipt["state_guard"]["changed_paths"])

    def test_malformed_policy_is_config_error(self):
        path = self.repo / runner.POLICY_RELATIVE_PATH
        path.write_text(json.dumps({"schema": runner.POLICY_SCHEMA, "profiles": {"standard": {"checks": [{"id": "x"}]}}}), encoding="utf-8")
        self.commit("bad policy")
        with self.assertRaises(runner.CheckRunnerConfigError):
            self.run_checks()


class ReceiptTests(CheckRunnerTestBase):
    def test_receipt_written_and_verifiable(self):
        receipt = self.run_checks()
        on_disk = json.loads((self.receipts / f"{receipt['receipt_id']}.json").read_text(encoding="utf-8"))
        ok, _ = runner.verify_receipt(on_disk)
        self.assertTrue(ok)

    def test_full_log_retains_early_output_the_tail_dropped(self):
        # Final regression round 2 (chk-1d433ed21c46e235729b): tracebacks that
        # scroll past the 4000-char tail are unattributable. The full log must
        # keep the head of the run while the tail (and the receipt's digest-
        # stable output_tail field) stays exactly as before.
        noisy = (
            'import unittest\nprint("EARLY_MARKER " + "z" * 6000)\n\n'
            "class Noisy(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertTrue(True)\n"
        )
        (self.repo / "tests" / "test_noisy.py").write_text(noisy, encoding="utf-8")
        self.commit("noisy suite")
        receipt = self.run_checks()
        self.assertEqual(receipt["verdict"], runner.PASS)
        check = receipt["checks"][0]
        self.assertEqual(len(check["output_tail"]), runner.LOG_TAIL_CHARS)
        self.assertNotIn("EARLY_MARKER", check["output_tail"])
        logs_dir = self.receipts / receipt["receipt_id"]
        tail_log = (logs_dir / f"{check['id']}.tail.log").read_text(encoding="utf-8")
        full_log = (logs_dir / f"{check['id']}.full.log").read_text(encoding="utf-8")
        self.assertNotIn("EARLY_MARKER", tail_log)
        self.assertIn("EARLY_MARKER", full_log)
        self.assertIn("test_ok", full_log)
        # The full log is the same stream the receipt's tail was cut from
        # (both normalized: write_text applies platform newline translation).
        self.assertTrue(
            full_log.replace("\r\n", "\n").endswith(check["output_tail"].replace("\r\n", "\n"))
        )

    def test_tampered_receipt_detected(self):
        receipt = self.run_checks()
        receipt["verdict"] = runner.PASS
        receipt["checks"][0]["failures"] = 0
        receipt["target"]["commit"] = "0" * 40
        ok, message = runner.verify_receipt(receipt)
        self.assertFalse(ok, message)

    def test_cli_exit_codes(self):
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            self.assertEqual(runner.main(["run", "--repo", str(self.repo), "--json"]), 0)
            (self.repo / "tests" / "test_sample.py").write_text(FAILING_TEST, encoding="utf-8")
            self.assertEqual(runner.main(["run", "--repo", str(self.repo)]), 1)
            self.assertEqual(runner.main(["run", "--repo", str(self.repo), "--profile", "nope"]), runner.EXIT_CONFIG_ERROR)
        self.assertIn("VERDICT: FAIL", sink.getvalue())


class RatchetTests(CheckRunnerTestBase):
    def _failing_baseline(self) -> dict:
        (self.repo / "tests" / "test_sample.py").write_text(FAILING_TEST, encoding="utf-8")
        self.commit("baseline with one known failure")
        return self.run_checks()

    def test_same_failures_pass_ratchet(self):
        baseline = self._failing_baseline()
        receipt = self.run_checks(baseline=baseline, gate="ratchet")
        self.assertEqual(receipt["verdict"], runner.FAIL)
        self.assertEqual(receipt["gate_verdict"], runner.PASS)
        self.assertEqual(receipt["ratchet"]["new_failures"], {})

    def test_new_failure_fails_ratchet(self):
        baseline = self._failing_baseline()
        (self.repo / "tests" / "test_more.py").write_text(
            "import unittest\nclass U(unittest.TestCase):\n    def test_new_regression(self):\n        self.fail('regressed')\n",
            encoding="utf-8",
        )
        receipt = self.run_checks(baseline=baseline, gate="ratchet")
        self.assertEqual(receipt["gate_verdict"], runner.FAIL)
        new = receipt["ratchet"]["new_failures"]["suite"]
        self.assertEqual(len(new), 1)
        self.assertIn("test_new_regression", new[0])

    def test_ratchet_requires_baseline(self):
        with self.assertRaises(runner.CheckRunnerConfigError):
            self.run_checks(gate="ratchet")

    def test_unmatched_counts_are_counted_per_check(self):
        self.assertEqual(
            runner._unmatched_counts(
                {"failures": 2, "errors": 1, "failing_tests": ["a", "a", "b"]}
            ),
            1,
        )
        self.assertEqual(runner._unmatched_counts({"failures": 0, "errors": 0}), 0)
        self.assertEqual(runner._unmatched_counts({}), 0)

    def test_unmatched_failure_counts_may_not_grow(self):
        # Same named failing ids as the baseline, but one more aggregate
        # failure than the parser could name: the extra, unidentified failure
        # must fail the ratchet rather than hide behind the stable named set.
        baseline = self._failing_baseline()
        self.assertEqual(runner._unmatched_counts(baseline["checks"][0]), 0)
        current = dict(baseline)
        current["checks"] = [dict(baseline["checks"][0], failures=2)]
        ratchet = runner.ratchet_compare(current, baseline)
        self.assertEqual(ratchet["verdict"], runner.FAIL)
        added = ratchet["new_failures"]["suite"]
        self.assertTrue(
            any("unidentified failure/error count" in entry for entry in added),
            added,
        )
        self.assertTrue(
            any("unmatched failure/error counts grew" in r for r in ratchet["reasons"]),
            ratchet["reasons"],
        )

    def test_stable_unmatched_counts_and_named_set_pass_ratchet(self):
        # Equal unmatched counts on both sides means no *new* problem: the
        # comparison accounts for the counts (no growth) and the names (no add).
        baseline = self._failing_baseline()
        legacy = dict(baseline, checks=[dict(baseline["checks"][0], failures=2)])
        current = dict(legacy, checks=[dict(legacy["checks"][0], failures=2)])
        ratchet = runner.ratchet_compare(current, legacy)
        self.assertEqual(ratchet["verdict"], runner.PASS)
        self.assertEqual(ratchet["new_failures"], {})

    def test_unknown_current_result_never_passes_ratchet(self):
        baseline = self._failing_baseline()
        current = dict(baseline)
        current["checks"] = [dict(baseline["checks"][0], verdict=runner.UNKNOWN, failing_tests=[])]
        self.assertEqual(runner.ratchet_compare(current, baseline)["verdict"], runner.UNKNOWN)


class _FakeAdapter(runner.ForgeAdapter):
    name = "fake"

    def __init__(self, runs):
        self._runs = runs

    def check_runs(self, repo, sha):
        return self._runs


class CorroborationTests(CheckRunnerTestBase):
    def test_divergent_ci_is_flagged(self):
        receipt = self.run_checks(adapter=_FakeAdapter([{"name": "ci", "status": "completed", "conclusion": "failure"}]))
        self.assertEqual(receipt["verdict"], runner.PASS)
        self.assertEqual(receipt["ci"]["status"], "DIVERGENT")

    def test_unavailable_ci_is_never_agreement(self):
        receipt = self.run_checks(adapter=_FakeAdapter(None))
        self.assertEqual(receipt["ci"]["status"], "UNAVAILABLE")

    def test_uncommitted_snapshot_has_no_ci(self):
        (self.repo / "extra.txt").write_text("x", encoding="utf-8")
        receipt = self.run_checks(adapter=_FakeAdapter([]))
        self.assertEqual(receipt["ci"]["status"], "NOT_APPLICABLE")


class FullLogTests(unittest.TestCase):
    def test_full_log_written_verbatim_when_under_the_cap(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cosmos-full-log-") as tmp:
            path = Path(tmp) / "suite.full.log"
            self.assertTrue(runner.write_full_log(path, "exact output\n"))
            self.assertEqual(path.read_text(encoding="utf-8"), "exact output\n")

    def test_full_log_truncation_keeps_head_and_tail_with_marker(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cosmos-full-log-") as tmp:
            path = Path(tmp) / "suite.full.log"
            body = "HEADMARK" + "a" * (700_000) + "TAILMARK"
            self.assertTrue(runner.write_full_log(path, body, max_bytes=100_000))
            size = path.stat().st_size
            self.assertLessEqual(size, 100_000 + 400, size)
            data = path.read_text(encoding="utf-8")
            self.assertIn("HEADMARK", data)   # early-test output survives
            self.assertIn("TAILMARK", data)   # final summary survives
            self.assertIn("full log truncated", data)
            self.assertIn("bytes omitted", data)

    def test_full_log_failure_is_swallowed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cosmos-full-log-") as tmp:
            missing = Path(tmp) / "no-such-dir" / "nested" / "suite.full.log"
            self.assertFalse(runner.write_full_log(missing, "x"))

    def test_receipt_fields_do_not_carry_the_full_log(self) -> None:
        # Diagnosis lives in the log file; receipt fields (and digests) are
        # unchanged, so baselines stay comparable.
        result = runner.CheckResult(
            id="suite", argv=("x",), parser="unittest", required=True, verdict=runner.PASS,
            exit_code=0, duration_seconds=1.0, timed_out=False, tests_run=1,
            failures=0, errors=0, skipped=0, failing_tests=[], reasons=[],
            output_tail="tail", output_full="FULL",
        )
        self.assertNotIn("output_full", result.to_dict())
        self.assertEqual(runner.CheckResult.from_dict(result.to_dict()).output_full, "")
        self.assertEqual(runner.CheckResult.from_dict(result.to_payload_dict()).output_full, "FULL")


class StreamingExecutionTests(unittest.TestCase):
    def test_execute_observes_output_while_the_child_runs(self) -> None:
        # Regression guard for the buffered-communicate defect: lines must be
        # visible to the caller while the child is still producing them, the
        # start pid must be reported for progress/health sampling, and ticks
        # must fire during execution.
        seen: list[str] = []
        marks: list[float] = []
        ticks: list[int] = []
        pids: list[int] = []
        argv = [
            sys.executable, "-u", "-c",
            (
                "import time\n"
                "print('line 0')\n"
                "time.sleep(1.5)\n"
                "print('line 1')\n"
            ),
        ]
        with tempfile.TemporaryDirectory(prefix="cosmos-stream-test-") as tmp:
            started = time.monotonic()
            exit_code, output, timed_out, launch_error = runner._execute(
                argv, Path(tmp), dict(os.environ), 60,
                on_line=lambda line: (seen.append(line), marks.append(time.monotonic())),
                on_tick=lambda: ticks.append(1),
                tick_seconds=0.1,
                on_start=pids.append,
            )
            elapsed = time.monotonic() - started
        self.assertEqual(exit_code, 0)
        self.assertFalse(timed_out)
        self.assertIsNone(launch_error)
        self.assertIn("line 0", output)
        self.assertIn("line 1", output)
        self.assertTrue(pids and isinstance(pids[0], int))
        # 'line 0' is emitted immediately but the child sleeps 1.5s before
        # 'line 1': a buffered implementation would surface both at the end.
        first_mark = marks[0] - started
        self.assertLess(first_mark, elapsed - 0.7, "output was buffered until exit")
        self.assertGreaterEqual(len(ticks), 1)

    def test_execute_timeout_still_kills_and_returns_partial_output(self) -> None:
        argv = [
            sys.executable, "-u", "-c",
            "import sys, time\nprint('before hang')\nsys.stdout.flush()\ntime.sleep(30)\n",
        ]
        with tempfile.TemporaryDirectory(prefix="cosmos-stream-timeout-") as tmp:
            started = time.monotonic()
            _exit_code, output, timed_out, launch_error = runner._execute(
                argv, Path(tmp), dict(os.environ), 2,
            )
            elapsed = time.monotonic() - started
        self.assertTrue(timed_out)
        self.assertIsNone(launch_error)
        self.assertIn("before hang", output)
        self.assertLess(elapsed, 20, "timeout was not enforced promptly")


class ParserTests(unittest.TestCase):
    def test_unittest_parser_handles_py310_and_py311_formats(self):
        output = (
            "FAIL: test_a (pkg.mod.Case)\n"
            "ERROR: test_b (pkg.mod.Case.test_b)\n"
            "----------------------------------------------------------------------\n"
            "Ran 7 tests in 0.5s\n\nFAILED (failures=1, errors=1, skipped=2)\n"
        )
        parsed = runner.parse_unittest(output)
        self.assertEqual(parsed["tests_run"], 7)
        self.assertEqual(parsed["failures"], 1)
        self.assertEqual(parsed["errors"], 1)
        self.assertEqual(parsed["skipped"], 2)
        self.assertEqual(parsed["failing_tests"], ["pkg.mod.Case.test_a", "pkg.mod.Case.test_b"])

    def test_unittest_parser_keeps_names_and_locations_with_spaces(self):
        # Regression: the old `(\S+)` name group silently dropped unittest
        # pseudo-tests such as the pollution guard's "repository .cosmos
        # unchanged (cosmos pollution guard)", producing aggregate counts that
        # exceeded the named failing ids (the v7 receipt's 9-vs-8 off-by-one).
        output = (
            "FAIL: duplicate markers found (tracker render guard)\n"
            "ERROR: repository .cosmos unchanged (cosmos pollution guard)\n"
            "FAIL: test_a (pkg.mod.Case)\n"
            "----------------------------------------------------------------------\n"
            "Ran 9 tests in 0.5s\n\nFAILED (failures=2, errors=1)\n"
        )
        parsed = runner.parse_unittest(output)
        self.assertEqual(parsed["tests_run"], 9)
        self.assertEqual(parsed["failures"], 2)
        self.assertEqual(parsed["errors"], 1)
        self.assertEqual(
            parsed["failing_tests"],
            [
                "cosmos pollution guard.repository .cosmos unchanged",
                "pkg.mod.Case.test_a",
                "tracker render guard.duplicate markers found",
            ],
        )
        # Every aggregate failure/error is attributable: no blind spot remains.
        self.assertEqual(runner._unmatched_counts(parsed), 0)

    def test_pytest_parser(self):
        output = "FAILED tests/test_x.py::test_one - assert 0\n===== 1 failed, 3 passed, 1 skipped in 0.12s =====\n"
        parsed = runner.parse_pytest(output)
        self.assertEqual(parsed["tests_run"], 4)
        self.assertEqual(parsed["failures"], 1)
        self.assertEqual(parsed["failing_tests"], ["tests/test_x.py::test_one"])

    def test_reserved_windows_names_detected(self):
        self.assertIn("nul", runner.WINDOWS_RESERVED_NAMES)
        self.assertIn("com1", runner.WINDOWS_RESERVED_NAMES)


if __name__ == "__main__":
    unittest.main()
