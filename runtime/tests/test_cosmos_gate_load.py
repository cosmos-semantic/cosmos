"""X-018 (a failed check's evidence shows the failing line) and X-020 (a timing-sensitive check waits for a quiet machine and
names the outside processes; the gate's heavy jobs run at below-normal priority). Real processes and a real temporary git
repository; the load is real CPU burned by real outside processes. H-22, H-23 and H-30 are replaced by these checks."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from runtime.tests.gate_local_support import (BURN, controlled_outside_load, isolated_gate_env, outside_burners,
                                              stop_pids)
from tools import cosmos_gate as gate
from tools import cosmos_gate_load as load
from tools import cosmos_proc as subprocess

REPO = Path(__file__).resolve().parents[2]
GIT_WARNING = ("warning: in the working copy of 'docs/note.md', CRLF will be replaced by LF the next time Git touches it\n"
               "The file will have its original line endings in your working directory\n")


class FailureTailTests(unittest.TestCase):
    def test_git_line_ending_warnings_are_dropped_and_the_failing_line_is_kept(self):
        output = ("FAIL: test_price (tests.test_pricing.T.test_price)\nTraceback (most recent call last):\n"
                  '  File "tests/test_pricing.py", line 9, in test_price\n    self.assertEqual(price(3), 6)\n'
                  "AssertionError: 9 != 6\n" + GIT_WARNING * 40)
        tail = load.failure_tail(output)
        self.assertIn("AssertionError: 9 != 6", tail)
        self.assertIn("FAIL: test_price", tail)
        self.assertNotIn("CRLF will be replaced", tail)
        self.assertNotIn("original line endings", tail)
        self.assertLessEqual(len(tail), load.TAIL_CHARS)

    def test_the_old_tail_lost_the_failing_line(self):
        output = "AssertionError: 9 != 6\n" + GIT_WARNING * 40
        self.assertNotIn("AssertionError", output[-400:], "the last 400 characters were only git's warnings (X-018)")
        self.assertIn("AssertionError", load.failure_tail(output))

    def test_a_long_failure_stays_within_the_limit_and_keeps_its_end(self):
        output = "".join(f"line {n}\n" for n in range(3000)) + "AssertionError: boom\nthe last line\n"
        tail = load.failure_tail(output, 600)
        self.assertLessEqual(len(tail), 600)
        self.assertIn("AssertionError: boom", tail)
        self.assertIn("the last line", tail)

    def test_output_with_no_failure_marker_keeps_its_end(self):
        tail = load.failure_tail("a\nb\nexit with a message nobody classified\n")
        self.assertIn("exit with a message nobody classified", tail)

    def test_git_lf_notice_warnings_do_not_hide_a_trailing_error(self):
        output = ("ERROR: test_boom (tests.T)\nTraceback (most recent call last):\n"
                  "RuntimeError: bad config\n"
                  + "warning: LF will be replaced by CRLF in file.txt.\n" * 40)
        tail = load.failure_tail(output)
        self.assertIn("ERROR: test_boom", tail)
        self.assertIn("RuntimeError: bad config", tail)
        self.assertNotIn("LF will be replaced", tail)

    def test_a_real_failed_check_through_the_gate_shows_its_failing_line_not_git_warnings(self):
        # a real git repository with autocrlf on and LF files: `git add` prints the warnings, as it does on the owner's machine
        temp = Path(tempfile.mkdtemp(prefix="cosmos-tail-"))
        self.addCleanup(shutil.rmtree, temp, True)
        script = temp / "check.py"
        script.write_text(textwrap.dedent(r'''
            import subprocess, sys
            sys.stderr.write("AssertionError: price(3) is 9, expected 6\n")
            sys.stderr.flush()
            subprocess.run(["git", "-c", "core.autocrlf=true", "-c", "core.safecrlf=warn", "add", "-A"], check=False)
            sys.exit(1)
        '''), encoding="utf-8")
        work = temp / "wt"
        work.mkdir()
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t.invalid"}
        subprocess.run(["git", "init", "-q"], cwd=str(work), check=True, env=env, capture_output=True)
        for n in range(30):
            (work / f"f{n}.txt").write_bytes(b"one\ntwo\n")  # LF files: autocrlf=true warns that LF becomes CRLF
        raw = subprocess.run([sys.executable, str(script)], cwd=str(work), capture_output=True, text=True)
        self.assertNotIn("AssertionError", (raw.stdout + raw.stderr)[-400:], "the old 400-character tail lost the line")
        (work / ".git" / "index").unlink()  # so the gate's run meets the same warnings again
        result = gate.run_step({"name": "t", "kind": "required", "argv": [sys.executable, str(script)]}, work, 120)
        self.assertEqual(result["status"], "fail")
        self.assertIn("AssertionError: price(3) is 9, expected 6", result["tail"])
        self.assertNotIn("will be replaced", result["tail"])

    def test_a_passing_check_keeps_the_short_tail(self):
        result = gate.run_step({"name": "t", "kind": "required", "argv": [sys.executable, "-c", "print('x' * 1000)"]},
                               REPO, 60)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(len(result["tail"]), 400)


def burners(seconds: float, count: int | None = None):
    """One CPU-burning process per core (outside the gate's tree when the caller names another root)."""
    count = count or min(os.cpu_count() or 2, 8)
    return [subprocess.Popen([sys.executable, "-c", BURN, str(seconds)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL) for _ in range(count)]


def stop(procs):
    for proc in procs:
        proc.kill()
    for proc in procs:
        proc.wait(timeout=30)


class OutsideLoadTests(unittest.TestCase):
    """The load is measured over real processes. The 'gate's own tree' is a sleeping process here, so the burners the test
    starts count as outside, as another program on the owner's machine does."""

    def setUp(self):
        self.root = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], stdin=subprocess.DEVNULL)
        self.addCleanup(stop, [self.root])
        self.started: list = []

    def start(self, seconds, count=None):
        procs = burners(seconds, count)
        self.started += procs
        self.addCleanup(stop, procs)
        return procs

    def test_a_quiet_machine_is_waited_for_zero_samples_beyond_the_first(self):
        # no burner: whatever else this machine does, a limit of 100% cannot be exceeded
        wait = load.wait_for_quiet(max_wait_s=30, quiet_pct=100.0, window_s=0.5, root=self.root.pid)
        self.assertTrue(wait["quiet"])
        self.assertEqual(wait["samples"], 1)
        self.assertTrue(load.describe(wait).startswith("machine quiet at the start"))

    def test_outside_processes_are_measured_and_named(self):
        procs = self.start(12)
        time.sleep(1.0)
        measured = load.sample(1.5, root=self.root.pid)
        named = {row["pid"] for row in measured["top"]}
        self.assertTrue(named & {p.pid for p in procs}, f"the burners are named: {measured['top']}")
        self.assertGreater(measured["outside_pct"], 40.0, f"{len(procs)} busy processes on {measured['cores']} cores")

    def test_the_gates_own_processes_are_not_outside_load(self):
        mine = self.start(12)
        time.sleep(1.0)
        measured = load.sample(1.5, root=os.getpid())  # the burners are this test's children: its own tree
        self.assertFalse({row["pid"] for row in measured["top"]} & {p.pid for p in mine})

    def test_the_wait_ends_when_the_outside_load_ends_and_names_who_used_the_machine(self):
        procs = self.start(8)
        time.sleep(2.0)  # the burners have started
        started = time.time()
        with controlled_outside_load(self.root.pid, [p.pid for p in procs]):
            wait = load.wait_for_quiet(max_wait_s=120, quiet_pct=1.0, window_s=1.0, root=self.root.pid)
        self.assertTrue(wait["quiet"], load.describe(wait))
        self.assertGreater(wait["samples"], 1, "the machine was busy at the start, so the gate waited")
        self.assertGreater(wait["waited_s"], 1.0)
        self.assertLess(time.time() - started, 100)
        text = load.describe(wait)
        self.assertIn("waited", text)
        self.assertTrue(any(f"pid {p.pid}" in text for p in procs), text)

    def test_the_wait_is_bounded_and_the_evidence_says_the_machine_was_busy(self):
        self.start(30)
        time.sleep(2.0)
        wait = load.wait_for_quiet(max_wait_s=3, quiet_pct=1.0, window_s=1.0, root=self.root.pid)
        self.assertFalse(wait["quiet"])
        self.assertLess(wait["waited_s"], 20)
        text = load.describe(wait)
        self.assertIn("still busy", text)
        self.assertIn("a failure may be this load, not the code", text)

    def test_only_checks_that_measure_a_latency_wait(self):
        self.assertTrue(load.is_timing_sensitive({"argv": ["powershell.exe", "-File", "scripts/demo/w_watchdog.ps1", "-NoModel"]}))
        self.assertTrue(load.is_timing_sensitive({"argv": [sys.executable, "-m", "unittest", "runtime.tests.test_cosmos_watchdog"]}))
        self.assertTrue(load.is_timing_sensitive({"argv": [sys.executable, "scripts/demo/speed_limits.py"]}))
        self.assertFalse(load.is_timing_sensitive({"argv": [sys.executable, "scripts/demo/g_gate_run.py"]}))
        self.assertFalse(load.is_timing_sensitive({"argv": [sys.executable, "-m", "unittest", "runtime.tests.test_cosmos_gate"]}))


class GateWaitsForTimingChecksTests(unittest.TestCase):
    """The gate's own run_checks: a timing-sensitive check waits and records who used the machine; another check does not."""

    def setUp(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-load-run-"))
        self.addCleanup(shutil.rmtree, temp, True)
        self.work = temp / "wt"
        self.work.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=str(self.work), check=True, capture_output=True)
        self.temp = temp
        env = mock.patch.dict(os.environ, isolated_gate_env(temp / "home", COSMOS_GATE_QUIET_MAX_WAIT_S="60",
                                                            COSMOS_GATE_QUIET_WINDOW_S="1"))
        env.start()
        self.addCleanup(env.stop)

    def run_steps(self, steps):
        return gate.run_checks({"required": steps, "holdout": None, "real_projects": []}, steps, self.work,
                               time.time() + 600, self.temp / "cache.git")

    def test_a_timing_check_waits_for_the_load_to_end_and_the_other_check_does_not(self):
        pids = outside_burners(20)
        self.addCleanup(stop_pids, pids)
        time.sleep(2.5)  # the burners have started
        os.environ[load.ENV_QUIET_PCT] = "1.0"
        steps = [{"name": "demo:latency w_watchdog", "kind": "required", "class": "demo",
                  "argv": [sys.executable, "-c", "pass", "w_watchdog"]},
                 {"name": "test:plain", "kind": "required", "class": "test", "argv": [sys.executable, "-c", "pass"]}]
        with controlled_outside_load(os.getpid(), pids):
            results = {r["name"]: r for r in self.run_steps(steps)}
        timing, plain = results["demo:latency w_watchdog"], results["test:plain"]
        self.assertEqual(timing["status"], "pass")
        self.assertIn("waited", timing["load"], timing["load"])
        self.assertTrue(timing["load_quiet"])
        self.assertNotIn("load", plain, "a check that measures no latency does not wait")
        evidence = gate.evidence_markdown({"pr": 1, "sha": "a" * 40, "verdict": "success", "reasons": [], "minutes": 0,
                                           "profile": {}, "ledger": {}, "checks": list(results.values())})
        self.assertIn("Machine load before demo:latency w_watchdog: waited", evidence)

    def test_a_timing_check_that_fails_on_a_busy_machine_says_so_in_its_evidence(self):
        pids = outside_burners(40)
        self.addCleanup(stop_pids, pids)
        time.sleep(2.5)
        with mock.patch.dict(os.environ, {"COSMOS_GATE_QUIET_MAX_WAIT_S": "3", "COSMOS_GATE_QUIET_PCT": "1"}):
            steps = [{"name": "demo:latency w_watchdog", "kind": "required", "class": "demo",
                      "argv": [sys.executable, "-c", "raise AssertionError('p95 61 ms is over 50 ms')", "w_watchdog"]}]
            result = self.run_steps(steps)[0]
        self.assertEqual(result["status"], "fail", "a failure on a busy machine still stands: it is not re-run or hidden")
        self.assertFalse(result["load_quiet"])
        self.assertIn("[machine load: the machine was still busy", result["tail"])
        self.assertIn("AssertionError: p95 61 ms is over 50 ms", result["tail"])


class BelowNormalPriorityTests(unittest.TestCase):
    """When the owner switches it on (COSMOS_GATE_PRIORITY=below_normal) the gate's heavy job, and everything it starts, runs at
    below-normal priority. Off by default."""

    CHILD = ("import sys; from pathlib import Path; from tools import cosmos_gate_fast as f, cosmos_gate_load as l; "
             "from tools import cosmos_proc as sp\n"
             "with f.heavy_job('priority-test', Path(sys.argv[1])) as info:\n"
             "    inner = sp.run([sys.executable, '-c', 'from tools import cosmos_gate_load as l; print(l.priority_class())'],"
             " capture_output=True, text=True)\n"
             "    print(info['priority'], l.priority_class(), inner.stdout.strip(), flush=True)\n")

    def test_the_heavy_job_and_its_children_run_below_normal(self):
        temp = Path(tempfile.mkdtemp(prefix="cosmos-prio-"))
        self.addCleanup(shutil.rmtree, temp, True)
        env = {k: v for k, v in os.environ.items() if k != "COSMOS_GATE_HEAVY"}
        env.update({"PYTHONPATH": str(REPO), "COSMOS_GATE_PRIORITY": "below_normal"})
        done = subprocess.run([sys.executable, "-c", self.CHILD, str(temp)], capture_output=True, text=True, env=env,
                              cwd=str(REPO), timeout=300, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        own, child = done.stdout.strip().splitlines()[-1].split()[-2:]
        self.assertNotIn("unchanged", done.stdout)
        if os.name == "nt":
            self.assertEqual((own, child), (str(0x4000), str(0x4000)), done.stdout)
        else:
            self.assertGreaterEqual(int(own), 5)
            self.assertGreaterEqual(int(child), 5)

    def test_normal_priority_is_the_default(self):
        env = {k: v for k, v in os.environ.items() if k != "COSMOS_GATE_PRIORITY"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertIn("unchanged", load.lower_priority())


class DemoContractTests(unittest.TestCase):
    """X-146: the X-020 demo imports the shared load helpers. A test-only refactor that removes one fails here, in the load
    suite, instead of in the gate's demo step."""

    def test_the_load_demo_imports_the_shared_helpers_it_runs(self):
        path = REPO / "scripts" / "demo" / "x020_load.py"
        spec = importlib.util.spec_from_file_location("x020_load_demo", path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(demo)
        self.assertIs(demo.outside_burners, outside_burners)
        self.assertIs(demo.stop_pids, stop_pids)
        self.assertIs(demo.controlled_outside_load, controlled_outside_load)


if __name__ == "__main__":
    unittest.main()
