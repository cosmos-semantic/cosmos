"""cosmos_proc.run(..., stop_owned_tree_on_timeout=True): opt-in, consumed by the wrapper, and on timeout the parent and
every process it started are stopped and awaited, with subprocess.run's results and timeout semantics kept."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_proc as subprocess


def _parent_with_child(child_pid_file: Path, sentinel: Path, child_sleep: float = 6.0) -> list[str]:
    """A parent that starts a child sharing nothing but its tree, says something, and outlives any short timeout. The
    child writes ``sentinel`` after ``child_sleep`` seconds unless it is stopped first."""
    child = "\n".join(["import os, time", f"open({str(child_pid_file)!r}, 'w').write(str(os.getpid()))",
                       f"time.sleep({child_sleep})", f"open({str(sentinel)!r}, 'w').write('outlived the timeout')"])
    parent = "\n".join(["import sys, time", "from tools import cosmos_proc",
                        f"cosmos_proc.Popen([sys.executable, '-c', {child!r}])",
                        "print('partial: child started', flush=True)",
                        "print('partial: on stderr', file=sys.stderr, flush=True)", "time.sleep(60)"])
    return [sys.executable, "-c", parent]


class OwnedTreeRunTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-owned-tree-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = str(Path(__file__).resolve().parents[2])

    def wait_for(self, path: Path, seconds: float = 10.0) -> None:
        end = time.monotonic() + seconds
        while not path.is_file() and time.monotonic() < end:
            time.sleep(0.05)

    def test_success_is_subprocess_runs_result(self):
        done = subprocess.run([sys.executable, "-c", "print('done')"], capture_output=True, text=True, timeout=60,
                              stop_owned_tree_on_timeout=True)
        self.assertIsInstance(done, subprocess.CompletedProcess)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "done\n", ""))
        self.assertEqual(done.args[0], sys.executable)

    def test_failure_keeps_its_exit_status_and_output(self):
        argv = [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, stop_owned_tree_on_timeout=True)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (3, "out\n", "err\n"))
        with self.assertRaises(subprocess.CalledProcessError) as raised:
            subprocess.run(argv, capture_output=True, text=True, timeout=60, check=True, stop_owned_tree_on_timeout=True)
        self.assertEqual((raised.exception.returncode, raised.exception.output, raised.exception.stderr),
                         (3, "out\n", "err\n"))

    def test_input_reaches_the_process(self):
        done = subprocess.run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"], input="ping",
                              capture_output=True, text=True, timeout=60, stop_owned_tree_on_timeout=True)
        self.assertEqual(done.stdout, "PING\n")

    def assert_timeout_stops_the_tree(self):
        child_pid_file, sentinel = self.root / "child.pid", self.root / "sentinel.txt"
        bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            subprocess.run(_parent_with_child(child_pid_file, sentinel), cwd=self.repo, capture_output=True, text=True,
                           timeout=2, env={**__import__("os").environ, "PYTHONPATH": self.repo},
                           stop_owned_tree_on_timeout=True)
        exc = raised.exception
        self.assertLess(time.monotonic() - started, 5, "the timeout waited for the child instead of stopping it")
        self.assertEqual(exc.timeout, 2)
        self.assertEqual(exc.cmd[0], sys.executable)
        self.assertIn("partial: child started", exc.stdout or "")
        self.assertIn("partial: on stderr", exc.stderr or "")
        self.assertIs(exc.owned_tree_stopped, True)
        self.wait_for(child_pid_file, 1)
        self.assertTrue(child_pid_file.is_file(), "the parent never started its child")
        self.assertFalse(subprocess.is_alive(int(child_pid_file.read_text())), "the child kept running")
        time.sleep(max(0.0, started + 8 - time.monotonic()))  # past the moment the child would have written
        self.assertFalse(sentinel.exists(), "the child outlived the timeout")
        self.assertIsNone(bystander.poll(), "a process the run does not own was stopped")

    def test_timeout_stops_and_awaits_the_parent_and_its_descendants(self):
        self.assert_timeout_stops_the_tree()

    @unittest.skipUnless(sys.platform == "win32", "the job-object fallback is Windows only")
    def test_timeout_without_a_job_object_stops_the_descendants_from_the_process_table(self):
        with mock.patch.object(subprocess, "_job_create", return_value=None):
            self.assert_timeout_stops_the_tree()

    def test_existing_calls_keep_subprocess_runs_own_path(self):
        done = subprocess.CompletedProcess(["x"], 0, "", "")
        for extra in ({}, {"stop_owned_tree_on_timeout": False}):
            with self.subTest(extra=extra), mock.patch.object(subprocess._sp, "run", return_value=done) as std_run, \
                    mock.patch.object(subprocess, "_run_owning_tree") as owning:
                self.assertIs(subprocess.run(["x"], capture_output=True, timeout=5, **extra), done)
                owning.assert_not_called()
                self.assertEqual(std_run.call_args.args, (["x"],))
                self.assertNotIn("stop_owned_tree_on_timeout", std_run.call_args.kwargs)
                self.assertEqual((std_run.call_args.kwargs["capture_output"], std_run.call_args.kwargs["timeout"]),
                                 (True, 5))

    def test_the_option_is_never_passed_to_subprocess(self):
        seen: list[dict] = []
        original = subprocess._sp.Popen.__init__

        def spy(self_, *args, **kwargs):
            seen.append(dict(kwargs))
            original(self_, *args, **kwargs)

        with mock.patch.object(subprocess._sp.Popen, "__init__", spy), \
                mock.patch.object(subprocess._sp, "run", side_effect=AssertionError("the opt-in path used run")):
            done = subprocess.run([sys.executable, "-c", "pass"], timeout=60, stop_owned_tree_on_timeout=True)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(len(seen), 1)
        self.assertNotIn("stop_owned_tree_on_timeout", seen[0])


class _Posix:
    """os as a POSIX host sees it for the owned-tree stop: killpg reaches a group that still exists (its members are
    zombies an unreaping PID 1 never collects, or live processes), and every other name is the real os."""

    name = "posix"

    def __init__(self):
        self.signals = []

    def killpg(self, pgid, sig):
        self.signals.append(sig)  # the group never disappears: zombies keep it in the process table

    def __getattr__(self, attr):
        return getattr(os, attr)


class _ReapedParent:
    """The direct parent, already reaped: wait returns at once, so a loop that only waits on it would spin."""

    pid = 4242

    def __init__(self):
        self.waits = 0

    def wait(self, timeout=None):
        self.waits += 1
        return -9

    def poll(self):
        return -9

    def kill(self):
        pass


class PosixGroupStopTests(unittest.TestCase):
    """The PR #398 review finding (POSIX): after killpg, a group whose members are zombies has stopped executing, yet
    os.killpg(pgid, 0) still succeeds for it. The stop must judge the members' states, not the group's existence, and must
    not busy-spin once the parent is reaped. Simulated POSIX host: a disposable /proc fixture (pid/stat files) and a
    killpg stand-in; this Windows checkout cannot run a Linux container whose PID 1 does not reap."""

    def proc_root(self, members):
        root = Path(tempfile.mkdtemp(prefix="cosmos-fake-proc-"))
        self.addCleanup(__import__("shutil").rmtree, root, True)
        for pid, state, pgrp in members:
            (root / str(pid)).mkdir()
            (root / str(pid) / "stat").write_text(f"{pid} (py thon) {state} 1 {pgrp} {pgrp} 0 -1 4194560 0 0\n",
                                                  encoding="utf-8")
        (root / "self").mkdir()  # not a process directory
        return root

    def stop(self, members, grace=1.0):
        fake_os, parent = _Posix(), _ReapedParent()
        root = self.proc_root(members)
        tree = subprocess._OwnedTree()
        with mock.patch.object(subprocess, "os", fake_os), \
                mock.patch.object(subprocess.signal, "SIGKILL", 9, create=True), \
                mock.patch.object(subprocess, "_PROC_ROOT", str(root), create=True):
            started = time.monotonic()
            stopped = tree.stop(parent, time.monotonic() + grace)
            elapsed = time.monotonic() - started
        return stopped, elapsed, parent, fake_os

    def test_a_group_of_zombies_is_stopped_at_once(self):
        stopped, elapsed, _parent, fake_os = self.stop([(4242, "Z", 4242), (4243, "Z", 4242), (777, "S", 777)])
        self.assertIn(9, fake_os.signals, "the whole group was signalled")
        self.assertTrue(stopped, "zombies have stopped executing: the owned tree is stopped")
        self.assertLess(elapsed, 0.5, "the stop waited out the grace period for zombies")

    def test_a_running_member_keeps_the_tree_unstopped_without_spinning(self):
        stopped, elapsed, parent, _fake_os = self.stop([(4242, "Z", 4242), (4244, "S", 4242)], grace=1.0)
        self.assertFalse(stopped, "a member that still runs means the tree is not stopped")
        self.assertGreaterEqual(elapsed, 0.9, "the bounded wait lasts its grace period")
        self.assertLess(parent.waits, 100, "the loop busy-spun on an already reaped parent")

    def test_a_group_that_is_gone_is_stopped(self):
        stopped, elapsed, _parent, _fake_os = self.stop([(777, "S", 777)])
        self.assertTrue(stopped)
        self.assertLess(elapsed, 0.5)


class _PosixKill(_Posix):
    """A POSIX host whose kill(pid, 0) reports which pids still exist (a zombie still exists until it is reaped). kill is
    never the real one: on Windows os.kill(pid, 0) would send CTRL_C_EVENT instead of probing."""

    def __init__(self, existing):
        super().__init__()
        self.existing = set(existing)

    def kill(self, pid, sig):
        if pid not in self.existing:
            raise ProcessLookupError(pid)


class PosixLivenessTests(unittest.TestCase):
    """is_alive on POSIX: a zombie has exited (it only awaits reaping by its parent, or by a PID 1 that may never reap it),
    so it is not alive, although kill(pid, 0) still succeeds for it. Found on real Linux (PR #410 R1): the owned tree was
    stopped, yet the check counted the unreaped child as running. Simulated here with a /proc fixture; the real-process
    control runs in the Linux container."""

    def alive(self, pid, members, existing=None, proc=True):
        root = PosixGroupStopTests.proc_root(self, members) if proc else Path(tempfile.gettempdir()) / "cosmos-no-proc-x"
        with mock.patch.object(subprocess, "os", _PosixKill(existing if existing is not None else [m[0] for m in members])), \
                mock.patch.object(subprocess, "_PROC_ROOT", str(root), create=True):
            return subprocess.is_alive(pid)

    def test_a_zombie_is_not_alive(self):
        self.assertFalse(self.alive(501, [(501, "Z", 501)]))

    def test_a_dead_entry_is_not_alive(self):
        self.assertFalse(self.alive(501, [(501, "X", 501)]))

    def test_a_running_or_sleeping_process_is_alive(self):
        for state in ("R", "S", "D", "T"):
            with self.subTest(state=state):
                self.assertTrue(self.alive(501, [(501, state, 501)]))

    def test_a_process_that_does_not_exist_is_not_alive(self):
        self.assertFalse(self.alive(501, [], existing=[]))

    def test_a_process_reaped_between_the_probe_and_the_read_is_not_alive(self):
        self.assertFalse(self.alive(501, [], existing=[501]))

    def test_without_proc_existence_still_decides(self):
        self.assertTrue(self.alive(501, [], existing=[501], proc=False))


if __name__ == "__main__":
    unittest.main()
