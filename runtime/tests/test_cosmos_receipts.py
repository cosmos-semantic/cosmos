"""X-159 telemetry-first pivot: the unified receipt ledger and its report.

The ledger is the one place a person can answer, without trusting a narration:
what did Cosmos do, for which task/contract, in which harness, on which model,
and what did the guard block?  These tests pin the record schema, the append
safety, identity attribution (never fabricated), legacy-store ingestion,
dedupe/corruption tolerance, the report aggregation, and every producer wired
in phase 1.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tools import cosmos_proc as subprocess

from tools import cosmos_receipts as R

REPO_ROOT = Path(__file__).resolve().parents[2]
HEAD = "a" * 40


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _make_repo(root: Path, *, ignore_cosmos: bool = True) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "tests@example.invalid")
    _git(root, "config", "user.name", "Cosmos Tests")
    if ignore_cosmos:
        (root / ".gitignore").write_text(".cosmos/\n", encoding="utf-8")
    (root / "README.md").write_text("# fixture\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "fixture")


def _write_jsonl(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(row if isinstance(row, str) else json.dumps(row, sort_keys=True))
            handle.write("\n")


def _ledger(root: Path) -> list[dict]:
    path = root / R.LEDGER_RELATIVE
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class RecordEventTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_every_supported_kind_is_recorded_with_the_public_schema(self) -> None:
        for index, kind in enumerate(R.KINDS):
            record = R.record_event(
                self.root, kind, summary=f"event {index}", task_id="X-159",
                contract_id=f"C-{index}", session_id="s-1", harness="claude-code",
                model="claude-test", details={"index": index},
            )
            self.assertIsNotNone(record, kind)
        rows = _ledger(self.root)
        self.assertEqual([row["kind"] for row in rows], list(R.KINDS))
        for row in rows:
            self.assertEqual(row["schema"], R.SCHEMA)
            self.assertTrue(row["event_id"])
            self.assertTrue(row["at"].endswith("Z"))
            self.assertEqual(set(row), {"schema", "event_id", "at", "kind", "task_id", "contract_id",
                                        "session_id", "harness", "model", "summary", "details"})

    def test_event_ids_are_unique(self) -> None:
        for _ in range(20):
            R.record_event(self.root, "guard.detected", summary="same")
        ids = [row["event_id"] for row in _ledger(self.root)]
        self.assertEqual(len(ids), len(set(ids)))

    def test_unknown_kind_is_refused_without_writing(self) -> None:
        self.assertIsNone(R.record_event(self.root, "not.a.kind", summary="x"))
        self.assertEqual(_ledger(self.root), [])

    def test_home_paths_are_redacted_from_summary_and_details(self) -> None:
        home = str(Path.home())
        record = R.record_event(self.root, "guard.blocked", summary=f"read {home}/secret",
                                details={"path": f"{home}\\project\\file.py", "nested": [home]})
        self.assertNotIn(home, record["summary"])
        self.assertNotIn(home, json.dumps(record["details"]))
        self.assertIn("~", record["summary"])

    def test_a_write_failure_returns_none_and_never_raises(self) -> None:
        blocker = self.root / "blocked-root"
        blocker.write_text("not a directory", encoding="utf-8")
        self.assertIsNone(R.record_event(blocker, "context.bound", summary="x"))

    def test_concurrent_appends_keep_one_valid_line_per_record(self) -> None:
        def write(index: int) -> None:
            R.record_event(self.root, "guard.detected", summary=f"thread {index}",
                           details={"payload": "x" * 200})

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(write, range(60)))
        rows = _ledger(self.root)
        self.assertEqual(len(rows), 60)
        self.assertEqual(len({row["event_id"] for row in rows}), 60)


class IdentityTests(unittest.TestCase):
    ENV_KEYS = ("COSMOS_HARNESS", "COSMOS_MODEL", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT",
                "ANTHROPIC_MODEL", "CLAUDE_MODEL", "OPENCODE_MODEL", "OPENCODE", "OPENCODE_BIN")

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-identity-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()
        self._env = mock.patch.dict(os.environ, {key: "" for key in self.ENV_KEYS})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_payload_wins_over_environment_and_cache(self) -> None:
        R.resolve_identity(self.root, {"session_id": "s", "harness": "cached", "model": "cached-model"})
        with mock.patch.dict(os.environ, {"COSMOS_HARNESS": "env", "COSMOS_MODEL": "env-model"}):
            identity = R.resolve_identity(self.root, {"session_id": "s", "harness": "payload",
                                                      "model": "payload-model"})
        self.assertEqual(identity, {"harness": "payload", "model": "payload-model", "session_id": "s"})

    def test_environment_is_used_when_the_payload_is_silent(self) -> None:
        with mock.patch.dict(os.environ, {"COSMOS_HARNESS": "opencode", "COSMOS_MODEL": "deepseek/x"}):
            identity = R.resolve_identity(self.root, {"session_id": "s"})
        self.assertEqual(identity["harness"], "opencode")
        self.assertEqual(identity["model"], "deepseek/x")

    def test_the_session_cache_is_used_when_payload_and_environment_are_silent(self) -> None:
        R.resolve_identity(self.root, {"session_id": "s", "harness": "claude-code", "model": "m1"})
        identity = R.resolve_identity(self.root, {"session_id": "s"})
        self.assertEqual(identity, {"harness": "claude-code", "model": "m1", "session_id": "s"})

    def test_a_model_name_is_never_fabricated(self) -> None:
        identity = R.resolve_identity(self.root, {"session_id": "s"})
        self.assertIsNone(identity["harness"])
        self.assertIsNone(identity["model"])
        self.assertEqual(_ledger(self.root), [])

    def test_first_sighting_is_not_a_switch(self) -> None:
        R.resolve_identity(self.root, {"session_id": "s", "model": "m1"})
        self.assertEqual([row for row in _ledger(self.root) if row["kind"] == "model.switched"], [])

    def test_a_non_null_model_change_emits_exactly_one_switch(self) -> None:
        R.resolve_identity(self.root, {"session_id": "s", "harness": "claude-code", "model": "m1"})
        R.resolve_identity(self.root, {"session_id": "s", "model": "m2"})
        R.resolve_identity(self.root, {"session_id": "s", "model": "m2"})
        switches = [row for row in _ledger(self.root) if row["kind"] == "model.switched"]
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0]["details"], {"from": "m1", "to": "m2"})
        self.assertEqual(switches[0]["model"], "m2")

    def test_a_harness_change_emits_harness_switched(self) -> None:
        R.resolve_identity(self.root, {"session_id": "s", "harness": "claude-code", "model": "m1"})
        R.resolve_identity(self.root, {"session_id": "s", "harness": "opencode"})
        switches = [row for row in _ledger(self.root) if row["kind"] == "harness.switched"]
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0]["details"], {"from": "claude-code", "to": "opencode"})
        self.assertEqual(switches[0]["model"], "m1")

    def test_an_opencode_model_object_is_normalized_to_provider_slash_model(self) -> None:
        identity = R.resolve_identity(self.root, {
            "session_id": "s",
            "model": {"id": "deepseek-v4", "providerID": "opencode"},
        })
        self.assertEqual(identity["model"], "opencode/deepseek-v4")


class LegacyIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-legacy-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_guard_deny_and_detect_become_blocked_and_detected(self) -> None:
        _write_jsonl(self.root / ".cosmos" / "guard" / "events.jsonl", [
            {"schema": "cosmos.guard-event/1", "at": "2026-12-01T10:00:00Z", "hook_event": "PreToolUse",
             "session_id": "s1", "tool_name": "Edit", "subject": "AGENTS.md", "decision": "deny",
             "findings": [{"rule_id": "G-FS-03", "mode": "block", "detail": "governed"}]},
            {"schema": "cosmos.guard-event/1", "at": "2026-12-01T10:01:00Z", "hook_event": "PostToolUse",
             "session_id": "s1", "tool_name": "Edit", "subject": "docs/x.md", "decision": "detect",
             "findings": [{"rule_id": "G-FS-04", "mode": "detect", "detail": "drift"}]},
            {"schema": "cosmos.guard-event/1", "at": "2026-12-01T10:02:00Z", "hook_event": "install",
             "subject": "settings", "decision": "guard-enabled", "findings": []},
        ])
        loaded = R.load_receipts(self.root)
        self.assertEqual([row["kind"] for row in loaded["receipts"]], ["guard.blocked", "guard.detected"])
        self.assertEqual(loaded["receipts"][0]["details"]["rules"], ["G-FS-03"])
        self.assertEqual(loaded["receipts"][1]["details"]["rules"], ["G-FS-04"])

    def test_trigger_and_session_sources_become_context_bound(self) -> None:
        identity = {"schema": "cosmos.endpoint-identity/1", "harness": "claude-code",
                    "session_id": "s1", "trigger_id": "hook:UserPromptSubmit"}
        _write_jsonl(self.root / ".cosmos" / "triggers" / "per-turn-continuity-binding.jsonl", [
            {"schema": "cosmos.trigger-record/1", "capability": "per-turn-continuity-binding",
             "trigger": "hook:UserPromptSubmit", "event": "UserPromptSubmit", "ts": "2026-12-01T10:00:00Z",
             "result": "anchor-projected", "session_id": "s1", "identity": identity, "head_sha": HEAD},
            {"schema": "cosmos.trigger-record/1", "capability": "per-turn-continuity-binding",
             "trigger": "hook:UserPromptSubmit", "event": "UserPromptSubmit", "ts": "2026-12-01T10:00:01Z",
             "result": "anchor-unavailable", "session_id": "s1", "identity": identity},
        ])
        _write_jsonl(self.root / ".cosmos" / "triggers" / "sessionstart-binding.jsonl", [
            {"schema": "cosmos.trigger-record/1", "capability": "sessionstart-binding",
             "trigger": "hook:SessionStart", "event": "SessionStart", "ts": "2026-12-01T09:00:00Z",
             "result": "binding-projected", "session_id": "s1", "identity": identity, "head_sha": HEAD},
        ])
        _write_jsonl(self.root / ".cosmos" / "sessions" / "session-events.jsonl", [
            {"schema": "cosmos.session-event/1", "event": "session_start", "at": "2026-12-01T08:00:00Z",
             "session_id": "s1", "harness": "claude-code", "head": HEAD},
            {"schema": "cosmos.session-event/1", "event": "session_end", "at": "2026-12-01T11:00:00Z",
             "session_id": "s1", "harness": "claude-code"},
        ])
        loaded = R.load_receipts(self.root)
        bound = [row for row in loaded["receipts"] if row["kind"] == "context.bound"]
        self.assertEqual(len(bound), 3)  # projected prompt + projected session start + session event
        self.assertTrue(all(row["harness"] == "claude-code" for row in bound))

    def test_check_receipts_become_contract_verified(self) -> None:
        checks = self.root / ".cosmos" / "receipts" / "checks"
        checks.mkdir(parents=True)
        (checks / "chk-1.json").write_text(json.dumps({
            "schema": "cosmos.check-receipt/1",
            "completed_at": "2026-12-02T12:00:00+00:00",
            "target": {"commit": HEAD},
            "policy": {"profile": "quick"},
            "checks": [{"id": "unit", "required": True, "verdict": "PASS"}],
        }), encoding="utf-8")
        (checks / "chk-1").write_text("companion output", encoding="utf-8")
        loaded = R.load_receipts(self.root)
        verified = [row for row in loaded["receipts"] if row["kind"] == "contract.verified"]
        self.assertEqual(len(verified), 1)
        self.assertEqual(verified[0]["details"]["verdict"], "PASS")
        self.assertEqual(verified[0]["details"]["profile"], "quick")
        self.assertTrue(verified[0]["contract_id"].startswith("check:quick:"))

    def test_corrupt_lines_are_skipped_and_counted_per_source(self) -> None:
        _write_jsonl(self.root / ".cosmos" / "guard" / "events.jsonl", [
            {"at": "2026-12-01T10:00:00Z", "hook_event": "PreToolUse", "decision": "deny",
             "tool_name": "Edit", "subject": "x", "findings": []},
            "{not json",
            "",
            json.dumps({"decision": "deny", "at": "2026-12-01T10:00:01Z", "hook_event": "PreToolUse",
                        "tool_name": "Edit", "subject": "y", "findings": []}),
        ])
        loaded = R.load_receipts(self.root)
        self.assertEqual(len(loaded["receipts"]), 2)
        self.assertEqual(loaded["skipped"]["total"], 1)
        self.assertEqual(loaded["skipped"]["by_source"][".cosmos/guard/events.jsonl"], 1)

    def test_the_same_event_in_the_ledger_and_a_legacy_store_is_counted_once(self) -> None:
        R.record_event(self.root, "guard.blocked", at="2026-12-01T10:00:00Z",
                       summary=R.summarize_guard("PreToolUse", "Edit", "AGENTS.md"),
                       details={"rules": ["G-FS-03"]})
        _write_jsonl(self.root / ".cosmos" / "guard" / "events.jsonl", [
            {"at": "2026-12-01T10:00:00Z", "hook_event": "PreToolUse", "decision": "deny",
             "tool_name": "Edit", "subject": "AGENTS.md", "findings": [{"rule_id": "G-FS-03"}]},
        ])
        loaded = R.load_receipts(self.root)
        self.assertEqual(len([row for row in loaded["receipts"] if row["kind"] == "guard.blocked"]), 1)

    def test_filters_apply_to_kind_harness_model_and_since(self) -> None:
        R.record_event(self.root, "guard.blocked", at="2026-12-01T10:00:00Z", summary="old",
                       harness="claude-code", model="m1")
        R.record_event(self.root, "context.bound", at="2026-12-03T10:00:00Z", summary="new",
                       harness="opencode", model="m2")
        self.assertEqual(len(R.load_receipts(self.root, kind="guard.blocked")["receipts"]), 1)
        self.assertEqual(len(R.load_receipts(self.root, harness="opencode")["receipts"]), 1)
        self.assertEqual(len(R.load_receipts(self.root, model="m1")["receipts"]), 1)
        self.assertEqual(len(R.load_receipts(self.root, since="24h", now=datetime(2026, 12, 4, tzinfo=timezone.utc))["receipts"]), 1)

    def test_reading_never_creates_the_cosmos_directory(self) -> None:
        empty = self.root / "plain"
        empty.mkdir()
        R.load_receipts(empty)
        self.assertFalse((empty / ".cosmos").exists())


class ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-report-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()
        R.record_event(self.root, "guard.blocked", at="2026-12-01T10:00:00Z",
                       summary="PreToolUse Edit: AGENTS.md", session_id="s1",
                       harness="claude-code", model="m1", details={"rules": ["G-FS-03"]})
        R.record_event(self.root, "guard.blocked", at="2026-12-02T10:00:00Z",
                       summary="PreToolUse Bash: rm", session_id="s2",
                       harness="claude-code", model="m1", details={"rules": ["G-SYS-01"]})
        R.record_event(self.root, "guard.detected", at="2026-12-02T11:00:00Z",
                       summary="PostToolUse drift", harness="opencode", model="m2")
        R.record_event(self.root, "contract.created", at="2026-12-01T09:00:00Z",
                       summary="contract X-159 created", task_id="X-159", contract_id="X-159")
        R.record_event(self.root, "contract.updated", at="2026-12-01T09:05:00Z",
                       summary="contract X-159 updated", task_id="X-159", contract_id="X-159")
        R.record_event(self.root, "contract.verified", at="2026-12-01T09:10:00Z",
                       summary="contract X-159 verify PASS", task_id="X-159", contract_id="X-159",
                       details={"verdict": "PASS"})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_totals_blocked_by_rule_and_recent_blocks(self) -> None:
        report = R.build_report(self.root, limit=1)
        self.assertEqual(report["totals"]["total"], 6)
        self.assertEqual(report["totals"]["guard.blocked"], 2)
        self.assertEqual(report["totals"]["context.bound"], 0)
        self.assertEqual(report["blocked_by_rule"], {"G-FS-03": 1, "G-SYS-01": 1})
        self.assertEqual(len(report["recent_blocks"]), 1)
        self.assertEqual(report["recent_blocks"][0]["at"], "2026-12-02T10:00:00Z")
        self.assertEqual(report["recent_blocks"][0]["rules"], ["G-SYS-01"])

    def test_contracts_are_grouped_with_their_last_verdict(self) -> None:
        report = R.build_report(self.root)
        self.assertEqual(len(report["contracts"]), 1)
        contract = report["contracts"][0]
        self.assertEqual(contract["contract_id"], "X-159")
        self.assertEqual((contract["created"], contract["updated"], contract["verified"]), (1, 1, 1))
        self.assertEqual(contract["last_verdict"], "PASS")

    def test_by_harness_model_marks_missing_identity_as_unattributed(self) -> None:
        R.record_event(self.root, "context.bound", summary="no identity")
        report = R.build_report(self.root)
        rows = {(row["harness"], row["model"]): row["count"] for row in report["by_harness_model"]}
        self.assertEqual(rows[("unattributed", "unattributed")], 4)  # 3 contract receipts + 1 no-identity
        self.assertEqual(rows[("claude-code", "m1")], 2)
        self.assertEqual(rows[("opencode", "m2")], 1)

    def test_the_time_window_and_skipped_counts_are_reported(self) -> None:
        report = R.build_report(self.root)
        self.assertEqual(report["time_window"]["earliest"], "2026-12-01T09:00:00Z")
        self.assertEqual(report["time_window"]["latest"], "2026-12-02T11:00:00Z")
        self.assertEqual(report["skipped"]["total"], 0)

    def test_text_and_markdown_formatters_name_the_data(self) -> None:
        report = R.build_report(self.root)
        text = R.format_report_text(report)
        self.assertIn("Cosmos receipts", text)
        self.assertIn("guard.blocked", text)
        self.assertIn("G-FS-03", text)
        self.assertIn("X-159", text)
        markdown = R.format_report_markdown(report)
        self.assertTrue(markdown.startswith("# Cosmos receipts"))
        self.assertIn("| Kind | Count |", markdown)
        self.assertIn("| Contract | Task |", markdown)

    def test_empty_report_is_still_useful(self) -> None:
        empty = self.root / "empty"
        (empty / ".cosmos").mkdir(parents=True)
        report = R.build_report(empty)
        self.assertEqual(report["totals"]["total"], 0)
        self.assertIn("0 receipts", R.format_report_text(report))


class ReceiptCacheTests(unittest.TestCase):
    """X-163: one parsed index per World, invalidated by any source change."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-cache-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()
        R.record_event(self.root, "guard.blocked", at="2026-12-01T10:00:00Z",
                       summary="first block", details={"rules": ["G-01"]})
        R.clear_receipt_cache()

    def tearDown(self) -> None:
        R.clear_receipt_cache()
        self._tmp.cleanup()

    def test_a_warm_load_reuses_the_parsed_index(self) -> None:
        real_read = R._read_jsonl
        calls = {"count": 0}

        def counted(path: Path):
            calls["count"] += 1
            return real_read(path)

        with mock.patch.object(R, "_read_jsonl", counted):
            first = R.load_receipts(self.root)
            self.assertEqual(calls["count"], 5)  # ledger + four legacy stores
            second = R.load_receipts(self.root)
            self.assertEqual(calls["count"], 5, "a warm load must not re-read the ledger")

        self.assertEqual(first["receipts"], second["receipts"])
        self.assertEqual(first["sources"], second["sources"])
        self.assertEqual(first["skipped"], second["skipped"])

    def test_a_new_event_invalidates_the_cache_immediately(self) -> None:
        R.load_receipts(self.root)
        R.record_event(self.root, "guard.detected", at="2026-12-01T11:00:00Z",
                       summary="second event")
        refreshed = R.load_receipts(self.root)
        self.assertEqual(len(refreshed["receipts"]), 2)
        self.assertEqual(refreshed["receipts"][-1]["summary"], "second event")

    def test_a_new_check_file_invalidates_the_cache(self) -> None:
        R.load_receipts(self.root)
        checks = self.root / ".cosmos" / "receipts" / "checks"
        checks.mkdir(parents=True)
        (checks / "check-1.json").write_text(json.dumps({
            "profile": "unit",
            "commit": "a" * 40,
            "verdict": "PASS",
            "checks": [{"id": "one", "verdict": "PASS"}],
            "completed_at": "2026-12-01T12:00:00Z",
        }), encoding="utf-8")
        refreshed = R.load_receipts(self.root)
        self.assertEqual(len(refreshed["receipts"]), 2)
        self.assertEqual(refreshed["receipts"][-1]["kind"], "contract.verified")

    def test_clear_receipt_cache_forces_a_reparse(self) -> None:
        R.load_receipts(self.root)
        R.clear_receipt_cache()
        real_read = R._read_jsonl
        calls = {"count": 0}

        def counted(path: Path):
            calls["count"] += 1
            return real_read(path)

        with mock.patch.object(R, "_read_jsonl", counted):
            R.load_receipts(self.root)
        self.assertEqual(calls["count"], 5)


class ActivitySeriesTests(unittest.TestCase):
    """X-163: every card and bucket honours the same selected window."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-activity-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()
        R.record_event(self.root, "guard.blocked", at="2026-12-05T11:00:00Z",
                       summary="recent block", harness="claude-code", model="m1",
                       details={"rules": ["G-01"]})
        R.record_event(self.root, "guard.blocked", at="2026-12-04T11:00:00Z",
                       summary="older block", details={"rules": ["G-OLD"]})
        R.record_event(self.root, "contract.verified", at="2026-12-05T10:00:00Z",
                       summary="verify PASS", details={"verdict": "PASS"})
        R.record_event(self.root, "context.bound", at="2026-12-01T10:00:00Z",
                       summary="old bind")
        R.clear_receipt_cache()
        self.now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        R.clear_receipt_cache()
        self._tmp.cleanup()

    def test_24h_window_is_consistent_across_every_card_and_bucket(self) -> None:
        report = R.build_report(self.root, since="24h", now=self.now)
        self.assertEqual(report["totals"]["total"], 2)
        self.assertEqual(report["blocked_by_rule"], {"G-01": 1})
        self.assertEqual([block["rules"] for block in report["recent_blocks"]], [["G-01"]])
        self.assertEqual(len(report["activity_series"]), 14)
        series = report["activity_series"]
        self.assertEqual(sum(bucket["total"] for bucket in series), 2)
        self.assertEqual(sum(bucket["blocked"] for bucket in series), 1)
        self.assertEqual(sum(bucket["verified"] for bucket in series), 1)
        self.assertEqual(sum(bucket["detected"] for bucket in series), 0)
        self.assertEqual(sum(bucket["context_bound"] for bucket in series), 0)
        self.assertEqual(sum(row["count"] for row in report["by_harness_model"]), 2)

    def test_all_time_series_tiles_the_whole_history(self) -> None:
        report = R.build_report(self.root, since="all", now=self.now)
        self.assertEqual(report["totals"]["total"], 4)
        self.assertEqual(len(report["activity_series"]), 14)
        self.assertEqual(sum(bucket["total"] for bucket in report["activity_series"]), 4)
        self.assertEqual(sum(bucket["blocked"] for bucket in report["activity_series"]), 2)
        self.assertEqual(sum(bucket["context_bound"] for bucket in report["activity_series"]), 1)

    def test_empty_window_still_returns_fourteen_buckets(self) -> None:
        empty = self.root / "empty"
        (empty / ".cosmos").mkdir(parents=True)
        report = R.build_report(empty, since="24h", now=self.now)
        self.assertEqual(len(report["activity_series"]), 14)
        self.assertEqual(sum(bucket["total"] for bucket in report["activity_series"]), 0)

    def test_text_report_uses_ascii_dashes(self) -> None:
        report = R.build_report(self.root, since="all", now=self.now)
        R.format_report_text(report).encode("ascii")
        R.format_receipts_text(report and R.load_receipts(self.root)["receipts"]).encode("ascii")


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-cli-")
        self.root = Path(self._tmp.name)
        _make_repo(self.root)
        R.record_event(self.root, "guard.blocked", at="2026-12-01T10:00:00Z",
                       summary="PreToolUse Edit: AGENTS.md", harness="claude-code", model="m1",
                       details={"rules": ["G-FS-03"]})
        R.record_event(self.root, "context.bound", at="2026-12-02T10:00:00Z",
                       summary="UserPromptSubmit context bound", harness="opencode", model="m2")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        from tools import cosmos
        old = __import__("sys").argv
        __import__("sys").argv = ["cosmos", *argv]
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = cosmos.main()
        finally:
            __import__("sys").argv = old
        return code, out.getvalue(), err.getvalue()

    def test_report_text_json_and_markdown(self) -> None:
        code, out, err = self._run(["report", str(self.root)])
        self.assertEqual(code, 0, err)
        self.assertIn("Cosmos receipts", out)
        self.assertIn("guard.blocked", out)

        code, out, err = self._run(["report", str(self.root), "--json"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["schema"], "cosmos.receipt-report/1")
        self.assertEqual(payload["totals"]["total"], 2)

        code, out, err = self._run(["report", str(self.root), "--markdown"])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("# Cosmos receipts"))

    def test_report_filters_and_limit(self) -> None:
        code, out, err = self._run(["report", str(self.root), "--harness", "opencode", "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["totals"]["total"], 1)

        code, out, err = self._run(["report", str(self.root), "--model", "m1", "--since", "all", "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["totals"]["total"], 1)

    def test_receipts_filters_by_kind_and_limit(self) -> None:
        code, out, err = self._run(["receipts", str(self.root), "--kind", "guard.blocked", "--limit", "1", "--json"])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(len(payload["receipts"]), 1)
        self.assertEqual(payload["receipts"][0]["kind"], "guard.blocked")
        self.assertEqual(payload["schema"], "cosmos.receipts/1")

        code, out, err = self._run(["receipts", str(self.root)])
        self.assertEqual(code, 0, err)
        self.assertIn("guard.blocked", out)
        self.assertIn("context.bound", out)

    def test_invalid_since_is_a_clean_exit_2(self) -> None:
        code, out, err = self._run(["report", str(self.root), "--since", "invalid-date"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("since must be an ISO", err)

    def test_delta_specific_flags_still_route_to_delta(self) -> None:
        from tools import cosmos
        with mock.patch.object(cosmos, "cmd_delta", return_value=7) as delta:
            code, out, err = self._run(["report", str(self.root), "--task-ref", "x", "--json"])
        self.assertEqual(code, 7)
        self.assertTrue(delta.called)


class ProducerWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-producers-")
        self.root = Path(self._tmp.name)
        _make_repo(self.root)
        (self.root / ".cosmos").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_packet_create_update_and_verify_emit_contract_receipts(self) -> None:
        from tools import cosmos_packet as packet
        head = _git(self.root, "rev-parse", "HEAD").stdout.strip()
        packet.create_contract(self.root, task_id="X-1", mode="scout", base_sha=head)
        packet.create_contract(self.root, task_id="X-1", mode="scout", base_sha=head)
        report = packet.verify_contract(self.root, self.root / ".cosmos" / "contracts" / "X-1.json")
        self.assertEqual(report["verdict"], "PASS", report["unverified_deviations"])
        rows = _ledger(self.root)
        kinds = [row["kind"] for row in rows]
        self.assertEqual(kinds.count("contract.created"), 1)
        self.assertEqual(kinds.count("contract.updated"), 1)
        self.assertEqual(kinds.count("contract.verified"), 1)
        verified = [row for row in rows if row["kind"] == "contract.verified"][0]
        self.assertEqual(verified["task_id"], "X-1")
        self.assertEqual(verified["contract_id"], "X-1")
        self.assertEqual(verified["details"]["verdict"], "PASS")

    def test_verify_contract_ignores_cosmos_ledger_without_a_gitignore(self) -> None:
        from tools import cosmos_packet as packet
        with tempfile.TemporaryDirectory(prefix="cosmos-receipts-no-ignore-") as tmp:
            root = Path(tmp)
            _make_repo(root, ignore_cosmos=False)
            head = _git(root, "rev-parse", "HEAD").stdout.strip()
            with mock.patch.dict(os.environ, {"COSMOS_HARNESS": "test-harness",
                                              "COSMOS_MODEL": "test-model"}):
                packet.create_contract(root, task_id="X-2", mode="scout", base_sha=head)
            self.assertTrue((root / ".cosmos" / "ledger" / "events.jsonl").is_file())
            self.assertTrue((root / ".cosmos" / "ledger" / "session-state.json").is_file())
            report = packet.verify_contract(root, root / ".cosmos" / "contracts" / "X-2.json")
            self.assertEqual(report["verdict"], "PASS", report["unverified_deviations"])
            self.assertEqual(report["unauthorized_files"], [])

    def test_guard_deny_emits_a_blocked_receipt_with_the_rule_and_identity(self) -> None:
        from tools import cosmos_guard as guard
        (self.root / "governance" / "policy").mkdir(parents=True)
        policy_src = REPO_ROOT / guard.POLICY_RELATIVE
        (self.root / guard.POLICY_RELATIVE).write_bytes(policy_src.read_bytes())
        (self.root / "AGENTS.md").write_text("# governed\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"COSMOS_HARNESS": "claude-code", "COSMOS_MODEL": "claude-test"}):
            decision = guard.pre_tool_decision({
                "hook_event_name": "PreToolUse", "session_id": "s-guard", "cwd": str(self.root),
                "tool_name": "Edit", "tool_input": {"file_path": str(self.root / "AGENTS.md")},
            })
        self.assertIsNotNone(decision)
        blocked = [row for row in _ledger(self.root) if row["kind"] == "guard.blocked"]
        self.assertEqual(len(blocked), 1)
        self.assertIn("G-FS-03", blocked[0]["details"]["rules"])
        self.assertEqual(blocked[0]["harness"], "claude-code")
        self.assertEqual(blocked[0]["model"], "claude-test")
        self.assertEqual(blocked[0]["session_id"], "s-guard")

    def test_session_start_post_model_switch_then_user_prompt_submit_uses_the_cached_model(self) -> None:
        from tools import cosmos_session_start as session
        with mock.patch.object(session, "_git", return_value=subprocess.CompletedProcess([], 0, HEAD + "\n", "")), \
             mock.patch.object(session, "continuity_anchor", return_value=("anchor", {"head": HEAD})), \
             mock.patch.object(session, "_read_last_continuity", return_value={}), \
             mock.patch.object(session, "_write_last_continuity"):
            session.handle_continuity_hook(self.root, json.dumps({
                "session_id": "s-claude", "cwd": str(self.root),
                "hook_event_name": "PostModelSwitch", "model": "claude-opus-4",
            }))
            session.handle_continuity_hook(self.root, json.dumps({
                "session_id": "s-claude", "cwd": str(self.root),
                "hook_event_name": "UserPromptSubmit",
            }))
        rows = _ledger(self.root)
        switched = [row for row in rows if row["kind"] == "model.switched"]
        bound = [row for row in rows if row["kind"] == "context.bound"]
        self.assertEqual(len(switched), 1)
        self.assertEqual(switched[0]["model"], "claude-opus-4")
        self.assertEqual(len(bound), 1)
        self.assertEqual(bound[0]["harness"], "claude-code")
        self.assertEqual(bound[0]["model"], "claude-opus-4")

    def test_session_start_hook_emits_context_bound_with_the_real_harness_and_model(self) -> None:
        from tools import cosmos_session_start as session
        facts = {"world": {"head": HEAD, "environment": "cosmos:environment:developer:t", "stale": False},
                 "task": {"objective": "T"}, "sessions": {"error": "not needed"},
                 "enforcement": {"governed": True}}
        with mock.patch.object(session, "collect", return_value=facts), \
             mock.patch.object(session, "render", return_value="context"), \
             mock.patch.object(session, "envelope_work_unit", return_value=None), \
             mock.patch.object(session, "record_event"):
            session.handle_hook(self.root, json.dumps({
                "session_id": "s-start", "model": "claude-sonnet-4", "cwd": str(self.root),
            }), refresh=False)
        bound = [row for row in _ledger(self.root) if row["kind"] == "context.bound"]
        self.assertEqual(len(bound), 1)
        self.assertEqual(bound[0]["harness"], "claude-code")
        self.assertEqual(bound[0]["model"], "claude-sonnet-4")
        self.assertEqual(bound[0]["session_id"], "s-start")

    def test_record_last_bind_emits_context_bound(self) -> None:
        from tools import cosmos_bind_record as observe
        payload = {"status": "success", "items": [], "head": HEAD, "world": {"id": "w"},
                   "excluded": {"count": 0, "reasons": {}}, "index": {}, "timings": {}, "text": "bundle"}
        self.assertTrue(observe.record_last_bind(self.root, "implement X-159", [], payload,
                                                 harness="claude-code"))
        bound = [row for row in _ledger(self.root) if row["kind"] == "context.bound"]
        self.assertEqual(len(bound), 1)
        self.assertIn("implement X-159", bound[0]["summary"])
        self.assertEqual(bound[0]["harness"], "claude-code")

    def test_opencode_plugin_forwards_the_model_and_the_harness(self) -> None:
        body = (REPO_ROOT / "tools" / "cosmos_opencode_push.js").read_text(encoding="utf-8")
        self.assertIn('harness: "opencode"', body)
        self.assertIn("function modelName", body)
        self.assertIn("model: modelName(", body)

    def test_mcp_bind_calls_record_last_bind(self) -> None:
        body = (REPO_ROOT / "tools" / "cosmos_mcp_server.py").read_text(encoding="utf-8")
        self.assertIn("record_last_bind(project_root, task, terms, result", body)


class ScrubTests(unittest.TestCase):
    """X-160: no secret, e-mail or operator path survives into telemetry output."""

    def test_named_secrets_keep_the_variable_and_lose_the_value(self) -> None:
        text = R.redact(
            "GITHUB_TOKEN=ghp_1234567890abcdefghijklmnop API_KEY=plain-value "
            "SECRET='two words' PASSWORD=hunter2 PASSWD=x AUTH=bearer-value"
        )
        self.assertIn("GITHUB_TOKEN=[REDACTED]", text)
        self.assertIn("API_KEY=[REDACTED]", text)
        self.assertIn("SECRET=[REDACTED]", text)
        self.assertIn("PASSWORD=[REDACTED]", text)
        self.assertIn("PASSWD=[REDACTED]", text)
        self.assertIn("AUTH=[REDACTED]", text)
        for raw in ("ghp_1234567890abcdefghijklmnop", "plain-value", "two words", "hunter2", "bearer-value"):
            self.assertNotIn(raw, text)

    def test_json_style_secrets_are_redacted(self) -> None:
        text = R.redact('{"api_key": "abc123", "client_secret": "shh"}')
        self.assertNotIn("abc123", text)
        self.assertNotIn("shh", text)
        self.assertIn("api_key=[REDACTED]", text)
        self.assertIn("client_secret=[REDACTED]", text)

    def test_token_shapes_are_redacted(self) -> None:
        text = R.redact(
            "Bearer abc.def-123 ghp_abcdefghijklmnopqrstuvwx "
            "sk-live-abcdefgh1234 AKIAABCDEFGHIJKLMNOP "
            "xoxb-1234567890-abcdef github_pat_abcdefghijklmnopqrstuvwx"
        )
        self.assertIn("Bearer [REDACTED]", text)
        for raw in ("abc.def-123", "ghp_abcdefghijklmnopqrstuvwx", "sk-live-abcdefgh1234",
                    "AKIAABCDEFGHIJKLMNOP", "xoxb-1234567890-abcdef",
                    "github_pat_abcdefghijklmnopqrstuvwx"):
            self.assertNotIn(raw, text)

    def test_e_mail_addresses_are_redacted(self) -> None:
        self.assertEqual(R.redact("mail alice@example.com now"), "mail [REDACTED_EMAIL] now")

    def test_home_paths_of_every_shape_become_tilde(self) -> None:
        cases = {
            r"C:\Users\alice\project": r"~\project",
            r"c:\users\alice\project": r"~\project",
            "C:/Users/alice/project": "~/project",
            "/c/Users/alice/project": "~/project",
            "/C/Users/alice/project": "~/project",
            "/Users/alice/project": "~/project",
            "/home/alice/project": "~/project",
        }
        for raw, expected in cases.items():
            self.assertEqual(R.redact(raw), expected)
            self.assertNotIn("alice", R.redact(raw))

    def test_compact_collapses_whitespace_and_caps_a_preview(self) -> None:
        self.assertEqual(R.compact("a\n\tb   c"), "a b c")
        preview = R.compact("x" * 300)
        self.assertLessEqual(len(preview), 120)
        self.assertTrue(preview.endswith("…"))


class ScrubbedReportTests(unittest.TestCase):
    """X-160: the CLI report and receipts scrub legacy stores at read time."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-scrub-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos" / "guard").mkdir(parents=True)
        reason = (
            "command references credential material C:\\Users\\alice\\project\\.env\n"
            "and GITHUB_TOKEN=ghp_1234567890abcdefghijklmnop"
        )
        raw = {
            "at": "2026-12-03T10:00:00Z",
            "decision": "deny",
            "findings": [{"rule_id": "G-CRED-01", "mode": "block", "reason": reason,
                          "evidence": {"target": "C:\\Users\\alice\\project\\.env"}}],
            "hook_event": "PreToolUse",
            "session_id": None,
            "subject": "curl -H 'Authorization: Bearer sk-live-abcdefgh12345678' https://alice@example.com/x",
            "tool_name": "Bash",
        }
        _write_jsonl(self.root / ".cosmos" / "guard" / "events.jsonl", [raw])

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_recent_blocks_lead_with_the_reason_then_a_one_line_preview(self) -> None:
        report = R.build_report(self.root)
        block = report["recent_blocks"][0]
        self.assertIn("credential material", block["reason"])
        self.assertNotIn("\n", block["reason"])
        self.assertNotIn("\n", block["summary"])
        self.assertLessEqual(len(block["summary"]), 120)
        self.assertNotIn("alice", block["reason"] + block["summary"])
        self.assertIn("GITHUB_TOKEN=[REDACTED]", block["reason"])
        self.assertIn("Bearer [REDACTED]", block["summary"])

        text = R.format_report_text(report)
        line = next(line for line in text.splitlines() if "credential material" in line)
        self.assertLess(line.index("credential material"), line.index("PreToolUse Bash"))
        self.assertNotIn("alice", line)
        self.assertNotIn("ghp_", line)

    def test_every_report_format_and_receipts_are_scrubbed(self) -> None:
        report = R.build_report(self.root)
        text = R.format_report_text(report)
        markdown = R.format_report_markdown(report)
        payload = json.dumps(report)
        loaded = R.load_receipts(self.root)
        receipts_text = R.format_receipts_text(list(reversed(loaded["receipts"])))
        receipts_json = json.dumps(loaded)
        for rendered in (text, markdown, payload, receipts_text, receipts_json):
            self.assertNotIn("alice", rendered)
            self.assertNotIn("ghp_", rendered)
            self.assertNotIn("sk-live", rendered)
            self.assertNotIn("C:\\\\Users", rendered)
            self.assertNotIn("C:/Users", rendered)

    def test_a_long_command_preview_is_capped_at_120_characters(self) -> None:
        command = "echo " + "a" * 400
        _write_jsonl(self.root / ".cosmos" / "guard" / "events.jsonl", [{
            "at": "2026-12-04T10:00:00Z", "decision": "deny", "findings": [
                {"rule_id": "G-SYS-01", "mode": "block", "reason": "blocked command"}],
            "hook_event": "PreToolUse", "subject": command, "tool_name": "Bash",
        }])
        report = R.build_report(self.root)
        block = report["recent_blocks"][0]
        self.assertLessEqual(len(block["summary"]), 120)
        self.assertTrue(block["summary"].endswith("…"))
        self.assertNotIn("\n", block["summary"])


class BoundedContractsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-contracts-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()
        for index in range(20):
            R.record_event(self.root, "contract.created", at=f"2026-11-{index + 1:02d}T09:00:00Z",
                           summary=f"contract X-{index + 1:02d} created", task_id=f"T-{index + 1:02d}",
                           contract_id=f"X-{index + 1:02d}")
        for index in range(5):
            R.record_event(self.root, "contract.verified", at=f"2026-12-04T0{index}:00:00Z",
                           summary=f"check run {index}", contract_id=f"check:profile:{index}",
                           details={"verdict": "PASS"})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_contracts_are_bounded_with_real_task_contracts_first(self) -> None:
        report = R.build_report(self.root, limit=10)
        self.assertEqual(report["contracts_total"], 25)
        self.assertEqual(report["contracts_omitted"], 15)
        self.assertEqual(len(report["contracts"]), 10)
        self.assertTrue(all(row["contract_id"].startswith("X-") for row in report["contracts"]))

        text = R.format_report_text(report)
        self.assertIn("... and 15 more (use --limit to expand)", text)
        markdown = R.format_report_markdown(report)
        self.assertIn("... and 15 more (use --limit to expand)", markdown)
        self.assertEqual(text.count("  task="), 10)

    def test_a_large_limit_shows_every_contract_without_a_note(self) -> None:
        report = R.build_report(self.root, limit=50)
        self.assertEqual(report["contracts_total"], 25)
        self.assertEqual(report["contracts_omitted"], 0)
        self.assertEqual(len(report["contracts"]), 25)
        self.assertNotIn("use --limit to expand", R.format_report_text(report))


class ModelStatsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-receipts-models-")
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()
        R.record_event(self.root, "guard.blocked", at="2026-12-01T10:00:00Z",
                       summary="blocked one", harness="claude-code", model="claude-opus-4",
                       details={"rules": ["G-FS-03"]})
        R.record_event(self.root, "guard.blocked", at="2026-12-01T11:00:00Z",
                       summary="blocked two", harness="claude-code", model="claude-opus-4",
                       details={"rules": ["G-FS-03", "G-SYS-01"]})
        R.record_event(self.root, "guard.detected", at="2026-12-01T12:00:00Z",
                       summary="detected", harness="claude-code", model="claude-opus-4",
                       details={"rules": ["G-SYS-01"]})
        R.record_event(self.root, "context.bound", at="2026-12-01T13:00:00Z",
                       summary="bound", harness="claude-code", model="claude-opus-4")
        R.record_event(self.root, "contract.verified", at="2026-12-01T14:00:00Z",
                       summary="verify PASS", harness="claude-code", model="claude-opus-4",
                       contract_id="X-1", details={"verdict": "PASS"})
        R.record_event(self.root, "contract.verified", at="2026-12-01T15:00:00Z",
                       summary="verify FAIL", harness="claude-code", model="claude-opus-4",
                       contract_id="X-1", details={"verdict": "FAIL"})
        R.record_event(self.root, "guard.blocked", at="2026-12-01T16:00:00Z",
                       summary="unattributed block", details={"rules": ["G-SYS-01"]})
        R.record_event(self.root, "context.bound", at="2026-12-01T17:00:00Z",
                       summary="harness only", harness="opencode")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rows_carry_the_full_model_scorecard(self) -> None:
        stats = R.build_model_stats(self.root)
        self.assertEqual(stats["schema"], "cosmos.model-stats/1")
        rows = {(row["harness"], row["model"]): row for row in stats["rows"]}
        claude = rows[("claude-code", "claude-opus-4")]
        self.assertEqual(claude["events"], 6)
        self.assertEqual(claude["context_binds"], 1)
        self.assertEqual(claude["guard_detected"], 1)
        self.assertEqual(claude["guard_blocked"], 2)
        self.assertAlmostEqual(claude["block_rate"], 0.6667)
        self.assertEqual(claude["verifications_passed"], 1)
        self.assertEqual(claude["verifications_failed"], 1)
        self.assertAlmostEqual(claude["verification_pass_rate"], 0.5)
        self.assertEqual(claude["top_blocked_rules"],
                         [{"rule": "G-FS-03", "count": 2}, {"rule": "G-SYS-01", "count": 1}])
        self.assertEqual(rows[("unattributed", "unattributed")]["guard_blocked"], 1)
        self.assertEqual(rows[("opencode", "unattributed")]["context_binds"], 1)
        self.assertEqual(stats["coverage_note"],
                         "attributed 87.5% of 8 receipts; 12.5% pre-attribution (unattributed)")

    def test_unattributed_rows_can_be_dropped_without_changing_coverage(self) -> None:
        stats = R.build_model_stats(self.root, include_unattributed=False)
        identities = {(row["harness"], row["model"]) for row in stats["rows"]}
        self.assertNotIn(("unattributed", "unattributed"), identities)
        self.assertIn(("opencode", "unattributed"), identities)
        self.assertIn("87.5%", stats["coverage_note"])

    def test_top_blocked_rules_are_capped_at_five(self) -> None:
        for index in range(6):
            R.record_event(self.root, "guard.blocked", at=f"2026-12-02T0{index}:00:00Z",
                           summary=f"many {index}", harness="many", model="m",
                           details={"rules": [f"R-{index + 1}"]})
        stats = R.build_model_stats(self.root)
        row = next(row for row in stats["rows"] if row["harness"] == "many")
        self.assertEqual(len(row["top_blocked_rules"]), 5)
        self.assertEqual([rule["rule"] for rule in row["top_blocked_rules"]],
                         ["R-1", "R-2", "R-3", "R-4", "R-5"])


if __name__ == "__main__":
    unittest.main()
