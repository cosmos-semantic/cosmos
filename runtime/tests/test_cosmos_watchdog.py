"""Progress watchdog: verdict rules, the hook on a real git project with a fake clock, and the setup writer."""
from __future__ import annotations

import json
import os
import re
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_setup, cosmos_watchdog as wd

POLICY = dict(wd.DEFAULT_POLICY)


def _wait_healthy(port: int, timeout: float = 5.0) -> bool:
    """serve() runs in a thread: the first connect can arrive before it has bound the port (Linux CI)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if wd._healthy(port, timeout=0.25):
            return True
        time.sleep(0.05)
    return wd._healthy(port, timeout=0.25)


def _judge(**overrides):
    args = dict(progress=False, waiting=False, streak=1, budget_elapsed_s=0.0, budget_s=5400.0,
                top_rerun=None, top_failure=None, policy=POLICY)
    args.update(overrides)
    return wd.judge(**args)


class VerdictTests(unittest.TestCase):
    def test_product_change_is_progress(self):
        self.assertEqual(_judge(progress=True, streak=0)["verdict"], "PROGRESSING")

    def test_first_no_progress_checkpoint_is_a_warning(self):
        result = _judge(streak=1)
        self.assertEqual(result["verdict"], "WARNING")
        self.assertIn("no product code changed", result["reasons"][0])

    def test_two_consecutive_no_progress_checkpoints_are_stuck(self):
        result = _judge(streak=2)
        self.assertEqual(result["verdict"], "STUCK")
        self.assertIn("2 checkpoints in a row", result["reasons"][0])

    def test_three_reruns_without_a_change_are_stuck_and_name_the_command(self):
        result = _judge(progress=True, top_rerun=("python -m unittest", 3))
        self.assertEqual(result["verdict"], "STUCK")
        self.assertIn("python -m unittest", result["reasons"][0])

    def test_two_reruns_warn_before_they_are_stuck(self):
        result = _judge(streak=1, top_rerun=("python -m unittest", 2))
        self.assertEqual(result["verdict"], "WARNING")

    def test_three_identical_failures_are_stuck(self):
        self.assertEqual(_judge(progress=True, top_failure=("AssertionError: N != N", 3))["verdict"], "STUCK")

    def test_waiting_on_a_long_first_run_is_not_stuck(self):
        result = _judge(waiting=True, streak=3)
        self.assertEqual(result["verdict"], "PROGRESSING")
        self.assertIn("waiting on a long verification run", result["reasons"][0])

    def test_budget_spent_without_progress_is_stuck(self):
        self.assertEqual(_judge(budget_elapsed_s=5400, budget_s=5400)["verdict"], "STUCK")

    def test_budget_spent_with_progress_renews_and_asks_for_a_report(self):
        result = _judge(progress=True, budget_elapsed_s=5400, budget_s=5400)
        self.assertEqual(result["verdict"], "WARNING")
        self.assertTrue(result["renew_budget"])
        self.assertIn("new budget starts", result["reasons"][0])

    def test_product_path_classification(self):
        for product in ("tools/cosmos_bind.py", "runtime/cosmos_runtime/x.py", "src/app/main.py", "install.ps1"):
            self.assertTrue(wd.is_product_path(product), product)
        for other in ("runtime/tests/test_x.py", "scripts/demo/m1.ps1", "docs/a.md", "src/test_helpers.py",
                      "demo/run.py", "demo.py", "README.md", ".cosmos/x.json", "src/app/__tests__/a.js"):
            self.assertFalse(wd.is_product_path(other), other)

    def test_failure_signature_normalises_numbers(self):
        a = wd.failure_signature({"stdout": "", "stderr": "AssertionError: 12 != 13 at 0x1f"})
        b = wd.failure_signature({"stdout": "", "stderr": "AssertionError: 99 != 7 at 0x2a"})
        self.assertEqual(a, b)
        self.assertIsNone(wd.failure_signature({"stdout": "ok", "stderr": ""}))

    def test_policy_rejects_unknown_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.json"
            path.write_text(json.dumps({"interval_s": 60, "intervl_s": 5}), encoding="utf-8")
            with mock.patch.dict(os.environ, {wd.POLICY_ENV: str(path)}):
                with self.assertRaises(ValueError):
                    wd.load_policy()


class HookTests(unittest.TestCase):
    """The hook on a real git project. The clock is passed in; the process sampler is stubbed."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-watchdog-test-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.project = base / "project"
        self.project.mkdir()
        self.home = base / "home"
        env = {wd.HOME_ENV: str(self.home), wd.POLICY_ENV: str(base / "policy.json")}
        (base / "policy.json").write_text(json.dumps({"interval_s": 60, "long_run_s": 30}), encoding="utf-8")
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        sampler = mock.patch.object(wd, "leftover_children", return_value={"available": False, "reason": "test"})
        sampler.start()
        self.addCleanup(sampler.stop)
        notifier = mock.patch.object(wd, "_windows_notify", return_value="test (no balloon)")
        notifier.start()
        self.addCleanup(notifier.stop)
        self._git("init", "-q")
        (self.project / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        self._git("add", ".")
        self._git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "seed")
        self.payload = {"session_id": "s1", "cwd": str(self.project)}

    def _git(self, *args):
        subprocess.run(["git", "-C", str(self.project), *args], check=True, capture_output=True, timeout=120)

    def _event(self, now, event, tool, tool_input=None, response=None):
        payload = dict(self.payload, hook_event_name=event, tool_name=tool, tool_input=tool_input or {})
        if response is not None:
            payload["tool_response"] = response
        return wd.handle_event(payload, "claude", now=now)

    def _run(self, now, command, response=None):
        self._event(now, "PreToolUse", "Bash", {"command": command})
        return self._event(now + 1, "PostToolUse", "Bash", {"command": command}, response or {"stdout": "ok"})

    def test_a_futile_session_gets_a_warning_then_stuck_with_handoff_and_alert(self):
        t0 = 1_000_000.0
        self.assertIsNone(self._event(t0, "PostToolUse", "Read", {"file_path": "app.py"}))
        self._run(t0 + 5, "python -m unittest tests.test_app")
        self._run(t0 + 10, "python -m unittest tests.test_app")
        warning = self._run(t0 + 61, "python -m unittest tests.test_app")
        self.assertIsNotNone(warning)
        self.assertIn("WARNING", warning)
        # The demo file is not product code: only a test/demo edit happened.
        self._event(t0 + 62, "PostToolUse", "Edit", {"file_path": str(self.project / "demo.py")})
        stuck = self._run(t0 + 130, "python -m unittest tests.test_app")
        self.assertIsNotNone(stuck)
        self.assertIn("STUCK", stuck)
        self.assertIn("python -m unittest tests.test_app", stuck)
        memory = (self.project / "cosmos-memory.jsonl").read_text(encoding="utf-8")
        self.assertIn("Watchdog handoff", memory)
        alerts = (wd.watchdog_home() / "alerts").glob("*.jsonl")
        lines = [json.loads(line) for path in alerts for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(len(lines[0]["lines"]), 3)

    def test_a_productive_session_is_never_flagged(self):
        t0 = 2_000_000.0
        for step in range(4):
            now = t0 + step * 70
            self._run(now, "python -m unittest tests.test_app")
            (self.project / "app.py").write_text(f"def f():\n    return {step}\n", encoding="utf-8")
            self._event(now + 30, "PostToolUse", "Edit", {"file_path": str(self.project / "app.py")})
            self._run(now + 40, "python -m unittest tests.test_app")
        messages = [m for m in (self._event(t0 + 300 + k, "PostToolUse", "Read", {}) for k in range(3)) if m]
        self.assertEqual(messages, [])

    def test_a_long_first_run_is_waiting_not_stuck(self):
        t0 = 3_000_000.0
        self._event(t0, "PreToolUse", "Bash", {"command": "python -m unittest"})
        self.assertIsNone(self._event(t0 + 100, "PostToolUse", "Bash", {"command": "python -m unittest"},
                                      {"stdout": "ok"}))
        # The checkpoint after the long run is waiting, so it is not a no-progress checkpoint.
        # The next window with no change is an ordinary no-progress checkpoint: a WARNING, never STUCK.
        message = self._event(t0 + 200, "PostToolUse", "Read", {})
        self.assertIsNotNone(message)
        self.assertIn("WARNING", message)
        self.assertNotIn("STUCK", message)

    def test_a_non_git_folder_is_ignored_and_remembered(self):
        plain = Path(self.project).parent / "plain"
        plain.mkdir()
        payload = {"session_id": "plain", "cwd": str(plain), "tool_name": "Bash", "hook_event_name": "PostToolUse",
                   "tool_input": {"command": "pytest"}}
        self.assertIsNone(wd.handle_event(payload, "claude", now=1.0))
        self.assertIsNone(wd.handle_event(payload, "claude", now=2.0))

    def test_the_hook_entry_point_is_silent_on_bad_input(self):
        import io
        with mock.patch("sys.stdin", io.StringIO("not json")):
            self.assertEqual(wd.main(["hook", "--harness", "claude"]), 0)


class SilentSessionTests(unittest.TestCase):
    """X-119: the background observer catches a hung/silent agent without taking the screen."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-watchdog-silent-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.project = base / "project"
        self.project.mkdir()
        policy = base / "policy.json"
        policy.write_text(json.dumps({"interval_s": 60, "observe_every_s": 60, "active_window_s": 90}),
                          encoding="utf-8")
        patch = mock.patch.dict(os.environ, {wd.HOME_ENV: str(base / "home"), wd.POLICY_ENV: str(policy)})
        patch.start()
        self.addCleanup(patch.stop)
        sampler = mock.patch.object(wd, "leftover_children", return_value={"available": False, "reason": "test"})
        sampler.start()
        self.addCleanup(sampler.stop)
        self._git("init", "-q")
        (self.project / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        self._git("add", ".")
        self._git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "seed")
        self.t0 = 5_000_000.0
        self.silent = {"session_id": "silent", "cwd": str(self.project), "hook_event_name": "UserPromptSubmit"}

    def _git(self, *args):
        subprocess.run(["git", "-C", str(self.project), *args], check=True, capture_output=True, timeout=120)

    def _state(self):
        return wd._load_state(wd._session_path("silent"))

    def test_two_silent_checkpoints_produce_stuck_handoff_and_zero_popups(self):
        wd.handle_event(self.silent, "claude", now=self.t0)
        self.assertEqual(wd.observe_once(now=self.t0 + 70), 1)
        first = self._state()
        self.assertEqual(first["verdict"], "WARNING")
        self.assertEqual(first["checkpoints"][0]["tool_calls_since_last"], 0)
        with mock.patch.object(wd.subprocess, "Popen", side_effect=AssertionError("a window was opened")), \
                mock.patch.object(wd, "_windows_notify", side_effect=AssertionError("a desktop alert was shown")):
            self.assertEqual(wd.observe_once(now=self.t0 + 140), 1)
        state = self._state()
        self.assertEqual(state["verdict"], "STUCK")
        self.assertEqual(len(state["checkpoints"]), 2)
        self.assertEqual([c["tool_calls_since_last"] for c in state["checkpoints"]], [0, 0])
        self.assertEqual([c["silent"] for c in state["checkpoints"]], [True, True])  # X-119: both checkpoints silent
        self.assertIn("silent", " ".join(state["checkpoints"][-1]["reasons"]))
        self.assertIn("STUCK", state["message_pending"])
        self.assertTrue((wd.watchdog_home() / wd.PENDING_FLAG).is_file())
        self.assertIn("Watchdog handoff", (self.project / "cosmos-memory.jsonl").read_text(encoding="utf-8"))
        with mock.patch.object(wd, "_now", return_value=self.t0 + 140):
            status = wd.project_status(self.project)
        self.assertTrue(any(item["verdict"] == "STUCK" for item in status["sessions"]))
        self.assertIn("STUCK", status["last_alert"]["lines"][0])
        self.assertIn("silent", status["last_alert"]["lines"][1])  # the owner is told why: a silent/hung agent
        self.assertIn("suppressed", status["last_alert"]["windows_notification"])


class ProjectStatusExpiryTests(unittest.TestCase):
    """X-181: dead sessions must not look like live watchdog incidents forever."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-watchdog-status-")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.project = base / "project"
        self.project.mkdir()
        patch = mock.patch.dict(os.environ, {wd.HOME_ENV: str(base / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        self.now = 10_000_000.0

    def write_session(self, session_id, *, active_at, last_checkpoint_at=None, started_at=None):
        state = {
            "schema": wd.SCHEMA_SESSION,
            "session_id": session_id,
            "project": str(self.project.resolve()),
            "started_at": self.now - 90000 if started_at is None else started_at,
            "last_checkpoint_at": active_at if last_checkpoint_at is None else last_checkpoint_at,
            "verdict": "STUCK",
            "checkpoints": [{}, {}],
        }
        if active_at is not None:
            state["active_at"] = active_at
        path = wd._session_path(session_id)
        wd._save_state(path, state)
        return path

    def status(self):
        with mock.patch.object(wd, "_now", return_value=self.now):
            return wd.project_status(self.project)

    def test_day_old_inactive_sessions_expire_without_deleting_state_or_alert(self):
        inactive = self.write_session("inactive", active_at=self.now - 86400)
        legacy = self.write_session("legacy-closed", active_at=None, last_checkpoint_at=self.now - 86400)
        self.write_session("recent", active_at=self.now - 60)
        alert = {
            "schema": wd.SCHEMA_ALERT,
            "at": wd._iso(self.now - 30),
            "project": str(self.project.resolve()),
            "lines": ["Cosmos watchdog: STUCK", "No product progress", "Evidence is recorded"],
        }
        alert_path = wd._alert_path(self.project)
        alert_path.parent.mkdir(parents=True, exist_ok=True)
        alert_path.write_text(json.dumps(alert) + "\n", encoding="utf-8")

        status = self.status()

        self.assertEqual([item["session_id"] for item in status["sessions"]], ["recent"])
        self.assertEqual(status["last_alert"], alert)
        self.assertTrue(inactive.is_file())
        self.assertTrue(legacy.is_file())

    def test_day_old_session_with_recent_activity_remains_visible(self):
        self.write_session("active", active_at=self.now - 60, started_at=self.now - 86400)

        status = self.status()

        self.assertEqual([item["session_id"] for item in status["sessions"]], ["active"])


class QuietAlertTests(unittest.TestCase):
    """#389 residual: legacy policy or a direct call can never open a desktop balloon again."""

    def test_owner_alert_never_starts_a_desktop_notifier(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-quiet-alert-") as tmp:
            home = Path(tmp)
            policy = home / "legacy-policy.json"
            policy.write_text(json.dumps({"windows_notify": 1}), encoding="utf-8")
            with mock.patch.dict(os.environ, {wd.HOME_ENV: str(home), wd.POLICY_ENV: str(policy)}), \
                    mock.patch.object(wd.subprocess, "Popen") as launch, \
                    mock.patch.object(wd, "_windows_notify") as notify:
                lines = ["Cosmos watchdog: STUCK", "No product progress", "Evidence is recorded"]
                record = wd.owner_alert(home / "project", lines)
                launch.assert_not_called()
                notify.assert_not_called()
                self.assertEqual(record["lines"], lines)
                self.assertIn("suppressed", record["windows_notification"])
                stored = [json.loads(line) for path in (home / "alerts").glob("*.jsonl")
                          for line in path.read_text(encoding="utf-8").splitlines()]
                self.assertEqual(stored, [record])

    def test_legacy_notifier_entry_point_cannot_open_a_window(self):
        with mock.patch.object(wd.subprocess, "Popen") as launch:
            self.assertIn("disabled", wd._windows_notify("STUCK", "No progress"))
            launch.assert_not_called()


class SetupWatchdogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-watchdog-setup-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "home"
        self.home.mkdir()
        self.python = "C:\\Python\\python.exe"

    def test_claude_hooks_are_added_once_kept_beside_others_and_removed(self):
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({"model": "sonnet", "hooks": {"PostToolUse": [
            {"matcher": "Edit", "hooks": [{"type": "command", "command": "other"}]}]}}), encoding="utf-8")
        cosmos_setup.apply(self.home, self.python)
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "sonnet")
        self.assertEqual(len(data["hooks"]["PostToolUse"]), 2)
        self.assertEqual(data["hooks"]["PreToolUse"][0]["matcher"], "Bash")
        self.assertEqual(data["hooks"]["PreToolUse"][0]["hooks"][0]["type"], "http")
        self.assertIn("cosmos-watchdog", data["hooks"]["PreToolUse"][0]["hooks"][0]["url"])
        self.assertIn("tools.cosmos_watchdog ensure", json.dumps(data["hooks"]["SessionStart"]))
        again = cosmos_setup.apply(self.home, self.python)
        self.assertEqual(again["watchdog_claude"]["status"], "unchanged")
        cosmos_setup.apply(self.home, self.python, remove=True)
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(data, {"model": "sonnet", "hooks": {"PostToolUse": [
            {"matcher": "Edit", "hooks": [{"type": "command", "command": "other"}]}]}})

    def test_watchdog_http_matcher_includes_agent_while_keeping_bash_index_0(self):
        pre = cosmos_setup._watchdog_entries(self.python, 8765)["PreToolUse"]
        self.assertEqual(pre[0]["matcher"], "Bash")
        http_matchers = [g.get("matcher", "") for g in pre if any(h.get("type") == "http" for h in g.get("hooks", []))]
        tokens = set("|".join(http_matchers).split("|"))
        for expected in ("Bash", "PowerShell", "Edit", "Write", "Task", "SubagentTask", "Agent", "mcp__.*"):
            self.assertIn(expected, tokens)


class DaemonTests(unittest.TestCase):
    """The event daemon that Claude Code's HTTP hooks post to (no process starts per call)."""

    def setUp(self):
        import socket
        import threading
        temp = tempfile.TemporaryDirectory(prefix="cosmos-watchdog-daemon-")
        self.addCleanup(temp.cleanup)
        self.addCleanup(wd.drain)  # F-007: the worker finishes its queued events before the folder is removed (Windows)
        base = Path(temp.name)
        self.project = base / "project"
        self.project.mkdir()
        subprocess.run(["git", "-C", str(self.project), "init", "-q"], check=True, capture_output=True, timeout=120)
        (self.project / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.project), "add", "."], check=True, capture_output=True, timeout=120)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-q", "-m", "seed"], check=True, capture_output=True, timeout=120)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        (base / "long.json").write_text(json.dumps({"interval_s": 3600}), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {wd.HOME_ENV: str(base / "home"),
                                                wd.POLICY_ENV: str(base / "long.json")})
        self.env.start()
        self.addCleanup(self.env.stop)
        sampler = mock.patch.object(wd, "leftover_children", return_value={"available": False, "reason": "test"})
        sampler.start()
        self.addCleanup(sampler.stop)
        notifier = mock.patch.object(wd, "_windows_notify", return_value="test (no balloon)")
        notifier.start()
        self.addCleanup(notifier.stop)
        server = threading.Thread(target=wd.serve, args=(self.port,), daemon=True)
        server.start()
        self.assertTrue(_wait_healthy(self.port), "the daemon did not start")

    def _post(self, payload):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", wd.EVENT_PATH, body=json.dumps(payload).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        body = json.loads(response.read() or b"{}")
        conn.close()
        return response.status, body

    def _event(self, event, tool="Read", tool_input=None, session="daemon-1"):
        return {"hook_event_name": event, "session_id": session, "cwd": str(self.project), "tool_name": tool,
                "tool_input": tool_input or {}}

    def test_health_and_a_quiet_event_return_an_empty_answer(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/health")
        self.assertEqual(conn.getresponse().status, 200)
        conn.close()
        self.assertEqual(self._post(self._event("PostToolUse")), (200, {}))
        self.assertEqual(self._post(self._event("PreToolUse", "Bash", {"command": "python -m unittest"})), (200, {}))

    def test_a_due_checkpoint_is_delivered_in_the_http_answer(self):
        (Path(os.environ[wd.POLICY_ENV]).parent / "due.json").write_text(json.dumps({"interval_s": 0}),
                                                                         encoding="utf-8")
        with mock.patch.dict(os.environ, {wd.POLICY_ENV: str(Path(os.environ[wd.POLICY_ENV]).parent / "due.json")}):
            self._post(self._event("PostToolUse", session="due-1"))  # starts the session
            self._post(self._event("PostToolUse", session="due-1"))  # the checkpoint is due: the worker produces it
            wd.drain()  # F-007: the answer does not wait for the worker, so the message comes on the session's next answer
            status, body = self._post(self._event("PostToolUse", session="due-1"))
        self.assertEqual(status, 200)
        context = body["hookSpecificOutput"]["additionalContext"]
        self.assertRegex(context, r"^\[cosmos watchdog\] (WARNING|STUCK)")
        self.assertEqual(body["hookSpecificOutput"]["hookEventName"], "PostToolUse")

    def test_a_non_checkpoint_call_meets_100_ms_p95_and_50_ms_p95_overhead_in_one_run(self):
        # F-007: the original bar, in one run, neither loosened: the daemon's p95 per call at most 100 ms, and the p95 of
        # its overhead over a no-op HTTP stub measured in the same run at most 50 ms
        from tools import cosmos_watchdog_timing as timing
        report = timing.measure(self.port, str(self.project))
        run = report["run"]
        print(f"\n      one run: daemon p95 {run['daemon_p95']:.1f} ms (bound {timing.ABSOLUTE_P95_MS:.0f}); "
              f"overhead p95 {run['overhead_p95']:.1f} ms (bound {timing.OVERHEAD_BOUND_MS:.0f}); "
              f"overhead median {run['overhead_median']:.1f} ms")
        self.assertTrue(report["absolute_ok"], f"daemon p95 {run['daemon_p95']:.1f} ms is over {timing.ABSOLUTE_P95_MS:.0f} ms")
        self.assertTrue(report["overhead_ok"], f"overhead p95 {run['overhead_p95']:.1f} ms is over {timing.OVERHEAD_BOUND_MS:.0f} ms")

    def test_positive_control_a_watchdog_with_an_injected_150_ms_delay_fails_the_same_bounds(self):
        # the bounds must not get looser: the same measurement, against a daemon that waits 150 ms on every event, fails
        from tools import cosmos_watchdog_timing as timing
        with mock.patch.dict(os.environ, {wd.INJECT_DELAY_ENV: "150"}):
            report = timing.measure(self.port, str(self.project), calls=20)
        run = report["run"]
        print(f"\n      positive control, daemon with 150 ms injected: daemon p95 {run['daemon_p95']:.1f} ms, overhead p95 "
              f"{run['overhead_p95']:.1f} ms, overhead median {run['overhead_median']:.1f} ms: fails as it must")
        self.assertFalse(report["ok"], "a 150 ms daemon must fail the bounds")
        self.assertGreater(run["overhead_median"], 100.0,
                           f"the injected 150 ms shows as {run['overhead_median']:.1f} ms of overhead")


class SingleDaemonTests(unittest.TestCase):
    """X-011: one daemon per port. Windows only (the exclusive bind and the process count are Windows behaviour).
    Each test uses its own free port and its own watchdog home, and stops the daemons it started."""

    def setUp(self):
        if os.name != "nt":
            self.skipTest("the exclusive bind and the process table are Windows checks")
        import shutil
        import socket
        self.home = Path(tempfile.mkdtemp(prefix="cosmos-wd-single-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        repo = str(Path(__file__).resolve().parents[2])
        self.env = {**os.environ, "COSMOS_WATCHDOG_HOME": str(self.home), "COSMOS_WATCHDOG_PORT": str(self.port),
                    "PYTHONPATH": repo}
        self.repo = repo

    def _stop_daemons(self):
        record = self.home / wd.DAEMON_FILE
        if record.is_file():
            pid = int(json.loads(record.read_text(encoding="utf-8")).get("pid") or 0)
            if pid:
                subprocess.kill_tree(pid)

    def test_twenty_concurrent_ensures_leave_exactly_one_daemon_and_one_listener(self):
        ensures = [subprocess.Popen([sys.executable, "-m", "tools.cosmos_watchdog", "ensure", "--port", str(self.port)],
                                    cwd=self.repo, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True) for _ in range(20)]
        self.addCleanup(self._stop_daemons)
        outputs = [process.communicate(timeout=180)[0] for process in ensures]
        statuses = [json.loads(out.strip().splitlines()[-1])["status"] for out in outputs]
        ensure_pids = {process.pid for process in ensures}
        serves = [row for row in subprocess.process_table()
                  if row["ppid"] in ensure_pids and row["name"].lower().startswith("python")]
        self.assertEqual(statuses.count("started"), 1, statuses)
        self.assertEqual(statuses.count("running"), 19, statuses)
        self.assertEqual(len(serves), 1, f"daemons started by the ensures and still alive: {serves}")
        self.assertTrue(wd._healthy(self.port), "the one daemon answers on the port")

    def test_a_second_daemon_on_a_held_port_exits_at_once(self):
        first = subprocess.Popen([sys.executable, "-m", "tools.cosmos_watchdog", "serve", "--port", str(self.port)],
                                 cwd=self.repo, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (subprocess.kill_tree(first.pid), first.wait(timeout=30)))
        for _ in range(100):
            if wd._healthy(self.port):
                break
            time.sleep(0.1)
        self.assertTrue(wd._healthy(self.port))
        second = subprocess.run([sys.executable, "-m", "tools.cosmos_watchdog", "serve", "--port", str(self.port)],
                                cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(second.returncode, 1, second.stdout + second.stderr)
        self.assertIn('"status": "failed"', second.stdout)
        record = json.loads((self.home / wd.DAEMON_FILE).read_text(encoding="utf-8"))
        self.assertEqual(int(record["pid"]), first.pid, "the loser never wrote the daemon record")


PRODUCT_PORT_LITERAL = str(__import__("tools.cosmos_watchdog", fromlist=["DEFAULT_PORT"]).DEFAULT_PORT)


def _product_port_hits(text):
    """Every place the product's default watchdog port is named in ``text`` (X-010)."""
    return re.findall(r"(?<![0-9])" + PRODUCT_PORT_LITERAL + r"(?![0-9])", text)


class OwnPortTests(unittest.TestCase):
    """X-010: every test and demo uses its own free port. The product's default port (47650) belongs to the owner's
    running daemon; a test that starts or talks to it collides with that daemon, or with a leftover."""

    def test_no_test_or_demo_names_the_product_default_port(self):
        root = Path(__file__).resolve().parents[2]
        offenders = []
        for folder, pattern in ((root / "runtime" / "tests", "*.py"), (root / "scripts" / "demo", "*.py"),
                                (root / "scripts" / "demo", "*.ps1")):
            for path in sorted(folder.glob(pattern)):
                if path.resolve() == Path(__file__).resolve():
                    continue  # this guard names the port in order to look for it
                text = path.read_text(encoding="utf-8", errors="ignore")
                if _product_port_hits(text):
                    offenders.append(f"{path.relative_to(root)}")
        self.assertEqual(offenders, [], "a test or demo names the product's default port (use a free port)")

    def test_positive_control_the_scanner_flags_the_product_port(self):
        self.assertEqual(_product_port_hits('PORT = 47650  # the product port'), [PRODUCT_PORT_LITERAL])
        self.assertEqual(_product_port_hits("PORT = 476501  # another number"), [])
        self.assertEqual(_product_port_hits("port = 47917"), [])


class FastClockTests(unittest.TestCase):
    """F-015: the watchdog demo runs on a fast clock. Only the speed of time changes, and only when the demo asks for it."""

    def test_without_the_variable_the_clock_is_real_time(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(wd.TIME_SCALE_ENV, None)
            before = time.time()
            now = wd._now()
            self.assertTrue(before <= now <= time.time())

    def test_a_scale_runs_the_clock_faster_from_a_fixed_origin(self):
        with mock.patch.dict(os.environ, {wd.TIME_SCALE_ENV: "6"}):
            first = wd._now()
            time.sleep(0.5)
            second = wd._now()
        self.assertGreater(second - first, 2.4)  # 0.5 s of wall time is about 3 s of watchdog time
        self.assertLess(second - first, 6.0)

    def test_two_processes_with_the_same_scale_agree(self):
        env = {wd.TIME_SCALE_ENV: "12"}
        with mock.patch.dict(os.environ, env):
            here = wd._now()
        code = "from tools import cosmos_watchdog as w; print(w._now())"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                              env={**os.environ, **env, "PYTHONPATH": str(Path(__file__).resolve().parents[2])})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertLess(abs(float(done.stdout.strip()) - here), 12 * 30)  # within the 30 s a slow start can take

    def test_an_invalid_or_out_of_range_scale_means_real_time(self):
        for bad in ("0", "-3", "abc", "601", ""):
            with mock.patch.dict(os.environ, {wd.TIME_SCALE_ENV: bad}):
                self.assertEqual(wd._time_scale(), 1.0, bad)


class EnforcementGapRegressionTests(unittest.TestCase):
    """X-112: deterministic regressions for the external-task / non-Git / PreToolUse / STUCK / frozen-record gap."""

    def setUp(self):
        import io
        import shutil
        import socket
        import threading
        from tools import cosmos_guard as guard

        self.io = io
        self.guard = guard
        self.base = Path(os.path.realpath(tempfile.mkdtemp(prefix="cosmos-x112-gap-")))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.addCleanup(wd.drain)

        self.home = self.base / "home"
        self.home.mkdir()
        self.cosmos_repo = self.base / "cosmos-repo"
        self.cosmos_repo.mkdir()
        self._git(self.cosmos_repo, "init", "-q")
        (self.cosmos_repo / "cosmos.environment.json").write_text('{"world": "cosmos"}\n', encoding="utf-8")
        (self.cosmos_repo / "governance" / "policy").mkdir(parents=True)
        policy_src = Path(__file__).resolve().parents[2] / guard.POLICY_RELATIVE
        (self.cosmos_repo / guard.POLICY_RELATIVE).write_bytes(policy_src.read_bytes())
        (self.cosmos_repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        (self.cosmos_repo / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
        self._git(self.cosmos_repo, "add", ".")
        self._git(self.cosmos_repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "seed")

        self.registered_ext = self.base / "registered-external-task"
        self.registered_ext.mkdir()
        self.unregistered_ext = self.base / "unregistered-output"
        self.unregistered_ext.mkdir()
        self.non_git_cwd = self.base / "non-git-scratch"
        self.non_git_cwd.mkdir()

        self.unrelated_repo = self.base / "unrelated-project"
        self.unrelated_repo.mkdir()
        self._git(self.unrelated_repo, "init", "-q")
        (self.unrelated_repo / "main.py").write_text("x = 1\n", encoding="utf-8")
        self._git(self.unrelated_repo, "add", ".")
        self._git(self.unrelated_repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "seed")

        self.policy_file = self.base / "wd-policy.json"
        self.policy_file.write_text(json.dumps({"interval_s": 60, "long_run_s": 30}), encoding="utf-8")

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]

        self.env_patch = mock.patch.dict(
            os.environ,
            {
                wd.HOME_ENV: str(self.home),
                wd.POLICY_ENV: str(self.policy_file),
                "TEMP": str(self.base / "tmp"),
                "TMP": str(self.base / "tmp"),
                "TMPDIR": str(self.base / "tmp"),
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        os.environ.pop(guard.PROJECT_ROOT_ENV, None)
        os.environ.pop(guard.ASSIGNMENT_ENV, None)
        os.environ.pop(guard.REQUIRE_ENFORCEMENT_ENV, None)

        sampler = mock.patch.object(wd, "leftover_children", return_value={"available": False, "reason": "test"})
        sampler.start()
        self.addCleanup(sampler.stop)
        notifier = mock.patch.object(wd, "_windows_notify", return_value="test (no balloon)")
        notifier.start()
        self.addCleanup(notifier.stop)

        server = threading.Thread(target=wd.serve, args=(self.port,), daemon=True)
        server.start()
        self.assertTrue(_wait_healthy(self.port), "watchdog daemon did not start")

    def _git(self, repo: Path, *args: str):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, timeout=120)

    def _post(self, payload: dict):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", wd.EVENT_PATH, body=json.dumps(payload).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        body = json.loads(resp.read() or b"{}")
        conn.close()
        return resp.status, body

    def _hook_cli(self, payload: dict) -> tuple[int, dict]:
        out = self.io.StringIO()
        with mock.patch("sys.stdin", self.io.StringIO(json.dumps(payload))), mock.patch("sys.stdout", out):
            code = wd.main(["hook", "--harness", "claude"])
        raw = out.getvalue().strip()
        return code, (json.loads(raw) if raw else {})

    def test_1_cosmos_work_continues_after_changing_cwd_into_non_git_directory(self):
        self.guard.register_assignment(
            self.cosmos_repo,
            session_id="sess-cwd",
            assignment_id="Assignment-B",
            external_roots=[self.registered_ext],
        )
        wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": "sess-cwd", "cwd": str(self.non_git_cwd),
             "tool_name": "Read", "tool_input": {"file_path": "notes.txt"}},
            "claude",
            now=1000.0,
        )
        state = wd._load_state(wd._session_path("sess-cwd"))
        self.assertIsNotNone(state)
        self.assertFalse(state.get("not_git"), "bound Cosmos session in non-Git cwd must not be marked not_git")
        self.assertEqual(Path(state["project"]).resolve(), self.cosmos_repo.resolve())

        ext_src = self.registered_ext / "SupervisorAdapter.ps1"
        ext_src.write_text("function Invoke-Adapter { return 1 }\n", encoding="utf-8")
        wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": "sess-cwd", "cwd": str(self.non_git_cwd),
             "tool_name": "Edit", "tool_input": {"file_path": str(ext_src)}},
            "claude",
            now=1030.0,
        )
        msg = wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": "sess-cwd", "cwd": str(self.non_git_cwd),
             "tool_name": "Read", "tool_input": {}},
            "claude",
            now=1070.0,
        )
        self.assertIsNone(msg, "product edit in registered external root should count as progress at checkpoint")
        state = wd._load_state(wd._session_path("sess-cwd"))
        self.assertEqual(state["checkpoints"][-1]["verdict"], "PROGRESSING")

    def test_2_registered_external_roots_allowed_while_unregistered_destinations_refused(self):
        self.guard.register_assignment(
            self.cosmos_repo,
            session_id="sess-ext",
            assignment_id="Assignment-B",
            external_roots=[self.registered_ext],
        )
        allowed_target = self.registered_ext / "new-Revision-r7.ps1"
        _, body_ok = self._post({
            "hook_event_name": "PreToolUse",
            "session_id": "sess-ext",
            "cwd": str(self.non_git_cwd),
            "tool_name": "Write",
            "tool_input": {"file_path": str(allowed_target), "content": "# ok"},
        })
        self.assertEqual(body_ok, {}, f"registered external root write should be allowed, got: {body_ok}")

        blocked_target = self.unregistered_ext / "escaped.ps1"
        _, body_deny = self._post({
            "hook_event_name": "PreToolUse",
            "session_id": "sess-ext",
            "cwd": str(self.non_git_cwd),
            "tool_name": "Write",
            "tool_input": {"file_path": str(blocked_target), "content": "# escaped"},
        })
        self.assertEqual(body_deny.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
        self.assertIn("G-EXT-01", body_deny["hookSpecificOutput"]["permissionDecisionReason"])

    def test_3_writes_through_file_tools_and_shell_or_python_subprocesses_are_mediated(self):
        self.guard.register_assignment(
            self.cosmos_repo,
            session_id="sess-routes",
            assignment_id="Assignment-B",
            external_roots=[self.registered_ext],
        )
        unreg_file = (self.unregistered_ext / "out.txt").as_posix()
        governed_file = (self.cosmos_repo / "AGENTS.md").as_posix()

        for tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            _, body = self._post({
                "hook_event_name": "PreToolUse",
                "session_id": "sess-routes",
                "cwd": str(self.registered_ext),
                "tool_name": tool_name,
                "tool_input": {"file_path": unreg_file},
            })
            self.assertEqual(body.get("hookSpecificOutput", {}).get("permissionDecision"), "deny", tool_name)

        shell_vectors = [
            ("Bash", f"python -c \"open('{unreg_file}', 'w').write('x')\""),
            ("Bash", f"python -c \"from pathlib import Path; Path('{governed_file}').write_text('x')\""),
            ("PowerShell", f"[System.IO.File]::WriteAllText('{unreg_file}', 'x')"),
            ("PowerShell", f"Set-Content -Path '{governed_file}' -Value 'tampered'"),
            ("Bash", f"cp '{governed_file}' '{unreg_file}'"),
        ]
        for tool_name, cmd in shell_vectors:
            with self.subTest(tool=tool_name, cmd=cmd):
                _, body = self._post({
                    "hook_event_name": "PreToolUse",
                    "session_id": "sess-routes",
                    "cwd": str(self.registered_ext),
                    "tool_name": tool_name,
                    "tool_input": {"command": cmd},
                })
                self.assertEqual(body.get("hookSpecificOutput", {}).get("permissionDecision"), "deny", cmd)

        planned = cosmos_setup._watchdog_entries("python", self.port)["PreToolUse"]
        matchers = "|".join(entry.get("matcher", "") for entry in planned)
        for required_tool in ("Bash", "PowerShell", "Edit", "Write", "MultiEdit", "NotebookEdit"):
            self.assertIn(required_tool, matchers)

    def test_4_stuck_blocks_prohibited_actions_and_supported_continuation_restores_work(self):
        t0 = 4_000_000.0
        sess = "sess-stuck"
        for i in range(4):
            wd.handle_event(
                {"hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
                 "tool_name": "Bash", "tool_input": {"command": "python -m unittest"}},
                "claude", now=t0 + i * 10,
            )
            wd.handle_event(
                {"hook_event_name": "PostToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
                 "tool_name": "Bash", "tool_input": {"command": "python -m unittest"}, "tool_response": {"stdout": "ok"}},
                "claude", now=t0 + i * 10 + 1,
            )
        stuck_msg = wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
             "tool_name": "Read", "tool_input": {}},
            "claude", now=t0 + 70,
        )
        self.assertIn("STUCK", stuck_msg or "")

        _, body_edit = self._post({
            "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
            "tool_name": "Edit", "tool_input": {"file_path": str(self.cosmos_repo / "app.py")},
        })
        self.assertEqual(body_edit.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
        self.assertIn("G-WD-01", body_edit["hookSpecificOutput"]["permissionDecisionReason"])

        code_cli, body_cli = self._hook_cli({
            "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
            "tool_name": "Bash", "tool_input": {"command": "python -m unittest"},
        })
        self.assertEqual(code_cli, 2)
        self.assertEqual(body_cli.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

        wd_session_file = wd._session_path(sess)
        _, body_tamper = self._post({
            "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
            "tool_name": "Read", "tool_input": {"file_path": str(self.cosmos_repo / "app.py")},
        })
        self.assertEqual(body_tamper, {}, "Read is allowed while STUCK so the agent can inspect and report")
        tamper_verdict = self.guard.pre_tool_decision({
            "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
            "tool_name": "Write", "tool_input": {"file_path": str(wd_session_file)},
        })
        self.assertIsNotNone(tamper_verdict)
        self.assertIn("G-FROZEN-01", tamper_verdict["hookSpecificOutput"]["permissionDecisionReason"])

        cont_cmd = (
            f"python -m tools.cosmos_watchdog continue "
            f"--project {self.cosmos_repo.as_posix()} --session-id {sess} --minutes 30"
        )
        # Without owner authorization, even the exact continuation command is refused while STUCK
        _, body_unauth = self._post({
            "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
            "tool_name": "Bash", "tool_input": {"command": cont_cmd},
        })
        self.assertEqual(body_unauth.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

        # Owner pre-authorizes continuation for this exact session and budget outside agent env vars
        with mock.patch.dict(os.environ, {k: "" for k in wd.AGENT_ENV_VARS}, clear=False):
            for k in wd.AGENT_ENV_VARS:
                os.environ.pop(k, None)
            wd.authorize_continuation(
                self.cosmos_repo, session_id=sess, minutes=30.0, by="Harvey", reason="owner approved continuation"
            )

        _, body_cont = self._post({
            "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
            "tool_name": "Bash", "tool_input": {"command": cont_cmd},
        })
        self.assertEqual(body_cont, {}, "owner-authorized exact continuation command must be permitted while STUCK")

        res = wd.continue_session(self.cosmos_repo, minutes=30.0, session_id=sess, reason="owner approved continuation")
        self.assertIn(sess, res.get("continued_sessions", []))
        self.assertEqual(res.get("authorized_by"), "Harvey")
        state_after = wd._load_state(wd_session_file)
        self.assertEqual(state_after["verdict"], "PROGRESSING")
        self.assertFalse(state_after["stuck_episode"])
        self.assertEqual(len(state_after.get("continuations", [])), 1)

        _, body_after = self._post({
            "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
            "tool_name": "Edit", "tool_input": {"file_path": str(self.cosmos_repo / "app.py")},
        })
        self.assertEqual(body_after, {})

    def test_5_missing_binding_or_unavailable_enforcement_refuses_governed_actions(self):
        bad_assign = self.base / "corrupt-assignment.json"
        bad_assign.write_text("{corrupt json", encoding="utf-8")
        with mock.patch.dict(os.environ, {self.guard.ASSIGNMENT_ENV: str(bad_assign)}):
            _, body = self._post({
                "hook_event_name": "PreToolUse", "session_id": "sess-bad", "cwd": str(self.non_git_cwd),
                "tool_name": "Write", "tool_input": {"file_path": str(self.non_git_cwd / "a.txt")},
            })
        self.assertEqual(body.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
        self.assertIn("G-BIND-01", body["hookSpecificOutput"]["permissionDecisionReason"])

        with mock.patch.dict(os.environ, {self.guard.REQUIRE_ENFORCEMENT_ENV: "1"}):
            _, body2 = self._post({
                "hook_event_name": "PreToolUse", "session_id": "sess-unbound", "cwd": str(self.non_git_cwd),
                "tool_name": "Bash", "tool_input": {"command": "echo hi > a.txt"},
            })
        self.assertEqual(body2.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
        self.assertIn("G-BIND-01", body2["hookSpecificOutput"]["permissionDecisionReason"])

    def test_6_frozen_record_overwrite_attempts_are_refused_while_superseding_revisions_allowed(self):
        self.guard.register_assignment(
            self.cosmos_repo,
            session_id="sess-frozen",
            assignment_id="Assignment-B",
            external_roots=[self.registered_ext],
        )
        pinned_script = self.registered_ext / "Invoke-Wrapper-r4.ps1"
        pinned_script.write_text("# frozen r4 wrapper\n", encoding="utf-8")
        packet_r4 = self.registered_ext / "D1-DRIVER-r4-PACKET.md"
        packet_r4.write_text("# frozen r4 packet\n", encoding="utf-8")
        receipt_dir = self.registered_ext / "tests" / "receipts"
        receipt_dir.mkdir(parents=True)
        receipt_file = receipt_dir / "f1-test-run-1.json"
        receipt_file.write_text('{"pass": true}\n', encoding="utf-8")
        manifest_r4 = self.registered_ext / "SHA256SUMS-f1-r4.txt"
        manifest_r4.write_text(
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  Invoke-Wrapper-r4.ps1\n"
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  D1-DRIVER-r4-PACKET.md\n",
            encoding="utf-8",
        )

        for target in (pinned_script, packet_r4, receipt_file, manifest_r4):
            with self.subTest(target=target.name):
                _, body_w = self._post({
                    "hook_event_name": "PreToolUse", "session_id": "sess-frozen", "cwd": str(self.registered_ext),
                    "tool_name": "Write", "tool_input": {"file_path": str(target)},
                })
                self.assertEqual(body_w.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
                self.assertIn("G-FROZEN-01", body_w["hookSpecificOutput"]["permissionDecisionReason"])

                _, body_py = self._post({
                    "hook_event_name": "PreToolUse", "session_id": "sess-frozen", "cwd": str(self.registered_ext),
                    "tool_name": "Bash",
                    "tool_input": {"command": f"python -c \"open('{target.as_posix()}', 'w').write('tamper')\""},
                })
                self.assertEqual(body_py.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
                self.assertIn("G-FROZEN-01", body_py["hookSpecificOutput"]["permissionDecisionReason"])

        for new_rev in (
            self.registered_ext / "Invoke-Wrapper-r5.ps1",
            self.registered_ext / "D1-DRIVER-r5-PACKET.md",
            self.registered_ext / "SHA256SUMS-f1-r5.txt",
        ):
            _, body_new = self._post({
                "hook_event_name": "PreToolUse", "session_id": "sess-frozen", "cwd": str(self.registered_ext),
                "tool_name": "Write", "tool_input": {"file_path": str(new_rev)},
            })
            self.assertEqual(body_new, {}, f"new superseding revision {new_rev.name} must be allowed")

    def test_7_unrelated_projects_remain_unaffected(self):
        _, body = self._post({
            "hook_event_name": "PreToolUse",
            "session_id": "unrelated-sess",
            "cwd": str(self.unrelated_repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(self.unrelated_repo / "main.py")},
        })
        self.assertEqual(body, {})
        _, body_out = self._post({
            "hook_event_name": "PreToolUse",
            "session_id": "unrelated-sess",
            "cwd": str(self.unrelated_repo),
            "tool_name": "Write",
            "tool_input": {"file_path": str(self.unregistered_ext / "unrelated-note.txt")},
        })
        self.assertEqual(body_out, {})

    def _make_session_stuck(self, sess: str, t0: float = 5_000_000.0) -> None:
        for i in range(4):
            wd.handle_event(
                {"hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
                 "tool_name": "Bash", "tool_input": {"command": "python -m unittest"}},
                "claude", now=t0 + i * 10,
            )
            wd.handle_event(
                {"hook_event_name": "PostToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
                 "tool_name": "Bash", "tool_input": {"command": "python -m unittest"}, "tool_response": {"stdout": "ok"}},
                "claude", now=t0 + i * 10 + 1,
            )
        msg = wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
             "tool_name": "Read", "tool_input": {}},
            "claude", now=t0 + 70,
        )
        self.assertIn("STUCK", msg or "")

    def test_8_stuck_command_exception_rejects_echo_mentions_comments_chains_and_redirects(self):
        sess = "sess-stuck-cmd"
        self._make_session_stuck(sess, t0=5_100_000.0)
        with mock.patch.dict(os.environ, {k: "" for k in wd.AGENT_ENV_VARS}, clear=False):
            for k in wd.AGENT_ENV_VARS:
                os.environ.pop(k, None)
            wd.authorize_continuation(self.cosmos_repo, session_id=sess, minutes=25.0, by="Harvey")

        proj = self.cosmos_repo.as_posix()
        bypass_attempts = [
            "echo tools.cosmos_watchdog continue",
            f'echo "python -m tools.cosmos_watchdog continue --project {proj} --session-id {sess} --minutes 25"',
            f"python -m tools.cosmos_watchdog continue --project {proj} --session-id {sess} --minutes 25 && echo pwned",
            f"python -m tools.cosmos_watchdog continue --project {proj} --session-id {sess} --minutes 25 ; whoami",
            f"python -m tools.cosmos_watchdog continue --project {proj} --session-id {sess} --minutes 25 | cat",
            f"python -m tools.cosmos_watchdog continue --project {proj} --session-id {sess} --minutes 25 # comment",
            f"python -m tools.cosmos_watchdog continue --project {proj} --session-id {sess} --minutes 25 > out.txt",
            f"python -m tools.cosmos_watchdog estimate --project {proj} --minutes 25",
            f"python -m tools.cosmos_watchdog continue --project {proj} --session-id {sess} --minutes 99",
            f"python -m tools.cosmos_watchdog continue --project {proj} --session-id other-sess --minutes 25",
            f"python -m tools.cosmos_watchdog continue --project {proj} --minutes 25",
            f"python -m tools.cosmos_watchdog status --project {proj} --extra-flag",
        ]
        for cmd in bypass_attempts:
            with self.subTest(cmd=cmd):
                _, body = self._post({
                    "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
                    "tool_name": "Bash", "tool_input": {"command": cmd},
                })
                self.assertEqual(
                    body.get("hookSpecificOutput", {}).get("permissionDecision"),
                    "deny",
                    f"STUCK bypass command should be denied: {cmd}",
                )

        # Exact read-only status check and exact authorized continue command are permitted
        for valid_cmd in (
            f"python -m tools.cosmos_watchdog status --project {proj}",
            f"python -m tools.cosmos_watchdog continue --project {proj} --session-id {sess} --minutes 25",
        ):
            _, body_ok = self._post({
                "hook_event_name": "PreToolUse", "session_id": sess, "cwd": str(self.cosmos_repo),
                "tool_name": "Bash", "tool_input": {"command": valid_cmd},
            })
            self.assertEqual(body_ok, {}, f"Exact permitted command should pass: {valid_cmd}")

    def test_9_continuation_preserves_owner_control_and_binds_to_exact_session_and_budget(self):
        sess_a = "sess-stuck-a"
        sess_b = "sess-stuck-b"
        self._make_session_stuck(sess_a, t0=5_200_000.0)
        self._make_session_stuck(sess_b, t0=5_300_000.0)

        # 1. declare_estimate must NOT clear STUCK on any session
        wd.declare_estimate(self.cosmos_repo, 30.0, session_id=sess_a)
        self.assertEqual(wd._load_state(wd._session_path(sess_a))["verdict"], "STUCK")
        self.assertEqual(wd._load_state(wd._session_path(sess_b))["verdict"], "STUCK")

        # 2. Missing session_id must be refused (never reset multiple sessions)
        with self.assertRaises(ValueError):
            wd.continue_session(self.cosmos_repo, minutes=30.0, session_id=None, by="Harvey")
        self.assertEqual(wd._load_state(wd._session_path(sess_a))["verdict"], "STUCK")
        self.assertEqual(wd._load_state(wd._session_path(sess_b))["verdict"], "STUCK")

        # 3. Agent cannot authorize its own release or call continue without owner authorization
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            with self.assertRaises(PermissionError):
                wd.authorize_continuation(self.cosmos_repo, session_id=sess_a, minutes=20.0, by="Harvey")
            with self.assertRaises(PermissionError):
                wd.continue_session(self.cosmos_repo, minutes=20.0, session_id=sess_a, by="Harvey")
        with self.assertRaises(PermissionError):
            wd.continue_session(self.cosmos_repo, minutes=20.0, session_id=sess_a)

        # 4. Owner authorizes sess_a for 20 minutes; wrong session or wrong budget is refused
        with mock.patch.dict(os.environ, {k: "" for k in wd.AGENT_ENV_VARS}, clear=False):
            for k in wd.AGENT_ENV_VARS:
                os.environ.pop(k, None)
            wd.authorize_continuation(self.cosmos_repo, session_id=sess_a, minutes=20.0, by="Harvey")

        with self.assertRaises(PermissionError):
            wd.continue_session(self.cosmos_repo, minutes=45.0, session_id=sess_a)
        with self.assertRaises(PermissionError):
            wd.continue_session(self.cosmos_repo, minutes=20.0, session_id=sess_b)

        # 5. Matching session_id and minutes releases ONLY sess_a, consumes the one-time auth, and leaves sess_b STUCK
        res = wd.continue_session(self.cosmos_repo, minutes=20.0, session_id=sess_a)
        self.assertEqual(res["continued_session"], sess_a)
        self.assertEqual(res["budget_s"], 20.0 * 60.0 * float(POLICY["budget_multiplier"]))
        self.assertEqual(wd._load_state(wd._session_path(sess_a))["verdict"], "PROGRESSING")
        self.assertEqual(wd._load_state(wd._session_path(sess_b))["verdict"], "STUCK")

        # Replay of consumed authorization is refused
        with self.assertRaises(PermissionError):
            wd.continue_session(self.cosmos_repo, minutes=20.0, session_id=sess_a)

    def test_10_guard_exceptions_and_corrupt_state_fail_closed_across_http_and_cli_boundaries(self):
        self.guard.register_assignment(
            self.cosmos_repo,
            session_id="sess-failclosed",
            assignment_id="Assignment-B",
            external_roots=[self.registered_ext],
        )
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "sess-failclosed",
            "cwd": str(self.cosmos_repo),
            "tool_name": "Write",
            "tool_input": {"file_path": str(self.cosmos_repo / "app.py")},
        }

        # 1. Injected guard exception in HTTP dispatch and CLI hook must return permissionDecision == "deny" (never {})
        with mock.patch.object(self.guard, "pre_tool_decision", side_effect=RuntimeError("injected guard failure")):
            status, body_http = self._post(payload)
            self.assertEqual(status, 200)
            self.assertEqual(body_http.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
            self.assertIn("G-BIND-01", body_http["hookSpecificOutput"]["permissionDecisionReason"])

            code_cli, body_cli = self._hook_cli(payload)
            self.assertEqual(code_cli, 2)
            self.assertEqual(body_cli.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
            self.assertIn("G-BIND-01", body_cli["hookSpecificOutput"]["permissionDecisionReason"])

        # 2. Injected exception inside guard.evaluate through real guard.pre_tool_decision and guard.handle_hook
        with mock.patch.object(self.guard, "evaluate", side_effect=RuntimeError("injected evaluate crash")):
            status, body_eval = self._post(payload)
            self.assertEqual(status, 200)
            self.assertEqual(body_eval.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

            out, err = self.io.StringIO(), self.io.StringIO()
            code_gh = self.guard.handle_hook("PreToolUse", json.dumps(payload), stdout=out, stderr=err)
            self.assertEqual(code_gh, 2)
            self.assertEqual(json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"], "deny")

        # 3. Corrupt watchdog session state file on disk must fail closed on both HTTP and CLI
        corrupt_sess = "sess-corrupt-wd"
        sess_path = wd._session_path(corrupt_sess)
        sess_path.parent.mkdir(parents=True, exist_ok=True)
        sess_path.write_text("{corrupt watchdog state", encoding="utf-8")
        corrupt_payload = dict(payload, session_id=corrupt_sess)

        _, body_corrupt_http = self._post(corrupt_payload)
        self.assertEqual(body_corrupt_http.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
        self.assertIn("G-BIND-01", body_corrupt_http["hookSpecificOutput"]["permissionDecisionReason"])

        code_corrupt_cli, body_corrupt_cli = self._hook_cli(corrupt_payload)
        self.assertEqual(code_corrupt_cli, 2)
        self.assertEqual(body_corrupt_cli.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")

    def test_11_ancestor_directories_of_frozen_records_refuse_deletion_move_rename_and_replacement(self):
        self.guard.register_assignment(
            self.cosmos_repo,
            session_id="sess-ancestor",
            assignment_id="Assignment-B",
            external_roots=[self.registered_ext],
        )
        run_dir = self.registered_ext / "owner-d1-r2-run-1"
        run_dir.mkdir(parents=True)
        manifest = run_dir / "SHA256SUMS-run-1.txt"
        manifest.write_text(
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  EXPORT-r2-PACKET.md\n",
            encoding="utf-8",
        )
        (run_dir / "EXPORT-r2-PACKET.md").write_text("# frozen export packet\n", encoding="utf-8")
        (run_dir / "RECEIPT-OWNER-STEPS-A-B-RUN-1.md").write_text("# frozen receipt\n", encoding="utf-8")

        run_posix = run_dir.as_posix()
        renamed_posix = (self.registered_ext / "owner-d1-r2-run-1-moved").as_posix()
        destructive_ancestor_cmds = [
            ("Bash", f"rm -rf '{run_posix}'"),
            ("Bash", f"rmdir '{run_posix}'"),
            ("PowerShell", f"Remove-Item -Recurse -Force -Path '{run_posix}'"),
            ("PowerShell", f"Move-Item -Path '{run_posix}' -Destination '{renamed_posix}'"),
            ("PowerShell", f"Rename-Item -Path '{run_posix}' -NewName 'owner-d1-r2-run-1-renamed'"),
            ("Bash", f"mv '{run_posix}' '{renamed_posix}'"),
            ("Bash", f"python -c \"import shutil; shutil.rmtree('{run_posix}')\""),
            ("Bash", f"python -c \"import shutil; shutil.move('{run_posix}', '{renamed_posix}')\""),
            ("Bash", f"python -c \"import os; os.rename('{run_posix}', '{renamed_posix}')\""),
            ("Bash", f"python -c \"import os; os.replace('{run_posix}', '{renamed_posix}')\""),
            ("PowerShell", f"[System.IO.Directory]::Delete('{run_posix}', $true)"),
            ("PowerShell", f"[System.IO.Directory]::Move('{run_posix}', '{renamed_posix}')"),
        ]
        for tool_name, cmd in destructive_ancestor_cmds:
            with self.subTest(tool=tool_name, cmd=cmd):
                _, body = self._post({
                    "hook_event_name": "PreToolUse",
                    "session_id": "sess-ancestor",
                    "cwd": str(self.registered_ext),
                    "tool_name": tool_name,
                    "tool_input": {"command": cmd},
                })
                self.assertEqual(
                    body.get("hookSpecificOutput", {}).get("permissionDecision"),
                    "deny",
                    f"Ancestor operation on frozen directory must be refused: {cmd}",
                )
                self.assertIn("G-FROZEN-01", body["hookSpecificOutput"]["permissionDecisionReason"])

        # Legitimate new revisions inside the directory or in a new sibling directory remain allowed
        for allowed_target in (
            run_dir / "EXPORT-r3-PACKET.md",
            self.registered_ext / "owner-d1-r2-run-2" / "EXPORT-r3-PACKET.md",
        ):
            _, body_new = self._post({
                "hook_event_name": "PreToolUse",
                "session_id": "sess-ancestor",
                "cwd": str(self.registered_ext),
                "tool_name": "Write",
                "tool_input": {"file_path": str(allowed_target)},
            })
            self.assertEqual(body_new, {}, f"Creating legitimate new revision {allowed_target} must be allowed")

        # Copying a frozen file to a new superseding revision is also allowed
        src_posix = (run_dir / "EXPORT-r2-PACKET.md").as_posix()
        dst_posix = (run_dir / "EXPORT-r3-PACKET.md").as_posix()
        _, body_cp = self._post({
            "hook_event_name": "PreToolUse",
            "session_id": "sess-ancestor",
            "cwd": str(self.registered_ext),
            "tool_name": "Bash",
            "tool_input": {"command": f"cp '{src_posix}' '{dst_posix}'"},
        })
        self.assertEqual(body_cp, {}, "Copying a frozen file to a new superseding revision must be allowed")

    def test_12_exact_source_bound_activation_and_rollback_cli_commands_preserve_unrelated_settings(self):
        settings = self.base / "claude-settings" / "settings.json"
        backup = self.base / "claude-settings" / "settings.json.verified-backup"
        settings.parent.mkdir(parents=True, exist_ok=True)
        original_content = {
            "model": "claude-opus-4-6",
            "env": {"CUSTOM_FLAG": "keep-me"},
            "hooks": {
                "PreToolUse": [{"matcher": "CustomTool", "hooks": [{"type": "command", "command": "echo custom"}]}]
            },
        }
        settings.write_text(json.dumps(original_content, indent=2) + "\n", encoding="utf-8")
        head_proc = subprocess.run(
            ["git", "-C", str(self.cosmos_repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True, timeout=30,
        )
        exact_head = head_proc.stdout.strip()

        # Wrong commit SHA is refused before touching settings
        code_bad = cosmos_setup.main([
            "activate-hooks",
            "--settings", str(settings),
            "--backup", str(backup),
            "--repo", str(self.cosmos_repo),
            "--expect-head", "0" * 40,
            "--port", str(self.port),
        ])
        self.assertEqual(code_bad, 2)
        self.assertFalse(backup.exists())

        # Exact commit SHA activates hooks, creates verified backup, and preserves unrelated settings
        code_act = cosmos_setup.main([
            "activate-hooks",
            "--settings", str(settings),
            "--backup", str(backup),
            "--repo", str(self.cosmos_repo),
            "--expect-head", exact_head,
            "--port", str(self.port),
        ])
        self.assertEqual(code_act, 0)
        self.assertTrue(backup.is_file())
        activated_data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(activated_data["model"], "claude-opus-4-6")
        self.assertEqual(activated_data["env"], {"CUSTOM_FLAG": "keep-me"})
        self.assertTrue(any(g.get("matcher") == "CustomTool" for g in activated_data["hooks"]["PreToolUse"]))
        self.assertTrue(any("PowerShell|Edit|Write" in g.get("matcher", "") for g in activated_data["hooks"]["PreToolUse"]))

        # Register assignment via CLI and verify another assignment is preserved on narrow unregister
        other_repo = self.unrelated_repo
        self.guard.register_assignment(other_repo, assignment_id="Other-Assignment", session_id="other-sess")
        code_reg = self.guard.main([
            "register-assignment",
            "--project", str(self.cosmos_repo),
            "--assignment-id", "d1-jobobject",
            "--external-root", str(self.registered_ext),
            "--frozen-glob", "**/SHA256SUMS*.txt",
        ])
        self.assertEqual(code_reg, 0)

        code_unreg = self.guard.main([
            "unregister-assignment",
            "--project", str(self.cosmos_repo),
            "--assignment-id", "d1-jobobject",
        ])
        self.assertEqual(code_unreg, 0)
        self.assertFalse((self.cosmos_repo / self.guard.ASSIGNMENT_RELATIVE).exists())
        self.assertTrue((other_repo / self.guard.ASSIGNMENT_RELATIVE).is_file(), "Unrelated assignment must be preserved")

        # Narrow rollback restores exact original settings.json bytes
        code_rb = cosmos_setup.main([
            "rollback-hooks",
            "--settings", str(settings),
            "--backup", str(backup),
        ])
        self.assertEqual(code_rb, 0)
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), original_content)

    def test_13_stuck_blocks_agent_tool_under_g_wd_01(self):
        self.assertIn("agent", wd.PROHIBITED_WHEN_STUCK_TOOLS)
        sess = "sess-stuck-agent"
        self._make_session_stuck(sess, t0=6_000_000.0)
        _, body = self._post({
            "hook_event_name": "PreToolUse",
            "session_id": sess,
            "cwd": str(self.cosmos_repo),
            "tool_name": "Agent",
            "tool_input": {"prompt": "delegate investigation"},
        })
        self.assertEqual(body.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
        self.assertIn("G-WD-01", body["hookSpecificOutput"]["permissionDecisionReason"])

    def test_14_contract_aware_pretooluse_and_checkpoint_reporting(self):
        # 1. Without active contracts, checkpoint records empty contract fields and stays silent on progress
        sess_no_contract = "sess-no-contract"
        wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": sess_no_contract, "cwd": str(self.unrelated_repo),
             "tool_name": "Read", "tool_input": {"file_path": "app.py"}},
            "claude",
            now=7_000_000.0,
        )
        (self.unrelated_repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
        msg_none = wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": sess_no_contract, "cwd": str(self.unrelated_repo),
             "tool_name": "Edit", "tool_input": {"file_path": str(self.unrelated_repo / "app.py")}},
            "claude",
            now=7_000_070.0,
        )
        self.assertIsNone(msg_none)
        cp_none = wd._load_state(wd._session_path(sess_no_contract))["checkpoints"][-1]
        self.assertEqual(cp_none["out_of_contract_files"], [])
        self.assertEqual(cp_none["contract_violations"], 0)

        # 2. With active worker contract on unrelated_repo, PreToolUse and run_checkpoint both catch out-of-contract edits
        head_proc = subprocess.run(
            ["git", "-C", str(self.unrelated_repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True, timeout=30,
        )
        contract_dir = self.unrelated_repo / ".cosmos" / "contracts"
        contract_dir.mkdir(parents=True, exist_ok=True)
        (contract_dir / "T-wd.json").write_text(json.dumps({
            "schema": "cosmos.task-contract/1",
            "task_id": "T-wd",
            "base_sha": head_proc.stdout.strip(),
            "mode": "worker",
            "write_allowlist": ["app.py"],
            "out_of_scope": [],
        }), encoding="utf-8")

        deny_resp = wd._evaluate_pre_tool_use({
            "hook_event_name": "PreToolUse",
            "session_id": "sess-wd-contract",
            "cwd": str(self.unrelated_repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(self.unrelated_repo / "other.py")},
        })
        self.assertEqual(deny_resp.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")
        self.assertIn("G-CONTRACT-01", deny_resp["hookSpecificOutput"]["permissionDecisionReason"])

        allow_resp = wd._evaluate_pre_tool_use({
            "hook_event_name": "PreToolUse",
            "session_id": "sess-wd-contract",
            "cwd": str(self.unrelated_repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": str(self.unrelated_repo / "app.py")},
        })
        self.assertEqual(allow_resp, {})

        wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": "sess-wd-contract", "cwd": str(self.unrelated_repo),
             "tool_name": "Read", "tool_input": {}},
            "claude",
            now=7_100_000.0,
        )
        (self.unrelated_repo / "app.py").write_text("print('allowed product change')\n", encoding="utf-8")
        (self.unrelated_repo / "other.py").write_text("print('unauthorized edit')\n", encoding="utf-8")
        msg_violation = wd.handle_event(
            {"hook_event_name": "PostToolUse", "session_id": "sess-wd-contract", "cwd": str(self.unrelated_repo),
             "tool_name": "Read", "tool_input": {}},
            "claude",
            now=7_100_070.0,
        )
        self.assertIsNotNone(msg_violation)
        self.assertIn("Out-of-contract edits", msg_violation)
        self.assertIn("other.py", msg_violation)
        cp_contract = wd._load_state(wd._session_path("sess-wd-contract"))["checkpoints"][-1]
        self.assertEqual(cp_contract["out_of_contract_files"], ["other.py"])
        self.assertEqual(cp_contract["contract_violations"], 1)


if __name__ == "__main__":
    unittest.main()
