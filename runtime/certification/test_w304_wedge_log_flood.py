"""W3.04 — one wedge produces exactly one resolution, then permanent silence.

Regression gate for the post-recovery log flood.

The healthy branch in ``supervise()`` used to gate on::

    if stale_streak or wedged_recoveries:

``wedged_recoveries`` is cumulative and never reset, so after the FIRST
successful wedge recovery that condition stayed true forever and the supervisor
emitted ``watcher healthy again (recovered from N wedge event(s))`` on *every*
healthy tick, indefinitely. Observed live on this host: 29 consecutive lines
for a single recovery, and a 337 KB ``supervisor.log``.

The fix separates the two lifetimes:

* ``wedged_recoveries`` stays CUMULATIVE — truthful lifetime accounting of how
  many recoveries were paid for out of the shared restart budget;
* a transient ``recovery_pending`` bit gates the one-shot success log;
* the open-alert set gates the one-shot ``RESOLVED`` (so a supervisor restarted
  mid-recovery still closes a stranded alert, exactly once).

While a supervisor is engaged it is also the ONLY resolver of a wedge alert —
the drift re-check must not close it, because "no drift" says nothing about
whether the replacement watcher has published a fresh heartbeat.

Run alone:  python -m unittest runtime.tests.test_w304_wedge_log_flood
"""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import shutil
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

# Real child programme: the FIRST incarnation publishes exactly one heartbeat
# and then goes silent while staying alive (the wedge condition, for real);
# any later incarnation heartbeats normally, which is what makes "recovered"
# observable rather than merely assumed.
CHILD_SRC = r"""
import json, os, sys, time

hb = sys.argv[1]
marker = hb + ".wedged-once"


def beat(n):
    payload = {
        "schema": "cosmos.watcher-heartbeat/1",
        "state": "running",
        "pid": os.getpid(),
        "repo": ".",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ticks": n,
        "events": 0,
        "last_event_at": None,
        "debounce_ms": 50,
        "watched": ["."],
    }
    with open(hb, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload))


if os.path.exists(marker):
    n = 0
    while True:
        n += 1
        beat(n)
        time.sleep(0.5)

beat(1)
with open(marker, "w", encoding="utf-8") as fh:
    fh.write("wedged-once")
time.sleep(600)
"""

# Second incarnation DELAYS its first publish, so the replacement spends real
# time inside the startup grace with the heartbeat still frozen on the wedged
# child. That window is where the old gate fired RESOLVED (observed live: 25
# false RESOLVED rows sourced from supervise, 12-19 s after their OPENED).
CHILD_SRC_DELAYED = r"""
import json, os, sys, time

hb = sys.argv[1]
delay = float(sys.argv[2])
marker = hb + ".wedged-once"


def beat(n):
    payload = {
        "schema": "cosmos.watcher-heartbeat/1",
        "state": "running",
        "pid": os.getpid(),
        "repo": ".",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ticks": n,
        "events": 0,
        "last_event_at": None,
        "debounce_ms": 50,
        "watched": ["."],
    }
    with open(hb, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload))


if os.path.exists(marker):
    time.sleep(delay)
    n = 0
    while True:
        n += 1
        beat(n)
        time.sleep(0.5)

beat(1)
with open(marker, "w", encoding="utf-8") as fh:
    fh.write("wedged-once")
time.sleep(600)
"""


def _function_source(module: str, name: str) -> str:
    """Exact source of one function, located by ``ast`` (never string search)."""
    source = (REPO_ROOT / module).read_text(encoding="utf-8")
    lines = source.splitlines()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return "\n".join(lines[node.lineno - 1: node.end_lineno or node.lineno])
    raise AssertionError(f"{name} not found in {module}")


def _resolved_is_inside_the_healthy_gate(module: str, fn: str) -> bool:
    """True only if ``supervise``'s wedge RESOLVED append sits inside ``if verdict == "healthy"``.

    ``wedge_verdict`` returns ``"grace"`` for the whole startup grace of a
    replacement -- during which the heartbeat on disk is still the WEDGED
    child's frozen record. Gating RESOLVED on "any non-stale verdict" therefore
    emits a resolution that asserts a fresh heartbeat nobody published; that is
    the bug behind the 12-19 s RESOLVED rows in the live host record. This
    checks containment via ``ast`` rather than text order, because text order
    cannot tell "inside the healthy branch" from "somewhere after it".
    """
    tree = ast.parse((REPO_ROOT / module).read_text(encoding="utf-8"))
    func = next(
        (n for n in ast.walk(tree)
         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn),
        None,
    )
    if func is None:
        raise AssertionError(f"{fn} not found in {module}")
    for node in ast.walk(func):
        if not isinstance(node, ast.If):
            continue
        test = ast.unparse(node.test)
        if "verdict" not in test or "healthy" not in test:
            continue
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            if getattr(sub.func, "id", None) != "append_alert":
                continue
            for kw in sub.keywords:
                if (kw.arg == "event" and isinstance(kw.value, ast.Constant)
                        and kw.value.value == "RESOLVED"):
                    return True
    return False


class WedgeRecoveryLogFloodGate(unittest.TestCase):
    """Drive one REAL wedge recovery, then many healthy ticks, and count."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="w304-flood-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "repo"
        self.wdir = self.root / ".cosmos" / "watcher"
        self.wdir.mkdir(parents=True)
        self.hb_path = self.wdir / "heartbeat.json"
        child = self.tmp / "child.py"
        child.write_text(CHILD_SRC, encoding="utf-8")
        self.child_argv = [sys.executable, str(child), str(self.hb_path)]
        self.thread_errors: list[str] = []
        self.captured = io.StringIO()
        self.addCleanup(self._kill_leftover_child)

    # -- harness ------------------------------------------------------------

    def _kill_leftover_child(self) -> None:  # pragma: no cover - teardown
        rec = D._read_json(self.wdir / "supervisor.json") or {}
        pid = rec.get("child_pid")
        if pid and D.pid_alive(pid):
            try:
                os.kill(int(pid), 9)
            except OSError:
                pass

    def _supervise(self, **overrides) -> None:
        kwargs = {
            "root": self.root,
            "paths": [str(self.root)],
            "debounce_ms": 50,
            "heartbeat_interval": 0.5,
            "child_argv": self.child_argv,
            "tick_s": 0.1,
            "backoff_base_s": 0.05,
            "backoff_max_s": 0.2,
            "max_restarts": 10,
            # Production code path; only the thresholds are scaled down.
            # The bookkeeping under test (one OPENED / one RESOLVED / one
            # log line) is threshold-independent.
            "wedge_startup_grace_s": 1.0,
            "wedge_stale_observations": 2,
            "wedge_freshness_window_s": 2.0,
        }
        kwargs.update(overrides)
        try:
            D.supervise(**kwargs)
        except BaseException as exc:  # noqa: BLE001 - thread must not die silently
            self.thread_errors.append(f"{type(exc).__name__}: {exc}")

    def _alerts(self) -> list[dict]:
        path = self.wdir / D.ALERTS_FILE
        if not path.is_file():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    # -- the gate -----------------------------------------------------------

    def test_one_wedge_then_many_healthy_ticks_logs_and_resolves_exactly_once(self) -> None:
        thread = threading.Thread(target=self._supervise, name="w304-flood", daemon=True)
        with contextlib.redirect_stderr(self.captured):
            thread.start()
            try:
                deadline = time.monotonic() + 90.0
                while time.monotonic() < deadline:
                    if any(a.get("event") == "RESOLVED" for a in self._alerts()):
                        break
                    time.sleep(0.2)
                else:  # pragma: no cover - failure path
                    self.fail(
                        "no RESOLVED alert: wedge recovery never completed; "
                        f"alerts={self._alerts()} stderr={self.captured.getvalue()!r}"
                    )
                # Keep the loop running through many healthy ticks. At tick_s
                # = 0.1 this is ~40 healthy ticks; the flood produced one line
                # per tick, so a regression is unmissable.
                time.sleep(4.0)
            finally:
                (self.wdir / D.STOP_FILE).write_text("{}", encoding="utf-8")
                thread.join(timeout=30.0)

        out = self.captured.getvalue()
        alerts = self._alerts()
        # Count only the wedge alert: the health probe runs its own drift check
        # inside this loop and legitimately opens unrelated kinds (graph-missing
        # in an empty fixture root), which say nothing about wedge bookkeeping.
        opened = [a for a in alerts
                  if a.get("event") == "OPENED" and a.get("kind") == D.ALERT_WATCHER_WEDGED]
        resolved = [a for a in alerts
                    if a.get("event") == "RESOLVED" and a.get("kind") == D.ALERT_WATCHER_WEDGED]
        diag = f"\n--- alerts ---\n{json.dumps(alerts, indent=2)}\n--- stderr ---\n{out}"

        self.assertEqual(
            self.thread_errors, [],
            f"supervise() died: {self.thread_errors}{diag}",
        )

        # OPENED exactly once per wedge
        self.assertEqual(len(opened), 1, f"expected exactly one OPENED, got {opened}{diag}")

        # RESOLVED exactly once, and only once the replacement was healthy
        self.assertEqual(len(resolved), 1,
                         f"expected exactly one RESOLVED, got {resolved}{diag}")
        self.assertIn("heartbeat advancing", str(resolved[0].get("detail")))

        # the success log fires ONCE per recovery, never once per tick
        self.assertEqual(
            out.count("watcher healthy again"), 1,
            "post-recovery log must fire once per recovery, not once per tick:\n" + out,
        )
        self.assertIn("recovery #1", out, "cumulative recovery counter must be truthful")

        # the wedge itself was classified exactly once
        self.assertEqual(out.count("WATCHER_WEDGED"), 1, out)
        self.assertEqual(len(opened), len(resolved), "OPENED/RESOLVED must pair up")

    def test_resolved_is_never_emitted_before_the_replacement_publishes(self) -> None:
        """Behavioural proof of the healthy-only gate, not just its text.

        The replacement DELAYS its first publish for 3.0 s while the startup
        grace is 1.0 s, so for a whole second there is a window in which the
        child is alive, ``wedge_verdict`` can only answer ``"grace"``, and the
        heartbeat on disk still belongs to the WEDGED child. A RESOLVED written
        in that window claims a fresh heartbeat nobody published.

        The old gate (``stale_streak or wedged_recoveries``) fired exactly
        there: on the real host 25 of 40 RESOLVED rows landed 12-19 s after
        their OPENED, i.e. while the replacement was still starting. This test
        fails if any RESOLVED appears while the heartbeat still carries the
        wedged child's pid.
        """
        child = self.tmp / "child_delayed.py"
        child.write_text(CHILD_SRC_DELAYED, encoding="utf-8")
        # Fixture must satisfy BOTH inequalities, each measured from the
        # replacement's spawn S:
        #   delay (3.0) > grace (1.0)          -> the discriminating window exists
        #   grace + required * tick (1.0 + 40*0.1 = 5.0) > delay (3.0)
        #                                      -> the publish at S+3.0 always wins
        #                                        the race against a second wedge
        # The second one is what keeps the scenario "exactly one wedge, then a
        # delayed replacement publishes" instead of cascading.
        self.child_argv = [sys.executable, str(child), str(self.hb_path), "3.0"]
        overrides = {"wedge_stale_observations": 40}

        thread = threading.Thread(
            target=lambda: self._supervise(**overrides),
            name="w304-grace", daemon=True,
        )
        first_beat: float | None = None
        early_resolved: dict | None = None
        resolved: list[dict] = []
        with contextlib.redirect_stderr(self.captured):
            thread.start()
            try:
                deadline = time.monotonic() + 90.0
                opened = None
                while time.monotonic() < deadline:
                    opened = next(
                        (a for a in self._alerts()
                         if a.get("event") == "OPENED"
                         and a.get("kind") == D.ALERT_WATCHER_WEDGED),
                        None,
                    )
                    if opened is not None:
                        break
                    time.sleep(0.05)
                else:  # pragma: no cover - failure path
                    self.fail(
                        "no wedge OPENED: the delayed fixture never wedged; "
                        f"alerts={self._alerts()} stderr={self.captured.getvalue()!r}"
                    )
                wedged_pid = (opened.get("evidence") or {}).get("child_pid")
                self.assertIsNotNone(wedged_pid, f"OPENED carries no child_pid: {opened}")

                while time.monotonic() < deadline:
                    resolved = [a for a in self._alerts()
                                if a.get("event") == "RESOLVED"
                                and a.get("kind") == D.ALERT_WATCHER_WEDGED]
                    hb = D._read_json(self.hb_path)
                    # only a real, different pid counts as a replacement publish;
                    # an unreadable/truncated read must not be mistaken for one.
                    published = (isinstance(hb, dict)
                                 and hb.get("pid") not in (None, wedged_pid))
                    if published and first_beat is None:
                        first_beat = time.monotonic()
                    if resolved and first_beat is None:
                        early_resolved = resolved[0]
                        break
                    if resolved and first_beat is not None:
                        break
                    time.sleep(0.05)
            finally:
                (self.wdir / D.STOP_FILE).write_text("{}", encoding="utf-8")
                thread.join(timeout=30.0)

        out = self.captured.getvalue()
        diag = (f"\n--- alerts ---\n{json.dumps(self._alerts(), indent=2)}"
                f"\n--- stderr ---\n{out}")
        self.assertEqual(self.thread_errors, [],
                         f"supervise() died: {self.thread_errors}{diag}")
        self.assertIsNone(
            early_resolved,
            "RESOLVED was emitted while the heartbeat still belonged to the "
            "wedged child, i.e. before the replacement published anything - "
            f"a false claim of recovery: {json.dumps(early_resolved)}{diag}",
        )
        self.assertIsNotNone(first_beat, f"the replacement never published{diag}")
        self.assertEqual(len(resolved), 1,
                         f"expected exactly one RESOLVED, got {resolved}{diag}")
        self.assertEqual(out.count("watcher healthy again"), 1,
                         f"success log must fire exactly once:\n{out}")
        self.assertEqual(out.count("WATCHER_WEDGED"), 1, out)

    def test_wedged_recoveries_stays_cumulative_while_the_log_gate_is_transient(self) -> None:
        body = _function_source("tools/cosmos_daemon_supervisor.py", "supervise")
        # the cumulative counter is still incremented and still truthful
        self.assertIn("wedged_recoveries += 1", body)
        # but it must no longer gate the one-shot log/resolution
        self.assertNotIn(
            "if stale_streak or wedged_recoveries:", body,
            "the cumulative counter must not gate the recovery log",
        )
        # the transient bit exists, is cleared on success, and gates the log
        self.assertIn("recovery_pending = True", body)
        self.assertIn("recovery_pending = False", body)
        self.assertIn("if recovery_pending:", body)
        # the open-alert set is the RESOLVED latch
        self.assertIn('event="RESOLVED", kind=ALERT_WATCHER_WEDGED', body)
        self.assertIn("ALERT_WATCHER_WEDGED in open_alert_kinds(root_path)", body)
        # ...but the latch is only pulled inside the HEALTHY gate. During the
        # replacement's startup grace `wedge_verdict` returns "grace" while the
        # heartbeat on disk is still the wedged child's frozen record, so a
        # RESOLVED there reports a fresh heartbeat nobody published (observed
        # live: RESOLVED 12-19 s after OPENED, before the replacement beat).
        self.assertIn('if verdict == "healthy":', body)
        self.assertTrue(
            _resolved_is_inside_the_healthy_gate(
                "tools/cosmos_daemon_supervisor.py", "supervise"),
            'the wedge RESOLVED append must be INSIDE `if verdict == "healthy":`, '
            "not merely somewhere after it",
        )

    def test_health_probe_never_closes_a_wedge_alert_behind_the_supervisors_back(self) -> None:
        # The drift re-check resolves every open kind that is not in its own
        # `want` set -- and watcher-wedged is never in `want`. That used to
        # emit RESOLVED ~4 s after OPENED, i.e. before the replacement had
        # published anything at all.
        src = _function_source("tools/cosmos_daemon_supervisor.py", "health")
        start = src.index("for kind in sorted(existing - want):")
        loop = src[start: src.index("else:", start)]
        self.assertIn("ALERT_WATCHER_WEDGED", loop)
        guard = loop.index("ALERT_WATCHER_WEDGED")
        closer = loop.index("continue")
        self.assertLess(
            guard, closer,
            "the wedge guard must come before the RESOLVED append it suppresses",
        )
        self.assertIn('event="RESOLVED"', loop)
        # the not-engaged branch must still be able to close it
        self.assertIn("nothing engaged remains; alert closed", src)

    def test_supervise_passes_wedge_thresholds_through_explicitly(self) -> None:
        # Thresholds must come from the injectable parameters, not from
        # wedge_verdict's default arguments (bound at def time, so a test
        # cannot scale them), and production must keep the real values.
        body = _function_source("tools/cosmos_daemon_supervisor.py", "supervise")
        self.assertIn("required=wedge_stale_observations", body)
        self.assertIn("startup_grace_s=wedge_startup_grace_s", body)
        self.assertIn("freshness_window_s=wedge_freshness_window_s", body)
        self.assertEqual(D.WEDGE_STARTUP_GRACE_S, 30.0)
        self.assertEqual(D.WEDGE_STALE_OBSERVATIONS, 3)
        self.assertEqual(D.FRESH_WINDOW_S, 15.0)
        # the CLI must not expose a way to weaken them
        main_src = _function_source("tools/cosmos_daemon_supervisor.py", "main")
        for flag in ("--wedge-startup-grace", "--wedge-stale-observations",
                     "--wedge-freshness-window"):
            self.assertNotIn(flag, main_src)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
