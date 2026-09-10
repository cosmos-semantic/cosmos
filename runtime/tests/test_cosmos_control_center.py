"""PV-C3 + PV-F1: Control Center tests (live read-only governance surface).

AC-039 / CD-002 verification: all panels consume durable records via GET
routes only; the server implements no mutation endpoints (POST -> 501) and
every source stays byte-identical across requests. PV-F1 adds: the query
endpoint (filters + grouping), session derivation, the graph audit surface,
and the SSE live stream delivering appended events in real time.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tools import cosmos_studio_app
from tools.cosmos_control_center import run_control_center
from tools.cosmos_delta import DELTA_REPORT_SCHEMA


class TestCosmosControlCenter(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        (cls.root / ".cosmos" / "studio").mkdir(parents=True)
        # Fixture roots are minimal git repos (cosmos project-root contract).
        subprocess.run(["git", "init", "-q", str(cls.root)],
                       capture_output=True, text=True)
        cls._log_path = cls.root / ".cosmos" / "studio" / "effect-log.jsonl"
        cls._graph_path = cls.root / ".cosmos" / "graph.json"
        old_env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(cls._log_path)
        try:
            cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
            from tools.cosmos_studio_app import _now_iso
            appender = cosmos_studio_app._append_effect_event
            appender("submitted", "fx:1",
                     {"action": "terminal.exec", "command": "x"},
                     _now_iso(), "cosmos:actor:A")
            appender("approved", "fx:1",
                     {"action": "terminal.exec", "command": "x"},
                     _now_iso(), "cosmos:user")
            appender("completed", "fx:1",
                     {"action": "terminal.exec", "command": "x"},
                     _now_iso(), "cosmos:studio")
            appender("denied", "fx:2",
                     {"action": "workspace.patch", "path": "p"},
                     _now_iso(), "cosmos:user")
        finally:
            if old_env is None:
                os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
            else:
                os.environ["COSMOS_STUDIO_EFFECT_LOG"] = old_env
            cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        cls._graph_path.write_text(json.dumps({
            "nodes": [
                {"schema": "cosmos.knowledge/1", "lifecycle_state": "active",
                 "display_name": "k1", "statement": "s"},
                {"schema": "cosmos.knowledge/1", "lifecycle_state": "stale",
                 "display_name": "k2", "statement": "s"},
            ],
        }), encoding="utf-8")
        # port=0: OS-assigned ephemeral port — tests never fight a live
        # Control Center the operator may be running.
        cls.server = run_control_center(
            port=0,
            project_root=cls.root,
            effect_log_path=cls._log_path,
            graph_path=cls._graph_path,
        )
        cls._base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls._tmp.cleanup()

    def _get(self, path: str) -> tuple[int, Any]:
        req = urllib.request.Request(f"{self._base}{path}")
        try:
            with urllib.request.urlopen(req) as res:
                body = res.read().decode("utf-8")
                status = res.status
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8")
            status = e.code
        try:
            return status, json.loads(body)
        except json.JSONDecodeError:
            return status, body

    def _post(self, path: str, payload: dict) -> int:
        req = urllib.request.Request(
            f"{self._base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req) as res:
                return res.status
        except urllib.error.HTTPError as e:
            return e.status

    def test_dashboard_shell_serves_with_disclosure(self) -> None:
        """V4/V5: the shell serves CSP-protected external assets and honest
        read-only disclosure; quarantine content renders client-side from
        the Delta API, not in the static HTML."""
        status, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("Control Center", html)
        self.assertIn("Read-only projection", html)
        self.assertIn("Your World persists", html)
        self.assertIn('href="/assets/control-center/styles.css"', html)
        self.assertIn('src="/assets/control-center/app.js"', html)
        for view in ("overview", "activity", "observatory", "knowledge",
                     "evidence"):
            self.assertIn(f'data-view="{view}"', html)
        self.assertNotIn("rogue effects denied", html)  # client-rendered
        status, delta = self._get("/api/delta")
        self.assertEqual(delta["attribution"]["effects_denied"]["count"], 1)

    def test_hypothesis_briefing_endpoint(self) -> None:
        """T3.2: the cold-start briefing is served via the Control Center."""
        # Record a rejected approach via the durable log.
        old_env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(self._log_path)
        try:
            cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
            from tools.cosmos_studio_app import _now_iso
            from tools.cosmos_hypothesis import record_rejected_approach
            record_rejected_approach(
                hypothesis="Use OAuth implicit flow for the CLI",
                failure_reason="Provider does not expose implicit-flow "
                               "redirect URIs for native clients",
                task_ref="cosmos:task:auth",
                evidence_refs=["test run #238"],
                log_path=self._log_path)
        finally:
            cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        status, payload = self._get(
            "/api/hypothesis/briefing?task_ref=cosmos:task:auth")
        self.assertEqual(status, 200)
        self.assertIn("Rejected approaches on record (1)", payload["briefing"])
        self.assertIn("OAuth implicit flow", payload["briefing"])
        self.assertIn("do not re-run without new evidence", payload["briefing"])

    def test_status_endpoint_reports_source_awareness(self) -> None:
        """V4: distinct source states, honest coverage and integrity."""
        status, status_payload = self._get("/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(status_payload["schema"],
                         "cosmos.control-center-status/1")
        self.assertTrue(status_payload["read_only"])
        sources = {s["id"]: s for s in status_payload["sources"]}
        self.assertEqual(sources["effect_log"]["status"], "ready")
        self.assertEqual(sources["runtime"]["status"], "not_connected")
        self.assertFalse(status_payload["coverage"]["complete"])
        self.assertEqual(status_payload["integrity"]["status"],
                         "not_verified")
        self.assertEqual(status_payload["disclosure"]["policy"],
                         "cosmos.local-visibility/1")

    def test_delta_api_reconciles_with_sources(self) -> None:
        status, report = self._get("/api/delta")
        self.assertEqual(status, 200)
        self.assertEqual(report["schema"], DELTA_REPORT_SCHEMA)
        a = report["attribution"]
        self.assertEqual(a["effects_submitted"]["count"], 1)
        self.assertEqual(a["effects_denied"]["count"], 1)
        self.assertEqual(a["effects_executed"]["count"], 1)
        self.assertEqual(a["stale_knowledge_records"]["count"], 1)
        self.assertEqual(a["active_knowledge_records"]["count"], 1)
        self.assertIn("epistemic", report)
        self.assertEqual(report["epistemic"]["claims_recorded"]["count"], 0)

    def test_effect_log_api_serves_disclosed_records(self) -> None:
        """V3/V4: records carry the reveal disclosure and honest integrity
        state; chain digests are NOT exposed on this surface (integrity is
        not_verified here — the chain is verified by its own tooling)."""
        status, payload = self._get("/api/effect-log")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(payload["events"]), 4)
        self.assertIn("source", payload)
        for event in payload["events"]:
            self.assertIn("event_id", event)
            self.assertIn("narrative", event)
            self.assertIn("_disclosure", event)
            self.assertEqual(event["_disclosure"]["policy"],
                             "cosmos.local-visibility/1")
            self.assertTrue(event["_disclosure"]["redacted"])
            self.assertNotIn("chain_digest", event)
        self.assertEqual(payload["source"]["status"], "ready")

    def test_knowledge_api_serves_records(self) -> None:
        status, payload = self._get("/api/graph/knowledge")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["records"]), 2)

    def test_unknown_path_404(self) -> None:
        status, _ = self._get("/api/does-not-exist")
        self.assertEqual(status, 404)

    def test_no_mutation_endpoints_exist(self) -> None:
        """Provably read-only: POST is unsupported on every route (501)."""
        for path in ("/", "/api/delta", "/api/effect-log",
                     "/api/graph/knowledge"):
            self.assertEqual(self._post(path, {"x": 1}), 501,
                             f"mutation unexpectedly accepted on {path}")

    def test_dashboard_script_has_no_broken_inline_quotes(self) -> None:
        """Regression (2026-09-08): a Python-escape collapse emitted
        `onclick="investigate(''`, a JS syntax error that blanked the whole
        console. V4/V5 serves JS as a CSP-protected external asset; the
        regression check moves to that asset, and the shell must contain no
        inline script at all (CSP: script-src 'self')."""
        status, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertNotIn("onclick=\"investigate(''", html)
        self.assertNotIn("<script>", html)
        self.assertIn('src="/assets/control-center/app.js"', html)
        status, app_js = self._get("/assets/control-center/app.js")
        self.assertEqual(status, 200)
        self.assertNotIn("onclick=\"investigate(''", app_js)
        self.assertIn("EventSource", app_js)

    def test_sources_byte_identical_after_all_requests(self) -> None:
        before_log = self._log_path.read_bytes()
        before_graph = self._graph_path.read_bytes()
        self._get("/")
        self._get("/api/delta")
        self._get("/api/effect-log")
        self._get("/api/graph/knowledge")
        self.assertEqual(self._log_path.read_bytes(), before_log)
        self.assertEqual(self._graph_path.read_bytes(), before_graph)

    # -- PV-F1: live streaming + queryable audit console ----------------------

    def test_events_query_filters_and_groups(self) -> None:
        """Server-side filters reconcile 1-to-1 with the fixture log."""
        status, denied = self._get("/api/events?action=denied")
        self.assertEqual(status, 200)
        self.assertEqual(denied["count"], 1)
        self.assertEqual(denied["events"][0]["action"], "denied")
        # PV-F2.1: every event carries a customer-comprehensible narrative.
        self.assertIn("Guardrail: denied",
                      denied["events"][0]["narrative"]["headline"])

        status, by_actor = self._get("/api/events?actor=cosmos:user")
        self.assertEqual(by_actor["count"], 2)
        self.assertTrue(all(e["actor"] == "cosmos:user"
                            for e in by_actor["events"]))

        status, grouped = self._get("/api/events?group_by=action")
        self.assertEqual(grouped["groups"],
                         {"approved": 1, "completed": 1,
                          "denied": 1, "submitted": 1})

        status, text = self._get("/api/events?q=workspace.patch")
        self.assertEqual(text["count"], 1)

    def test_sessions_endpoint_derives_groupings(self) -> None:
        status, payload = self._get("/api/sessions")
        self.assertEqual(status, 200)
        sessions = payload["sessions"]
        self.assertGreaterEqual(len(sessions), 1)
        self.assertTrue(all("derived" in s for s in sessions))

    def test_graph_audit_covers_every_record_class(self) -> None:
        """The audit surface counts all schemas, incl. the repo graph shape."""
        before = self._graph_path.read_bytes()
        try:
            self._graph_path.write_text(json.dumps([
                {"schema": "cosmos.artifact/1", "display_name": "artifact a",
                 "artifact_type": "core.document"},
                {"schema": "cosmos.artifact/1", "display_name": "artifact b",
                 "artifact_type": "test.report"},
                {"schema": "cosmos.node/1", "node_type": "entity",
                 "display_name": "docs",
                 "authority": {"class": "derived"}},
                {"schema": "cosmos.edge/1"},
            ]), encoding="utf-8")
            status, audit = self._get("/api/graph/audit")
            self.assertEqual(status, 200)
            self.assertEqual(audit["total"], 4)
            self.assertEqual(audit["by_schema"]["cosmos.artifact/1"], 2)
            self.assertEqual(audit["by_schema"]["cosmos.edge/1"], 1)
            self.assertEqual(len(audit["artifacts"]), 2)
            self.assertEqual(audit["actors"][0]["display_name"], "docs")
        finally:
            self._graph_path.write_bytes(before)

    def test_sse_stream_delivers_events_in_real_time(self) -> None:
        """A connected client receives records the moment they are appended.

        The unmanufacturable proof: connect, then append from this side —
        the record arrives on the stream within the poll interval.
        """
        req = urllib.request.Request(f"{self._base}/api/stream")
        res = urllib.request.urlopen(req, timeout=10)
        self.assertTrue(res.headers.get("Content-Type", "")
                        .startswith("text/event-stream"))
        # Read the hello comment.
        self.assertEqual(res.readline().strip(), b": connected to cosmos "
                                                 b"effect-log stream")
        # Append a fresh event while the stream is connected.
        marker_effect = "fx:live-1"
        from tools.cosmos_studio_app import _now_iso
        old_env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(self._log_path)
        try:
            cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
            cosmos_studio_app._append_effect_event(
                "submitted", marker_effect,
                {"action": "terminal.exec", "command": "live"},
                _now_iso(), "harness:live-test")
        finally:
            if old_env is None:
                os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
            else:
                os.environ["COSMOS_STUDIO_EFFECT_LOG"] = old_env
            cosmos_studio_app._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        received = None
        deadline = time.time() + 10
        while time.time() < deadline:
            line = res.readline().decode("utf-8").strip()
            if line.startswith("data:") and marker_effect in line:
                received = json.loads(line[len("data:"):].strip())
                break
        res.close()
        self.assertIsNotNone(received,
                             "stream did not deliver the appended event")
        self.assertEqual(received["effect_id"], marker_effect)
        # V3/V4: streamed records carry their narrative + disclosure; chain
        # digests stay off this surface (integrity is not_verified here).
        self.assertIn("narrative", received)
        self.assertIn("_disclosure", received)
        self.assertNotIn("chain_digest", received)

    def test_api_responds_while_stream_open(self) -> None:
        """Threading server: an open stream does not block other requests."""
        stream = urllib.request.urlopen(
            urllib.request.Request(f"{self._base}/api/stream"), timeout=10)
        try:
            self.assertEqual(stream.readline().strip(),
                             b": connected to cosmos effect-log stream")
            status, _ = self._get("/api/delta")
            self.assertEqual(status, 200)
        finally:
            stream.close()


if __name__ == "__main__":
    unittest.main()
