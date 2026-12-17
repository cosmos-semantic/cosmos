"""PV-C2: `cosmos delta` / `cosmos report` CLI tests.

Golden human output, JSON payload, subprocess end-to-end, and the CD-002
read-only guarantee (the CLI writes nothing).
"""

from __future__ import annotations

import io
import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools import cosmos_effect_log
from tools.cosmos import cmd_delta, main
from tools.cosmos_delta import DELTA_REPORT_SCHEMA

REPO_ROOT = Path(cosmos_effect_log.REPO_ROOT)

# Class B repair (2026-09-27, Repair-Exception: class-b-safe-defect-repair):
# every subprocess in this module decodes the child's stdout as UTF-8, but a
# spawned child inherits the *host locale* stdio encoding — on a cp1252
# Windows session `Cosmos Delta — attribution report` is emitted as byte
# 0x97, the strict UTF-8 decode raises inside the reader thread,
# result.stdout becomes None, and the assertion fails as an
# environment-dependent flake (proven: PYTHONUTF8=1 flips the test green with
# no code change). Pin the child's stdio to UTF-8 so the contract this module
# asserts is deterministic on every host and matches CI. The production-side
# JSON-encoding contract is filed as a durable defect in the 2026-09-27
# activation/speed investigation rather than changed in this repair.
CHILD_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


class TestCosmosDeltaCli(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / ".cosmos" / "studio").mkdir(parents=True)
        # cmd_delta resolves project roots like every cosmos subcommand —
        # the fixture is a minimal git repo.
        subprocess.run(["git", "init", "-q", str(self.root)],
                       capture_output=True, text=True, timeout=600)
        self._log_path = self.root / ".cosmos" / "studio" / "effect-log.jsonl"
        self._graph_path = self.root / ".cosmos" / "graph.json"
        # Fixture: real chained effect-log records via the Studio appender.
        old_env = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(self._log_path)
        try:
            cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
            from tools.cosmos_effect_log import _now_iso
            appender = cosmos_effect_log._append_effect_event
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
            appender("chat.dispatch", "chat:1",
                     {"action": "chat.dispatch", "model": "model-x"},
                     _now_iso(), "cosmos:studio")
        finally:
            if old_env is None:
                os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
            else:
                os.environ["COSMOS_STUDIO_EFFECT_LOG"] = old_env
            cosmos_effect_log._EFFECT_LOG_CHAIN_STATE["loaded"] = False
        self._graph_path.write_text(json.dumps({
            "nodes": [
                {"schema": "cosmos.knowledge/1", "lifecycle_state": "active",
                 "display_name": "k1", "statement": "s"},
                {"schema": "cosmos.knowledge/1", "lifecycle_state": "stale",
                 "display_name": "k2", "statement": "s"},
            ],
        }), encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_human_output_is_calm_and_accurate(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = cmd_delta(self.root)
        output = buffer.getvalue()
        self.assertEqual(exit_code, 0)
        self.assertIn("Cosmos Delta — attribution report", output)
        self.assertIn("effects: 1 submitted | 1 denied | 1 executed | 0 failed",
                      output)
        self.assertIn("model dispatches attributed: 1 (model-x: 1)", output)
        self.assertIn("knowledge: 1 active | 1 stale/superseded/contradicted",
                      output)
        self.assertIn("cosmos:actor:A (1 events)", output)
        self.assertIn("agent handoffs: not observed", output)
        self.assertIn("epistemic: 0 claims recorded (0 admitted, 0 not admitted) "
                      "| 0 invalidated | 0 rejected approaches recorded "
                      "| recall not observed | 0 decisions", output)
        self.assertIn("sources: studio.durable_effect_log", output)

    def test_json_output_is_full_payload(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = cmd_delta(self.root, as_json=True)
        self.assertEqual(exit_code, 0)
        report = json.loads(buffer.getvalue())
        self.assertEqual(report["schema"], DELTA_REPORT_SCHEMA)
        self.assertEqual(report["attribution"]["effects_denied"]["count"], 1)
        self.assertEqual(report["attribution"]["effects_executed"]["count"], 1)
        self.assertEqual(report["actor_contribution"]["model_dispatch_share"],
                         {"model-x": 1})

    def test_report_alias_emits_json(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exit_code = cmd_delta(self.root, as_json=True)
        self.assertEqual(exit_code, 0)
        self.assertIn(f'"{DELTA_REPORT_SCHEMA}"', buffer.getvalue())

    def test_cli_subprocess_end_to_end(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "tools.cosmos", "delta", str(self.root),
             "--effect-log", str(self._log_path),
             "--graph", str(self._graph_path)],
            capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT),
            env=CHILD_ENV, timeout=600,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Cosmos Delta — attribution report", result.stdout)

        result_json = subprocess.run(
            [sys.executable, "-m", "tools.cosmos", "report", str(self.root),
             "--effect-log", str(self._log_path),
             "--graph", str(self._graph_path)],
            capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT),
            env=CHILD_ENV, timeout=600,
        )
        self.assertEqual(result_json.returncode, 0, result_json.stderr)
        report = json.loads(result_json.stdout)
        self.assertEqual(report["schema"], DELTA_REPORT_SCHEMA)

    def test_cli_writes_nothing(self) -> None:
        """CD-002: running the CLI leaves every source byte-identical."""
        before_log = self._log_path.read_bytes()
        before_graph = self._graph_path.read_bytes()
        main_argv = sys.argv
        sys.argv = ["cosmos", "delta", str(self.root),
                    "--effect-log", str(self._log_path),
                    "--graph", str(self._graph_path)]
        try:
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                exit_code = main()
        finally:
            sys.argv = main_argv
        self.assertEqual(exit_code, 0)
        self.assertEqual(self._log_path.read_bytes(), before_log)
        self.assertEqual(self._graph_path.read_bytes(), before_graph)

    def test_cli_filters_are_applied_on_both_commands(self) -> None:
        for command in ("delta", "report"):
            argv = [sys.executable, "-m", "tools.cosmos", command,
                    str(self.root), "--model", "model-x", "--action", "chat.dispatch"]
            if command == "delta":
                argv.append("--json")
            result = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT), env=CHILD_ENV, timeout=600)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["attribution"]["effects_submitted"]["count"], 0)
            self.assertEqual(report["attribution"]["model_dispatches_attributed"]["count"], 1)
            self.assertEqual(report["filters"], {"model": "model-x", "action": "chat.dispatch"})

    def test_cli_unknown_task_does_not_match_and_bad_date_is_an_error(self) -> None:
        argv = [sys.executable, "-m", "tools.cosmos", "report", str(self.root)]
        result = subprocess.run([*argv, "--task-ref", "missing"], capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT), env=CHILD_ENV, timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["attribution"]["effects_submitted"]["count"], 0)
        self.assertIn("studio.durable_effect_log", report["sources"])
        result = subprocess.run([*argv, "--since", "invalid-date"], capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT), env=CHILD_ENV, timeout=600)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("since must be an ISO", result.stderr)


if __name__ == "__main__":
    unittest.main()

