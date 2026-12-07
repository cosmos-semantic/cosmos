"""W3.04 Option A — truthful `starting` liveness, current-child identity, exact x3/x4.

Operator-authorized narrow correction. What each group proves:

* **Startup liveness** — the expensive ``validate_graph`` preflight now runs
  under a continuously refreshed ``state: "starting"`` heartbeat carrying the
  CURRENT pid, so the supervisor's 30 s startup grace can never be outlived by
  a watcher that is merely busy. ``starting`` is explicitly non-ready: it never
  means capture works, and only a fully initialised observer may write
  ``running``. A failed preflight leaves a terminal ``state != "running"``
  record, never a ``starting`` beat ageing in place.
* **Current-child identity** — a heartbeat from any other pid cannot satisfy
  startup liveness, satisfy normal health, reset a stale streak, or defer a
  legitimate recovery; and every child creation (initial, crash replacement,
  wedge replacement) resets the child-relative state.
* **Exact x3/x4** — the algorithm, the constants, the arithmetic helpers and
  the evidence all say the same thing: freshness 15 s, 3 accumulated stale
  observations, action on the 4th observed tick, 18 s minimum continuous
  silence, 33 s minimum elapsed from spawn. No ``~45 s`` claim survives.
* **Certification fail-closed** — a dead or absent window sampler is a
  certification failure, never a report of zero visible windows, and the
  certification's own supervisor cycle removes only its own provably dead
  record while preserving every live one.

The slow preflight test deliberately runs the REAL supervisor with the REAL
production thresholds (30 s grace, 15 s freshness, 3 observations, 1 s tick)
against a preflight that lasts longer than that grace: under the old behaviour
that watcher was wedged and killed at ~33 s.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_daemon_supervisor as D
from tools import cosmos_fs_watcher as W

GRAPH_FIXTURE = REPO_ROOT / "fixtures" / "developer" / "graph.json"

# ---------------------------------------------------------------------------
# Child programmes (real processes, real heartbeats)
# ---------------------------------------------------------------------------
NEVER_BEATS = r"""
import os, sys, time
marker = sys.argv[1]
if not os.path.exists(marker):
    open(marker, "w").write("1")
    time.sleep(float(sys.argv[2]))   # first incarnation: lives, then dies
    sys.exit(0)
time.sleep(600)                      # later incarnations: alive, never publishing
"""

CRASH_AFTER_PUBLISH = r"""
import json, os, sys, time
marker = sys.argv[1]
hb = sys.argv[3]


def beat():
    with open(hb, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema": "cosmos.watcher-heartbeat/1", "state": "running",
            "pid": os.getpid(), "repo": ".",
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ticks": 1, "events": 0, "last_event_at": None,
            "debounce_ms": 50, "watched": ["."]}))


if not os.path.exists(marker):
    beat()                            # leaves a record naming THIS pid
    open(marker, "w").write("1")
    time.sleep(float(sys.argv[2]))    # first incarnation dies (crash path)
    sys.exit(0)
time.sleep(600)                       # replacement: alive, publishes nothing
"""

WEDGE_ONCE_THEN_DELAYED_BEATS = r"""
import json, os, sys, time
hb = sys.argv[1]
delay = float(sys.argv[2])
marker = hb + ".wedged-once"


def beat(n):
    with open(hb, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema": "cosmos.watcher-heartbeat/1", "state": "running",
            "pid": os.getpid(), "repo": ".",
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ticks": n, "events": 0, "last_event_at": None,
            "debounce_ms": 50, "watched": ["."]}))


if os.path.exists(marker):
    time.sleep(delay)                 # replacement stays silent past its grace
    n = 0
    while True:
        n += 1
        beat(n)
        time.sleep(0.5)

beat(1)                               # first incarnation wedges for real
open(marker, "w").write("wedged-once")
time.sleep(600)
"""

SLOW_PREFLIGHT_DRIVER = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
from tools import cosmos_fs_watcher as W

_real = W.validate_graph


def slow(path, *args, **kwargs):
    deadline = time.monotonic() + float(sys.argv[3])
    while time.monotonic() < deadline:
        time.sleep(0.2)
    return _real(path, *args, **kwargs)


W.validate_graph = slow
sys.exit(W._main([
    "--repo", sys.argv[2], "--paths", sys.argv[2],
    "--heartbeat-interval", "1.0", "--debounce-ms", "50",
]))
"""


def _function_source(module: str, name: str) -> str:
    """Source text of one top-level-or-nested function/method OR class."""
    source = (REPO_ROOT / module).read_text(encoding="utf-8")
    lines = source.splitlines()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and node.name == name:
            return "\n".join(lines[node.lineno - 1: node.end_lineno or node.lineno])
    raise AssertionError(f"{name} not found in {module}")


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


class _SupervisorHarness(unittest.TestCase):
    """Shared fixture: an isolated watcher root and a supervise() thread."""

    grace = 1.0
    required = 3
    freshness = 2.0

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="w304-opta-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "repo"
        self.wdir = self.root / ".cosmos" / "watcher"
        self.wdir.mkdir(parents=True)
        self.hb_path = self.wdir / D.HEARTBEAT_FILE
        self.thread_errors: list[str] = []
        self.captured = io.StringIO()
        self.addCleanup(self._kill_leftover_child)

    def _kill_leftover_child(self) -> None:  # pragma: no cover - teardown
        rec = D._read_json(self.wdir / D.SUPERVISOR_FILE) or {}
        pid = rec.get("child_pid")
        if pid and D.pid_alive(pid):
            try:
                os.kill(int(pid), 9)
            except OSError:
                pass

    def _supervise(self, child_argv, **overrides) -> None:
        kwargs = {
            "root": self.root,
            "paths": [str(self.root)],
            "debounce_ms": 50,
            "heartbeat_interval": 0.5,
            "child_argv": child_argv,
            "tick_s": 0.1,
            "backoff_base_s": 0.05,
            "backoff_max_s": 0.2,
            "max_restarts": 8,
            "wedge_startup_grace_s": self.grace,
            "wedge_stale_observations": self.required,
            "wedge_freshness_window_s": self.freshness,
        }
        kwargs.update(overrides)
        try:
            D.supervise(**kwargs)
        except BaseException as exc:  # noqa: BLE001
            self.thread_errors.append(f"{type(exc).__name__}: {exc}")

    def _spawn(self, child_argv, name: str, **overrides) -> threading.Thread:
        thread = threading.Thread(
            target=lambda: self._supervise(child_argv, **overrides),
            name=name, daemon=True,
        )
        thread.start()
        return thread

    def _stop(self, thread: threading.Thread) -> None:
        (self.wdir / D.STOP_FILE).write_text("{}", encoding="utf-8")
        thread.join(timeout=30.0)
        self.assertEqual(self.thread_errors, [], f"supervise() died: {self.thread_errors}")

    def _alerts(self) -> list[dict]:
        path = self.wdir / D.ALERTS_FILE
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

    def _wedge(self, event: str | None = None) -> list[dict]:
        return [a for a in self._alerts()
                if a.get("kind") == D.ALERT_WATCHER_WEDGED
                and (event is None or a.get("event") == event)]

    def _wait(self, predicate, timeout: float, interval: float = 0.05):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(interval)
        return None

    # -- helpers ------------------------------------------------------------
    def _child_script(self, source: str, name: str) -> Path:
        path = self.tmp / name
        path.write_text(source, encoding="utf-8")
        return path


# ===========================================================================
# 1. Startup-liveness publisher
# ===========================================================================
class StartupLivenessPublisherGate(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="w304-startup-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "repo"
        self.hb = self.root / ".cosmos" / "watcher" / "heartbeat.json"

    def _publisher(self, interval: float = 1.0) -> W._StartupLiveness:
        return W._StartupLiveness(str(self.hb), interval=interval,
                                  repo_root=str(self.root), watched=[str(self.root)])

    def _read(self) -> dict | None:
        if not self.hb.is_file():
            return None
        try:
            return json.loads(self.hb.read_text(encoding="utf-8"))
        except ValueError:
            return None

    def _fingerprint(self) -> str:
        return hashlib.sha256(self.hb.read_bytes()).hexdigest() if self.hb.is_file() else "-"

    def test_starting_payload_never_claims_running_or_capture_ready(self) -> None:
        pub = self._publisher()
        pub.begin(phase="preflight")
        try:
            payload = self._read()
            self.assertIsNotNone(payload)
            self.assertEqual(payload["state"], "starting")
            self.assertEqual(payload["pid"], os.getpid(), "starting must carry the CURRENT pid")
            self.assertEqual(payload["phase"], "preflight")
            self.assertEqual(payload["preflight"], "in-progress")
            self.assertNotEqual(payload["capture"], "ready")
            self.assertEqual(payload["capture"], "not-ready")
            self.assertNotIn("running", {payload["state"]})
            pub.set_phase("observer-init", preflight="passed")
            payload = self._read()
            self.assertEqual(payload["state"], "starting")
            self.assertEqual(payload["phase"], "observer-init")
            self.assertEqual(payload["preflight"], "passed")
            self.assertEqual(payload["capture"], "not-ready",
                             "passing preflight must not imply capture works")
        finally:
            pub.retire()

    def test_publisher_refreshes_and_retire_hands_over_exactly_once(self) -> None:
        pub = self._publisher(interval=0.2)
        pub.begin(phase="preflight")
        time.sleep(1.6)
        first = self._fingerprint()
        self.assertNotEqual(first, "-", "the publisher wrote nothing")
        self.assertTrue(pub.retire(), "first retire must be the handoff")
        after_retire = self._fingerprint()
        time.sleep(1.0)
        self.assertEqual(self._fingerprint(), after_retire,
                         "a `starting` beat landed AFTER retire: two publishers "
                         "are racing for the same file")
        self.assertFalse(pub.retire(), "retire must be idempotent")
        self.assertTrue(pub.retired)
        # a phase change after handoff is also refused (ownership transferred)
        self.assertFalse(pub.set_phase("observer-init"))
        self.assertEqual(self._fingerprint(), after_retire)

    def test_failed_startup_leaves_a_terminal_non_running_record(self) -> None:
        pub = self._publisher()
        pub.begin(phase="preflight")
        self.assertTrue(pub.finish(W.EX_VALIDATION, "startup-failed"))
        payload = self._read()
        self.assertEqual(payload["state"], "stopped",
                         "a failed startup must never leave a running/starting record")
        self.assertEqual(payload["startup_exit_code"], W.EX_VALIDATION)
        self.assertEqual(payload["phase"], "startup-failed")
        self.assertEqual(payload["preflight"], "failed")
        self.assertEqual(payload["capture"], "never-operational")
        self.assertTrue(pub.retired)
        # idempotent: a later finish cannot rewrite the terminal record
        self.assertFalse(pub.finish(W.EX_BUG, "startup-failed"))
        self.assertEqual(self._read()["state"], "stopped")

    def test_failure_never_clobbers_a_live_foreign_publisher_record(self) -> None:
        pub = self._publisher()
        pub.begin(phase="preflight")
        foreign = {"schema": W.HEARTBEAT_SCHEMA, "state": "running",
                   "pid": os.getpid() + 7, "repo": str(self.root),
                   "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self.hb.write_text(json.dumps(foreign), encoding="utf-8")
        self.assertFalse(pub.finish(W.EX_VALIDATION, "startup-failed"),
                         "a record another live publisher owns must be preserved")
        self.assertEqual(self._read()["pid"], foreign["pid"],
                         "a failed startup destroyed a live watcher's record")
        self.assertEqual(self._read()["state"], "running")

    def test_run_daemon_retires_the_startup_publisher_before_writing_running(self) -> None:
        src = _function_source("tools/cosmos_fs_watcher.py", "run_daemon")
        handoff = src.index("startup_liveness.retire()")
        # `_hb_loop` also writes "running" -- but only the thread it starts,
        # which exists solely AFTER the handoff below. Anchor on the handoff
        # write itself (immediately followed by the thread slot).
        owned = src.index('_write_heartbeat(hb_path, _hb_payload("running"))\n'
                          '    hb_thread')
        self.assertLess(handoff, owned,
                        "the startup publisher must stop BEFORE the daemon "
                        "publisher owns the file — never two concurrent writers")
        self.assertIn("startup_liveness.set_phase(", src,
                      "observer initialisation must be reported as startup")
        self.assertIn("_StartupLiveness", (REPO_ROOT / "tools" / "cosmos_fs_watcher.py")
                      .read_text(encoding="utf-8"))


# ===========================================================================
# 2. `starting` is never healthy / capture-ready
# ===========================================================================
class HealthStartingTruthGate(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="w304-health-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "repo"
        self.wdir = self.root / ".cosmos" / "watcher"
        (self.root / ".cosmos").mkdir(parents=True)
        shutil.copy2(GRAPH_FIXTURE, self.root / ".cosmos" / "graph.json")
        self.wdir.mkdir(parents=True)
        _write_json(self.wdir / D.INSTALL_FILE, {
            "schema": D.SCHEMA_INSTALL, "root": str(self.root),
            "paths": [str(self.root)], "debounce_ms": 50,
            "heartbeat_interval": 5.0, "os_install": "failed",
        })
        # A drift-free fixture: without it `final_state` is forced to degraded
        # by environment drift and automatic_capture could never read "active",
        # which would mask what this gate is actually testing.
        D.write_baseline(self.root, source="test")

    def _now(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _record(self, *, hb_state: str, hb_pid: int, child_pid: int) -> dict:
        _write_json(self.wdir / D.SUPERVISOR_FILE, {
            "schema": D.SCHEMA_SUPERVISOR, "pid": os.getpid(),
            "child_pid": child_pid, "child_alive": True, "ts": self._now(),
            "state": "running", "root": str(self.root), "restarts": 0,
        })
        _write_json(self.wdir / D.HEARTBEAT_FILE, {
            "schema": D.SCHEMA_HEARTBEAT, "state": hb_state, "pid": hb_pid,
            "repo": str(self.root), "ts": self._now(), "ticks": 1,
            "events": 0, "last_event_at": None, "debounce_ms": 50,
            "watched": [str(self.root)], "phase": "preflight",
            "preflight": "in-progress", "capture": "not-ready",
        })
        return D.health(self.root, sync_alerts=False)

    def test_starting_is_never_reported_running_healthy_or_capture_ready(self) -> None:
        report = self._record(hb_state="starting", hb_pid=os.getpid(),
                              child_pid=os.getpid())
        self.assertEqual(report["substate"], "running-starting", report["reasons"])
        self.assertNotEqual(report["state"], D.STATE_RUNNING,
                            "`starting` must never map to the running state")
        self.assertEqual(report["state"], D.STATE_DEGRADED)
        self.assertEqual(report["automatic_capture"], "inactive",
                         "starting must never read as capture-ready")
        self.assertNotEqual(report["watcher"]["state"], "running")
        self.assertTrue(report["watcher"]["starting"])
        self.assertEqual(report["watcher"]["pid"], os.getpid(),
                         "the starting beat must carry the CURRENT pid")
        self.assertIsNotNone(report["watcher"]["age_seconds"],
                             "starting liveness must carry a fresh timestamp")
        self.assertFalse(
            report["watcher"]["alive"],
            "`alive` means 'the watcher is RUNNING'; a starting heartbeat must "
            "never satisfy it (the liveness claim lives in `starting` + `age`)",
        )
        self.assertFalse(report["watcher"]["fresh"],
                         "a starting heartbeat must never satisfy running-fresh")
        self.assertIn("NOT operational", " ".join(report["reasons"]))
        self.assertEqual(tuple(report["state_values"]), D.STATE_VALUES)
        self.assertEqual(len(report["state_values"]), 4,
                         "the four-state public model must be preserved")

    def test_old_pid_heartbeat_cannot_prove_new_child_health(self) -> None:
        # A previous child's `running` record, still fresh: it must not prove
        # health for the CURRENT child, which has published nothing yet.
        report = self._record(hb_state="running", hb_pid=os.getpid() + 7,
                              child_pid=os.getpid())
        self.assertFalse(report["watcher"]["matches_current_child"])
        self.assertFalse(report["watcher"]["alive"],
                         "a previous child's fresh record proved health")
        self.assertFalse(report["watcher"]["fresh"])
        self.assertNotEqual(report["substate"], "running-healthy")
        self.assertNotEqual(report["automatic_capture"], "active")
        # Positive control: the SAME record carrying the current pid is healthy.
        matched = self._record(hb_state="running", hb_pid=os.getpid(),
                               child_pid=os.getpid())
        self.assertEqual(matched["drift_kinds"], [],
                         "fixture is not drift-free, so automatic_capture is "
                         f"untestable here: {matched['drift_kinds']}")
        self.assertTrue(matched["watcher"]["matches_current_child"])
        self.assertTrue(matched["watcher"]["alive"])
        self.assertEqual(matched["substate"], "running-healthy")
        self.assertEqual(matched["automatic_capture"], "active")


# ===========================================================================
# 3. Current-child identity inside supervise()
# ===========================================================================
class CurrentChildIdentityGate(_SupervisorHarness):

    freshness = 5.0  # far larger than the age of the foreign beats we keep fresh

    def test_a_fresh_foreign_pid_heartbeat_cannot_defer_a_legitimate_recovery(self) -> None:
        """A live, perfectly fresh record from ANOTHER pid must not buy one tick."""
        child = self._child_script(NEVER_BEATS, "silent.py")
        marker = self.tmp / "seen"
        child_argv = [sys.executable, str(child), str(marker), "60"]
        foreign_pid = os.getpid() + 4242
        stop = threading.Event()

        def _refresher() -> None:
            while not stop.is_set():
                try:
                    self.hb_path.write_text(json.dumps({
                        "schema": D.SCHEMA_HEARTBEAT, "state": "running",
                        "pid": foreign_pid, "repo": str(self.root),
                        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "ticks": 1, "events": 0, "last_event_at": None,
                        "debounce_ms": 50, "watched": [str(self.root)],
                    }), encoding="utf-8")
                except OSError:  # pragma: no cover - transient lock
                    pass
                time.sleep(0.05)

        refresher = threading.Thread(target=_refresher, daemon=True)
        refresher.start()
        try:
            thread = self._spawn(child_argv, "w304-foreign")
            opened = self._wait(lambda: self._wedge("OPENED"), timeout=10.0)
            # Read the supervisor's LIVE record before stop() clears it.
            live_sup = D._read_json(self.wdir / D.SUPERVISOR_FILE) or {}
            observed_child_pid = live_sup.get("child_pid")
            self.assertIsNotNone(
                opened,
                "a continuously fresh heartbeat from a FOREIGN pid deferred a "
                "legitimate wedge recovery — current-child identity is not "
                "enforced in supervise()",
            )
        finally:
            stop.set()
            self._stop(thread)
        self.assertEqual(len(self._wedge("OPENED")), 1)
        evidence = opened[0]["evidence"]
        self.assertIsNone(
            evidence.get("heartbeat_age_s"),
            "supervise() still read the foreign heartbeat as this child's: "
            f"{evidence}",
        )
        self.assertIsNotNone(observed_child_pid,
                             "supervisor record never identified its child")
        self.assertNotEqual(evidence["child_pid"], foreign_pid,
                            "the foreign heartbeat's pid was adopted as the child")
        self.assertEqual(evidence["child_pid"], observed_child_pid)
        self.assertEqual(evidence["observed_at_stale_tick"], self.required + 1)

    def test_crash_replacement_gets_a_fresh_startup_grace(self) -> None:
        """Item 6: the ordinary crash path must reset child_started too."""
        self.grace = 5.0
        self.freshness = 1.0
        child = self._child_script(CRASH_AFTER_PUBLISH, "crashy.py")
        marker = self.tmp / "crashed"
        child_argv = [sys.executable, str(child), str(marker), "4.0", str(self.hb_path)]
        started = time.monotonic()
        thread = self._spawn(child_argv, "w304-crash")
        opened = self._wait(lambda: self._wedge("OPENED"), timeout=20.0)
        elapsed = time.monotonic() - started
        self._stop(thread)
        self.assertIsNotNone(opened, "the replacement never wedged at all")
        # child1 dies at 4.0 s, the replacement spawns ~4.05 s and must get its
        # OWN 5.0 s grace: action cannot land before ~9.3 s. If child_started
        # leaked from the dead child the grace would already have expired and
        # the wedge would land near 5.3 s.
        self.assertGreaterEqual(elapsed, 8.0,
                                f"wedge fired at {elapsed:.1f}s: the replacement "
                                f"inherited the dead child's startup grace")
        self.assertLess(elapsed, 14.0, f"no wedge in {elapsed:.1f}s")
        evidence = self._wedge("OPENED")[0]["evidence"]
        self.assertIsNone(evidence.get("heartbeat_age_s"),
                          "the dead child's record was read as the replacement's")
        self.assertEqual(evidence["observed_at_stale_tick"], self.required + 1)

    def test_wedge_replacement_gets_a_fresh_startup_grace(self) -> None:
        """Item 7: a wedge replacement must restart the grace clock as well."""
        # grace must outlast the replacement's 2.0 s silence window PLUS real
        # CPython startup, or the fixture -- not the reset -- would be what
        # decides whether the replacement wedges.
        self.grace = 6.0
        self.required = 3
        self.freshness = 2.0
        child = self._child_script(WEDGE_ONCE_THEN_DELAYED_BEATS, "wedge-once.py")
        child_argv = [sys.executable, str(child), str(self.hb_path), "2.0"]
        thread = self._spawn(child_argv, "w304-wedge-grace")
        resolved = self._wait(
            lambda: [a for a in self._wedge("RESOLVED")], timeout=45.0)
        self.assertIsNotNone(resolved, f"no RESOLVED; alerts={self._alerts()}")
        time.sleep(2.5)  # long enough that an unreset grace would wedge again
        self._stop(thread)
        self.assertEqual(len(self._wedge("OPENED")), 1,
                         "the replacement wedged again inside its own startup "
                         "grace: child_started was not reset on wedge replacement")
        self.assertEqual(len(self._wedge("RESOLVED")), 1)

    def test_reset_child_state_runs_at_every_spawn_site(self) -> None:
        body = _function_source("tools/cosmos_daemon_supervisor.py", "supervise")
        self.assertGreaterEqual(
            body.count("_reset_child_state()"), 3,
            "every spawn site (initial/crash, wedge replacement) must reset the "
            "child-relative state",
        )
        helper = _function_source("tools/cosmos_daemon_supervisor.py", "supervise")
        self.assertIn("nonlocal child_started, stale_streak, recovery_pending", helper)
        self.assertIn("child_started = time.monotonic()", body)
        # the wedge replacement must not reset child_started inline any more
        self.assertNotIn("child = subprocess.Popen(list(child_argv), **_child_spawn_kwargs())\n"
                         "                        child_started = time.monotonic()", body)


# ===========================================================================
# 4. Exact x3/x4 arithmetic
# ===========================================================================
class WedgeArithmeticGate(unittest.TestCase):

    def test_constants_are_the_committed_contract(self) -> None:
        self.assertEqual(D.FRESH_WINDOW_S, 15.0)
        self.assertEqual(D.WEDGE_STARTUP_GRACE_S, 30.0)
        self.assertEqual(D.WEDGE_STALE_OBSERVATIONS, 3)
        self.assertEqual(D.SUPERVISOR_TICK_S, 1.0)

    def test_floors_are_the_ones_the_algorithm_actually_implies(self) -> None:
        # continuous silence once grace has elapsed: 15 + 3*1
        self.assertEqual(D.wedge_min_silence_s(), 18.0)
        # elapsed from spawn: 30 + 3*1 (15 s of freshness sits inside 30 s grace)
        self.assertEqual(D.wedge_min_action_age_s(), 33.0)
        self.assertEqual(D.wedge_min_action_age_s(),
                         D.WEDGE_STARTUP_GRACE_S
                         + D.WEDGE_STALE_OBSERVATIONS * D.SUPERVISOR_TICK_S)
        self.assertEqual(D.wedge_min_silence_s(),
                         D.FRESH_WINDOW_S
                         + D.WEDGE_STALE_OBSERVATIONS * D.SUPERVISOR_TICK_S)
        # freshness is never the binding term in production
        self.assertGreater(D.WEDGE_STARTUP_GRACE_S, D.FRESH_WINDOW_S)

    def test_action_lands_on_the_fourth_observed_stale_tick(self) -> None:
        verdict = D.wedge_verdict
        seen = []
        for accumulated in range(5):
            seen.append(verdict(heartbeat_age_s=999.0, child_alive=True,
                                uptime_s=600, consecutive_stale=accumulated))
        self.assertEqual(seen, ["stale", "stale", "stale", "wedged", "wedged"])
        # the action tick is accumulated == required, i.e. observation #4
        self.assertEqual(seen.index("wedged"), D.WEDGE_STALE_OBSERVATIONS)
        self.assertEqual(seen.index("wedged") + 1, 4)

    def test_no_fourty_five_second_claim_survives_as_a_fact(self) -> None:
        src = (REPO_ROOT / "tools" / "cosmos_daemon_supervisor.py").read_text(encoding="utf-8")
        self.assertIn("the delay is NOT ``15 x 3 = 45 s``", src)
        self.assertEqual(
            src.count("45 s"), 1,
            "the supervisor source must state 45 s exactly once, as the REJECTED "
            "figure — never as a retained claim",
        )
        proof = json.loads((REPO_ROOT / "docs" / "verification" / "evidence" /
                            "2026-10-04-w3.04-wedge-recovery-proof.json")
                           .read_text(encoding="utf-8"))
        th = proof["thresholds"]
        self.assertEqual(th["freshness_window_s"], 15.0)
        self.assertEqual(th["consecutive_stale_required"], 3)
        self.assertEqual(th["action_lands_on_observed_stale_tick"], 4)
        self.assertEqual(th["continuous_silence_before_action_s"], 18.0)
        self.assertEqual(th["startup_grace_s"], 30.0)
        self.assertEqual(th["min_action_age_from_spawn_s"], 33.0)
        self.assertIn("WRONG", th["explicitly_rejected_arithmetic"])


# ===========================================================================
# 5. The action tick, observed for real
# ===========================================================================
class BehaviouralActionTickGate(_SupervisorHarness):
    """The x3/x4 contract as the SUPERVISOR actually executes it."""

    grace = 0.5
    required = 3
    freshness = 0.2

    def test_action_lands_on_the_fourth_observed_stale_tick(self) -> None:
        child = self._child_script(NEVER_BEATS, "silent.py")
        argv = [sys.executable, str(child), str(self.tmp / "seen"), "60"]
        thread = self._spawn(argv, "w304-x34")
        opened = self._wait(lambda: self._wedge("OPENED"), timeout=10.0)
        self._stop(thread)
        self.assertIsNotNone(opened, "no wedge at all with grace=0.5/tick=0.1")
        evidence = opened[0]["evidence"]
        self.assertEqual(evidence["observed_at_stale_tick"], 4,
                         "action must land on the 4th observed stale tick")
        self.assertEqual(evidence["threshold_prior_observations"], 3)
        self.assertEqual(evidence["action_lands_on_observed_stale_tick"], 4)
        self.assertIsNone(evidence["heartbeat_age_s"],
                          "this child never published; the age must read as absent")
        self.assertEqual(evidence["freshness_window_s"], 0.2)
        self.assertEqual(evidence["startup_grace_s"], 0.5)
        self.assertAlmostEqual(evidence["min_silence_before_action_s"], 0.2 + 3 * 0.1,
                               places=9, msg="silence floor must be fresh+3*tick")
        self.assertAlmostEqual(evidence["min_action_age_from_spawn_s"], 0.5 + 3 * 0.1,
                               places=9, msg="action floor must be grace+3*tick")


# ===========================================================================
# 6. One recovery -> one RESOLVED -> one log
# ===========================================================================
class RecoveryTransitionGate(_SupervisorHarness):

    # The grace must comfortably cover CPython cold-start on a loaded Windows
    # host (measured >1.2 s here): a replacement that is still *starting* is
    # exactly what grace exists for, and a test-tuned 1.0 s grace would wedge
    # an otherwise perfectly healthy child. Production uses 30.0 s against a
    # child that publishes `starting` in well under a second.
    grace = 6.0
    required = 2
    freshness = 2.0

    def test_one_recovery_yields_exactly_one_resolution_and_one_log(self) -> None:
        from runtime.certification.test_w304_wedge_log_flood import CHILD_SRC

        child = self._child_script(CHILD_SRC, "wedge-child.py")
        argv = [sys.executable, str(child), str(self.hb_path)]
        thread = threading.Thread(
            target=lambda: self._supervise(argv),
            name="w304-recovery", daemon=True,
        )
        with contextlib.redirect_stderr(self.captured):
            thread.start()
            resolved = self._wait(
                lambda: [a for a in self._wedge("RESOLVED")], timeout=60.0)
            self.assertIsNotNone(resolved, f"no RESOLVED; alerts={self._alerts()}")
            time.sleep(4.0)  # many healthy ticks: a per-tick log would show here
            self._stop(thread)
        out = self.captured.getvalue()
        self.assertEqual(self.thread_errors, [], self.thread_errors)
        self.assertEqual(len(self._wedge("OPENED")), 1, self._alerts())
        self.assertEqual(len(self._wedge("RESOLVED")), 1, self._alerts())
        self.assertEqual(out.count("WATCHER_WEDGED"), 1, out)
        self.assertEqual(out.count("watcher healthy again"), 1,
                         "healthy ticks must not repeat the recovery log:\n" + out)
        self.assertIn("recovery #1", out)


# ===========================================================================
# 6. Certification instrumentation fails closed + clean lifecycle
# ===========================================================================
class CertificationFailClosedGate(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        from runtime.certification import test_certify_w304_windows_silence as C
        cls.C = C

    def _case(self):
        return self.C.WindowsBackgroundSilenceCertification(
            "test_no_cosmos_background_process_ever_owned_a_visible_window")

    def _watcher(self, *, error, samples, survived):
        w = self.C._TreeWatcher(os.getpid())
        w.thread_error = error
        w.samples = samples
        w.survived_interval = survived
        return w

    def test_sampler_death_fails_certification(self) -> None:
        detail: dict = {}
        with self.assertRaises(AssertionError) as ctx:
            self._case()._require_live_sampler(
                "x", self._watcher(error="RuntimeError: boom", samples=40, survived=True),
                detail)
        self.assertIn("sampler died", str(ctx.exception))
        self.assertEqual(detail["watcher_error"], "RuntimeError: boom")
        self.assertEqual(detail["watcher_samples"], 40)

    def test_zero_samples_fails_even_without_an_exception(self) -> None:
        with self.assertRaises(AssertionError) as ctx:
            self._case()._require_live_sampler(
                "x", self._watcher(error=None, samples=0, survived=True), {})
        self.assertIn("never produced a single sample", str(ctx.exception))

    def test_sampler_that_did_not_cover_the_interval_fails(self) -> None:
        with self.assertRaises(AssertionError) as ctx:
            self._case()._require_live_sampler(
                "x", self._watcher(error=None, samples=999, survived=False), {})
        self.assertIn("not alive when the observation window closed",
                      str(ctx.exception))

    def test_a_live_sampler_passes_and_reports_its_own_health(self) -> None:
        detail: dict = {}
        self._case()._require_live_sampler(
            "x", self._watcher(error=None, samples=1234, survived=True), detail)
        self.assertIsNone(detail["watcher_error"])
        self.assertEqual(detail["watcher_samples"], 1234)
        self.assertTrue(detail["watcher_survived_interval"])

    def test_sampler_exceptions_are_captured_not_swallowed(self) -> None:
        original = self.C.process_table

        def _boom():
            raise RuntimeError("sampler exploded")

        self.C.process_table = _boom
        try:
            watcher = self.C._TreeWatcher(os.getpid())
            watcher._run()
        finally:
            self.C.process_table = original
        self.assertIsNotNone(watcher.thread_error)
        self.assertIn("sampler exploded", watcher.thread_error)
        self.assertFalse(watcher.survived_interval)

    def test_certification_keeps_its_hard_thread_warning_and_clean_lifecycle(self) -> None:
        from runtime.tests import test_w304_silent_background as guard
        src = (REPO_ROOT / "runtime" / "certification" /
               "test_certify_w304_windows_silence.py").read_text(encoding="utf-8")
        self.assertIn("_require_live_sampler", src)
        self.assertIn("survived_interval", src)
        self.assertIn("discard_stale_supervisor_record", src)
        self.assertIn("removed-dead-certified-supervisor", src)
        self.assertIn("2026-10-03-w3.04-windows-silence-certification.json", src,
                      "the superseded artifact must be retained, not deleted")
        # the guard suite that pins the certification contract still exists
        self.assertTrue(issubclass(guard.CertificationSuiteGuard, unittest.TestCase))


# ===========================================================================
# 7. No duplicate supervisor
# ===========================================================================
class DuplicateSupervisorGate(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="w304-dup-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "repo"
        self.wdir = self.root / ".cosmos" / "watcher"
        self.wdir.mkdir(parents=True)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _write_json(self.wdir / D.INSTALL_FILE, {
            "schema": D.SCHEMA_INSTALL, "root": str(self.root),
            "paths": [str(self.root)], "debounce_ms": 50,
            "heartbeat_interval": 5.0, "os_install": "failed",
        })
        _write_json(self.wdir / D.SUPERVISOR_FILE, {
            "schema": D.SCHEMA_SUPERVISOR, "pid": os.getpid(),
            "child_pid": os.getpid(), "child_alive": True, "ts": now,
            "state": "running", "root": str(self.root), "restarts": 0,
        })
        self.calls: list[list] = []
        self._original = D._spawn_detached
        D._spawn_detached = lambda argv, log: self.calls.append(list(argv)) or 999
        self.addCleanup(setattr, D, "_spawn_detached", self._original)

    def _heartbeat(self, state: str) -> None:
        _write_json(self.wdir / D.HEARTBEAT_FILE, {
            "schema": D.SCHEMA_HEARTBEAT, "state": state, "pid": os.getpid(),
            "repo": str(self.root), "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ticks": 2, "events": 0, "last_event_at": None, "debounce_ms": 50,
            "watched": [str(self.root)],
        })

    def test_running_pair_is_an_idempotent_no_op(self) -> None:
        self._heartbeat("running")
        report = D.start(self.root, timeout=5.0)
        self.assertIn("already running and healthy", report["reason"])
        self.assertEqual(self.calls, [], "start() spawned a second supervisor")

    def test_starting_pair_is_also_never_a_second_supervisor(self) -> None:
        """A watcher in `starting` must not be mistaken for a missing watcher."""
        self._heartbeat("starting")
        report = D.start(self.root, timeout=5.0)
        self.assertIn("no second supervisor spawned", report["reason"])
        self.assertEqual(self.calls, [],
                         "start() duplicated a supervisor while its watcher was "
                         "still starting up")


# ===========================================================================
# 8. Foreground / UI behaviour untouched
# ===========================================================================
class ForegroundUntouchedGate(unittest.TestCase):

    def test_startup_liveness_changes_no_console_or_foreground_behaviour(self) -> None:
        from tools import cosmos_background as bg

        # Foreground policy returns NOTHING: a user-visible surface simply
        # inherits the caller's console. Option A must not have touched that.
        self.assertEqual(bg.spawn_kwargs(background=False), {},
                         "foreground spawn policy changed")
        bg_kwargs = bg.spawn_kwargs(background=True)
        self.assertIn("creationflags", bg_kwargs)
        self.assertTrue(bg_kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
        self.assertIn("startupinfo", bg_kwargs)

    def test_the_watcher_and_supervisor_touch_no_window_or_registry_api(self) -> None:
        for module in ("tools/cosmos_fs_watcher.py", "tools/cosmos_daemon_supervisor.py"):
            src = (REPO_ROOT / module).read_text(encoding="utf-8")
            for forbidden in ("ShowWindow", "AllocConsole", "FreeConsole",
                              "winreg", "HKEY_CURRENT_USER", "StartupApproved",
                              "SetForegroundWindow"):
                self.assertNotIn(forbidden, src,
                                 f"{module} must not gain UI/registry behaviour")
        # the startup publisher writes a JSON file and nothing user-visible
        publisher = _function_source("tools/cosmos_fs_watcher.py", "_StartupLiveness")
        self.assertIn("_write_heartbeat", publisher)
        self.assertNotIn("print(", publisher)
        self.assertNotIn("subprocess", publisher)
        self.assertNotIn("ctypes", publisher)

    def test_the_startup_liveness_addition_is_the_only_watcher_change(self) -> None:
        """Option A must not have touched the watcher's user-facing surface."""
        parser = _function_source("tools/cosmos_fs_watcher.py", "_main")
        for flag in ("--repo", "--paths", "--debounce-ms", "--heartbeat-interval",
                     "--heartbeat-file", "--once"):
            self.assertIn(flag, parser, f"CLI surface lost {flag}")
        # How the watcher is LAUNCHED is unchanged too: it still goes through
        # the windowless background policy, and containment is still enforced.
        child_kwargs = _function_source("tools/cosmos_daemon_supervisor.py",
                                        "_child_spawn_kwargs")
        self.assertIn("bg.spawn_kwargs(background=True)", child_kwargs)
        supervise_src = _function_source("tools/cosmos_daemon_supervisor.py", "supervise")
        self.assertIn("bg.enforce_containment()", supervise_src)


# ===========================================================================
# 9. Real slow preflight under PRODUCTION thresholds (items 1 + 3)
# ===========================================================================
class SlowPreflightLifecycleGate(unittest.TestCase):

    SLOW_S = 36.0  # strictly greater than the production 30 s startup grace

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="w304-slow-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "repo"
        (self.root / ".cosmos").mkdir(parents=True)
        shutil.copy2(GRAPH_FIXTURE, self.root / ".cosmos" / "graph.json")
        self.wdir = self.root / ".cosmos" / "watcher"
        self.wdir.mkdir(parents=True)
        # An installed contract + a clean baseline: without them `health()` is
        # entitled to report `not-installed` / `running-unsupervised`, which
        # says nothing about the starting/running lifecycle under test.
        _write_json(self.wdir / D.INSTALL_FILE, {
            "schema": D.SCHEMA_INSTALL, "root": str(self.root),
            "paths": [str(self.root)], "debounce_ms": 50,
            "heartbeat_interval": 1.0, "os_install": "failed",
        })
        D.write_baseline(self.root, source="test")
        self.samples: list[dict] = []
        self.thread_errors: list[str] = []
        self.addCleanup(self._kill_leftover)

    def _kill_leftover(self) -> None:  # pragma: no cover - teardown
        rec = D._read_json(self.wdir / D.SUPERVISOR_FILE) or {}
        for key in ("child_pid", "pid"):
            pid = rec.get(key)
            if pid and D.pid_alive(pid):
                try:
                    os.kill(int(pid), 9)
                except OSError:
                    pass

    def test_slow_valid_preflight_stays_fresh_starting_and_is_never_wedged(self) -> None:
        # A sibling test in this class shares `self.root`; start from a clean
        # slate so the first sampled state is this run's own, not a leftover.
        for marker in (D.HEARTBEAT_FILE, D.ALERTS_FILE, D.CRASH_LOOP_FILE):
            try:
                (self.wdir / marker).unlink()
            except OSError:
                pass
        driver = self.tmp / "driver.py"
        driver.write_text(SLOW_PREFLIGHT_DRIVER, encoding="utf-8")
        argv = [sys.executable, str(driver), str(REPO_ROOT), str(self.root),
                str(self.SLOW_S)]

        def _run() -> None:
            try:
                # PRODUCTION thresholds: nothing scaled down, nothing weakened.
                D.supervise(
                    root=self.root, paths=[str(self.root)], debounce_ms=50,
                    heartbeat_interval=1.0, child_argv=argv,
                    tick_s=1.0, backoff_base_s=0.2, backoff_max_s=1.0,
                    max_restarts=2,
                    wedge_startup_grace_s=30.0,
                    wedge_stale_observations=3,
                    wedge_freshness_window_s=15.0,
                )
            except BaseException as exc:  # noqa: BLE001
                self.thread_errors.append(f"{type(exc).__name__}: {exc}")

        thread = threading.Thread(target=_run, name="w304-slow", daemon=True)
        started = time.monotonic()
        thread.start()
        states: list[str] = []
        health_seen: dict | None = None
        try:
            deadline = time.monotonic() + self.SLOW_S + 60.0
            while time.monotonic() < deadline:
                rec = D._read_json(self.wdir / D.HEARTBEAT_FILE) or {}
                now = time.monotonic() - started
                if rec:
                    age = D._age_seconds(rec.get("ts"))
                    self.samples.append({"t": round(now, 2), "state": rec.get("state"),
                                         "pid": rec.get("pid"), "age": age,
                                         "phase": rec.get("phase")})
                    if not states or states[-1] != rec.get("state"):
                        states.append(rec.get("state"))
                if health_seen is None and now >= 26.0:
                    health_seen = D.health(self.root, sync_alerts=False)
                if rec.get("state") == "running" and now > 5.0:
                    break
                time.sleep(0.25)
            else:  # pragma: no cover - failure path
                self.fail(f"the watcher never reached `running`; states={states}")
            # Capture the supervisor's LIVE child identity while it is still
            # running -- its terminal record clears `child_pid` on shutdown.
            sup = D._read_json(self.wdir / D.SUPERVISOR_FILE) or {}
            self.assertIsNotNone(sup.get("child_pid"),
                                 "the supervisor never identified its child")
            time.sleep(3.0)  # several real heartbeat intervals after running
            # Health of a LIVE system. After the shutdown below the supervisor
            # is gone and the watcher has written its terminal `stopped`
            # record, so a post-mortem probe would rightly report neither.
            final = D.health(self.root, sync_alerts=False)
        finally:
            (self.wdir / D.STOP_FILE).write_text("{}", encoding="utf-8")
            thread.join(timeout=60.0)

        self.assertEqual(self.thread_errors, [], self.thread_errors)
        diag = "\n".join(json.dumps(s) for s in self.samples[-40:])

        # -- lifecycle: starting first, exactly one transition to running ----
        self.assertEqual(states[0], "starting", f"states={states}")
        self.assertIn("running", states, f"states={states}")
        self.assertLess(states.index("starting"), states.index("running"),
                        f"states={states}")
        first_running = states.index("running")
        self.assertNotIn("starting", states[first_running + 1:],
                         "a second `starting` phase appeared AFTER `running`: "
                         f"the startup publisher was not retired cleanly ({states})")
        self.assertEqual(states.count("running"), 1, f"states={states}")

        # -- item 1: continuous fresh starting liveness past the 30 s grace ---
        window = [s for s in self.samples if 26.0 <= s["t"] <= 32.0]
        self.assertTrue(window, f"no samples inside the grace window; {diag}")
        for s in window:
            self.assertEqual(s["state"], "starting",
                             f"preflight was not publishing `starting` at t={s['t']} "
                             f"({s['state']}); {diag}")
            self.assertIsNotNone(s["age"], f"no timestamp at t={s['t']}")
            self.assertLessEqual(
                s["age"], 3.0,
                f"the starting heartbeat went stale (age {s['age']}s) at t={s['t']}: "
                "a >30 s preflight would be wedged and killed; {0}".format(diag))
        # current-child identity holds for the whole startup
        for s in window:
            self.assertEqual(s["pid"], sup.get("child_pid"),
                             "the `starting` heartbeat is not from the current child")

        # -- never wedged ---------------------------------------------------
        alerts_path = self.wdir / D.ALERTS_FILE
        wedge_alerts: list[dict] = []
        if alerts_path.is_file():
            for line in alerts_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                if record.get("kind") == D.ALERT_WATCHER_WEDGED:
                    wedge_alerts.append(record)
        self.assertEqual(
            wedge_alerts, [],
            "the supervisor wedged a watcher that was healthy and merely busy "
            f"through an expensive preflight: {wedge_alerts}",
        )

        # -- health told the truth about `starting` --------------------------
        self.assertIsNotNone(health_seen, "health() was never sampled during startup")
        self.assertEqual(health_seen["substate"], "running-starting",
                         health_seen["reasons"])
        self.assertNotEqual(health_seen["state"], D.STATE_RUNNING)
        self.assertEqual(health_seen["automatic_capture"], "inactive")

        # -- and it really did become running afterwards ---------------------
        self.assertEqual(final["substate"], "running-healthy", final["reasons"])
        self.assertEqual(final["automatic_capture"], "active")
        self.assertEqual(final["state"], D.STATE_RUNNING, final["reasons"])

    def test_invalid_preflight_never_transitions_to_running(self) -> None:
        samples: list[str] = []
        real = W.validate_graph

        def _reject(path, *args, **kwargs):
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                rec = D._read_json(self.wdir / D.HEARTBEAT_FILE) or {}
                samples.append(rec.get("state"))
                time.sleep(0.15)
            return ["schema violation: deliberately invalid"]

        W.validate_graph = _reject
        try:
            code = W._main(["--repo", str(self.root), "--paths", str(self.root),
                            "--heartbeat-interval", "1.0"])
        finally:
            W.validate_graph = real

        self.assertEqual(code, W.EX_VALIDATION, "the failure exit code changed")
        self.assertTrue(samples, "no starting heartbeat was observed during preflight")
        self.assertTrue(all(s == "starting" for s in samples),
                        f"preflight published something other than `starting`: {samples}")
        self.assertNotIn("running", samples)
        rec = D._read_json(self.wdir / D.HEARTBEAT_FILE)
        self.assertEqual(rec["state"], "stopped",
                         "a failed preflight must not leave a running/starting record")
        self.assertEqual(rec["startup_exit_code"], W.EX_VALIDATION)
        self.assertEqual(rec["capture"], "never-operational")

    def test_missing_graph_also_exits_without_a_running_record(self) -> None:
        empty = self.tmp / "empty"
        (empty / ".cosmos").mkdir(parents=True)
        code = W._main(["--repo", str(empty), "--paths", str(empty),
                        "--heartbeat-interval", "1.0"])
        self.assertEqual(code, W.EX_NO_GRAPH, "the explicit failure result changed")
        rec = D._read_json(empty / ".cosmos" / "watcher" / D.HEARTBEAT_FILE)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["state"], "stopped")
        self.assertNotEqual(rec["state"], "running")
        self.assertEqual(rec["startup_exit_code"], W.EX_NO_GRAPH)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
