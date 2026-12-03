"""Focused tests for the LC1.16 live run monitor (worker S2).

Everything runs against throwaway temp directories, fixture progress files,
fake pids and synthetic receipt history.  Nothing touches the real project
state, the check runner, certification or the obligations ledger.
"""

from __future__ import annotations

import contextlib
import io
import json
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools import cosmos_run_monitor as mon

T0 = datetime(2026, 9, 27, 12, 0, 0, tzinfo=timezone.utc)
FAKE_PID = 999_999_999  # beyond any real pid budget on Windows and POSIX


def iso(dt: datetime) -> str:
    return dt.isoformat()


def make_receipt(duration_s: float, profile: str = "standard", check_id: str = "runtime-unittest") -> dict:
    return {
        "schema": "cosmos.check-receipt/1",
        "started_at": iso(T0),
        "completed_at": iso(T0 + timedelta(seconds=duration_s)),
        "policy": {"profile": profile},
        "checks": [{"id": check_id, "duration_seconds": duration_s}],
    }


def make_progress(**overrides) -> dict:
    progress = {
        "schema": "cosmos.run-progress/1",
        "run_id": "run-fixture",
        "objective": "LC1.16 fixture run",
        "work_unit": "LC1.16",
        "pid": FAKE_PID,
        "started_at": iso(T0),
        "elapsed_s": 0,
        "expected_p50_s": None,
        "expected_p95_s": None,
        "phase": "running",
        "shard": 0,
        "check": "runtime-unittest",
        "tests_discovered": 1000,
        "tests_completed": 0,
        "current_test": "runtime.tests.test_example",
        "last_progress_at": iso(T0),
        "cpu_percent": 0.0,
        "worktree": "wt-fixture",
        "failures_so_far": 0,
        "stall": {"state": "ok", "since": None},
        "next_action": "continue",
    }
    progress.update(overrides)
    return progress


def minimal_state(run_id: str = "run-fixture") -> dict:
    return {
        "schema": mon.SCHEMA_STATE,
        "run_id": run_id,
        "stall": {"state": "ok", "since": None},
        "transitions": [],
        "alert_level": None,
        "last_alert_at": None,
        "hard_alert_count": 0,
        "recovery_count": 0,
        "incidents": [],
    }


class MonitorTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-run-monitor-s2-")
        self.tmp = Path(self._tmp.name)
        self.monitor_dir = self.tmp / "run-monitor"
        self.receipts_dir = self.tmp / "receipts"
        self.monitor_dir.mkdir()
        self.receipts_dir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def write_receipts(self, durations: list[float], profile: str = "standard", check_id: str = "runtime-unittest") -> None:
        start = len(list(self.receipts_dir.glob("chk-fixture*.json")))
        for i, dur in enumerate(durations):
            path = self.receipts_dir / f"chk-fixture{start + i:03d}.json"
            path.write_text(json.dumps(make_receipt(dur, profile, check_id)), encoding="utf-8")

    def write_progress(self, run_id: str, progress: dict) -> Path:
        path = self.monitor_dir / f"{run_id}.progress.json"
        path.write_text(json.dumps(progress, indent=2), encoding="utf-8")
        return path

    def cycle(self, run_id: str, now: datetime, sample_s: float = 0.0, record: bool = True, diagnosis=None, policy=None):
        history = mon.historical_distributions(self.receipts_dir)
        factory = None
        if diagnosis is not None:
            factory = lambda pid, pol, sample_s=None, _d=diagnosis: dict(_d)
        return mon.monitor_cycle(
            run_id,
            self.monitor_dir,
            history,
            policy or mon.POLICY,
            now=now,
            sample_s=sample_s,
            record=record,
            diagnosis_factory=factory,
        )

    @staticmethod
    def dead_diagnosis() -> dict:        return {
            "schema": "cosmos.run-monitor-diagnosis/1",
            "available": True,
            "sampler": "fixture",
            "alive": False,
            "health": "dead",
            "children": [],
            "cpu_delta_s": 0.0,
            "reason": "pid-not-in-process-table",
        }

    def alert_lines(self) -> list[dict]:
        path = self.monitor_dir / "alerts.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    @contextlib.contextmanager
    def frozen_now(self, when: datetime):
        """Pin the monitor's wall clock so CLI entry points are deterministic."""
        original = mon._utc_now
        mon._utc_now = lambda: when
        try:
            yield
        finally:
            mon._utc_now = original


class HistoryDistributionTests(MonitorTestCase):
    def test_p50_p95_computed_from_receipts_and_corruption_skipped(self):
        durations = [float(v) for v in range(100, 1001, 100)]  # 100..1000
        self.write_receipts(durations)
        # known corrupted receipt class (shell-redirect damage) + foreign schema
        (self.receipts_dir / "chk-bad.json").write_text("valid prefix\nEXIT:1\n", encoding="utf-8")
        (self.receipts_dir / "chk-foreign.json").write_text(json.dumps({"schema": "other/1"}), encoding="utf-8")

        history = mon.historical_distributions(self.receipts_dir)
        self.assertEqual(history["receipts_seen"], 12)
        self.assertEqual(history["receipts_used"], 10)
        self.assertEqual(history["receipts_skipped"], 2)
        self.assertIn("chk-bad.json", history["skipped_files"])
        stats = history["profiles"]["standard"]
        self.assertEqual(stats["n"], 10)
        self.assertEqual(stats["min_s"], 100.0)
        self.assertEqual(stats["max_s"], 1000.0)
        self.assertAlmostEqual(stats["p50_s"], 550.0, places=3)
        self.assertAlmostEqual(stats["p95_s"], 955.0, places=3)
        self.assertAlmostEqual(history["all"]["p95_s"], 955.0, places=3)
        self.assertEqual(history["checks"]["runtime-unittest"]["n"], 10)

    def test_missing_receipts_dir_is_tolerated(self):
        history = mon.historical_distributions(self.tmp / "does-not-exist")
        self.assertEqual(history["receipts_seen"], 0)
        self.assertIsNone(history["all"])
        self.assertEqual(history["profiles"], {})

    def test_expected_threshold_precedence(self):
        self.write_receipts([float(v) for v in range(100, 600, 100)])  # 5 standard samples
        self.write_receipts([50.0, 60.0], profile="quick", check_id="quick-check")  # too few
        history = mon.historical_distributions(self.receipts_dir)

        runner = mon.expected_thresholds(
            {"expected_p95_s": 42.0, "expected_p50_s": 21.0}, history, mon.POLICY
        )
        self.assertEqual(runner["source"], "runner")
        self.assertEqual(runner["p95_s"], 42.0)

        profile = mon.expected_thresholds({"profile": "standard"}, history, mon.POLICY)
        self.assertEqual(profile["source"], "receipts:profile:standard")
        self.assertEqual(profile["samples"], 5)

        check = mon.expected_thresholds({"check": "runtime-unittest"}, history, mon.POLICY)
        self.assertEqual(check["source"], "receipts:check:runtime-unittest")

        # insufficient profile samples fall through to all-receipts history
        thin = mon.expected_thresholds({"profile": "quick"}, history, mon.POLICY)
        self.assertEqual(thin["source"], "receipts:all")

        fallback = mon.expected_thresholds({}, {"profiles": {}, "checks": {}, "all": None}, mon.POLICY)
        self.assertEqual(fallback["source"], "policy-fallback")
        self.assertEqual(fallback["samples"], 0)
        self.assertEqual(fallback["p95_s"], mon.POLICY["fallback_expected_p95_s"])


class StallEvaluationTests(MonitorTestCase):
    def test_ok_when_inside_budgets(self):
        progress = make_progress(last_progress_at=iso(T0), started_at=iso(T0))
        evaluation, state = mon.evaluate(
            progress,
            {"p50_s": 1000.0, "p95_s": 3000.0, "source": "receipts:all", "samples": 10},
            mon.POLICY,
            minimal_state(),
            now=T0 + timedelta(seconds=60),
        )
        self.assertEqual(evaluation["stall"]["state"], "ok")
        self.assertIsNone(evaluation["stall"]["since"])
        self.assertEqual(evaluation["reasons"], [])
        self.assertEqual(state["stall"]["state"], "ok")

    def test_soft_on_no_progress_at_five_minutes(self):
        progress = make_progress(last_progress_at=iso(T0), started_at=iso(T0))
        evaluation, _ = mon.evaluate(
            progress,
            {"p50_s": 1000.0, "p95_s": 3000.0, "source": "receipts:all", "samples": 10},
            mon.POLICY,
            minimal_state(),
            now=T0 + timedelta(seconds=mon.POLICY["soft_no_progress_s"] + 1),
        )
        self.assertEqual(evaluation["stall"]["state"], "soft")
        self.assertIn("no-progress", evaluation["reasons"])
        self.assertEqual(evaluation["stall"]["since"], iso(T0 + timedelta(seconds=301)))

    def test_immediate_soft_when_elapsed_materially_exceeds_p95(self):
        # progress is fresh (no no-progress trigger) but the run is past p95
        # (yet still inside the hard bound, which would be a different test)
        progress = make_progress(last_progress_at=iso(T0 + timedelta(seconds=109)), started_at=iso(T0))
        evaluation, _ = mon.evaluate(
            progress,
            {"p50_s": 100.0, "p95_s": 100.0, "source": "receipts:profile:standard", "samples": 73},
            mon.POLICY,
            minimal_state(),
            now=T0 + timedelta(seconds=110),
        )
        self.assertEqual(evaluation["stall"]["state"], "soft")
        self.assertIn("historical-p95-overrun", evaluation["reasons"])
        self.assertNotIn("no-progress", evaluation["reasons"])
        self.assertTrue(evaluation["over_p95"])
        self.assertGreater(evaluation["over_p95_by_s"], 5.0)

    def test_hard_stall_bounds_and_ladder_with_since(self):
        progress = make_progress(last_progress_at=iso(T0), started_at=iso(T0))
        expected = {"p50_s": 1000.0, "p95_s": 3000.0, "source": "receipts:all", "samples": 10}
        soft_at = T0 + timedelta(seconds=301)
        _, state = mon.evaluate(progress, expected, mon.POLICY, minimal_state(), now=soft_at)
        self.assertEqual(state["stall"]["state"], "soft")
        soft_since = state["stall"]["since"]

        later = T0 + timedelta(seconds=mon.POLICY["hard_no_progress_s"] + 1)
        evaluation, state = mon.evaluate(progress, expected, mon.POLICY, state, now=later)
        self.assertEqual(evaluation["stall"]["state"], "hard")
        self.assertIn("no-progress-hard", evaluation["reasons"])
        # ladder: the stall *episode* onset (soft) survives the soft -> hard
        # escalation, while state_since records the hard step itself
        self.assertEqual(state["stall"]["since"], soft_since)
        self.assertEqual(state["stall"]["state_since"], iso(later))
        self.assertEqual(
            [t["to"] for t in state["transitions"]],
            ["soft", "hard"],
        )

        # progress resumes -> honest recovery, since cleared, transition logged
        recovered = make_progress(last_progress_at=iso(later), started_at=iso(T0))
        evaluation, state = mon.evaluate(recovered, expected, mon.POLICY, state, now=later + timedelta(seconds=5))
        self.assertEqual(evaluation["stall"]["state"], "ok")
        self.assertIsNone(state["stall"]["since"])
        self.assertEqual(state["recovery_count"], 1)
        self.assertEqual(state["transitions"][-1]["to"], "ok")

    def test_hard_on_elapsed_bounds_not_only_no_progress(self):
        progress = make_progress(last_progress_at=iso(T0 + timedelta(seconds=3600)), started_at=iso(T0))
        expected = {"p50_s": 100.0, "p95_s": 100.0, "source": "receipts:all", "samples": 10}
        evaluation, _ = mon.evaluate(
            progress, expected, mon.POLICY, minimal_state(),
            now=T0 + timedelta(seconds=3600 + int(mon.POLICY["hard_elapsed_p95_factor"] * 100) + 1),
        )
        self.assertEqual(evaluation["stall"]["state"], "hard")
        self.assertIn("elapsed-hard-bound", evaluation["reasons"])

    def test_terminal_run_is_not_stalled(self):
        progress = make_progress(phase="completed", last_progress_at=iso(T0), started_at=iso(T0))
        evaluation, _ = mon.evaluate(
            progress, {"p50_s": 1.0, "p95_s": 1.0, "source": "receipts:all", "samples": 10},
            mon.POLICY, minimal_state(), now=T0 + timedelta(seconds=99999),
        )
        self.assertEqual(evaluation["stall"]["state"], "ok")
        self.assertTrue(evaluation["terminal"])


class StatusAndResponseTests(MonitorTestCase):
    def test_no_run_is_honest_and_not_an_error(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = mon.main([
                "--monitor-dir", str(self.monitor_dir),
                "--receipts-dir", str(self.receipts_dir),
                "--json", "status",
            ])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["status"], "no-run")
        self.assertIn("no run", payload["message"])
        self.assertFalse((self.monitor_dir / "alerts.jsonl").exists())

    def test_explicit_unknown_run_id_is_no_run(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = mon.main([
                "--monitor-dir", str(self.monitor_dir),
                "--receipts-dir", str(self.receipts_dir),
                "--json", "status", "no-such-run",
            ])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["status"], "no-run")

    def test_soft_stall_surfaces_alert_and_preserves_evidence(self):
        self.write_receipts([float(v) for v in range(100, 601, 100)])
        self.write_progress("run-fixture", make_progress(
            last_progress_at=iso(T0), started_at=iso(T0),
        ))
        now = T0 + timedelta(seconds=mon.POLICY["soft_no_progress_s"] + 1)
        result = self.cycle("run-fixture", now, diagnosis=self.dead_diagnosis())

        self.assertEqual(result["status"], "soft")
        self.assertEqual(result["evaluation"]["stall"]["state"], "soft")
        self.assertEqual(result["diagnosis"]["health"], "dead")

        alerts = self.alert_lines()
        self.assertEqual(len(alerts), 1)
        alert = alerts[0]
        self.assertEqual(alert["schema"], mon.SCHEMA_ALERT)
        self.assertEqual(alert["level"], "soft")
        self.assertEqual(alert["diagnosis"]["health"], "dead")
        self.assertEqual(alert["recommended"]["action"], mon.ACTION_BOUNDED_RETRY)
        self.assertEqual(alert["incident_path"], result["incident_path"])

        incident = Path(result["incident_path"])
        self.assertTrue(incident.is_file())
        self.assertTrue(str(incident).startswith(str(self.monitor_dir / "incidents" / "run-fixture")))
        payload = json.loads(incident.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], mon.SCHEMA_INCIDENT)
        self.assertEqual(payload["stall"]["state"], "soft")
        self.assertEqual(payload["progress"]["run_id"], "run-fixture")
        self.assertEqual(payload["diagnosis"]["health"], "dead")
        self.assertIn("evaluation", payload)
        self.assertIn("policy_digest", payload)
        self.assertIn("-soft.json", incident.name)

        state = mon.load_state(self.monitor_dir, "run-fixture")
        self.assertEqual(state["stall"]["state"], "soft")
        self.assertEqual(len(state["incidents"]), 1)

    def test_alert_dedupe_respects_repeat_interval(self):
        self.write_progress("run-fixture", make_progress(
            last_progress_at=iso(T0), started_at=iso(T0),
        ))
        base = T0 + timedelta(seconds=mon.POLICY["soft_no_progress_s"] + 1)
        self.cycle("run-fixture", base, diagnosis=self.dead_diagnosis())
        self.cycle("run-fixture", base + timedelta(seconds=60), diagnosis=self.dead_diagnosis())
        self.assertEqual(len(self.alert_lines()), 1)
        self.cycle(
            "run-fixture",
            base + timedelta(seconds=mon.POLICY["alert_repeat_s"] + 61),
            diagnosis=self.dead_diagnosis(),
        )
        self.assertEqual(len(self.alert_lines()), 2)

    def test_stall_state_persists_between_invocations(self):
        self.write_progress("run-fixture", make_progress(
            last_progress_at=iso(T0), started_at=iso(T0),
        ))
        soft_at = T0 + timedelta(seconds=mon.POLICY["soft_no_progress_s"] + 1)
        first = self.cycle("run-fixture", soft_at, diagnosis=self.dead_diagnosis())
        second = self.cycle("run-fixture", soft_at + timedelta(seconds=30), record=False, diagnosis=self.dead_diagnosis())
        self.assertEqual(first["evaluation"]["stall"]["since"], second["evaluation"]["stall"]["since"])
        state_file = mon.state_path(self.monitor_dir, "run-fixture")
        self.assertTrue(state_file.is_file())
        persisted = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(persisted["stall"], first["evaluation"]["stall"])

    def test_hard_stall_exit_code_and_quarantine_hook_after_retry_budget(self):
        self.write_progress("run-fixture", make_progress(
            last_progress_at=iso(T0), started_at=iso(T0),
        ))
        hard_at = T0 + timedelta(seconds=mon.POLICY["hard_no_progress_s"] + 1)
        first = self.cycle("run-fixture", hard_at, diagnosis=self.dead_diagnosis())
        self.assertEqual(first["status"], "hard")
        self.assertEqual(first["recommended"]["action"], mon.ACTION_BOUNDED_RETRY)

        second = self.cycle(
            "run-fixture",
            hard_at + timedelta(seconds=mon.POLICY["alert_repeat_s"] + 1),
            diagnosis=self.dead_diagnosis(),
        )
        self.assertEqual(second["recommended"]["action"], mon.ACTION_QUARANTINE_REPLACE)
        self.assertIn("quarantine_replace", second["recommended"]["policy_hooks"])
        self.assertEqual(len(self.alert_lines()), 2)

        frozen = hard_at + timedelta(seconds=mon.POLICY["alert_repeat_s"] + 62)
        buf = io.StringIO()
        with self.frozen_now(frozen), contextlib.redirect_stdout(buf):
            code = mon.main([
                "--monitor-dir", str(self.monitor_dir),
                "--receipts-dir", str(self.receipts_dir),
                "--json", "status", "run-fixture",
            ])
        self.assertEqual(code, 1)  # hard stall is machine-visible to callers

    def test_policy_json_override_changes_budget(self):
        override = self.tmp / "policy.json"
        override.write_text(json.dumps({"schema": mon.SCHEMA_POLICY, "soft_no_progress_s": 10}), encoding="utf-8")
        policy = mon.load_policy(override)
        self.assertEqual(policy["soft_no_progress_s"], 10)
        self.assertEqual(policy["hard_no_progress_s"], mon.POLICY["hard_no_progress_s"])  # merged, not replaced

        self.write_progress("run-fixture", make_progress(
            last_progress_at=iso(T0), started_at=iso(T0),
        ))
        result = self.cycle("run-fixture", T0 + timedelta(seconds=30), policy=policy, diagnosis=self.dead_diagnosis())
        self.assertEqual(result["evaluation"]["stall"]["state"], "soft")

    def test_watch_loop_streams_and_exits_nonzero_on_hard(self):
        self.write_progress("run-fixture", make_progress(
            last_progress_at=iso(T0), started_at=iso(T0),
        ))
        buf = io.StringIO()
        with self.frozen_now(T0 + timedelta(seconds=10000)), contextlib.redirect_stdout(buf):
            code = mon.main([
                "--monitor-dir", str(self.monitor_dir),
                "--receipts-dir", str(self.receipts_dir),
                "--json", "watch", "run-fixture",
                "--count", "2", "--interval", "0", "--sample", "0",
            ])
        lines = [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["schema"], "cosmos.run-monitor-status/1")
        self.assertEqual(lines[-1]["evaluation"]["stall"]["state"], "hard")
        self.assertEqual(code, 1)
        self.assertEqual(len(self.alert_lines()), 1)  # deduped across watch iterations

    def test_watch_terminal_run_exits_zero(self):
        self.write_progress("run-fixture", make_progress(phase="completed"))
        buf = io.StringIO()
        with self.frozen_now(T0 + timedelta(seconds=10)), contextlib.redirect_stdout(buf):
            code = mon.main([
                "--monitor-dir", str(self.monitor_dir),
                "--receipts-dir", str(self.receipts_dir),
                "watch", "run-fixture", "--count", "3", "--interval", "0", "--sample", "0",
            ])
        self.assertEqual(code, 0)
        self.assertIn("completed", buf.getvalue())

    def test_history_cli_json(self):
        self.write_receipts([float(v) for v in range(100, 600, 100)])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = mon.main([
                "--monitor-dir", str(self.monitor_dir),
                "--receipts-dir", str(self.receipts_dir),
                "--json", "history",
            ])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["profiles"]["standard"]["n"], 5)
        self.assertAlmostEqual(payload["profiles"]["standard"]["p50_s"], 300.0, places=3)


class RecommendationTests(unittest.TestCase):
    def _eval(self, level: str, reasons: list[str]) -> dict:
        return {"stall": {"state": level, "since": "x"}, "reasons": reasons}

    def _diag(self, health: str) -> dict:
        return {"health": health}

    def test_action_matrix(self):
        cases = [
            ("ok", [], "unknown", mon.ACTION_CONTINUE_MONITORING),
            ("soft", ["no-progress"], "active", mon.ACTION_CONTINUE_INDEPENDENT),
            ("soft", ["no-progress"], "idle", mon.ACTION_REPLAN_ROUTE),
            ("soft", ["no-progress"], "dead", mon.ACTION_BOUNDED_RETRY),
            ("soft", ["no-progress"], "unknown", mon.ACTION_REPLAN_ROUTE),
            ("soft", ["historical-p95-overrun"], "active", mon.ACTION_REPLAN_ROUTE),
            ("hard", ["no-progress-hard"], "active", mon.ACTION_REPLAN_ROUTE),
            ("hard", ["no-progress-hard"], "idle", mon.ACTION_REPLAN_ROUTE),
            ("hard", ["no-progress-hard"], "unknown", mon.ACTION_REPLAN_ROUTE),
            ("hard", ["no-progress-hard"], "dead", mon.ACTION_BOUNDED_RETRY),
        ]
        for level, reasons, health, expected in cases:
            with self.subTest(level=level, health=health, reasons=reasons):
                rec = mon.recommend(self._eval(level, reasons), self._diag(health), mon.POLICY, minimal_state())
                self.assertEqual(rec["action"], expected)

        exhausted = minimal_state()
        exhausted["hard_alert_count"] = mon.POLICY["bounded_retry_count"] + 1
        rec = mon.recommend(self._eval("hard", ["no-progress-hard"]), self._diag("dead"), mon.POLICY, exhausted)
        self.assertEqual(rec["action"], mon.ACTION_QUARANTINE_REPLACE)
        self.assertIn("quarantine_replace", rec["policy_hooks"])


class DiagnosisTests(unittest.TestCase):
    def test_fail_closed_when_no_sampler(self):
        result = mon.diagnose(
            1234,
            mon.POLICY,
            sample_s=0.0,
            snapshot=lambda: (False, {}, "no-windows-sampler"),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["health"], "unknown")
        self.assertIsNone(result["alive"])
        self.assertNotIn(result["health"], ("active", "idle"))

    def test_fake_pid_never_reports_healthy(self):
        result = mon.diagnose(FAKE_PID, mon.POLICY, sample_s=0.0)
        # either the OS sampled and the pid is absent (dead), or sampling is
        # unavailable - both must fail closed, never active/idle
        self.assertIn(result["health"], ("dead", "unknown"))
        if result["available"]:
            self.assertFalse(result["alive"])

    def test_tree_diagnosis_uses_real_cpu_delta_with_injected_sampler(self):
        calls = {"n": 0}
        table_parent = {
            100: {"ppid": 1, "name": "parent", "cpu_s": 1.0},
            101: {"ppid": 100, "name": "child", "cpu_s": 0.5},
            1: {"ppid": 0, "name": "init", "cpu_s": 0.0},
        }
        table_child = {
            100: {"ppid": 1, "name": "parent", "cpu_s": 1.2},
            101: {"ppid": 100, "name": "child", "cpu_s": 0.9},
            1: {"ppid": 0, "name": "init", "cpu_s": 0.0},
        }

        def snapshot():
            calls["n"] += 1
            return True, (table_parent if calls["n"] == 1 else table_child), "fixture"

        result = mon.diagnose(100, mon.POLICY, sample_s=1.0, sleeper=lambda _s: None, snapshot=snapshot)
        self.assertTrue(result["available"])
        self.assertTrue(result["alive"])
        self.assertEqual(result["health"], "active")
        self.assertAlmostEqual(result["cpu_delta_s"], 0.6, places=3)
        self.assertAlmostEqual(result["descendant_cpu_delta_s"], 0.4, places=3)
        self.assertEqual([c["pid"] for c in result["children"]], [101])
        self.assertEqual(result["cpu_percent"], 60.0)

        # idle: no CPU movement in the window
        calls["n"] = 0
        result = mon.diagnose(100, mon.POLICY, sample_s=1.0, sleeper=lambda _s: None,
                              snapshot=lambda: (True, dict(table_parent), "fixture"))
        self.assertEqual(result["health"], "idle")

    @unittest.skipUnless(sys.platform in ("win32", "linux", "darwin"), "unsupported platform")
    def test_live_process_is_sampled_from_the_real_os(self):
        proc = subprocess.Popen([sys.executable, "-c", "while True:\n    pass"])
        try:
            result = mon.diagnose(proc.pid, mon.POLICY, sample_s=0.4)
            if not result["available"] or result["cpu_delta_s"] is None:
                self.skipTest(f"no usable OS sampler: {result.get('sampler')} / {result.get('reason')}")
            self.assertTrue(result["alive"])
            self.assertEqual(result["health"], "active")
            self.assertGreaterEqual(result["cpu_delta_s"], mon.POLICY["cpu_active_threshold_s"])
        finally:
            proc.kill()
            proc.wait(timeout=30)

        # after the process is gone, liveness must report dead, never healthy
        gone = mon.diagnose(proc.pid, mon.POLICY, sample_s=0.0)
        self.assertIn(gone["health"], ("dead", "unknown"))
        if gone["available"]:
            self.assertFalse(gone["alive"])


if __name__ == "__main__":
    unittest.main()
