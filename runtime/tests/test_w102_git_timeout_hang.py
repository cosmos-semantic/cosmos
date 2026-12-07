"""W1.02 adversarial proof: a non-exiting git child is bounded, killed, and
surfaced as an explicit failure — never success, never an empty/default read.

Scope discipline (W1.02 contract):
  * the hung git substitute is test-local injection (in-process module patch);
    no host git binary, PATH, environment, shim, or registry is touched;
  * each proof drives a real production call site hardened by W1.02 and
    asserts the timeout boundary terminates the child and produces the loud
    failure the caller needs (LC1.8 register row L9, tool-hang);
  * normal-success semantics are asserted unchanged on the real git.

Proofs:
 1. hung git is bounded and the child is killed .......... TestHungGitProofs.test_10_hung_git_bounded_and_killed
 2. observe() never hangs: explicit unreachable (not enforced) . test_20_observe_unreachable_never_hang
 3. certification never binds to a default sha ........... test_30_certification_raises_never_default
 4. handoff never reads [] for a wedged git .............. test_40_handoff_raises_never_empty_list
 5. dependency graph never reads [] for a wedged git ...... test_50_dependency_graph_raises_never_empty_list
 6. check runner fails the snapshot loudly (config error) . test_60_check_runner_config_error_never_snapshot
 7. normal success semantics preserved on the real git .... test_90_normal_success_preserved
"""
from __future__ import annotations

import ctypes
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools import (  # noqa: E402
    cosmos_certification as certification,
    cosmos_check_runner as check_runner,
    cosmos_dependency_graph as dependency_graph,
    cosmos_forge_protection as forge_protection,
)
from runtime.cosmos_runtime.continuity import handoff  # noqa: E402

# Child substitute: a real process that reports its pid and then never exits.
_SLEEPER = (
    "import os, sys, time\n"
    "with open(sys.argv[1], 'w', encoding='utf-8') as fh:\n"
    "    fh.write(str(os.getpid()))\n"
    "    fh.flush()\n"
    "time.sleep(300)\n"
)

_HUNG_TIMEOUT_SECONDS = 1.0   # patched per-module so the proof stays fast
_MAX_ELAPSED_SECONDS = 20.0   # hard wall: anything near this means unbounded


class _WedgedGit:
    """Test-local subprocess stand-in.

    ``run`` swaps any ``["git", ...]`` argv for a real never-exiting child and
    then delegates to the REAL ``subprocess.run`` — so the genuine timeout,
    kill and reap logic under test executes unchanged. Exception classes are
    the real ones so production ``except`` clauses match truthfully.
    """

    TimeoutExpired = subprocess.TimeoutExpired
    CalledProcessError = subprocess.CalledProcessError

    def __init__(self, pidfile: Path) -> None:
        self.pidfile = pidfile
        self.spawned: list[subprocess.Popen] = []

    def __getattr__(self, name: str):
        return getattr(subprocess, name)

    def run(self, cmd, **kwargs):  # noqa: ANN001
        if cmd and str(cmd[0]) == "git":
            cmd = [sys.executable, "-c", _SLEEPER, str(self.pidfile)]
        return subprocess.run(cmd, **kwargs)


def _pid_alive(pid: int) -> bool:
    if os.name == "posix":
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
    # Windows: OpenProcess + GetExitCodeProcess (os.kill(pid, 0) would
    # terminate on Windows — never use it as a liveness probe there).
    PROCESS_SYNCHRONIZE = 0x00100000
    STILL_ACTIVE = 259
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_SYNCHRONIZE, False, pid)
    if not handle:
        return False
    code = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(handle)
    return bool(ok) and code.value == STILL_ACTIVE


def _read_pid(pidfile: Path, deadline: float = 5.0) -> int:
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        try:
            text = pidfile.read_text(encoding="utf-8").strip()
            if text:
                return int(text)
        except OSError:
            pass
        time.sleep(0.05)
    raise AssertionError("hung git substitute never reported a pid")


class TestHungGitProofs(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="w102-hung-git-")
        self.pidfile = Path(self._tmp.name) / "wedged-git.pid"
        self.wedged = _WedgedGit(self.pidfile)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # ------------------------------------------------------------- proofs

    def test_10_hung_git_bounded_and_killed(self) -> None:
        """Real subprocess.run(timeout=) kills the wedged child at the boundary.

        Drives the hardened forge-observer _repo_slug call (raw timeout
        propagation): TimeoutExpired raises inside the timeout window and the
        child pid is dead immediately after — bounded, terminated, explicit
        failure.
        """
        with mock.patch.object(forge_protection, "subprocess", self.wedged), \
                mock.patch.object(forge_protection, "GIT_TIMEOUT", _HUNG_TIMEOUT_SECONDS):
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                forge_protection._repo_slug(_REPO_ROOT)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, _MAX_ELAPSED_SECONDS,
                        f"git child not bounded: {elapsed:.1f}s elapsed")
        pid = _read_pid(self.pidfile)
        time.sleep(0.2)  # allow the kernel to retire the reaped child
        self.assertFalse(_pid_alive(pid), f"wedged git child pid {pid} still alive")

    def test_20_observe_unreachable_never_hang(self) -> None:
        """observe() classifies a wedged git as documented `unreachable` (loud),
        never hangs, and never reports an enforcement success."""
        with mock.patch.object(forge_protection, "subprocess", self.wedged), \
                mock.patch.object(forge_protection, "GIT_TIMEOUT", _HUNG_TIMEOUT_SECONDS):
            started = time.monotonic()
            result = forge_protection.observe(_REPO_ROOT)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, _MAX_ELAPSED_SECONDS,
                        f"observe() not bounded: {elapsed:.1f}s elapsed")
        self.assertEqual(result["state"], "unreachable",
                         f"wedged git must never classify as success: {result}")
        self.assertIn("timed out", result["reason"],
                      f"timeout reason must be explicit and truthful: {result}")
        # alarm follows policy, never silently disabled by the failure
        self.assertIsInstance(result["alarm"], bool)

    def test_30_certification_raises_never_default(self) -> None:
        """get_current_git_commit raises TimeoutExpired — it can never fall
        through to the 'unknown-commit' default (a certification must not
        bind to a fabricated sha)."""
        with mock.patch.object(certification, "subprocess", self.wedged), \
                mock.patch.object(certification, "GIT_TIMEOUT", _HUNG_TIMEOUT_SECONDS):
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                certification.get_current_git_commit(_REPO_ROOT)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, _MAX_ELAPSED_SECONDS,
                        f"certification git not bounded: {elapsed:.1f}s elapsed")

    def test_40_handoff_raises_never_empty_list(self) -> None:
        """_get_uncommitted_files raises TimeoutExpired — it can never return
        [] for a wedged git (that empty list reads as a clean tree)."""
        with mock.patch.object(handoff, "subprocess", self.wedged), \
                mock.patch.object(handoff, "GIT_TIMEOUT", _HUNG_TIMEOUT_SECONDS):
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                handoff._get_uncommitted_files(_REPO_ROOT)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, _MAX_ELAPSED_SECONDS,
                        f"handoff git not bounded: {elapsed:.1f}s elapsed")

    def test_50_dependency_graph_raises_never_empty_list(self) -> None:
        """detect_git_modified_files raises TimeoutExpired — it can never
        return [] for a wedged git (that empty list reads as 'nothing modified')."""
        with mock.patch.object(dependency_graph, "subprocess", self.wedged), \
                mock.patch.object(dependency_graph, "GIT_TIMEOUT", _HUNG_TIMEOUT_SECONDS):
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                dependency_graph.detect_git_modified_files(_REPO_ROOT)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, _MAX_ELAPSED_SECONDS,
                        f"dependency-graph git not bounded: {elapsed:.1f}s elapsed")

    def test_60_check_runner_config_error_never_snapshot(self) -> None:
        """check_runner._git converts timeout to CheckRunnerConfigError with an
        explicit 'timed out' message — never a CompletedProcess a caller could
        mistake for a snapshot."""
        with mock.patch.object(check_runner, "subprocess", self.wedged), \
                mock.patch.object(check_runner, "GIT_TIMEOUT", _HUNG_TIMEOUT_SECONDS):
            started = time.monotonic()
            with self.assertRaises(check_runner.CheckRunnerConfigError) as ctx:
                check_runner._git(_REPO_ROOT, "rev-parse", "HEAD")
            elapsed = time.monotonic() - started
        self.assertIn("timed out", str(ctx.exception))
        self.assertLess(elapsed, _MAX_ELAPSED_SECONDS,
                        f"check-runner git not bounded: {elapsed:.1f}s elapsed")

    def test_90_normal_success_preserved(self) -> None:
        """On the real git (no injection) the hardened call sites behave exactly
        as before: normal success semantics are untouched by W1.02."""
        sha = certification.get_current_git_commit(_REPO_ROOT)
        self.assertRegex(sha, r"^[0-9a-f]{40}$", f"unexpected sha: {sha!r}")
        files = handoff._get_uncommitted_files(_REPO_ROOT)
        self.assertIsInstance(files, list)
        modified = dependency_graph.detect_git_modified_files(_REPO_ROOT)
        self.assertIsInstance(modified, list)
        slug = forge_protection._repo_slug(_REPO_ROOT)
        self.assertTrue(slug is None or isinstance(slug, str))
        completed = check_runner._git(_REPO_ROOT, "rev-parse", "HEAD")
        self.assertRegex(completed.stdout.strip(), r"^[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
