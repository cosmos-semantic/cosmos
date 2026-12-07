"""X-160: the four read-only telemetry tools on the default MCP surface.

``cosmos_report``, ``cosmos_receipts``, ``cosmos_guard_events`` and
``cosmos_model_stats`` let any MCP harness ask what Cosmos did without a shell.
These tests pin the default listing, the scrubbed payloads, the bounded limits,
and the read-only guarantee: a call writes no file.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_receipts as R
from tools import cosmos_mcp_server as server

TELEMETRY_TOOLS = (
    "cosmos_report",
    "cosmos_receipts",
    "cosmos_guard_events",
    "cosmos_model_stats",
)

SECRET = "ghp_1234567890abcdefghijklmnop"
EMAIL = "alice@example.com"
HOME_PATH = r"C:\Users\alice\project\.env"
REASON = (
    "command references credential material " + HOME_PATH
    + "\nand the token GITHUB_TOKEN=" + SECRET
)


def _snapshot(root: Path) -> dict[str, str]:
    """Every file under the project, by path and content hash."""
    rows: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rows[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows


def _legacy_guard_event() -> dict:
    return {
        "at": "2026-12-03T10:00:00Z",
        "decision": "deny",
        "error": None,
        "findings": [{
            "evidence": {"target": HOME_PATH},
            "mode": "block",
            "reason": REASON,
            "rule_id": "G-CRED-01",
        }],
        "guard_version": "1.0.2",
        "hook_event": "PreToolUse",
        "policy_digest": "sha256:" + "a" * 64,
        "policy_problems": [],
        "schema": "cosmos.guard-event/1",
        "session_id": None,
        "subject": "curl -H 'Authorization: Bearer sk-live-abcdefgh12345678' https://" + EMAIL + "/x",
        "tool_name": "Bash",
    }


class McpTelemetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-mcp-telemetry-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos").mkdir()
        self._write_fixture()
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        os.environ.pop("COSMOS_MCP_GOVERNANCE", None)

    def _write_fixture(self) -> None:
        R.record_event(
            self.root, "guard.blocked", at="2026-12-02T10:00:00Z",
            summary="PreToolUse Bash: curl with " + SECRET,
            harness="claude-code", model="claude-opus-4",
            details={"rules": ["G-CRED-01"], "findings": [{"reason": REASON, "rule_id": "G-CRED-01"}]},
        )
        R.record_event(
            self.root, "guard.detected", at="2026-12-02T11:00:00Z",
            summary="PostToolUse drift", harness="claude-code", model="claude-opus-4",
            details={"rules": ["G-SYS-01"]},
        )
        R.record_event(
            self.root, "guard.blocked", at="2026-12-02T12:00:00Z",
            summary="PreToolUse Edit: AGENTS.md",
            details={"rules": ["G-FS-03"]},
        )
        R.record_event(
            self.root, "context.bound", at="2026-12-02T13:00:00Z",
            summary="UserPromptSubmit context bound", harness="opencode",
        )
        R.record_event(
            self.root, "contract.verified", at="2026-12-02T14:00:00Z",
            summary="verify PASS", harness="claude-code", model="claude-opus-4",
            contract_id="X-01", details={"verdict": "PASS"},
        )
        # A raw legacy store: it predates the scrubber, so output must scrub it.
        path = self.root / ".cosmos" / "guard" / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_legacy_guard_event()) + "\n", encoding="utf-8")
        for index in range(60):
            R.record_event(
                self.root, "context.bound", at=f"2026-12-01T{index // 60:02d}:{index % 60:02d}:00Z",
                summary=f"bound {index}", harness="opencode",
            )
        for index in range(20):
            R.record_event(
                self.root, "contract.created", at=f"2026-11-{index + 1:02d}T09:00:00Z",
                summary=f"contract X-{index + 1:02d} created", task_id=f"T-{index + 1:02d}",
                contract_id=f"X-{index + 1:02d}",
            )
        for index in range(5):
            R.record_event(
                self.root, "contract.verified", at=f"2026-12-04T0{index}:00:00Z",
                summary=f"check run {index}", contract_id=f"check:profile:{index}",
                details={"verdict": "PASS"},
            )

    def _call(self, name: str, arguments: dict) -> dict:
        response = server.handle_request({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        self.assertFalse(response["result"]["isError"], response["result"])
        return json.loads(response["result"]["content"][0]["text"])

    def test_all_four_tools_are_on_the_default_surface(self) -> None:
        tools = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        names = {tool["name"] for tool in tools}
        for name in TELEMETRY_TOOLS:
            self.assertIn(name, names)
        self.assertEqual(names, set(server.CORE_TOOL_NAMES))

    def test_report_is_scrubbed_bounded_and_lists_real_contracts_first(self) -> None:
        report = self._call("cosmos_report", {"project_root": str(self.root), "since": "all", "limit": 10})
        self.assertEqual(report["schema"], "cosmos.receipt-report/1")
        self.assertEqual(report["contracts_total"], 25)
        self.assertEqual(report["contracts_omitted"], 15)
        self.assertEqual(len(report["contracts"]), 10)
        self.assertTrue(all(row["contract_id"].startswith("X-") for row in report["contracts"]))
        self.assertNotIn(SECRET, json.dumps(report))
        self.assertNotIn("alice", json.dumps(report))
        self.assertNotIn("C:\\\\Users", json.dumps(report))

    def test_receipts_are_scrubbed_and_the_limit_is_capped_at_50(self) -> None:
        payload = self._call("cosmos_receipts", {
            "project_root": str(self.root), "kind": "context.bound", "since": "all", "limit": 500,
        })
        self.assertEqual(payload["schema"], "cosmos.receipts/1")
        self.assertLessEqual(len(payload["receipts"]), 50)
        self.assertEqual(payload["returned"], len(payload["receipts"]))
        self.assertGreaterEqual(payload["total"], 60)
        self.assertTrue(payload["truncated"])

        blocked = self._call("cosmos_receipts", {
            "project_root": str(self.root), "kind": "guard.blocked", "limit": 50,
        })
        text = json.dumps(blocked)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(EMAIL, text)
        self.assertNotIn("alice", text)

    def test_guard_events_lead_with_the_scrubbed_human_reason(self) -> None:
        payload = self._call("cosmos_guard_events", {
            "project_root": str(self.root), "decision": "blocked", "limit": 20,
        })
        self.assertEqual(payload["schema"], "cosmos.guard-events/1")
        self.assertTrue(payload["events"])
        for event in payload["events"]:
            self.assertEqual(event["decision"], "blocked")
            self.assertNotIn("\n", event["reason"] or "")
            self.assertLessEqual(len(event["preview"]), 120)
        text = json.dumps(payload)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(EMAIL, text)
        self.assertNotIn("alice", text)
        self.assertNotIn("C:\\\\Users", text)

        filtered = self._call("cosmos_guard_events", {
            "project_root": str(self.root), "decision": "all", "rule_id": "G-CRED-01", "limit": 20,
        })
        self.assertTrue(filtered["events"])
        self.assertTrue(all("G-CRED-01" in event["rules"] for event in filtered["events"]))

    def test_model_stats_are_scrubbed_and_can_drop_unattributed(self) -> None:
        payload = self._call("cosmos_model_stats", {"project_root": str(self.root), "since": "all"})
        self.assertEqual(payload["schema"], "cosmos.model-stats/1")
        self.assertTrue(payload["rows"])
        self.assertIn("attributed", payload["coverage_note"])
        self.assertNotIn(SECRET, json.dumps(payload))
        self.assertNotIn("alice", json.dumps(payload))

        without = self._call("cosmos_model_stats", {
            "project_root": str(self.root), "since": "all", "include_unattributed": False,
        })
        self.assertNotIn(("unattributed", "unattributed"),
                         {(row["harness"], row["model"]) for row in without["rows"]})

    def test_every_telemetry_call_is_read_only(self) -> None:
        before = _snapshot(self.root)
        self._call("cosmos_report", {"project_root": str(self.root), "limit": 10})
        self._call("cosmos_receipts", {"project_root": str(self.root), "limit": 10})
        self._call("cosmos_guard_events", {"project_root": str(self.root), "limit": 10})
        self._call("cosmos_model_stats", {"project_root": str(self.root)})
        self.assertEqual(_snapshot(self.root), before)

    def test_a_missing_project_root_is_a_clean_tool_error(self) -> None:
        response = server.handle_request({
            "jsonrpc": "2.0", "id": 8, "method": "tools/call",
            "params": {"name": "cosmos_report",
                       "arguments": {"project_root": str(self.root / "does-not-exist")}},
        })
        self.assertTrue(response["result"]["isError"])
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertIn("project_root", payload["error"])


if __name__ == "__main__":
    unittest.main()
