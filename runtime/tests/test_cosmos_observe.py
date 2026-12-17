"""X-170: the Studio/Observatory/Control Center web UI is retired; what is not UI survives.

Cosmos is a CLI + MCP product. The command that launched the Studio window, the
``cosmos observe`` command and its one static HTML page, and every browser
dashboard are gone. This module used to be the F-011 ``cosmos observe`` test; it
is kept in place because the required gate check names it, and it now proves the
retirement contract instead:

* no retired module, asset directory, launcher or page is still present;
* the top-level CLI no longer offers ``open`` or ``observe``;
* what an agent was given is still recorded durably (``record_last_bind``),
  now from ``tools/cosmos_bind_record.py``, which the MCP server calls;
* the non-UI behaviour that came out of the UI host is unchanged — the
  tamper-evident effect log (``tools/cosmos_effect_log.py``) and World identity
  (``tools/cosmos_world_identity.py``);
* the static landing board and the ``cosmos report``/``cosmos delta`` surface
  survive.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_bind_record, cosmos_effect_log, cosmos_memory, cosmos_world_identity

REPO_ROOT = Path(__file__).resolve().parents[2]

RETIRED_PATHS = (
    "tools/cosmos_studio_app.py",
    "tools/reference_observatory.py",
    "tools/cosmos_control_center.py",
    "tools/cosmos_launcher.py",
    "tools/cosmos_observation_projection.py",
    "tools/cosmos_visibility_policy.py",
    "tools/harness_staging_sync.py",
    "tools/cosmos_observe.py",
    "tools/studio",
    "tools/observatory",
    "tools/control_center",
    "scripts/obs.cmd",
    "docs/TEST-LIVE-OBSERVATORY.md",
    "runtime/tests/test_cosmos_studio.py",
    "runtime/tests/test_cosmos_open.py",
    "runtime/tests/test_cosmos15_observatory.py",
    "runtime/certification/test_cosmos_control_center.py",
)


class RetiredSurfaceTests(unittest.TestCase):
    def test_retired_modules_assets_and_pages_are_gone(self) -> None:
        still_there = [rel for rel in RETIRED_PATHS if (REPO_ROOT / rel).exists()]
        self.assertEqual(still_there, [], f"retired UI surfaces still present: {still_there}")

    def test_the_top_level_cli_no_longer_offers_open_or_observe(self) -> None:
        import sys

        from tools import cosmos

        for command in ("open", "observe"):
            stderr = io.StringIO()
            with mock.patch.object(sys, "argv", ["cosmos", command, "."]):
                with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as caught:
                    cosmos.main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("invalid choice", stderr.getvalue())

    def test_no_static_observe_page_is_written(self) -> None:
        with tempfile.TemporaryDirectory(prefix="x170-observe-") as tmp:
            root = Path(tmp)
            (root / ".cosmos").mkdir()
            payload = {"status": "success", "items": [{"kind": "file", "statement": "src/a.py"}]}
            self.assertTrue(cosmos_bind_record.record_last_bind(root, "implement X-170", ["retire"], payload))
            self.assertFalse((root / ".cosmos" / "observe").exists())
            self.assertFalse(list(root.rglob("*.html")))


class LastBindTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="x170-last-bind-")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_record_last_bind_never_raises_and_needs_an_attached_project(self) -> None:
        self.assertFalse(cosmos_bind_record.record_last_bind(self.root, "t", [], {"status": "success"}))
        (self.root / ".cosmos").mkdir()
        self.assertTrue(cosmos_bind_record.record_last_bind(
            self.root, "t", None, {"status": "success", "items": [{"kind": "file"}]}))
        stored = json.loads((self.root / cosmos_bind_record.LAST_BIND_RELATIVE).read_text(encoding="utf-8"))
        self.assertEqual(stored["schema"], "cosmos.last-bind/1")
        self.assertEqual(stored["task"], "t")
        self.assertEqual(stored["items"], [{"kind": "file"}])

    def test_record_last_bind_keeps_what_the_agent_was_given(self) -> None:
        (self.root / ".cosmos").mkdir()
        cosmos_memory.remember(self.root, "Tokens expire after 15 minutes.", kind="decision", about=["src/auth"])
        payload = {"status": "success", "items": [
            {"kind": "decision", "statement": "Tokens expire after 15 minutes.",
             "source": "cosmos-memory.jsonl:1", "why": "matches the task on: token"}]}
        self.assertTrue(cosmos_bind_record.record_last_bind(self.root, "fix logout", ["session"], payload,
                                                            harness="x"))
        stored = json.loads((self.root / cosmos_bind_record.LAST_BIND_RELATIVE).read_text(encoding="utf-8"))
        self.assertEqual(stored["harness"], "x")
        self.assertEqual(stored["terms"], ["session"])
        self.assertEqual(stored["items"][0]["kind"], "decision")
        self.assertIn("matches the task", stored["items"][0]["why"])

    def test_mcp_server_calls_the_surviving_record_helper(self) -> None:
        body = (REPO_ROOT / "tools" / "cosmos_mcp_server.py").read_text(encoding="utf-8")
        self.assertIn("from tools.cosmos_bind_record import record_last_bind", body)
        self.assertIn("record_last_bind(project_root, task, terms, result", body)
        self.assertNotIn("tools.cosmos_observe", body)


class SurvivingSharedBehaviourTests(unittest.TestCase):
    """X-171: the ledger and World identity keep their exact contract without any UI."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="x170-ledger-")
        self.root = Path(self._tmp.name)
        self.log = self.root / "effect-log.jsonl"
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False

    def tearDown(self) -> None:
        cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        self._tmp.cleanup()

    def test_effect_log_is_still_hash_chained_and_verifies(self) -> None:
        with mock.patch.dict(os.environ, {"COSMOS_STUDIO_EFFECT_LOG": str(self.log)}):
            first = cosmos_effect_log._append_effect_event(
                "probe.action", "effect:1", {"task_ref": "X-170"}, cosmos_effect_log._now_iso(), "cosmos:test")
            second = cosmos_effect_log._append_effect_event(
                "probe.action", "effect:2", {"task_ref": "X-170"}, cosmos_effect_log._now_iso(), "cosmos:test")
            verdict = cosmos_effect_log.verify_effect_log()
            events = cosmos_effect_log.list_effect_log()
        self.assertTrue(verdict["valid"], verdict)
        self.assertEqual([event["effect_id"] for event in events], ["effect:1", "effect:2"])
        self.assertEqual(first["sequence"], 1)
        self.assertEqual(second["previous_chain_digest"], first["chain_digest"])

    def test_effect_log_defaults_to_the_active_world(self) -> None:
        world = self.root / "attached-world"
        (world / ".git").mkdir(parents=True)
        nested = world / "src" / "deep"
        nested.mkdir(parents=True)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
            os.environ.pop("COSMOS_PROJECT_ROOT", None)
            cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
            with contextlib.chdir(nested):
                cosmos_effect_log._append_effect_event(
                    "probe.action", "effect:world", {"task_ref": "X-170"},
                    cosmos_effect_log._now_iso(), "cosmos:test")
        log = world / ".cosmos" / "studio" / "effect-log.jsonl"
        self.assertTrue(log.is_file(), f"ledger was not written under {world}")
        self.assertEqual(cosmos_effect_log.verify_effect_log(log)["entries"], 1)

    def test_world_identity_is_the_graph_bytes(self) -> None:
        graph = REPO_ROOT / ".cosmos" / "graph.json"
        expected = hashlib.sha256(
            graph.read_bytes() if graph.is_file() else b'{"nodes":[],"edges":[]}').hexdigest()
        self.assertEqual(cosmos_world_identity.world_identity_hash(), expected)
        self.assertEqual(cosmos_world_identity.world_identity_hash(),
                         cosmos_world_identity.world_identity_hash())

    def test_world_identity_hashes_the_requested_world(self) -> None:
        world = self.root / "other-world"
        (world / ".cosmos").mkdir(parents=True)
        graph_bytes = b'{"nodes":[{"id":"w"}],"edges":[]}'
        (world / ".cosmos" / "graph.json").write_bytes(graph_bytes)
        self.assertEqual(cosmos_world_identity.world_identity_hash(world),
                         hashlib.sha256(graph_bytes).hexdigest())

    def test_report_and_landing_board_survive(self) -> None:
        from tools import cosmos_delta, cosmos_landing_board

        self.assertTrue(callable(cosmos_delta.build_delta_report))
        self.assertTrue(callable(cosmos_delta.load_effect_log))
        self.assertTrue(callable(cosmos_landing_board.landing_board_facts))
        self.assertTrue((REPO_ROOT / "tools" / "cosmos_landing_board.py").is_file())


if __name__ == "__main__":
    unittest.main()
