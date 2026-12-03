"""LC1.23 live tests — daemon install lifecycle, supervision, honest health.

Focused suite — run ONLY this module:

    python -m unittest runtime.tests.test_daemon_supervisor_c5b -v

Adopted from the pre-split C5 mixed module
(``test_retrieval_daemon_live_c5.py``, classes ``DaemonInstallContractC5``
and ``DaemonSupervisionLifecycleC5``) and extended for the required LC1.23
outcomes (DEC-2026-0927-01):

* Install contract: dry-run renders the plan with ZERO OS commands; a real
  install executes only through an injected recording runner — the real
  scheduled task on this machine is NEVER created by tests. Idempotent
  install, clean + idempotent uninstall.
* Honest health state: the probe reports exactly one of
  ``running | stopped | not-installed | degraded`` (+ granular substate);
  ``not-installed`` is a fully supported honest state and a dry run is never
  presented as active/completed automatic functionality.
* Supervision: real ephemeral child processes (temp fixtures, bounded
  timeouts) prove start/capture/stop, bounded restart budget with
  restart-on-crash backoff, graceful stop (never forced), and degraded
  state after the budget is exhausted.
* Automatic environment-change detection: root-moved, graph-missing,
  permissions-lost and harness-change surface as health transitions plus
  durable OPENED/RESOLVED records in ``.cosmos/watcher/alerts.jsonl``
  (NEVER ``.cosmos/run-monitor/*``, which belongs to S2). The watcher
  re-checks on every heartbeat, so detection is automatic, not on-demand.
* Entry points (H2/H3): ``cosmos watcher ...`` and ``cosmos daemon ...``
  dispatch through ``tools/cosmos.py`` argv passthrough to the owning
  modules' CLIs (proven by real subprocess runs).
* G3 firing records (LP3 handoff): watcher start + observed events fire
  ``daemon:fs-event`` into ``.cosmos/triggers/filesystem-watcher.jsonl``,
  supervisor baseline writes fire ``daemon:supervisor-heartbeat`` into
  ``.cosmos/triggers/continuous-daemon.jsonl`` — machine-matched to HEAD,
  best-effort, never raising. ``ensure_installed_on_session_start`` is the
  H3b install trigger (SessionStart call site C3-owned) and self-guards
  so tests never create a real OS task.

No test here calls certify()/auto_certify() or touches the obligation
ledger, and none writes outside temp fixtures + the repo's own gitignored
``.cosmos/`` is left untouched (pollution-guard enforced).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

from tools import cosmos_daemon_supervisor as S

REPO_ROOT = Path(__file__).resolve().parents[2]
GRAPH_FIXTURE = REPO_ROOT / "fixtures" / "developer" / "graph.json"

WATCHDOG_AVAILABLE = True
try:
    import watchdog  # noqa: F401
except ImportError:  # pragma: no cover - depends on host
    WATCHDOG_AVAILABLE = False


def _recording_runner() -> tuple[Any, list[list[str]]]:
    """A runner that records OS commands instead of executing them."""
    calls: list[list[str]] = []

    class _Recorded:
        def __init__(self, argv: Sequence[str]) -> None:
            self.returncode = 0
            self.stdout = "recorded (not executed on this machine)\n"
            self.stderr = ""

    def runner(argv: Sequence[str], **kwargs: Any) -> Any:
        calls.append([str(a) for a in argv])
        return _Recorded(argv)

    return runner, calls


def _temp_repo(prefix: str) -> Path:
    """Temp project root, git-initialised WITH a commit, developer graph fixture.

    The commit matters: G3 firing records carry ``head_sha`` (record_trigger
    reads ``git rev-parse HEAD``), so a repo without a commit cannot append
    one. ``.cosmos/`` is gitignored like the real World.
    """
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    subprocess.run(
        ["git", "init", "-q", str(tmp)],
        check=True,
        capture_output=True,
        timeout=60,
    )
    for key, value in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(
            ["git", "-C", str(tmp), "config", key, value],
            check=True,
            capture_output=True,
            timeout=60,
        )
    (tmp / ".gitignore").write_text(".cosmos/\n", encoding="utf-8")
    (tmp / ".cosmos").mkdir()
    shutil.copy2(GRAPH_FIXTURE, tmp / ".cosmos" / "graph.json")
    (tmp / "seed.txt").write_text("seed\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(tmp), "add", "."],
        check=True,
        capture_output=True,
        timeout=60,
    )
    subprocess.run(
        ["git", "-C", str(tmp), "commit", "-q", "-m", "init"],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return tmp


def _write(root: Path, rel: str, payload: dict[str, Any]) -> None:
    path = root / S.WATCHER_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _read_trigger_records(root: Path, capability: str) -> list[dict[str, Any]]:
    path = root / ".cosmos" / "triggers" / f"{capability}.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _run_cosmos_cli(*args: str, timeout: float = 90.0) -> subprocess.CompletedProcess[str]:
    """Run `python -m tools.cosmos <args>` from the repository root."""
    return subprocess.run(
        [sys.executable, "-m", "tools.cosmos", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _fresh_heartbeat(root: Path, *, state: str = "running", age_s: float = 0.0) -> dict[str, Any]:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age_s))
    payload = {
        "schema": S.SCHEMA_HEARTBEAT,
        "state": state,
        "pid": os.getpid(),
        "ts": ts,
        "ticks": 3,
        "repo": str(root),
    }
    _write(root, S.HEARTBEAT_FILE, payload)
    return payload


def _fresh_supervisor(root: Path, *, age_s: float = 0.0) -> dict[str, Any]:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age_s))
    payload = {
        "schema": S.SCHEMA_SUPERVISOR,
        "state": "running",
        "pid": os.getpid(),
        "child_pid": os.getpid(),
        "restarts": 0,
        "ts": ts,
        "root": str(root),
    }
    _write(root, S.SUPERVISOR_FILE, payload)
    return payload


class DaemonInstallContractC5b(unittest.TestCase):
    """Install/uninstall lifecycle — temp fixtures, recording runner only."""

    def setUp(self) -> None:
        self.root = _temp_repo("c5b-install-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_01_not_installed_state_is_honest_and_supported(self) -> None:
        report = S.status(self.root)
        self.assertEqual(report["state"], "not-installed")
        self.assertEqual(report["substate"], "not-installed")
        self.assertEqual(report["state"], S.STATE_NOT_INSTALLED)
        self.assertEqual(report["exit_code"], S.EX_NOT_INSTALLED)
        self.assertEqual(report["automatic_capture"], "inactive")
        self.assertIn(report["state"], S.STATE_VALUES)
        self.assertIn("install", report["hint"])
        self.assertIn("opt-in", " ".join(report["reasons"]).lower())
        # never presented as completed/active automatic functionality
        blob = json.dumps(report).lower()
        for banned in ('"automatic_capture": "active"', "completed", "running-healthy"):
            self.assertNotIn(banned, blob)

    def test_02_dry_run_install_records_plan_without_executing(self) -> None:
        runner, calls = _recording_runner()
        report = S.install(self.root, dry_run=True, runner=runner)
        self.assertEqual(calls, [], "dry run must not execute any OS command")
        self.assertEqual(report["os_install"], "planned-not-executed")
        plan_ids = [e["id"] for e in report["plan"]]
        self.assertIn("schtasks-create", plan_ids)
        create = next(e for e in report["plan"] if e["id"] == "schtasks-create")
        self.assertIn("/SC", create["argv"])
        self.assertIn("ONLOGON", create["argv"])
        self.assertTrue((self.root / S.WATCHER_DIR / S.INSTALL_FILE).is_file())
        self.assertTrue((self.root / S.WATCHER_DIR / S.BASELINE_FILE).is_file())
        status = S.status(self.root)
        # a dry run is NOT installed: honest not-installed with the granular
        # substate explaining exactly why.
        self.assertEqual(status["state"], S.STATE_NOT_INSTALLED)
        self.assertEqual(status["substate"], "installed-dry-run-not-active")
        self.assertEqual(status["exit_code"], S.EX_NOT_INSTALLED)
        self.assertEqual(status["automatic_capture"], "inactive")

    def test_03_install_executes_plan_through_runner_not_the_machine(self) -> None:
        runner, calls = _recording_runner()
        report = S.install(self.root, dry_run=False, runner=runner)
        self.assertEqual(report["os_install"], "executed")
        creates = [c for c in calls if c and c[0] == "schtasks" and "/Create" in c]
        self.assertEqual(len(creates), 1, calls)
        self.assertEqual(creates[0][creates[0].index("/TN") + 1], S.task_name_for(self.root))
        status = S.status(self.root)
        self.assertEqual(status["state"], S.STATE_STOPPED)
        self.assertEqual(status["substate"], "installed-not-running")
        self.assertEqual(status["automatic_capture"], "inactive")
        self.assertEqual(status["exit_code"], S.EX_NOT_RUNNING)

    def test_04_install_is_idempotent(self) -> None:
        runner1, calls1 = _recording_runner()
        first = S.install(self.root, dry_run=False, runner=runner1)
        runner2, calls2 = _recording_runner()
        second = S.install(self.root, dry_run=False, runner=runner2)
        self.assertEqual(first["install"]["task_name"], second["install"]["task_name"])
        creates2 = [c for c in calls2 if c and c[0] == "schtasks" and "/Create" in c]
        # same /TN, /F (force overwrite) — one task, no duplicates
        self.assertEqual(len(creates2), 1, calls2)
        self.assertEqual(
            creates2[0][creates2[0].index("/TN") + 1],
            first["install"]["task_name"],
        )
        self.assertIn("/F", creates2[0])
        self.assertTrue((self.root / S.WATCHER_DIR / S.INSTALL_FILE).is_file())
        self.assertEqual(S.status(self.root)["state"], S.STATE_STOPPED)

    def test_05_uninstall_deregisters_and_removes_contract(self) -> None:
        runner, calls = _recording_runner()
        S.install(self.root, dry_run=False, runner=runner)
        calls.clear()
        report = S.uninstall(self.root, runner=runner)
        self.assertEqual(report["state"], "not-installed")
        deletes = [c for c in calls if c and c[0] == "schtasks" and "/Delete" in c]
        self.assertEqual(len(deletes), 1, calls)
        wdir = self.root / S.WATCHER_DIR
        self.assertFalse((wdir / S.INSTALL_FILE).exists())
        self.assertFalse((wdir / S.BASELINE_FILE).exists())
        self.assertEqual(S.status(self.root)["state"], S.STATE_NOT_INSTALLED)

    def test_06_uninstall_when_never_installed_is_idempotent(self) -> None:
        runner, calls = _recording_runner()
        report = S.uninstall(self.root, runner=runner)
        self.assertEqual(calls, [], "nothing installed, so no OS command may run")
        self.assertEqual(report["state"], "not-installed")
        self.assertIn("never installed", report["reason"])

    def test_07_uninstall_after_dry_run_touches_no_os_command(self) -> None:
        S.install(self.root, dry_run=True, runner=lambda *a, **k: None)
        runner, calls = _recording_runner()
        report = S.uninstall(self.root, runner=runner)
        self.assertEqual(calls, [], "nothing was installed at OS level, so nothing is deleted")
        self.assertEqual(report["state"], "not-installed")
        self.assertEqual(S.status(self.root)["state"], S.STATE_NOT_INSTALLED)

    def test_08_start_without_install_refuses_honestly(self) -> None:
        report = S.start(self.root)
        self.assertEqual(report["state"], S.STATE_NOT_INSTALLED)
        self.assertIn("install", report["reason"])

    def test_09_health_probe_distinguishes_fresh_stale_and_absent(self) -> None:
        runner, _ = _recording_runner()
        S.install(self.root, dry_run=False, runner=runner)
        old = 3600.0

        # fresh watcher + fresh supervisor -> healthy (proactive heartbeat)
        _fresh_heartbeat(self.root)
        _fresh_supervisor(self.root)
        fresh = S.health(self.root)
        self.assertEqual(fresh["state"], S.STATE_RUNNING)
        self.assertEqual(fresh["substate"], "running-healthy")
        self.assertEqual(fresh["exit_code"], S.EX_HEALTHY)
        self.assertEqual(fresh["automatic_capture"], "active")

        # supervisor fresh, watcher heartbeat stale -> degraded, not healthy
        _fresh_heartbeat(self.root, age_s=old)
        degraded = S.health(self.root)
        self.assertEqual(degraded["state"], S.STATE_DEGRADED)
        self.assertEqual(degraded["substate"], "running-degraded")
        self.assertEqual(degraded["exit_code"], S.EX_NOT_RUNNING)

        # a gracefully stopped watcher (state=stopped) never counts as alive
        _fresh_heartbeat(self.root, state="stopped")
        stopped = S.health(self.root)
        self.assertEqual(stopped["state"], S.STATE_DEGRADED)

        # everything stale -> installed but INACTIVE (honest, not "completed")
        _fresh_supervisor(self.root, age_s=old)
        _fresh_heartbeat(self.root, state="running", age_s=old)
        down = S.health(self.root)
        self.assertEqual(down["state"], S.STATE_STOPPED)
        self.assertEqual(down["substate"], "installed-not-running")
        self.assertEqual(down["exit_code"], S.EX_NOT_RUNNING)
        self.assertEqual(down["automatic_capture"], "inactive")

    def test_10_pid_alive_never_uses_os_kill_on_windows(self) -> None:
        self.assertTrue(S.pid_alive(os.getpid()))
        self.assertFalse(S.pid_alive(None))
        self.assertFalse(S.pid_alive(-1))
        # an invalid pid must not raise (and must not be signalled)
        self.assertFalse(S.pid_alive("not-a-pid"))


class DaemonHealthStateEnumC5b(unittest.TestCase):
    """Required outcome #3: exactly running | stopped | not-installed | degraded."""

    def setUp(self) -> None:
        self.root = _temp_repo("c5b-state-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_state_values_are_exactly_the_four_required(self) -> None:
        self.assertEqual(
            set(S.STATE_VALUES),
            {"running", "stopped", "not-installed", "degraded"},
        )
        # every substate maps into the four-state enum
        for substate, state in S._STATE_OF_SUBSTATE.items():
            self.assertIn(state, S.STATE_VALUES, substate)

    def test_unsupervised_running_watcher_reports_running(self) -> None:
        # config absent + fresh heartbeat: it IS running (honest), while
        # automatic_capture says unsupervised.
        _fresh_heartbeat(self.root)
        report = S.health(self.root)
        self.assertEqual(report["state"], S.STATE_RUNNING)
        self.assertEqual(report["substate"], "running-unsupervised")
        self.assertEqual(report["exit_code"], S.EX_HEALTHY)
        self.assertEqual(report["automatic_capture"], "active-unsupervised")

    def test_crash_loop_marker_degrades_and_recovers(self) -> None:
        runner, _ = _recording_runner()
        S.install(self.root, dry_run=False, runner=runner)

        # give-up marker present, watcher down -> degraded (never a clean
        # "stopped" that would hide the crash loop)
        S.note_supervisor_gave_up(
            self.root, restarts=3, last_exit=3, state_from=S.STATE_STOPPED
        )
        down = S.health(self.root)
        self.assertEqual(down["state"], S.STATE_DEGRADED)
        self.assertTrue(down["crash_loop"])
        self.assertIn(S.ALERT_RESTART_BUDGET, down["alerts_open"])
        alerts = S._read_alerts(self.root)
        opened = [a for a in alerts if a["event"] == "OPENED" and a["kind"] == S.ALERT_RESTART_BUDGET]
        self.assertEqual(len(opened), 1, alerts)
        self.assertEqual(opened[0]["state_to"], S.STATE_DEGRADED)

        # fresh heartbeat proves recovery -> marker closes, RESOLVED recorded
        _fresh_heartbeat(self.root)
        up = S.health(self.root)
        self.assertEqual(up["state"], S.STATE_RUNNING)
        self.assertFalse(up["crash_loop"])
        self.assertEqual(up["alerts_open"], [])
        self.assertFalse((self.root / S.WATCHER_DIR / S.CRASH_LOOP_FILE).exists())
        resolved = [
            a for a in S._read_alerts(self.root)
            if a["event"] == "RESOLVED" and a["kind"] == S.ALERT_RESTART_BUDGET
        ]
        self.assertEqual(len(resolved), 1, S._read_alerts(self.root))

    def test_never_installed_root_never_alerts(self) -> None:
        bare = Path(tempfile.mkdtemp(prefix="c5b-bare-"))
        self.addCleanup(shutil.rmtree, bare, ignore_errors=True)
        report = S.health(bare)
        self.assertEqual(report["state"], S.STATE_NOT_INSTALLED)
        self.assertFalse(report["engaged"])
        # graph-missing is visible as a reason, but with nothing engaged
        # there is no health transition to record and no alert file created.
        self.assertIn(S.DRIFT_GRAPH_MISSING, report["drift_kinds"])
        self.assertFalse((bare / S.WATCHER_DIR / S.ALERTS_FILE).exists())


class DaemonDriftAlertsC5b(unittest.TestCase):
    """Required outcome #4: automatic environment-change detection + alerts."""

    def setUp(self) -> None:
        self.root = _temp_repo("c5b-drift-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        runner, _ = _recording_runner()
        report = S.install(self.root, dry_run=False, runner=runner)
        self.assertEqual(report["os_install"], "executed")

    def _opened(self, kind: str) -> list[dict[str, Any]]:
        return [
            a for a in S._read_alerts(self.root)
            if a["event"] == "OPENED" and a["kind"] == kind
        ]

    def _resolved(self, kind: str) -> list[dict[str, Any]]:
        return [
            a for a in S._read_alerts(self.root)
            if a["event"] == "RESOLVED" and a["kind"] == kind
        ]

    def test_graph_missing_transition_and_dedup(self) -> None:
        graph = self.root / ".cosmos" / "graph.json"
        graph.unlink()

        first = S.health(self.root)
        self.assertEqual(first["state"], S.STATE_DEGRADED)
        self.assertIn(S.DRIFT_GRAPH_MISSING, first["drift_kinds"])
        self.assertIn(S.DRIFT_GRAPH_MISSING, first["alerts_open"])
        self.assertFalse(first["engaged"] and first["state"] == S.STATE_NOT_INSTALLED)

        second = S.health(self.root)
        self.assertEqual(second["state"], S.STATE_DEGRADED)
        self.assertEqual(
            len(self._opened(S.DRIFT_GRAPH_MISSING)), 1,
            "a still-open drift must not re-open a duplicate alert",
        )

        # condition clears -> RESOLVED record, state returns to stopped
        shutil.copy2(GRAPH_FIXTURE, graph)
        third = S.health(self.root)
        self.assertEqual(third["state"], S.STATE_STOPPED)
        self.assertEqual(third["alerts_open"], [])
        self.assertEqual(len(self._resolved(S.DRIFT_GRAPH_MISSING)), 1)

    def test_alert_records_carry_the_health_transition(self) -> None:
        (self.root / ".cosmos" / "graph.json").unlink()
        S.health(self.root)
        rec = self._opened(S.DRIFT_GRAPH_MISSING)[0]
        self.assertEqual(rec["schema"], S.SCHEMA_ALERT)
        self.assertEqual(rec["state_from"], S.STATE_STOPPED)
        self.assertEqual(rec["state_to"], S.STATE_DEGRADED)
        self.assertEqual(rec["kind"], S.DRIFT_GRAPH_MISSING)
        self.assertTrue(rec["ts"] and rec["detail"] and rec["root"])
        # durable record lives in the watcher's own namespace, never S2's
        self.assertTrue((self.root / S.WATCHER_DIR / S.ALERTS_FILE).is_file())
        self.assertFalse((self.root / ".cosmos" / "run-monitor").exists())

    def test_root_moved_detected(self) -> None:
        moved = Path(str(self.root) + "-moved")
        os.rename(self.root, moved)
        self.addCleanup(shutil.rmtree, moved, ignore_errors=True)
        report = S.health(moved)
        self.assertEqual(report["state"], S.STATE_DEGRADED)
        self.assertIn(S.DRIFT_ROOT_MOVED, report["drift_kinds"])
        opened = [
            a for a in S._read_alerts(moved)
            if a["event"] == "OPENED" and a["kind"] == S.DRIFT_ROOT_MOVED
        ]
        self.assertEqual(len(opened), 1)

    def test_harness_change_detected_and_resolved(self) -> None:
        # baseline recorded at install without AGENTS.md; then it appears
        harness_file = self.root / "AGENTS.md"
        self.assertFalse(harness_file.exists())
        report = S.health(self.root)
        self.assertNotIn(S.DRIFT_HARNESS, report["drift_kinds"])

        harness_file.write_text("# doorway\n", encoding="utf-8")
        drifted = S.health(self.root)
        self.assertEqual(drifted["state"], S.STATE_DEGRADED)
        self.assertIn(S.DRIFT_HARNESS, drifted["drift_kinds"])
        self.assertEqual(len(self._opened(S.DRIFT_HARNESS)), 1)
        self.assertFalse(drifted["harness"]["files_match"])

        harness_file.unlink()
        cleared = S.health(self.root)
        self.assertEqual(cleared["state"], S.STATE_STOPPED)
        self.assertEqual(len(self._resolved(S.DRIFT_HARNESS)), 1)

    def test_permissions_lost_detected_and_resolved(self) -> None:
        graph = self.root / ".cosmos" / "graph.json"
        os.chmod(graph, stat.S_IREAD)
        self.addCleanup(os.chmod, graph, 0o644)

        report = S.health(self.root)
        self.assertEqual(report["state"], S.STATE_DEGRADED)
        self.assertIn(S.DRIFT_PERMISSIONS, report["drift_kinds"])
        self.assertEqual(len(self._opened(S.DRIFT_PERMISSIONS)), 1)

        os.chmod(graph, 0o644)
        cleared = S.health(self.root)
        self.assertEqual(cleared["state"], S.STATE_STOPPED)
        self.assertEqual(len(self._resolved(S.DRIFT_PERMISSIONS)), 1)

    def test_detect_drift_is_pure_observation(self) -> None:
        before = sorted(p.name for p in (self.root / S.WATCHER_DIR).iterdir())
        findings = S.detect_drift(self.root)
        after = sorted(p.name for p in (self.root / S.WATCHER_DIR).iterdir())
        self.assertEqual(before, after, "detect_drift must not write state")
        self.assertIsInstance(findings, list)


@unittest.skipUnless(WATCHDOG_AVAILABLE, "watchdog not installed on this host")
class DaemonSupervisionLifecycleC5b(unittest.TestCase):
    """Real supervised watcher run — temp repo, ephemeral children, no OS install."""

    def setUp(self) -> None:
        self.root = _temp_repo("c5b-life-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.addCleanup(S.stop, self.root)  # never leave a process behind

    def test_supervised_lifecycle_install_start_capture_drift_stop_uninstall(self) -> None:
        runner, calls = _recording_runner()
        install_report = S.install(
            self.root, dry_run=False, runner=runner, heartbeat_interval=1.0
        )
        self.assertEqual(install_report["os_install"], "executed")
        # the OS task itself is never created by this test: only the fake
        # runner saw the command, and `start` only spawns python processes.
        self.assertTrue(all(c[0] != "schtasks" or "/Create" in c for c in calls))

        started = S.start(self.root, timeout=40.0)
        self.assertEqual(started["state"], S.STATE_RUNNING, started)

        health = S.health(self.root)
        self.assertEqual(health["state"], S.STATE_RUNNING)
        self.assertEqual(health["substate"], "running-healthy")
        self.assertLess(health["watcher"]["age_seconds"], 15.0)
        self.assertLess(health["supervisor"]["age_seconds"], 15.0)

        # G3 firing record (LP3 handoff → C5b): the real watcher start
        # machine-matches itself to HEAD in filesystem-watcher.jsonl.
        deadline = time.monotonic() + 8.0
        started_records: list[dict[str, Any]] = []
        while time.monotonic() < deadline and not started_records:
            time.sleep(0.3)
            started_records = [
                r
                for r in _read_trigger_records(self.root, "filesystem-watcher")
                if r.get("result") == "watcher-started"
            ]
        self.assertTrue(started_records, "watcher start did not fire its G3 record")
        self.assertEqual(started_records[0]["trigger"], "daemon:fs-event")
        self.assertEqual(started_records[0]["capability"], "filesystem-watcher")
        self.assertRegex(started_records[0]["head_sha"], r"^[0-9a-f]{40}$")

        # the supervised watcher really captures: write a file, see the event
        (self.root / "lifecycle-probe.txt").write_text("lc1.23 probe\n", encoding="utf-8")
        deadline = time.monotonic() + 12.0
        captured = False
        while time.monotonic() < deadline and not captured:
            time.sleep(0.5)
            try:
                records = json.loads(
                    (self.root / ".cosmos" / "graph.json").read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                continue
            captured = any("lifecycle-probe.txt" in str(r.get("summary", "")) for r in records)
        self.assertTrue(captured, "supervised watcher did not capture a real file event")

        # G3 firing record: the captured event surfaces on the heartbeat path
        # (daemon:fs-event, result event-observed) — bounded by real activity.
        deadline = time.monotonic() + 10.0
        observed: list[dict[str, Any]] = []
        while time.monotonic() < deadline and not observed:
            time.sleep(0.3)
            observed = [
                r
                for r in _read_trigger_records(self.root, "filesystem-watcher")
                if r.get("result") == "event-observed"
            ]
        self.assertTrue(observed, "captured event did not fire daemon:fs-event")
        detail = observed[0].get("detail") or {}
        self.assertTrue(detail.get("path"), observed[0])
        self.assertTrue(detail.get("kind"), observed[0])

        # AUTOMATIC environment-change detection (no probe invoked by us):
        # the watcher's own heartbeat loop must notice the vanished graph and
        # open a durable alert, transitioning health to degraded.
        (self.root / ".cosmos" / "graph.json").unlink()
        deadline = time.monotonic() + 10.0
        opened: list[dict[str, Any]] = []
        while time.monotonic() < deadline and not opened:
            time.sleep(0.5)
            try:
                opened = [
                    a
                    for a in S._read_alerts(self.root)
                    if a["event"] == "OPENED" and a["kind"] == S.DRIFT_GRAPH_MISSING
                ]
            except OSError:
                pass
        self.assertTrue(
            opened, "watcher heartbeat loop did not automatically record drift"
        )
        during = S.health(self.root)
        self.assertEqual(during["state"], S.STATE_DEGRADED)

        # restore the graph: alert resolves again (watcher or probe syncs)
        shutil.copy2(GRAPH_FIXTURE, self.root / ".cosmos" / "graph.json")
        deadline = time.monotonic() + 10.0
        resolved: list[dict[str, Any]] = []
        while time.monotonic() < deadline and not resolved:
            time.sleep(0.5)
            S.health(self.root)  # probe also syncs; either path is acceptable
            resolved = [
                a
                for a in S._read_alerts(self.root)
                if a["event"] == "RESOLVED" and a["kind"] == S.DRIFT_GRAPH_MISSING
            ]
        self.assertTrue(resolved, "drift alert never resolved after recovery")

        stopped = S.stop(self.root, timeout=20.0)
        self.assertFalse(stopped["forced"], stopped)
        after = S.health(self.root)
        self.assertEqual(after["state"], S.STATE_STOPPED)
        self.assertEqual(after["automatic_capture"], "inactive")

        # lifecycle closes honestly: deregistered, state back to not-installed
        removed = S.uninstall(self.root, runner=runner)
        self.assertEqual(removed["state"], "not-installed")
        self.assertEqual(S.status(self.root)["state"], S.STATE_NOT_INSTALLED)

    def test_stop_is_idempotent_when_nothing_runs(self) -> None:
        report = S.stop(self.root)
        self.assertFalse(report["forced"])
        self.assertEqual(report["state"], "not-installed")
        self.assertIn("nothing to stop", report["reason"])


class DaemonRestartBudgetC5b(unittest.TestCase):
    """Required outcome #2: bounded backoff, give-up surfaced as degraded."""

    def setUp(self) -> None:
        self.root = _temp_repo("c5b-budget-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        runner, _ = _recording_runner()
        S.install(self.root, dry_run=False, runner=runner)

    def test_restart_budget_is_bounded_and_give_up_degrades(self) -> None:
        spawn_log = self.root / "spawns.log"
        child_code = (
            f"import pathlib; pathlib.Path(r'{spawn_log}').open('a').write('x');"
            "raise SystemExit(3)"
        )
        started = time.monotonic()
        rc = S.supervise(
            self.root,
            child_argv=[sys.executable, "-c", child_code],
            max_restarts=2,
            backoff_base_s=0.05,
            backoff_max_s=0.1,
            tick_s=0.05,
        )
        elapsed = time.monotonic() - started
        self.assertEqual(rc, S.EX_NOT_RUNNING)
        # bounded: max_restarts + 1 spawns, then honest give-up (never a
        # crash-loop that runs forever), within a bounded wall-clock window
        spawns = spawn_log.read_text(encoding="utf-8")
        self.assertLessEqual(len(spawns), 3, f"unbounded restarts: {spawns!r}")
        self.assertGreaterEqual(len(spawns), 2)
        self.assertLess(elapsed, 20.0, f"backoff not bounded: {elapsed:.1f}s")

        report = S.health(self.root)
        self.assertEqual(report["state"], S.STATE_DEGRADED)
        self.assertTrue(report["crash_loop"])
        opened = [
            a
            for a in S._read_alerts(self.root)
            if a["event"] == "OPENED" and a["kind"] == S.ALERT_RESTART_BUDGET
        ]
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["state_to"], S.STATE_DEGRADED)

    def test_give_up_recovery_closes_the_alert(self) -> None:
        S.note_supervisor_gave_up(
            self.root, restarts=5, last_exit=1, state_from=S.STATE_STOPPED
        )
        self.assertEqual(S.health(self.root)["state"], S.STATE_DEGRADED)
        _fresh_heartbeat(self.root)  # a healthy watcher proves recovery
        recovered = S.health(self.root)
        self.assertEqual(recovered["state"], S.STATE_RUNNING)
        self.assertEqual(recovered["alerts_open"], [])
        kinds = {a["kind"] for a in S._read_alerts(self.root) if a["event"] == "RESOLVED"}
        self.assertIn(S.ALERT_RESTART_BUDGET, kinds)


class CosmosDispatchC5b(unittest.TestCase):
    """H2/H3: first-class `cosmos watcher` / `cosmos daemon` entry points.

    Each check runs the real CLI in a subprocess (bounded timeout) and
    asserts the dispatch reaches the owning module's argparse/behavior —
    argv passthrough, not a re-parsed approximation.
    """

    def test_watcher_dispatch_help_reaches_the_watcher_cli(self) -> None:
        proc = _run_cosmos_cli("watcher", "--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--repo", proc.stdout + proc.stderr)

    def test_watcher_dispatch_missing_repo_is_the_watcher_usage_error(self) -> None:
        # empty remainder falls through to cosmos_fs_watcher's own parser,
        # whose required --repo is the proof the dispatch reached it.
        proc = _run_cosmos_cli("watcher")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("--repo", proc.stderr)

    def test_leading_options_reach_the_owning_cli(self) -> None:
        # LP8 f1: a REMAINDER subparser does not capture a *leading* option, so
        # `cosmos watcher --repo …` used to die at the cosmos layer with
        # "unrecognized arguments" (usage listing {init,open,…}) instead of
        # reaching the watcher. With watcher/daemon in the forwarding
        # allowlist the raw argv passes through, so any failure must carry the
        # OWNING tool's identity — never the cosmos-level dispatcher's.
        for cmd, owner in (("watcher", "cosmos-fs-watcher"), ("daemon", "cosmos-daemon-supervisor")):
            proc = _run_cosmos_cli(cmd, "--definitely-unknown-option")
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn(owner, proc.stderr, f"{cmd}: dispatch did not reach the {cmd} CLI")
            self.assertNotIn("{init,open", proc.stderr, f"{cmd}: cosmos-level error — argv swallowed")

    def test_daemon_dispatch_health_reports_honest_state(self) -> None:
        root = _temp_repo("c5b-disp-")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        proc = _run_cosmos_cli("daemon", "health", "--root", str(root), "--json")
        self.assertEqual(proc.returncode, S.EX_NOT_INSTALLED, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["state"], "not-installed")
        self.assertEqual(report["substate"], "not-installed")

    def test_daemon_dispatch_install_dry_run_never_touches_the_os(self) -> None:
        root = _temp_repo("c5b-disp-")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        proc = _run_cosmos_cli("daemon", "install", "--root", str(root), "--dry-run", "--json")
        self.assertEqual(proc.returncode, S.EX_NOT_RUNNING, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["os_install"], "planned-not-executed")
        plan_ids = [e["id"] for e in report["plan"]]
        self.assertIn("schtasks-create", plan_ids)


class G3FiringRecordsC5b(unittest.TestCase):
    """LC1.33 LP3 handoff to C5b: daemon/watcher auto-trigger firing records."""

    def setUp(self) -> None:
        self.root = _temp_repo("c5b-g3-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_supervisor_baseline_write_fires_continuous_daemon_record(self) -> None:
        runner, calls = _recording_runner()
        S.install(self.root, dry_run=True, runner=runner)
        records = _read_trigger_records(self.root, "continuous-daemon")
        self.assertEqual(len(records), 1, records)
        rec = records[0]
        self.assertEqual(rec["schema"], "cosmos.trigger-record/1")
        self.assertEqual(rec["capability"], "continuous-daemon")
        self.assertEqual(rec["trigger"], "daemon:supervisor-heartbeat")
        self.assertEqual(rec["result"], "daemon-running")
        self.assertEqual(rec["source"], "tools/cosmos_daemon_supervisor.py write_baseline")
        self.assertRegex(rec["head_sha"], r"^[0-9a-f]{40}$")
        self.assertTrue(rec["ts"])
        # dry-run + recording runner: the firing record never implies an OS task
        self.assertTrue(all(c[0] != "schtasks" for c in calls), calls)

    def test_ensure_installed_self_guards_inside_test_process(self) -> None:
        runner, calls = _recording_runner()
        report = S.ensure_installed_on_session_start(self.root, runner=runner)
        self.assertEqual(report["state"], "skipped")
        self.assertIn("test process", report["reason"])
        self.assertEqual(calls, [], "the guard must prevent any OS command")
        self.assertFalse((self.root / S.WATCHER_DIR / S.INSTALL_FILE).exists())

    def test_ensure_installed_honours_no_install_env(self) -> None:
        runner, calls = _recording_runner()
        old = os.environ.get("COSMOS_DAEMON_NO_INSTALL")
        os.environ["COSMOS_DAEMON_NO_INSTALL"] = "1"
        try:
            report = S.ensure_installed_on_session_start(
                self.root, runner=runner, allow_in_test_process=True
            )
        finally:
            if old is None:
                os.environ.pop("COSMOS_DAEMON_NO_INSTALL", None)
            else:
                os.environ["COSMOS_DAEMON_NO_INSTALL"] = old
        self.assertEqual(report["state"], "skipped")
        self.assertEqual(calls, [])

    def test_ensure_installed_installs_via_runner_and_is_idempotent(self) -> None:
        runner, calls = _recording_runner()
        first = S.ensure_installed_on_session_start(
            self.root, runner=runner, allow_in_test_process=True
        )
        self.assertEqual(first["state"], "installed", first)
        creates = [c for c in calls if c and c[0] == "schtasks" and "/Create" in c]
        self.assertEqual(len(creates), 1, calls)

        calls.clear()
        second = S.ensure_installed_on_session_start(
            self.root, runner=runner, allow_in_test_process=True
        )
        self.assertEqual(second["state"], "installed", second)
        self.assertIn("idempotent", second["reason"])
        creates = [c for c in calls if c and c[0] == "schtasks" and "/Create" in c]
        self.assertEqual(creates, [], "idempotent re-entry must not re-create the task")
        queries = [c for c in calls if c and c[0] == "schtasks" and "/Query" in c]
        self.assertEqual(len(queries), 1, calls)

    def test_ensure_installed_never_raises(self) -> None:
        base = Path(tempfile.mkdtemp(prefix="c5b-g3-broken-"))
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        not_a_dir = base / "root.txt"
        not_a_dir.write_text("x", encoding="utf-8")
        report = S.ensure_installed_on_session_start(
            not_a_dir, allow_in_test_process=True, runner=lambda *a, **k: None
        )
        self.assertEqual(report["state"], "cannot-install")
        self.assertTrue(report["reason"])


if __name__ == "__main__":
    unittest.main()
