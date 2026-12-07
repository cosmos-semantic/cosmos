"""P0-03 watcher failure attribution tests (DEC-2026-1006-01 K.4).

Instrumentation-only: watcher heartbeat and publish failures become durably
attributable, each carrying timestamp, PID, error, and the relevant fs/git
correlation data.  Behavioural non-interference: no change to wedge grace,
freshness, observation thresholds, restart budgets, debounce, lifecycle
semantics; no root-cause diagnosis or repair.

Covers the required deterministic contract:
- OBSERVED does not alter OPENED/RESOLVED state;
- failure-burst latch resets after success;
- heartbeat/capture publication attribution;
- Git START->terminal lifecycle (shared operation_id);
- default-off behaviour for non-watcher record_trigger;
- subprocess return/exception equivalence;
- secret redaction;
- child generation identity;
- in-flight-only git correlation (completed ops never attached);
- frozen thresholds/constants reproduce the parent baseline.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from tools import cosmos_proc as subprocess

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import tools.cosmos_daemon_supervisor as sup
import tools.cosmos_fs_watcher as w
import tools.cosmos_session_start as sess


# --- helpers -----------------------------------------------------------------

def _read_alerts(root: Path) -> list[dict[str, Any]]:
    p = Path(root) / ".cosmos" / "watcher" / "alerts.jsonl"
    if not p.is_file():
        return []
    return [
        json.loads(line)
        for line in p.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _by_kind(root: Path, kind: str) -> list[dict[str, Any]]:
    return [r for r in _read_alerts(root) if r.get("kind") == kind]


def _hb_payload(root: Path, **over: Any) -> dict[str, Any]:
    payload = {
        "schema": "cosmos.watcher-heartbeat/1",
        "state": "running",
        "pid": _PID,
        "repo": str(root),
        "ts": "2026-10-07T00:00:00Z",
        "ticks": 1,
        "events": 0,
        "last_event_at": None,
    }
    payload.update(over)
    return payload


_PID = 11111  # stable test PID (overridden in payload, not os.getpid())


class _FakeChild:
    def __init__(self, pid: int, alive_s: float = 0.5) -> None:
        self.pid = pid
        self.returncode = 0
        self._alive_until = time.monotonic() + alive_s

    def poll(self):
        return None if time.monotonic() < self._alive_until else self.returncode

    def terminate(self) -> None:
        self._alive_until = 0.0

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout=None) -> int:
        return self.returncode


def _run_supervise(root: Path, fake_popen, **kwargs):
    """Run supervise in a thread with subprocess.Popen replaced; returns
    (thread, result_holder)."""
    result: dict[str, Any] = {}
    fake_sub = mock.MagicMock()
    fake_sub.Popen = fake_popen

    def run() -> None:
        try:
            with mock.patch.object(sup, "subprocess", fake_sub):
                result["rc"] = sup.supervise(
                    root=root, paths=[str(root)],
                    child_argv=["x"], **kwargs)
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, result


def _assert_wedge_enrichment_side_effect_free(root: Path):
    """wedge_git_correlation must be pure read-only: no new rows, no OPENED,
    no crash-loop change, no alert-kind set change."""
    before_rows = len(_read_alerts(root))
    before_open = sup.open_alert_kinds(root)
    before_crash = sup.read_crash_loop(root)
    return before_rows, before_open, before_crash


def _seed_git_start(
    root: Path, *, operation_id: str, producer_pid: int, fs_ctx=None,
    command_class: str = "rev-parse",
) -> None:
    """Write one durable git-subprocess START row (simulating what the
    watcher child's record_trigger path writes)."""
    sup.append_observed(
        root, kind="git-subprocess", stage="git-start",
        detail=f"git {command_class} in-flight (correlation record; no causal claim)",
        source="session-start",
        evidence={
            "operation_id": operation_id,
            "correlation_id": (fs_ctx or {}).get("correlation_id"),
            "command_class": command_class,
            "purpose": "trigger-head",
            "started_at": "2026-10-07T00:00:00Z",
            "finished_at": None,
            "outcome": "in-flight",
            "return_code": None,
            "error_class": None,
            "error": None,
            "timeout_s": 15,
            "spawned_pid": None,
            "fs_context": fs_ctx,
            "claim": "correlation-only",
            "producer_pid": producer_pid,
        },
    )


def _seed_git_terminal(
    root: Path, *, operation_id: str, producer_pid: int, outcome: str = "ok",
    returncode: int = 0, fs_ctx=None, command_class: str = "rev-parse",
) -> None:
    """Write the terminal row completing one observed git operation."""
    sup.append_observed(
        root, kind="git-subprocess", stage=f"git-{outcome}",
        detail=f"git {command_class} {outcome} (correlation record; no causal claim)",
        source="session-start",
        evidence={
            "operation_id": operation_id,
            "correlation_id": (fs_ctx or {}).get("correlation_id"),
            "command_class": command_class,
            "purpose": "trigger-head",
            "started_at": "2026-10-07T00:00:00Z",
            "finished_at": "2026-10-07T00:00:01Z",
            "outcome": outcome,
            "return_code": returncode,
            "error_class": None,
            "error": None,
            "timeout_s": 15,
            "spawned_pid": None,
            "fs_context": fs_ctx,
            "claim": "correlation-only",
            "producer_pid": producer_pid,
        },
    )


class WatcherFailureAttributionTests(unittest.TestCase):
    """Unittest conversion of the P0-03 watcher failure attribution suite."""

    def setUp(self) -> None:
        w._PUBLISH_FAILURE_ONSET.clear()
        sess._GIT_OP.clear()
        self.addCleanup(w._PUBLISH_FAILURE_ONSET.clear)
        self.addCleanup(sess._GIT_OP.clear)
        self._tmp = tempfile.TemporaryDirectory(prefix="p003-attr-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _assert_wedge_enrichment_unchanged(self, root: Path, before) -> None:
        before_rows, before_open, before_crash = before
        self.assertEqual(
            len(_read_alerts(root)), before_rows,
            "helper must not append any durable row",
        )
        self.assertEqual(
            sup.open_alert_kinds(root), before_open,
            "helper must not change the OPENED set",
        )
        self.assertEqual(
            sup.read_crash_loop(root), before_crash,
            "helper must not consume restart budget / mutate crash-loop",
        )

    # --- 1. OBSERVED state machine -----------------------------------------

    def test_observed_does_not_open_close_or_change_any_alert(self) -> None:
        """append_observed writes through the durable sink but never touches the
        OPENED/RESOLVED alert lifecycle, restart budget, crash-loop or recovery."""
        def _stable_health(r):
            h = dict(sup.health(r, sync_alerts=False))
            h.pop("checked_at", None)  # volatile timestamp, not state
            return h

        root = self.root
        before_open = sup.open_alert_kinds(root)
        before_health = _stable_health(root)
        before_crash = sup.read_crash_loop(root)

        rec = sup.append_observed(
            root, kind="heartbeat-publish-failed", stage="test",
            detail="test onset", source="fs-watcher",
            evidence={"error_class": "PermissionError", "error": "locked"},
        )
        self.assertIsNotNone(rec)

        after_open = sup.open_alert_kinds(root)
        after_health = _stable_health(root)
        after_crash = sup.read_crash_loop(root)

        # writes through the existing durable sink
        rows = _by_kind(root, "heartbeat-publish-failed")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["event"], "OBSERVED")

        # no OPENED, no RESOLVED, open set unchanged
        self.assertFalse(any(r.get("event") == "OPENED" for r in _read_alerts(root)))
        self.assertFalse(any(r.get("event") == "RESOLVED" for r in _read_alerts(root)))
        self.assertEqual(before_open, after_open)

        # budget/crash-loop/health unchanged (checked_at excluded: volatile ts)
        self.assertEqual(before_crash, after_crash)
        self.assertEqual(before_health, after_health)

    # --- 2-3. heartbeat burst latch ----------------------------------------

    def test_failure_burst_latch_and_reset(self) -> None:
        """Burst A -> one onset row; repeated failure suppressed; success clears
        the latch; burst B -> one new row.  Total exactly two."""
        root = self.root
        hb = str(root / ".cosmos" / "watcher" / "heartbeat.json")
        payload = _hb_payload(root)

        with mock.patch.object(w.os, "replace", side_effect=PermissionError("burst-a")):
            self.assertIs(w._write_heartbeat(hb, payload), False)
            self.assertIs(w._write_heartbeat(hb, payload), False)  # same burst: no dup
        rows = _by_kind(root, "heartbeat-publish-failed")
        self.assertEqual(len(rows), 1, "burst A must produce exactly one onset row")

        # success clears the latch
        self.assertIs(w._write_heartbeat(hb, payload), True)
        self.assertNotIn(hb, w._PUBLISH_FAILURE_ONSET)

        # burst B: fresh onset row
        with mock.patch.object(w.os, "replace", side_effect=PermissionError("burst-b")):
            self.assertIs(w._write_heartbeat(hb, payload), False)
        rows = _by_kind(root, "heartbeat-publish-failed")
        self.assertEqual(len(rows), 2, "two distinct bursts must produce two rows total")
        self.assertNotEqual(rows[0]["evidence"]["error"], rows[1]["evidence"]["error"])

    def test_success_path_no_rows_and_no_latch(self) -> None:
        root = self.root
        hb = str(root / ".cosmos" / "watcher" / "heartbeat.json")
        self.assertIs(w._write_heartbeat(hb, _hb_payload(root)), True)
        self.assertEqual(_read_alerts(root), [])
        self.assertNotIn(hb, w._PUBLISH_FAILURE_ONSET)

    # --- 4. heartbeat failure record fields --------------------------------

    def test_failure_row_fields(self) -> None:
        root = self.root
        hb = str(root / ".cosmos" / "watcher" / "heartbeat.json")
        with mock.patch.object(
            w.os, "replace",
            side_effect=PermissionError("locked-by-probe"),
        ):
            self.assertIs(w._write_heartbeat(hb, _hb_payload(root)), False)
        row = _by_kind(root, "heartbeat-publish-failed")[0]
        self.assertEqual(row["event"], "OBSERVED")
        self.assertRegex(row["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        ev = row["evidence"]
        self.assertEqual(ev["producer_pid"], sup.os.getpid())
        self.assertEqual(ev["watcher_pid"], _PID)
        self.assertEqual(ev["stage"], "heartbeat-replace")
        self.assertEqual(ev["error_class"], "PermissionError")
        self.assertIn("locked-by-probe", ev["error"])
        self.assertEqual(ev["attempts"], w._HEARTBEAT_PUBLISH_ATTEMPTS)
        self.assertEqual(ev["target"], hb)

    def test_dir_create_failure_stage(self) -> None:
        root = self.root
        blocker = root / "blocked"
        blocker.write_text("not a dir", encoding="utf-8")
        hb = str(blocker / "heartbeat.json")
        self.assertIs(w._write_heartbeat(hb, _hb_payload(root)), False)
        row = _by_kind(root, "heartbeat-publish-failed")[0]
        self.assertEqual(row["evidence"]["stage"], "heartbeat-dir-create")
        self.assertEqual(row["evidence"]["attempts"], 1)
        self.assertTrue(row["evidence"]["error_class"])  # concrete OSError subclass

    # --- 5. supervisor publish callback ------------------------------------

    def test_supervisor_publish_callback_receives_oserror(self) -> None:
        """on_error gets the genuine OSError; return False unchanged."""
        target = self.root / ".cosmos" / "watcher" / "supervisor.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        received: list[OSError] = []

        def on_error(exc) -> None:
            received.append(exc)

        with mock.patch.object(sup, "_write_json", side_effect=PermissionError("locked")):
            result = sup._write_json_or_skip(target, {"x": 1}, on_error=on_error)
        self.assertIs(result, False)
        self.assertEqual(len(received), 1)
        self.assertIsInstance(received[0], PermissionError)
        self.assertIn("locked", str(received[0]))

    def test_supervisor_publish_callback_failure_swallowed(self) -> None:
        target = self.root / ".cosmos" / "watcher" / "supervisor.json"
        boom = RuntimeError("callback exploded")

        def bad_callback(exc) -> None:
            raise boom

        with mock.patch.object(sup, "_write_json", side_effect=PermissionError("locked")):
            result = sup._write_json_or_skip(target, {"x": 1}, on_error=bad_callback)
        self.assertIs(result, False)  # callback failure cannot affect publication

    def test_write_json_or_skip_default_unchanged(self) -> None:
        """on_error=None (the default) -> byte-identical pre-P0-03 behaviour."""
        target = self.root / ".cosmos" / "watcher" / "supervisor.json"
        self.assertIs(sup._write_json_or_skip(target, {"a": 1}), True)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 1})
        with mock.patch.object(sup, "_write_json", side_effect=PermissionError("no")):
            self.assertIs(sup._write_json_or_skip(target, {"a": 2}), False)

    # --- 6. capture publication attribution --------------------------------

    def test_capture_exit_code_carries_fs_event(self) -> None:
        root = self.root
        counters = {
            "events": 0, "last_event_at": None, "last_event_path": None,
            "last_event_kind": None, "last_event_mtime_ns": None,
            "_recorded_events": 0,
        }
        sink = w._sink_factory(str(root), counters)
        with mock.patch.object(w, "_capture_event", return_value=w.EX_VALIDATION):
            sink(abs_path=str(root / "file.txt"), action="modified", mtime_ns=1234567890)
        rows = _by_kind(root, "capture-publish-failed")
        self.assertEqual(len(rows), 1)
        ev = rows[0]["evidence"]
        self.assertEqual(ev["stage"], "capture-publish")
        self.assertEqual(ev["exit_code"], w.EX_VALIDATION)
        fs = ev["fs_event"]
        self.assertEqual(fs["action"], "modified")
        self.assertEqual(fs["mtime_ns"], 1234567890)
        self.assertIn("idempotence_key", fs)
        self.assertEqual(counters["events"], 1, "counters still updated (unchanged)")
        self.assertEqual(counters["last_event_mtime_ns"], 1234567890)

    def test_capture_exception_records_and_reraises(self) -> None:
        root = self.root
        counters = {
            "events": 0, "last_event_at": None, "last_event_path": None,
            "last_event_kind": None, "last_event_mtime_ns": None,
        }
        sink = w._sink_factory(str(root), counters)
        with mock.patch.object(
            w, "_capture_event",
            side_effect=RuntimeError("sink exploded"),
        ):
            with self.assertRaisesRegex(RuntimeError, "sink exploded"):
                sink(abs_path=str(root / "f.txt"), action="modified", mtime_ns=1)
        rows = _by_kind(root, "capture-publish-failed")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["evidence"]["stage"], "capture-exception")
        self.assertEqual(rows[0]["evidence"]["error_class"], "RuntimeError")
        self.assertEqual(counters["events"], 0, "exception path skips counters (unchanged)")

    # --- 7. Git lifecycle: default-off + START->terminal -------------------

    def test_record_trigger_default_no_git_observation(self) -> None:
        """Opt-in is OFF by default: no observe_git -> zero git-subprocess rows,
        trigger record still written exactly as before."""
        root = self.root
        subprocess.run(
            ["git", "init", "-q"], cwd=root, capture_output=True,
            stdin=subprocess.DEVNULL, timeout=30,
        )
        entry = sess.record_trigger(root, "p003-test", "hook:Test", "ok", source="test")
        self.assertIsNotNone(entry)
        self.assertEqual(
            _by_kind(root, "git-subprocess"), [],
            "default record_trigger must not emit git observation rows",
        )

    def test_git_start_terminal_lifecycle(self) -> None:
        """observe_git=True -> START row (in-flight) + terminal row (ok) sharing
        one operation_id; CompletedProcess semantics preserved."""
        root = self.root

        def ok_runner(r, *args):
            return subprocess.CompletedProcess(args, 0, "a" * 40, "")

        result = sess._git_observed(root, "rev-parse", "HEAD", purpose="t", runner=ok_runner)
        self.assertIsInstance(result, subprocess.CompletedProcess)
        self.assertEqual(result.returncode, 0)
        rows = _by_kind(root, "git-subprocess")
        self.assertEqual(len(rows), 2, "exactly START + terminal")
        start, terminal = rows
        self.assertEqual(start["evidence"]["outcome"], "in-flight")
        self.assertEqual(start["evidence"]["stage"], "git-start")
        self.assertIsNone(start["evidence"]["finished_at"])
        op_id = start["evidence"]["operation_id"]
        self.assertEqual(terminal["evidence"]["operation_id"], op_id, "shared operation_id")
        self.assertEqual(terminal["evidence"]["outcome"], "ok")
        self.assertEqual(terminal["evidence"]["return_code"], 0)
        self.assertIsNotNone(terminal["evidence"]["finished_at"])

    def test_git_timeout_emits_start_and_terminal(self) -> None:
        """TimeoutExpired -> START + terminal(timeout), same operation_id; the
        ORIGINAL exception propagates unchanged (subprocess.run equivalence)."""
        root = self.root

        def hang_runner(r, *args):
            raise subprocess.TimeoutExpired(cmd="git", timeout=0.05)

        with self.assertRaises(subprocess.TimeoutExpired):
            sess._git_observed(root, "rev-parse", "HEAD", purpose="t", runner=hang_runner)
        rows = _by_kind(root, "git-subprocess")
        self.assertEqual(len(rows), 2)
        start, terminal = rows
        self.assertEqual(start["evidence"]["outcome"], "in-flight")
        self.assertEqual(terminal["evidence"]["outcome"], "timeout")
        self.assertEqual(terminal["evidence"]["error_class"], "TimeoutExpired")
        self.assertEqual(terminal["evidence"]["operation_id"], start["evidence"]["operation_id"])

    def test_git_nonzero_exit_distinct_from_timeout(self) -> None:
        root = self.root

        def rc128(r, *args):
            return subprocess.CompletedProcess(args, 128, "", "fatal")

        result = sess._git_observed(root, "rev-parse", "HEAD", purpose="t", runner=rc128)
        self.assertEqual(result.returncode, 128)
        terminal = _by_kind(root, "git-subprocess")[1]
        self.assertEqual(terminal["evidence"]["outcome"], "nonzero-exit")
        self.assertEqual(terminal["evidence"]["return_code"], 128)
        self.assertNotEqual(terminal["evidence"]["outcome"], "timeout")

    def test_git_spawn_failure_helper_contract(self) -> None:
        """Helper contract: OSError propagates; terminal row records spawn-failed."""
        root = self.root

        def fail_runner(r, *args):
            raise FileNotFoundError("git not found")

        with self.assertRaises(FileNotFoundError):
            sess._git_observed(root, "rev-parse", "HEAD", purpose="t", runner=fail_runner)
        rows = _by_kind(root, "git-subprocess")
        self.assertEqual(len(rows), 2)
        terminal = rows[1]
        self.assertEqual(terminal["evidence"]["outcome"], "spawn-failed")
        self.assertEqual(terminal["evidence"]["error_class"], "FileNotFoundError")
        self.assertIn("git not found", terminal["evidence"]["error"])

    def test_git_spawn_failure_record_trigger_contract(self) -> None:
        """record_trigger public contract: blanket except still returns None."""
        root = self.root
        with mock.patch.object(
            sess, "_git_observed",
            side_effect=FileNotFoundError("git not found"),
        ):
            result = sess.record_trigger(
                root, "p003-test", "hook:Test", "ok",
                source="test", observe_git=True,
            )
        self.assertIsNone(result, "record_trigger must return None, never raise")
        swallow = [
            r for r in _by_kind(root, "capture-publish-failed")
            if r["evidence"].get("stage") == "trigger-record"
        ]
        self.assertEqual(len(swallow), 1)
        self.assertEqual(swallow[0]["evidence"]["error_class"], "FileNotFoundError")

    def test_swallow_row_git_link_only_on_error_match(self) -> None:
        """Swallow row embeds git_operation_id ONLY on direct error-class match."""
        root = self.root
        with mock.patch.object(
            sess, "_git_observed",
            side_effect=subprocess.TimeoutExpired(cmd="git", timeout=1),
        ):
            sess.record_trigger(
                root, "p003-a", "hook:Test", "ok",
                source="test", observe_git=True,
            )
        # simulate a NON-git swallow: the registry shows a git timeout but the
        # caught exception is a plain OSError (trigger file append failure)
        with mock.patch.object(
            sess, "trigger_record_path",
            side_effect=OSError("disk full"),
        ):
            sess.record_trigger(
                root, "p003-b", "hook:Test", "ok",
                source="test", observe_git=True,
            )
        swallows = [
            r for r in _by_kind(root, "capture-publish-failed")
            if r["evidence"].get("stage") == "trigger-record"
        ]
        self.assertEqual(len(swallows), 2)
        # the first swallow (TimeoutExpired) may carry git_operation_id
        # the second swallow (OSError, not matching TimeoutExpired) must NOT
        self.assertNotIn("git_operation_id", swallows[1]["evidence"])

    # --- 8. fs->git correlation identity -----------------------------------

    def test_fs_context_carried_on_both_rows(self) -> None:
        root = self.root
        fs_ctx = {
            "action": "modified", "path": "sub/file.txt",
            "mtime_ns": 999, "correlation_id": "modified:sub/file.txt:999",
        }

        def ok_runner(r, *args):
            return subprocess.CompletedProcess(args, 0, "a" * 40, "")

        sess._git_observed(
            root, "rev-parse", "HEAD", purpose="trigger-head",
            runner=ok_runner, fs_context=fs_ctx,
        )
        rows = _by_kind(root, "git-subprocess")
        for row in rows:
            self.assertEqual(row["evidence"]["correlation_id"], fs_ctx["correlation_id"])
            self.assertEqual(row["evidence"]["fs_context"]["path"], "sub/file.txt")
            self.assertEqual(row["evidence"]["fs_context"]["mtime_ns"], 999)

    # --- 9. in-flight-only heartbeat correlation ---------------------------

    def test_heartbeat_failure_embeds_only_inflight_git(self) -> None:
        """Heartbeat failure while git is IN-FLIGHT -> embedded operation_id;
        failure AFTER git terminal -> NO git_correlation (never 'latest')."""
        root = self.root
        release = threading.Event()
        started = threading.Event()

        def slow_runner(r, *args):
            started.set()
            release.wait(5.0)
            return subprocess.CompletedProcess(args, 0, "", "")

        th = threading.Thread(
            target=lambda: sess._git_observed(
                root, "rev-parse", "HEAD", purpose="t", runner=slow_runner,
            ),
        )
        th.start()
        self.assertTrue(started.wait(5), "git operation must start")

        # heartbeat failure WHILE git is in-flight -> embeds the operation
        hb = str(root / ".cosmos" / "watcher" / "heartbeat.json")
        with mock.patch.object(w.os, "replace", side_effect=PermissionError("locked")):
            w._write_heartbeat(hb, _hb_payload(root))
        row = _by_kind(root, "heartbeat-publish-failed")[0]
        corr = row["evidence"].get("git_correlation")
        self.assertIsNotNone(corr, "in-flight git operation must be embedded")
        self.assertEqual(corr["status"], "in-flight")
        self.assertIn("operation_id", corr)
        self.assertEqual(row["evidence"]["claim"], "correlation-only")

        release.set()
        th.join(10)

        # heartbeat failure AFTER git completed -> NO git_correlation
        w._PUBLISH_FAILURE_ONSET.clear()
        hb2 = str(root / ".cosmos" / "watcher" / "hb2.json")
        with mock.patch.object(w.os, "replace", side_effect=PermissionError("locked2")):
            w._write_heartbeat(hb2, _hb_payload(root))
        row2 = _by_kind(root, "heartbeat-publish-failed")[1]
        self.assertNotIn(
            "git_correlation", row2["evidence"],
            "completed git operation must never be attached to a later failure",
        )

    def test_completed_git_op_not_correlated(self) -> None:
        """After a git operation completes, the in-flight snapshot is None."""
        root = self.root

        def ok_runner(r, *args):
            return subprocess.CompletedProcess(args, 0, "", "")

        sess._git_observed(root, "rev-parse", "HEAD", purpose="t", runner=ok_runner)
        self.assertIsNone(sess._git_inflight_snapshot())

    # --- 10. correlation wording + secret redaction ------------------------

    def test_correlation_only_no_causal_wording(self) -> None:
        root = self.root

        def ok_runner(r, *args):
            return subprocess.CompletedProcess(args, 0, "", "")

        sess._git_observed(root, "rev-parse", "HEAD", purpose="t", runner=ok_runner)
        for row in _by_kind(root, "git-subprocess"):
            self.assertEqual(row["evidence"]["claim"], "correlation-only")
            detail = row.get("detail", "").lower()
            for word in ("caused", "because", "due to", "made watcher", "led to"):
                self.assertNotIn(word, detail, f"causal wording '{word}' in detail")

    def test_secrets_absent_from_rows(self) -> None:
        """No argv, env, credentials, or unrestricted command strings in rows."""
        root = self.root
        sentinel = "SECRET-sentinel-token-42"

        def capture_runner(r, *args):
            return subprocess.CompletedProcess(args, 0, "", "")

        # the runner receives args containing the sentinel; the row must not
        sess._git_observed(
            root, "rev-parse", sentinel, purpose="t", runner=capture_runner,
        )
        serialized = json.dumps(_read_alerts(root))
        self.assertNotIn(sentinel, serialized, "argv content must never reach rows")
        for row in _read_alerts(root):
            ev_keys = set(row.get("evidence", {}).keys())
            for banned in ("argv", "args", "env", "environ", "command_line"):
                self.assertNotIn(banned, ev_keys)

    # --- 11. frozen thresholds/constants -----------------------------------

    def test_frozen_supervisor_constants(self) -> None:
        self.assertEqual(sup.FRESH_WINDOW_S, 15.0)
        self.assertEqual(sup.WEDGE_STARTUP_GRACE_S, 30.0)
        self.assertEqual(sup.WEDGE_STALE_OBSERVATIONS, 3)
        self.assertEqual(sup.MAX_RESTARTS, 20)
        self.assertEqual(sup.RESTART_BACKOFF_S, 2.0)
        self.assertEqual(sup.RESTART_BACKOFF_MAX_S, 10.0)
        self.assertEqual(sup.DEFAULT_HEARTBEAT_INTERVAL, 5.0)
        self.assertEqual(sup.DEFAULT_DEBOUNCE_MS, 1500)
        self.assertEqual(sup.SUPERVISOR_TICK_S, 1.0)
        self.assertEqual(sup._PUBLISH_ATTEMPTS, 4)
        self.assertEqual(sup._PUBLISH_BACKOFF_S, 0.05)
        self.assertEqual(sup.wedge_min_silence_s(), 18.0)
        self.assertEqual(sup.wedge_min_action_age_s(), 33.0)

    def test_frozen_watcher_constants(self) -> None:
        self.assertEqual(w._HEARTBEAT_PUBLISH_ATTEMPTS, 4)
        self.assertEqual(w._HEARTBEAT_PUBLISH_BACKOFF_S, 0.05)

    def test_frozen_session_start_constants(self) -> None:
        self.assertEqual(sess.GIT_TIMEOUT, 15)
        self.assertEqual(sess.HOOK_TIMEOUT_SECONDS, 30)

    # --- 12. telemetry failure never changes lifecycle ---------------------

    def test_write_heartbeat_with_broken_telemetry(self) -> None:
        """Publish failure + broken telemetry -> returns False, never raises."""
        root = self.root
        hb = str(root / ".cosmos" / "watcher" / "heartbeat.json")
        with mock.patch.object(w.os, "replace", side_effect=PermissionError("locked")), \
             mock.patch.object(sup, "append_observed", side_effect=RuntimeError("telemetry down")):
            self.assertIs(w._write_heartbeat(hb, _hb_payload(root)), False)

    def test_record_trigger_with_broken_telemetry(self) -> None:
        """Trigger record still written when telemetry emission fails."""
        root = self.root
        subprocess.run(
            ["git", "init", "-q"], cwd=root, capture_output=True,
            stdin=subprocess.DEVNULL, timeout=30,
        )
        with mock.patch.object(sup, "append_observed", side_effect=RuntimeError("telemetry down")):
            result = sess.record_trigger(
                root, "p003-tm", "hook:Test", "ok", source="test", observe_git=True,
            )
        self.assertIsNotNone(result, "trigger record must survive broken telemetry")

    def test_git_observed_with_broken_telemetry(self) -> None:
        root = self.root

        def ok_runner(r, *args):
            return subprocess.CompletedProcess(args, 0, "", "")

        with mock.patch.object(sup, "append_observed", side_effect=RuntimeError("telemetry down")):
            result = sess._git_observed(root, "rev-parse", "HEAD", purpose="t", runner=ok_runner)
        self.assertIsInstance(result, subprocess.CompletedProcess)

    def test_sink_exception_with_broken_telemetry(self) -> None:
        root = self.root
        counters = {"events": 0}
        sink = w._sink_factory(str(root), counters)
        with mock.patch.object(w, "_capture_event", side_effect=RuntimeError("sink exploded")), \
             mock.patch.object(sup, "append_observed", side_effect=RuntimeError("telemetry down")):
            with self.assertRaisesRegex(RuntimeError, "sink exploded"):
                sink(abs_path=str(root / "f.txt"), action="modified", mtime_ns=1)

    def test_append_observed_malformed_evidence(self) -> None:
        rec = sup.append_observed(
            self.root, kind="heartbeat-publish-failed", stage="t", detail="d",
            source="t", evidence={"bad": object()},
        )
        self.assertIsNone(rec, "non-serializable evidence returns None, never raises")

    # --- 13. child generation identity -------------------------------------

    def test_child_generation_identity(self) -> None:
        """Rapid replacement: strictly increasing generations, distinct pids."""
        root = self.root
        pids = iter([5000 + i for i in range(10)])
        children: list[_FakeChild] = []

        def fake_popen(argv, **kw):
            c = _FakeChild(next(pids), alive_s=0.05)
            children.append(c)
            return c

        th, result = _run_supervise(
            root, fake_popen, max_restarts=5,
            backoff_base_s=0.01, backoff_max_s=0.01, tick_s=0.05,
        )
        th.join(30)
        self.assertFalse(th.is_alive(), f"supervise did not exit: {result}")
        self.assertNotIn("error", result, f"supervise raised: {result.get('error')}")

        spawns = [
            r for r in _by_kind(root, "child-lifecycle")
            if r["evidence"].get("stage") == "spawn"
        ]
        self.assertGreaterEqual(len(spawns), 2, "must have spawned at least twice")
        gens = [r["evidence"]["generation"] for r in spawns]
        self.assertEqual(gens, sorted(set(gens)), f"generations not strictly increasing: {gens}")
        pids_seen = [r["evidence"]["child_pid"] for r in spawns]
        self.assertEqual(len(pids_seen), len(set(pids_seen)), "each spawn has a distinct pid")
        uids = [r["evidence"]["event_uid"] for r in _by_kind(root, "child-lifecycle")]
        self.assertEqual(len(uids), len(set(uids)), "each row has a unique event_uid")
        for row in _by_kind(root, "child-lifecycle"):
            self.assertEqual(row["evidence"]["supervisor_pid"], sup.os.getpid())

    def test_old_pid_failure_not_attributed_to_replacement(self) -> None:
        """A failure row stamped with the OLD watcher pid must not match the
        replacement's spawn row."""
        root = self.root
        pids = iter([1111, 2222])

        def fake_popen(argv, **kw):
            return _FakeChild(next(pids), alive_s=0.05)

        th, _result = _run_supervise(
            root, fake_popen, max_restarts=1,
            backoff_base_s=0.01, backoff_max_s=0.01, tick_s=0.05,
        )
        th.join(30)
        self.assertFalse(th.is_alive())

        # emit a failure row stamped with the OLD pid (1111)
        hb = str(root / ".cosmos" / "watcher" / "heartbeat.json")
        w._record_heartbeat_failure(
            _hb_payload(root, pid=1111), hb, "heartbeat-replace",
            PermissionError("old watcher"), attempts=4,
        )

        failure = _by_kind(root, "heartbeat-publish-failed")[0]
        self.assertEqual(failure["evidence"]["watcher_pid"], 1111)
        spawns = [
            r for r in _by_kind(root, "child-lifecycle")
            if r["evidence"].get("stage") == "spawn"
        ]
        latest = spawns[-1]["evidence"]
        self.assertEqual(latest["child_pid"], 2222)
        self.assertNotEqual(
            failure["evidence"]["watcher_pid"], latest["child_pid"],
            "old-PID failure must not be attributed to the replacement",
        )

    # --- 14. supervisor-side durable Git/WEDGE correlation -----------------

    def test_wedge_correlates_unmatched_git_start_for_current_child(self) -> None:
        """Unmatched durable git START for the CURRENT child -> the WEDGE
        correlation helper returns it with operation_id, fs context and
        claim='correlation-only'; and the wedge OPENED site uses the helper."""
        root = self.root
        child_pid = 777
        fs_ctx = {
            "action": "modified", "path": "sub/f.txt", "mtime_ns": 42,
            "correlation_id": "modified:sub/f.txt:42",
        }
        _seed_git_start(root, operation_id="op-1", producer_pid=child_pid, fs_ctx=fs_ctx)
        # (deliberately NO terminal row: the operation is unmatched/in-flight)

        before = _assert_wedge_enrichment_side_effect_free(root)
        corr = sup.wedge_git_correlation(root, child_pid)
        self.assertIsNotNone(corr, "unmatched START for current child must correlate")
        self.assertEqual(corr["operation_id"], "op-1")
        self.assertEqual(corr["fs_context"]["correlation_id"], "modified:sub/f.txt:42")
        self.assertEqual(corr["claim"], "correlation-only")
        self._assert_wedge_enrichment_unchanged(root, before)

        # The supervise() wedge OPENED site must actually call this helper so the
        # durable WEDGE evidence carries the correlation (source-text contract,
        # same precedent as the w304 suites).
        src = Path(sup.__file__).read_text(encoding="utf-8")
        self.assertIn(
            "wedge_git_correlation(", src,
            "supervise() must call wedge_git_correlation at the wedge site",
        )

    def test_wedge_ignores_completed_git_operation_for_current_child(self) -> None:
        """START + terminal both exist for the current child -> no correlation
        (a completed operation is never attached to a later wedge)."""
        root = self.root
        child_pid = 777
        fs_ctx = {
            "action": "modified", "path": "f.txt", "mtime_ns": 1,
            "correlation_id": "modified:f.txt:1",
        }
        _seed_git_start(root, operation_id="op-done", producer_pid=child_pid, fs_ctx=fs_ctx)
        _seed_git_terminal(
            root, operation_id="op-done", producer_pid=child_pid,
            outcome="ok", returncode=0, fs_ctx=fs_ctx,
        )

        before = _assert_wedge_enrichment_side_effect_free(root)
        self.assertIsNone(
            sup.wedge_git_correlation(root, child_pid),
            "completed operation must never correlate to a wedge",
        )
        self._assert_wedge_enrichment_unchanged(root, before)

    def test_wedge_ignores_unmatched_git_start_from_old_child(self) -> None:
        """Unmatched START for the PREDECESSOR pid -> no correlation for the
        current child (old-process operations are never attributed to the
        replacement)."""
        root = self.root
        old_pid, current_pid = 1111, 2222
        _seed_git_start(root, operation_id="op-old", producer_pid=old_pid)

        before = _assert_wedge_enrichment_side_effect_free(root)
        self.assertIsNone(
            sup.wedge_git_correlation(root, current_pid),
            "unmatched START from an old child must not correlate to the replacement",
        )
        self._assert_wedge_enrichment_unchanged(root, before)

    def test_wedge_selects_only_unmatched_current_child_operation(self) -> None:
        """Multiple durable operations exist; only the unmatched one for the
        CURRENT child is attached."""
        root = self.root
        current_pid, old_pid = 777, 1111
        fs_a = {
            "action": "modified", "path": "a.txt", "mtime_ns": 1,
            "correlation_id": "modified:a.txt:1",
        }
        fs_c = {
            "action": "modified", "path": "c.txt", "mtime_ns": 3,
            "correlation_id": "modified:c.txt:3",
        }

        # (a) COMPLETED operation for the current child -> must be ignored
        _seed_git_start(root, operation_id="op-a", producer_pid=current_pid, fs_ctx=fs_a)
        _seed_git_terminal(
            root, operation_id="op-a", producer_pid=current_pid,
            outcome="ok", returncode=0, fs_ctx=fs_a,
        )
        # (b) UNMATCHED operation for the OLD child -> must be ignored
        _seed_git_start(root, operation_id="op-b", producer_pid=old_pid)
        # (c) UNMATCHED operation for the CURRENT child -> must be selected
        _seed_git_start(root, operation_id="op-c", producer_pid=current_pid, fs_ctx=fs_c)

        before = _assert_wedge_enrichment_side_effect_free(root)
        corr = sup.wedge_git_correlation(root, current_pid)
        self.assertIsNotNone(corr)
        self.assertEqual(
            corr["operation_id"], "op-c",
            "only the unmatched current-child operation may be selected",
        )
        self.assertEqual(corr["fs_context"]["correlation_id"], "modified:c.txt:3")
        self._assert_wedge_enrichment_unchanged(root, before)

    # --- 15. exact filesystem event identity -------------------------------

    def test_git_fs_correlation_uses_capture_event_id(self) -> None:
        """The correlation event_id equals exactly the production graph event_id:
        stable_cosmos_ref(f"fs.{action}.{abs_path}.{mtime_ns}") using the
        ABSOLUTE path -- the same ID _capture_event() generates for that event.
        Exercises the SAME _fs_event_context helper that production _hb_loop now
        uses (not an independently reconstructed dictionary)."""
        from tools.reference_repository_projection import stable_cosmos_ref

        root = self.root
        action, mtime_ns = "modified", 1730000000000000000
        abs_path = str(root / "probe" / "file.txt")
        expected_id = stable_cosmos_ref(f"fs.{action}.{abs_path}.{mtime_ns}")

        # The production helper used by _hb_loop:
        ctx = w._fs_event_context(str(root), abs_path, action, mtime_ns)
        self.assertEqual(
            ctx["event_id"], expected_id,
            "event_id must equal the capture event id for the same event",
        )
        self.assertEqual(
            ctx["correlation_id"], expected_id,
            "correlation_id must be the production event_id (Amendment 2)",
        )
        self.assertEqual(ctx["abs_path"], abs_path)
        # readable path is separate metadata and does NOT feed the event_id
        self.assertEqual(ctx["path"], os.path.relpath(abs_path, str(root)))
        self.assertNotEqual(ctx["path"], abs_path)  # repo-relative differs from absolute


if __name__ == "__main__":
    unittest.main()
