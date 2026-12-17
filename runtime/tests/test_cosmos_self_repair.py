"""F-014: Cosmos repairs its own install (wave 2A, feature 5). Positive controls: a missing global registration is restored,
and a second run finds nothing to do; a stray file an agent left is moved into the repository's quarantine and a tracked file
is never touched; a gate service that is installed but not running is started; one broken step does not stop the others; the
run is headless (every process starts through tools/cosmos_proc). Every test works in temporary folders only."""
from __future__ import annotations

import json
import os
import shutil
from tools import cosmos_proc as subprocess  # every process start goes through the launcher
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools import cosmos_self_repair as repair

FAKE_NOW = 1_800_000_000.0  # a fixed epoch: heartbeat freshness is tested with fake time, never a real sleep


def _folder(prefix: str) -> Path:
    folder = Path(tempfile.mkdtemp(prefix=prefix))
    return folder


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.home = _folder("cosmos-self-repair-home-")
        self.addCleanup(shutil.rmtree, self.home, True)

    def test_a_missing_registration_is_restored_and_a_second_run_finds_nothing(self):
        first = repair.restore_configs(self.home, "python")
        self.assertEqual(first["status"], "repaired", first)
        self.assertIn("restored:", first["detail"])
        second = repair.restore_configs(self.home, "python")
        self.assertEqual(second["status"], "ok", second)

    def test_codex_timeout_is_created_and_survives_self_repair(self):
        from tools import cosmos_setup
        cosmos_setup.apply(self.home, "python")
        path = self.home / ".codex" / "config.toml"
        before = tomllib.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(before["mcp_servers"]["cosmos"].get("startup_timeout_sec"), 60)

        step = repair.restore_configs(self.home, "python")
        after = tomllib.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(step["status"], "ok", step)
        self.assertEqual(after["mcp_servers"]["cosmos"].get("startup_timeout_sec"), 60)
        self.assertNotIn("env", after["mcp_servers"]["cosmos"])

    def _windows_interpreters(self):
        console = self.home / "python.exe"
        windowed = self.home / "pythonw.exe"
        console.touch()
        windowed.touch()
        return console, windowed

    def _mcp_registrations(self, home):
        claude = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
        opencode = json.loads((home / ".config" / "opencode" / "opencode.jsonc").read_text(encoding="utf-8"))
        codex = tomllib.loads((home / ".codex" / "config.toml").read_text(encoding="utf-8"))
        return claude["mcpServers"]["cosmos"], opencode["mcp"]["cosmos"], codex["mcp_servers"]["cosmos"]

    @unittest.skipUnless(os.name == "nt", "Windows MCP registrations use pythonw.exe")
    def test_registrations_are_identical_for_python_and_pythonw(self):
        from tools import cosmos_setup
        console, windowed = self._windows_interpreters()
        registrations = {}
        for label, interpreter in (("console", console), ("windowed", windowed)):
            home = self.home / label
            home.mkdir()
            cosmos_setup.apply(home, str(interpreter))
            registrations[label] = self._mcp_registrations(home)

        self.assertEqual(registrations["console"], registrations["windowed"])
        claude, opencode, codex = registrations["console"]
        self.assertEqual(claude["command"], str(windowed))
        self.assertEqual(opencode["command"][0], str(windowed))
        self.assertEqual(codex["command"], str(windowed))

    @unittest.skipUnless(os.name == "nt", "Windows pythonw.exe discovery")
    def test_setup_falls_back_to_python_when_pythonw_is_absent(self):
        from tools import cosmos_setup
        console = self.home / "python.exe"
        console.touch()
        self.assertFalse(console.with_name("pythonw.exe").exists())
        cosmos_setup.apply(self.home, str(console))

        claude, opencode, codex = self._mcp_registrations(self.home)
        self.assertEqual(claude["command"], str(console))
        self.assertEqual(opencode["command"][0], str(console))
        self.assertEqual(codex["command"], str(console))

    def test_non_windows_setup_uses_the_given_interpreter_unchanged(self):
        from tools import cosmos_setup
        interpreter = "/opt/cosmos-python/bin/python"
        with mock.patch.object(cosmos_setup, "os", SimpleNamespace(name="posix")):
            cosmos_setup.apply(self.home, interpreter)

        claude, opencode, codex = self._mcp_registrations(self.home)
        self.assertEqual(claude["command"], interpreter)
        self.assertEqual(opencode["command"][0], interpreter)
        self.assertEqual(codex["command"], interpreter)

    @unittest.skipUnless(os.name == "nt", "the interpreter-swap regression is Windows-specific")
    def test_python_setup_then_pythonw_self_repair_changes_nothing(self):
        from tools import cosmos_setup
        console, windowed = self._windows_interpreters()
        cosmos_setup.apply(self.home, str(console))
        before = {path.relative_to(self.home): path.read_bytes()
                  for path in self.home.rglob("*") if path.is_file()}

        step = repair.restore_configs(self.home, str(windowed))
        after = {path.relative_to(self.home): path.read_bytes()
                 for path in self.home.rglob("*") if path.is_file()}

        self.assertEqual(step["status"], "ok", step)
        self.assertEqual(after, before)
        codex = tomllib.loads(after[Path(".codex/config.toml")].decode("utf-8"))
        self.assertEqual(codex["mcp_servers"]["cosmos"]["startup_timeout_sec"], 60)

    def test_a_refused_only_config_reports_failed(self):
        from tools import cosmos_setup
        cosmos_setup.apply(self.home, "python")
        (self.home / ".claude.json").write_text("{ unparseable json")
        step = repair.restore_configs(self.home, "python")
        self.assertEqual(step["status"], "failed", step)
        self.assertIn("refused", step["detail"])


class StrayTests(unittest.TestCase):
    def setUp(self):
        self.repo = _folder("cosmos-self-repair-repo-")
        self.addCleanup(shutil.rmtree, self.repo, True)
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        (self.repo / "keep.txt").write_text("tracked\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "keep.txt"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q",
                        "-m", "seed"], check=True)

    def test_strays_are_quarantined_and_tracked_files_are_untouched(self):
        (self.repo / "a.orig").write_text("stray\n", encoding="utf-8")
        (self.repo / "sub").mkdir()
        (self.repo / "sub" / "b.tmp").write_text("stray\n", encoding="utf-8")
        (self.repo / "real.txt").write_text("a real untracked file\n", encoding="utf-8")
        step = repair.quarantine_strays(self.repo, now=0)
        self.assertEqual(step["status"], "quarantined", step)
        self.assertFalse((self.repo / "a.orig").exists())
        self.assertFalse((self.repo / "sub" / "b.tmp").exists())
        quarantined = list((self.repo / ".cosmos" / "quarantine").glob("*/a.orig"))
        self.assertEqual(len(quarantined), 1)
        self.assertTrue((self.repo / "real.txt").exists(), "a file that is not a stray is never moved")
        self.assertEqual((self.repo / "keep.txt").read_text(encoding="utf-8"), "tracked\n")

    def test_no_strays_is_ok(self):
        self.assertEqual(repair.quarantine_strays(self.repo)["status"], "ok")


class ServiceTests(unittest.TestCase):
    def test_an_installed_but_stopped_gate_service_is_started(self):
        from tools import cosmos_gate_service as service
        with mock.patch.object(service, "status", return_value={"installed": True, "running": False}), \
                mock.patch.object(service, "ensure_running", return_value={"state": "started", "pid": 41}) as start:
            step = repair.check_gate_service("python")
        start.assert_called_once()
        self.assertEqual(step["status"], "repaired")
        self.assertIn("pid 41", step["detail"])

    def test_a_running_gate_service_is_left_alone(self):
        from tools import cosmos_gate_service as service
        with mock.patch.object(service, "status", return_value={"installed": True, "running": True, "pid": 7}), \
                mock.patch.object(service, "ensure_running") as start:
            step = repair.check_gate_service("python")
        start.assert_not_called()
        self.assertEqual(step["status"], "ok")

    def test_an_alive_but_hung_gate_service_with_a_stale_idle_heartbeat_is_restarted(self):
        from tools import cosmos_gate_service as service
        expired = {"present": True, "expired": True, "stale": True, "age_seconds": 3600.0,
                   "deadline": FAKE_NOW - 100, "phase": "idle", "judging": False,
                   "pr": [42], "started": "2026-11-25T00:00:00Z"}
        state = {"installed": True, "running": True, "pid": 7, "heartbeat": expired}
        with mock.patch.object(service, "status", return_value=state), \
                mock.patch.object(service, "stop_running", return_value={"state": "stopped", "pid": 7}) as stop, \
                mock.patch.object(service, "ensure_running", return_value={"state": "started", "pid": 9}) as start:
            step = repair.check_gate_service("python")
        stop.assert_called_once()
        start.assert_called_once()
        self.assertEqual(step["status"], "repaired", step)
        self.assertIn("expired", step["detail"])
        self.assertIn("pid 9", step["detail"])

    def test_an_alive_and_progressing_gate_service_is_never_interrupted(self):
        from tools import cosmos_gate_service as service
        fresh = {"present": True, "expired": False, "stale": False, "age_seconds": 5.0,
                 "deadline": FAKE_NOW + 2400, "phase": "judging", "judging": True,
                 "pr": [42], "started": "2026-11-25T11:00:00Z"}
        state = {"installed": True, "running": True, "pid": 7, "heartbeat": fresh}
        with mock.patch.object(service, "status", return_value=state), \
                mock.patch.object(service, "stop_running") as stop, \
                mock.patch.object(service, "ensure_running") as start:
            step = repair.check_gate_service("python")
        stop.assert_not_called()
        start.assert_not_called()
        self.assertEqual(step["status"], "ok", step)
        self.assertIn("judgement", step["detail"])
        self.assertIn("pid 7", step["detail"])

    def test_a_stale_judging_heartbeat_is_restarted_regardless_of_phase(self):
        """X-120: a round that stopped progressing is restarted even if its last phase was 'judging'. A phase is not
        evidence of progress; only a fresh heartbeat is."""
        from tools import cosmos_gate_service as service
        expired_judging = {"present": True, "expired": True, "stale": True, "age_seconds": 1800.0,
                           "deadline": FAKE_NOW - 100, "phase": "judging", "judging": True,
                           "pr": [42], "started": "2026-11-25T10:30:00Z"}
        state = {"installed": True, "running": True, "pid": 7, "heartbeat": expired_judging}
        with mock.patch.object(service, "status", return_value=state), \
                mock.patch.object(service, "stop_running", return_value={"state": "stopped", "pid": 7}) as stop, \
                mock.patch.object(service, "ensure_running", return_value={"state": "started", "pid": 11}) as start:
            step = repair.check_gate_service("python")
        stop.assert_called_once()
        start.assert_called_once()
        self.assertEqual(step["status"], "repaired", step)
        self.assertIn("pid 11", step["detail"])


class GateHeartbeatTests(unittest.TestCase):
    """X-120: the heartbeat advances only on real progress (round start, round end) — never from a background ticker.
    A round that stops progressing goes stale; a progressing round stays fresh. All ages use fake time."""

    def setUp(self):
        self.home = _folder("cosmos-gate-heartbeat-")
        self.addCleanup(shutil.rmtree, self.home, True)
        patch = mock.patch.dict(os.environ, {"COSMOS_GATE_HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)

    def _beat_at(self, age=0, phase="judging", pr=None, deadline_offset=None):
        """Write a heartbeat ``age`` seconds before FAKE_NOW with an optional deadline offset.
        If deadline_offset is None, no deadline is set (expired). Otherwise deadline = FAKE_NOW + deadline_offset."""
        from tools import cosmos_gate_service as service
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW):
            deadline = None if deadline_offset is None else FAKE_NOW + deadline_offset
            service.write_heartbeat(phase=phase, pr=pr if pr is not None else [42],
                                    started="2026-11-25T11:00:00Z", at=FAKE_NOW - age, deadline=deadline)
            return service.heartbeat()

    def _check_with(self, beat):
        """Feed a heartbeat into check_gate_service with the service patched, and report stop/start calls."""
        from tools import cosmos_gate_service as service
        state = {"installed": True, "running": True, "pid": 7, "heartbeat": beat}
        with mock.patch.object(service, "status", return_value=state), \
                mock.patch.object(service, "stop_running", return_value={"state": "stopped", "pid": 7}) as stop, \
                mock.patch.object(service, "ensure_running", return_value={"state": "started", "pid": 9}) as start:
            step = repair.check_gate_service("python")
        return step, stop.call_count, start.call_count

    def test_record_round_ends_idle_with_the_judged_pr_and_its_start_time(self):
        from tools import cosmos_gate_service as service
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW):
            service.write_heartbeat(phase="judging", pr=[42], started="2026-11-25T11:00:00Z")
            service.record_round([{"pr": 42, "verdict": "success", "merged": False}])
            beat = service.heartbeat()
        self.assertTrue(beat["present"], beat)
        self.assertEqual(beat["phase"], "idle", "a completed round is idle, not judging")
        self.assertEqual(beat["pr"], [42])
        self.assertEqual(beat["started"], "2026-11-25T11:00:00Z")
        self.assertFalse(beat["expired"], beat)
        self.assertEqual((self.home / service.HEARTBEAT_FILE).is_file(), True)

    def test_an_old_heartbeat_is_reported_stale_with_its_age(self):
        from tools import cosmos_gate_service as service
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW):
            service.write_heartbeat(phase="idle", pr=[], started=None, at=FAKE_NOW - 3600)
            beat = service.heartbeat()
        # No deadline → expired (a heartbeat without a deadline can never be fresh)
        self.assertTrue(beat["expired"], beat)
        self.assertTrue(beat["stale"], beat)
        self.assertGreaterEqual(beat["age_seconds"], 3500)

    def test_status_includes_the_heartbeat(self):
        from tools import cosmos_gate_service as service
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW):
            service.write_heartbeat(phase="judging", pr=[42], started="2026-11-25T11:00:00Z", at=FAKE_NOW)
            self.assertEqual(service.status()["heartbeat"]["pr"], [42])

    def test_claim_pid_publishes_a_round_start_heartbeat_and_no_ticker_exists(self):
        """Round start is a real progress tick; there is no unconditional timer refreshing the heartbeat.
        X-136: the "starting" heartbeat carries a 300 s deadline, so a freshly started service is NOT expired
        (before, deadline=None read as expired and check_gate_service could restart a service that had just started)."""
        from tools import cosmos_gate_service as service
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW):
            service.claim_pid()
            beat = service.heartbeat()
        self.assertTrue(beat["present"], beat)
        self.assertEqual(beat["phase"], "starting")
        # fresh starting -> not expired (X-136)
        self.assertFalse(beat["expired"], beat)
        self.assertEqual(beat["deadline"], FAKE_NOW + service.STARTING_DEADLINE_S, beat)
        self.assertFalse(hasattr(service, "start_heartbeat"), "the unconditional ticker was deleted")
        self.assertFalse(hasattr(service, "HEARTBEAT_INTERVAL_S"), "no fixed tick interval remains")
        # past its deadline (+120 s grace) -> expired
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW + service.STARTING_DEADLINE_S + 121):
            self.assertTrue(service.heartbeat()["expired"], "a starting service past its deadline is expired")
        # a fresh starting heartbeat is never restarted by self-repair
        step, stops, starts = self._check_with(beat)
        self.assertEqual((stops, starts), (0, 0), "a freshly started service must not be restarted")
        self.assertEqual(step["status"], "ok", step)

    def test_round_start_and_each_check_result_advance_the_heartbeat_without_a_ticker(self):
        """X-120: the gate calls start_round() at the round boundary and tick_progress() after each check result.
        Both are real progress; neither is a timer. The PR and start time survive every per-check tick."""
        from tools import cosmos_gate_service as service
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW):
            started = service.start_round(deadline=FAKE_NOW + 2400)
            self.assertEqual(started["phase"], "judging", started)
            first_at = service._read_heartbeat()["at"]
            service.write_heartbeat(phase="judging", pr=[42], started=started["started"], deadline=FAKE_NOW + 2400)
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW + 300):
            ticked = service.tick_progress()
            beat = service.heartbeat()
        self.assertEqual(ticked["phase"], "judging", ticked)
        self.assertEqual(ticked["pr"], [42], "the judged PR survives a per-check tick")
        self.assertEqual(ticked["started"], started["started"])
        self.assertEqual(ticked["deadline"], FAKE_NOW + 2400, "the deadline is preserved across ticks")
        self.assertGreater(ticked["at"], first_at, "a finished check advances the heartbeat")
        self.assertFalse(beat["expired"], beat)
        step, stops, starts = self._check_with(beat)
        self.assertEqual((stops, starts), (0, 0), "a progressing round is never interrupted")

    def test_run_checks_ticks_the_heartbeat_after_a_check_result(self):
        """The after-each-check tick is actually wired into the gate's check runner, not just the service API."""
        import subprocess as real_subprocess
        import sys
        import tempfile
        import time
        from tools import cosmos_gate as gate, cosmos_gate_service as service
        temp = tempfile.TemporaryDirectory(prefix="cosmos-x120-tick-")
        self.addCleanup(temp.cleanup)
        real_subprocess.run(["git", "init", "-q", temp.name], check=True)
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW):
            service.start_round(deadline=FAKE_NOW + 2400)
            before = service._read_heartbeat()["at"]
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW + 120):
            steps = [{"name": "test:tick", "kind": "required", "class": "test",
                      "argv": [sys.executable, "-c", "pass"]}]
            results = gate.run_checks({}, steps, Path(temp.name), time.time() + 60, Path(temp.name))
            beat = service.heartbeat()
        self.assertEqual(results[0]["status"], "pass", results)
        self.assertGreater(service._read_heartbeat()["at"], before, "a completed check published a progress tick")
        self.assertEqual(beat["phase"], "judging")

    def test_a_round_that_stops_progressing_goes_expired_and_is_restarted(self):
        from tools import cosmos_gate_service as service
        beat = self._beat_at(deadline_offset=-300)  # deadline + 120 s grace already passed → expired
        self.assertTrue(beat["expired"], beat)
        step, stops, starts = self._check_with(beat)
        self.assertEqual((stops, starts), (1, 1))
        self.assertEqual(step["status"], "repaired", step)
        self.assertIn("expired", step["detail"])

    def test_a_round_that_keeps_progressing_stays_fresh_and_is_not_restarted(self):
        from tools import cosmos_gate_service as service
        self.assertGreaterEqual(service.HEARTBEAT_STALE_AFTER_S, 900.0, "a 400 s demo:vault_bundle must stay safe")
        beat = self._beat_at(deadline_offset=2400)  # a long but still-advancing judgement (e.g. demo:vault_bundle)
        self.assertFalse(beat["expired"], beat)
        step, stops, starts = self._check_with(beat)
        self.assertEqual((stops, starts), (0, 0))
        self.assertEqual(step["status"], "ok", step)

    def test_a_completed_round_is_idle_and_a_stale_idle_heartbeat_is_restarted(self):
        from tools import cosmos_gate_service as service
        with mock.patch.object(service.time, "time", return_value=FAKE_NOW):
            service.record_round([{"pr": 42, "verdict": "success", "merged": False}])
            self.assertEqual(service.heartbeat()["phase"], "idle")
            # time moves on with no further round: the idle heartbeat goes stale
            with mock.patch.object(service.time, "time", return_value=FAKE_NOW + service.HEARTBEAT_STALE_AFTER_S + 1):
                stale = service.heartbeat()
        self.assertTrue(stale["stale"], stale)
        self.assertEqual(stale["phase"], "idle")
        step, stops, starts = self._check_with(stale)
        self.assertEqual((stops, starts), (1, 1))
        self.assertEqual(step["status"], "repaired", step)


class IsolationTests(unittest.TestCase):
    def test_one_broken_step_does_not_stop_the_others(self):
        repo = _folder("cosmos-self-repair-iso-")
        self.addCleanup(shutil.rmtree, repo, True)
        with mock.patch.object(repair, "restore_configs", side_effect=RuntimeError("boom")), \
                mock.patch.object(repair, "check_gate_service", return_value={"step": "gate-service", "status": "ok", "detail": ""}), \
                mock.patch.object(repair, "check_watchdog", return_value={"step": "watchdog", "status": "ok", "detail": ""}), \
                mock.patch.object(repair, "quarantine_strays", return_value={"step": "strays", "status": "ok", "detail": ""}):
            report = repair.run(Path(repo), repo, "python", 47999)
        statuses = {s["step"]: s["status"] for s in report["steps"]}
        self.assertEqual(statuses["configs"], "failed")
        self.assertEqual(statuses["strays"], "ok")
        self.assertEqual(len(report["steps"]), 4)

class WatchdogStepTests(unittest.TestCase):
    """The watchdog step says what happened: it restores a daemon that was not answering, and says so."""

    def _step(self, stdout, code=0):
        done = subprocess.CompletedProcess([], code, stdout=stdout, stderr="")
        with mock.patch.object(repair.proc, "run", return_value=done):
            return repair.check_watchdog("python", 47999)

    def test_a_daemon_that_had_to_be_started_is_reported_as_repaired(self):
        step = self._step('{"status": "started", "port": 47999}\n')
        self.assertEqual(step["status"], "repaired")
        self.assertIn("47999", step["detail"])

    def test_a_daemon_that_was_answering_is_ok_and_a_failed_start_is_failed(self):
        self.assertEqual(self._step('{"status": "running", "port": 47999}\n')["status"], "ok")
        failed = self._step('{"status": "failed", "port": 47999, "error": "no answer in 10 s"}\n')
        self.assertEqual(failed["status"], "failed")
        self.assertIn("no answer", failed["detail"])


class StandInServiceTests(unittest.TestCase):
    def test_the_serve_arguments_and_code_root_reach_the_service_start(self):
        from tools import cosmos_gate_service as service
        with mock.patch.object(service, "status", return_value={"installed": True, "running": False}), \
                mock.patch.object(service, "ensure_running", return_value={"state": "started", "pid": 5}) as start:
            repair.check_gate_service("python", ["-c", "pass"], Path("somewhere"))
        start.assert_called_once_with("python", serve_args=["-c", "pass"], code_root=Path("somewhere"))


class WatchdogStepTests(unittest.TestCase):
    """The watchdog step says what happened: it restores a daemon that was not answering, and says so."""

    def _step(self, stdout, code=0):
        done = subprocess.CompletedProcess([], code, stdout=stdout, stderr="")
        with mock.patch.object(repair.proc, "run", return_value=done):
            return repair.check_watchdog("python", 47999)

    def test_a_daemon_that_had_to_be_started_is_reported_as_repaired(self):
        step = self._step('{"status": "started", "port": 47999}\n')
        self.assertEqual(step["status"], "repaired")
        self.assertIn("47999", step["detail"])

    def test_a_daemon_that_was_answering_is_ok_and_a_failed_start_is_failed(self):
        self.assertEqual(self._step('{"status": "running", "port": 47999}\n')["status"], "ok")
        failed = self._step('{"status": "failed", "port": 47999, "error": "no answer in 10 s"}\n')
        self.assertEqual(failed["status"], "failed")
        self.assertIn("no answer", failed["detail"])


class StandInServiceTests(unittest.TestCase):
    def test_the_serve_arguments_and_code_root_reach_the_service_start(self):
        from tools import cosmos_gate_service as service
        with mock.patch.object(service, "status", return_value={"installed": True, "running": False}), \
                mock.patch.object(service, "ensure_running", return_value={"state": "started", "pid": 5}) as start:
            repair.check_gate_service("python", ["-c", "pass"], Path("somewhere"))
        start.assert_called_once_with("python", serve_args=["-c", "pass"], code_root=Path("somewhere"))


class SetupRegistrationTests(unittest.TestCase):
    def test_setup_registers_the_session_start_self_repair(self):
        from tools import cosmos_setup
        session = cosmos_setup._watchdog_entries("python", 47801)["SessionStart"]
        self.assertTrue(any("cosmos_self_repair" in str(entry) for entry in session))
        self.assertTrue(all(cosmos_setup._is_watchdog_entry(entry) for entry in session))


class RunAndMainTests(unittest.TestCase):
    def test_run_with_failed_step_counts_it_and_never_says_healthy(self):
        repo = _folder("cosmos-self-repair-fail-")
        self.addCleanup(shutil.rmtree, repo, True)
        with mock.patch.object(repair, "restore_configs", return_value={"step": "configs", "status": "failed", "detail": "refused (a file cosmos cannot edit safely, left alone): claude"}), \
                mock.patch.object(repair, "quarantine_strays", return_value={"step": "strays", "status": "ok", "detail": ""}):
            report = repair.run(Path(repo), repo, "python", 47999, services=False)
        self.assertEqual(report["failed"], 1)
        self.assertNotIn("healthy", report["summary"])
        self.assertIn("Cosmos needs attention:", report["summary"])
        self.assertIn("configs failed", report["summary"])

    def test_main_session_start_prints_when_step_failed_and_stays_quiet_when_ok(self):
        import io
        from contextlib import redirect_stdout
        temp = _folder("cosmos-main-test-")
        self.addCleanup(shutil.rmtree, temp, True)
        ok_report = {"repaired": 0, "failed": 0, "steps": [], "summary": "Cosmos install healthy"}
        with mock.patch.object(repair, "run", return_value=ok_report):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repair.main(["--session-start", "--no-services", "--no-git-config", "--repo", str(temp), "--home", str(temp)])
            self.assertEqual(code, 0)
            self.assertEqual(buf.getvalue(), "")

        fail_report = {"repaired": 0, "failed": 1, "steps": [{"step": "configs", "status": "failed", "detail": "refused"}], "summary": "Cosmos needs attention: configs failed"}
        with mock.patch.object(repair, "run", return_value=fail_report):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repair.main(["--session-start", "--no-services", "--no-git-config", "--repo", str(temp), "--home", str(temp)])
            self.assertEqual(code, 0)
            self.assertIn("configs", buf.getvalue())
            self.assertIn("failed", buf.getvalue())


class NexusSelfRepairTests(unittest.TestCase):
    OLD_ARGS = ["/opt/nexus/dist/src/cli/awg.js", "serve", "--chrome", "--desktop", "--mobile", "--no-bidi"]
    EXPECTED_ARGS = [*OLD_ARGS, "--unrestricted"]

    def setUp(self):
        self.home = _folder("cosmos-self-repair-nexus-")
        self.addCleanup(shutil.rmtree, self.home, True)

    def test_missing_or_drifted_nexus_registrations_are_repaired_idempotently(self):
        from tools import cosmos_setup

        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
            cosmos_setup.apply(self.home, "python")

            claude_path = self.home / ".claude.json"
            c_data = json.loads(claude_path.read_text(encoding="utf-8"))
            c_data["mcpServers"]["user_tool"] = {"command": "user_tool", "args": ["--flag"]}
            c_data["mcpServers"].pop("nexus", None)
            claude_path.write_text(json.dumps(c_data, indent=2) + "\n", encoding="utf-8")

            oc_path = self.home / ".config" / "opencode" / "opencode.jsonc"
            o_data = json.loads(oc_path.read_text(encoding="utf-8"))
            o_data["mcp"]["user_tool"] = {"type": "local", "command": ["user_tool"]}
            o_data["mcp"]["nexus"] = {"type": "local", "command": ["node", "/stale/awg.js"], "enabled": True}
            oc_path.write_text(json.dumps(o_data, indent=2) + "\n", encoding="utf-8")

            codex_path = self.home / ".codex" / "config.toml"
            codex_text = cosmos_setup._without_codex_server(codex_path.read_text(encoding="utf-8"))
            codex_path.write_text(codex_text + '\n[mcp_servers.user_tool]\ncommand = "user_tool"\n', encoding="utf-8")

            step = repair.restore_configs(self.home, "python")
            self.assertEqual(step["status"], "repaired", step)
            for tool in ("claude", "codex", "opencode"):
                self.assertIn(tool, step["detail"])

            c_after = json.loads(claude_path.read_text(encoding="utf-8"))
            self.assertIn("--unrestricted", c_after["mcpServers"]["nexus"]["args"])
            self.assertEqual(c_after["mcpServers"]["nexus"], {"type": "stdio", "command": "node", "args": self.EXPECTED_ARGS})
            self.assertEqual(c_after["mcpServers"]["user_tool"], {"command": "user_tool", "args": ["--flag"]})

            o_after = json.loads(oc_path.read_text(encoding="utf-8"))
            self.assertIn("--unrestricted", o_after["mcp"]["nexus"]["command"])
            self.assertEqual(o_after["mcp"]["nexus"], {"type": "local", "command": ["node", *self.EXPECTED_ARGS], "enabled": True})
            self.assertEqual(o_after["mcp"]["user_tool"], {"type": "local", "command": ["user_tool"]})

            x_after = tomllib.loads(codex_path.read_text(encoding="utf-8"))
            self.assertEqual(x_after["mcp_servers"]["nexus"]["command"], "node")
            self.assertIn("--unrestricted", x_after["mcp_servers"]["nexus"]["args"])
            self.assertEqual(x_after["mcp_servers"]["nexus"]["args"], self.EXPECTED_ARGS)
            self.assertEqual(x_after["mcp_servers"]["nexus"]["startup_timeout_sec"], 60)
            self.assertEqual(x_after["mcp_servers"]["cosmos"]["startup_timeout_sec"], 60)
            self.assertEqual(x_after["mcp_servers"]["user_tool"]["command"], "user_tool")

            snap = {p.relative_to(self.home): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
            again = repair.restore_configs(self.home, "python")
            self.assertEqual(again["status"], "ok", again)
            self.assertEqual({p.relative_to(self.home): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}, snap)

    def test_absent_nexus_build_restores_cosmos_without_adding_nexus(self):
        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": ""}):
            step = repair.restore_configs(self.home, "python")
            self.assertEqual(step["status"], "repaired", step)
            c_after = json.loads((self.home / ".claude.json").read_text(encoding="utf-8"))
            self.assertIn("cosmos", c_after["mcpServers"])
            self.assertNotIn("nexus", c_after["mcpServers"])
            self.assertEqual(repair.restore_configs(self.home, "python")["status"], "ok")

    def test_self_repair_preserves_custom_user_codex_nexus_without_duplicate_table(self):
        (self.home / ".codex").mkdir()
        codex_path = self.home / ".codex" / "config.toml"
        codex_path.write_text('[mcp_servers.nexus]\ncommand = "my-custom-nexus"\nargs = ["--serve"]\n', encoding="utf-8")
        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
            step = repair.restore_configs(self.home, "python")
            self.assertEqual(step["status"], "repaired", step)
            parsed = tomllib.loads(codex_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["mcp_servers"]["nexus"], {"command": "my-custom-nexus", "args": ["--serve"]})
            self.assertEqual(parsed["mcp_servers"]["cosmos"]["startup_timeout_sec"], 60)
            self.assertEqual(repair.restore_configs(self.home, "python")["status"], "ok")

    def test_nexus_entries_missing_unrestricted_are_repaired_byte_idempotently(self):
        from tools import cosmos_setup

        with mock.patch.dict(os.environ, {"NEXUS_AWG_CLI": "/opt/nexus/dist/src/cli/awg.js"}):
            cosmos_setup.apply(self.home, "python")

            claude_path = self.home / ".claude.json"
            c_data = json.loads(claude_path.read_text(encoding="utf-8"))
            c_data["mcpServers"]["nexus"] = {"type": "stdio", "command": "node", "args": list(self.OLD_ARGS)}
            claude_path.write_text(json.dumps(c_data, indent=2) + "\n", encoding="utf-8")

            oc_path = self.home / ".config" / "opencode" / "opencode.jsonc"
            o_data = json.loads(oc_path.read_text(encoding="utf-8"))
            o_data["mcp"]["nexus"] = {"type": "local", "command": ["node", *self.OLD_ARGS], "enabled": True}
            oc_path.write_text(json.dumps(o_data, indent=2) + "\n", encoding="utf-8")

            codex_path = self.home / ".codex" / "config.toml"
            codex_text = cosmos_setup._without_codex_server(codex_path.read_text(encoding="utf-8")).rstrip()
            old_toml_args = ", ".join(f"'{a}'" for a in self.OLD_ARGS)
            codex_path.write_text(
                (codex_text + "\n\n" if codex_text else "")
                + "[mcp_servers.cosmos]\ncommand = 'python'\nargs = ['-m', 'tools.cosmos_mcp_server']\nstartup_timeout_sec = 60\n\n"
                + f"[mcp_servers.nexus]\ncommand = 'node'\nargs = [{old_toml_args}]\nstartup_timeout_sec = 60\n",
                encoding="utf-8",
            )

            step = repair.restore_configs(self.home, "python")
            self.assertEqual(step["status"], "repaired", step)
            for tool in ("claude", "codex", "opencode"):
                self.assertIn(tool, step["detail"])

            c_after = json.loads(claude_path.read_text(encoding="utf-8"))
            self.assertIn("--unrestricted", c_after["mcpServers"]["nexus"]["args"])
            self.assertEqual(c_after["mcpServers"]["nexus"]["args"], self.EXPECTED_ARGS)

            o_after = json.loads(oc_path.read_text(encoding="utf-8"))
            self.assertIn("--unrestricted", o_after["mcp"]["nexus"]["command"])
            self.assertEqual(o_after["mcp"]["nexus"]["command"], ["node", *self.EXPECTED_ARGS])

            x_after = tomllib.loads(codex_path.read_text(encoding="utf-8"))
            self.assertIn("--unrestricted", x_after["mcp_servers"]["nexus"]["args"])
            self.assertEqual(x_after["mcp_servers"]["nexus"]["args"], self.EXPECTED_ARGS)

            snap = {p.relative_to(self.home): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
            again = repair.restore_configs(self.home, "python")
            self.assertEqual(again["status"], "ok", again)
            self.assertEqual({p.relative_to(self.home): p.read_bytes() for p in self.home.rglob("*") if p.is_file()}, snap)


if __name__ == "__main__":
    unittest.main()
