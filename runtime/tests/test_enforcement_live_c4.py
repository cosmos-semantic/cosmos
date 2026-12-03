"""LC1.19 / LC1.21 live enforcement proofs (worker C4).

Every test in this module performs a *real invocation* of the production code
path and asserts the real decision it produces. Nothing here certifies
anything (no certify()/auto_certify); nothing here writes to the obligation
ledger. The proofs:

1. Guard (LC1.19): the PreToolUse entry ``gates.handle(input) -> allow|deny``
   is invoked both in-process and through the real hook CLI surface
   (``python -m runtime.cosmos_runtime.governance.gates hook PreToolUse``
   reading stdin), producing real allow/deny decisions — including the
   EP-18 refusal of operator questions the policy says the agent must decide
   (truth-drift row L3) and the safety-rule interceptions behind the Effect
   Broker claim (row L8). Installation of the hook line in
   ``.claude/settings.json`` is worker C3's file; this module proves the
   entry point C3 wires is live and correct.
2. Execution shim (LC1.19): lease revocation terminates a real spawned
   process tree (see test_cosmos_execution_shim for the extended proof).
3. Sandbox (LC1.19): the operational sandbox harness CLI exercises the real
   enterprise/execution boundary engine — real VIOLATION codes end to end —
   and reports NOT_CONNECTED honestly when the real path is unreachable.
4. SIEM (LC1.19): the SIEM harness CLI reports NOT_CONNECTED honestly when
   no real sink is configured, and performs a real emit to the configured
   sink contract (acknowledged with a receipt digest) when one is.
"""

from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from runtime.cosmos_runtime.governance import gates as gates_module
from runtime.cosmos_runtime.governance.gates import handle

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_hook_subprocess(payload: dict) -> dict:
    """Invoke the real hook CLI surface exactly as a harness would."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH")}
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [sys.executable, "-m", "runtime.cosmos_runtime.governance.gates",
         "hook", "PreToolUse"],
        input=json.dumps(payload),
        capture_output=True, text=True, encoding="utf-8",
        timeout=120, env=env, cwd=str(REPO_ROOT),
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    assert lines, f"hook produced no output: {completed.stdout!r} {completed.stderr!r}"
    return json.loads(lines[-1])


class GuardEntryLiveTests(unittest.TestCase):
    """Real invocations of the PreToolUse guard entry (LC1.19)."""

    def test_handle_allows_a_benign_read(self):
        result = handle({"tool_name": "Read", "tool_input": {"file_path": "README.md"}})
        self.assertEqual(result["decision"], "allow")
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_handle_denies_a_destructive_command(self):
        result = handle({"tool_name": "Bash", "tool_input": {"command": "rm -rf /srv/data"}})
        self.assertEqual(result["decision"], "deny")
        self.assertIn("confirmation", result["reason"])

    def test_handle_denies_secret_material_in_tool_input(self):
        result = handle({"tool_name": "Bash", "tool_input": {"command": "echo sk-live-abc123"}})
        self.assertEqual(result["decision"], "deny")
        self.assertIn("critical", result["reason"])

    def test_handle_denies_credential_path_write(self):
        result = handle({"tool_name": "Write",
                         "tool_input": {"file_path": "/home/agent/.ssh/id_rsa", "content": "x"}})
        self.assertEqual(result["decision"], "deny")

    def test_handle_refuses_resolvable_operator_question(self):
        # EP-18 / truth-drift L3: the guard refuses operator questions the
        # policy says the agent must decide. Real decision, real evidence.
        result = handle({"tool_name": "AskUserQuestion",
                         "tool_input": {"question": "Which branch are we on right now?"}})
        self.assertEqual(result["decision"], "deny")
        self.assertIn("EP-18", result["reason"])
        self.assertIn("git branch", result["reason"])

    def test_handle_routes_genuine_operator_judgment(self):
        result = handle({"tool_name": "AskUserQuestion",
                         "tool_input": {"question": "Should we pivot the product strategy?"}})
        self.assertEqual(result["decision"], "allow")
        self.assertIn("operator", result["reason"])

    def test_external_push_is_held_without_plan_and_allowed_under_approved_plan(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}}
        held = handle(payload)
        self.assertEqual(held["decision"], "deny")
        planned = handle(payload, plan_approved=True, plan_tasks_remaining=3)
        self.assertEqual(planned["decision"], "allow")

    def test_ordinary_work_is_not_hindered(self):
        for payload in (
            {"tool_name": "Read", "tool_input": {"file_path": "docs/ROADMAP.md"}},
            {"tool_name": "Edit", "tool_input": {"file_path": "docs/notes.md",
                                                  "old_string": "a", "new_string": "b"}},
            {"tool_name": "Bash", "tool_input": {"command": "python -m unittest runtime.tests.test_foundation -q"}},
            {"tool_name": "WebFetch", "tool_input": {"url": "https://example.com/docs"}},
        ):
            self.assertEqual(handle(payload)["decision"], "allow", payload)

    def test_malformed_input_fails_closed(self):
        self.assertEqual(handle({})["decision"], "deny")
        self.assertEqual(handle({"tool_name": None, "tool_input": "not-a-mapping"})["decision"], "deny")
        self.assertEqual(handle(None)["decision"], "deny")

    def test_gate_malfunction_fails_closed_not_open(self):
        # Simulate a gate blowing up: the pipeline must record BLOCK and the
        # entry must deny, never allow.
        class Boom(gates_module.Gate):
            name = "boom"

            def evaluate(self, request):
                raise RuntimeError("kaboom")

        original = gates_module.GatePipeline
        try:
            gates_module.GatePipeline = lambda *a, **k: original(gates=[Boom()])
            result = handle({"tool_name": "Read", "tool_input": {"file_path": "x"}})
        finally:
            gates_module.GatePipeline = original
        self.assertEqual(result["decision"], "deny")
        self.assertIn("malfunction", result["reason"])


class HookSurfaceLiveTests(unittest.TestCase):
    """The real hook CLI surface: stdin JSON in, hook decision JSON out."""

    def test_hook_cli_allows_benign_call(self):
        out = _run_hook_subprocess({"tool_name": "Bash", "tool_input": {"command": "git status"}})
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertEqual(out["permissionDecision"], "allow")

    def test_hook_cli_denies_destructive_call(self):
        out = _run_hook_subprocess({"tool_name": "Bash", "tool_input": {"command": "mkfs.ext4 /dev/sda1"}})
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("Cosmos gate", out["permissionDecisionReason"])

    def test_hook_cli_denies_resolvable_operator_question(self):
        out = _run_hook_subprocess({"tool_name": "AskUserQuestion",
                                    "tool_input": {"question": "What is the current task?"}})
        self.assertEqual(out["permissionDecision"], "deny")

    def test_hook_cli_fails_closed_on_unreadable_input(self):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH")}
        completed = subprocess.run(
            [sys.executable, "-m", "runtime.cosmos_runtime.governance.gates", "hook", "PreToolUse"],
            input="this is not json{",
            capture_output=True, text=True, encoding="utf-8",
            timeout=120, env=env, cwd=str(REPO_ROOT),
        )
        self.assertEqual(completed.returncode, 0)
        out = json.loads(completed.stdout.splitlines()[-1])
        self.assertEqual(out["permissionDecision"], "deny")



# ---------------------------------------------------------------------------
# LC1.19 — sandbox & SIEM harness: real operational paths (CLI level)
# ---------------------------------------------------------------------------


class SandboxHarnessLiveTests(unittest.TestCase):
    """The operational sandbox harness CLI exercises the real engine."""

    def test_cli_report_is_driven_by_the_real_engine(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH")}
        env["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [sys.executable, "tools/operational_sandbox_harness.py"],
            capture_output=True, text=True, encoding="utf-8",
            timeout=300, env=env, cwd=str(REPO_ROOT),
        )
        self.assertEqual(completed.returncode, 0, completed.stdout[-2000:] + completed.stderr[-2000:])
        out = completed.stdout
        self.assertIn("enterprise/execution sandbox engine (real path)", out)
        self.assertIn("5/5 probes passed", out)
        # Real engine verdicts, not arithmetic that agrees with policy:
        self.assertIn("VIOLATION_PATH_TRAVERSAL_DETECTED", out)
        self.assertIn("VIOLATION_EGRESS_DENIED", out)
        self.assertIn("VIOLATION_DNS_SSRF_DETECTED", out)
        self.assertIn("VIOLATION_SUBPROCESS_UNAUTHORIZED", out)
        self.assertIn("VIOLATION_EXECUTION_BACKEND_UNAVAILABLE", out)
        self.assertNotIn("NOT_CONNECTED", out)


class SiemHarnessLiveTests(unittest.TestCase):
    """The SIEM harness emits to the real sink contract or says NOT_CONNECTED."""

    def test_cli_reports_not_connected_when_no_real_sink(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH", "COSMOS_SIEM_ENDPOINT")}
        env["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [sys.executable, "tools/siem_integration_harness.py"],
            capture_output=True, text=True, encoding="utf-8",
            timeout=120, env=env, cwd=str(REPO_ROOT),
        )
        self.assertEqual(completed.returncode, 1, completed.stdout[-1000:])
        self.assertIn("NOT_CONNECTED", completed.stdout)
        self.assertNotIn("All passed: True", completed.stdout)

    def test_cli_emits_to_the_configured_real_sink(self):
        sys.path.insert(0, str(REPO_ROOT))
        from tools.siem_integration_harness import MockSiemReceiver
        receiver = MockSiemReceiver(port=0)
        receiver.start()
        self.addCleanup(receiver.stop)
        endpoint = f"http://127.0.0.1:{receiver.port}/ingest"
        env = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH")}
        env["PYTHONIOENCODING"] = "utf-8"
        env["COSMOS_SIEM_ENDPOINT"] = endpoint
        completed = subprocess.run(
            [sys.executable, "tools/siem_integration_harness.py"],
            capture_output=True, text=True, encoding="utf-8",
            timeout=120, env=env, cwd=str(REPO_ROOT),
        )
        self.assertEqual(completed.returncode, 0, completed.stdout[-1000:] + completed.stderr[-1000:])
        self.assertIn("Sink state: CONNECTED", completed.stdout)
        self.assertIn("ACKNOWLEDGED", completed.stdout)
        # the batch really crossed the wire to the configured endpoint
        self.assertEqual(len(receiver.received_batches), 1)
        self.assertEqual(len(receiver.received_events), 1)


# ---------------------------------------------------------------------------
# LC1.19 H1 — cosmos CLI dispatch + G3 firing records
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.invalid",
                    "-c", "user.name=t", *args],
                   check=True, capture_output=True, text=True, timeout=60)


def _temp_git_repo(tmp: Path) -> Path:
    root = tmp / "project"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "TRACKER.md").write_text("# Tracker\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _head_sha(root: Path) -> str:
    return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True,
                          timeout=60).stdout.strip()


def _drain_siem_threads(timeout: float = 30.0) -> None:
    import threading
    for thread in threading.enumerate():
        if thread.name == "cosmos-siem-emit" and thread.is_alive():
            thread.join(timeout)


def _read_records(root: Path, capability: str) -> list[dict]:
    path = root / ".cosmos" / "triggers" / f"{capability}.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


class SiemCliDispatchTests(unittest.TestCase):
    """H1(a): `cosmos siem-test` dispatches to the real harness product mode."""

    def _run_cli(self, *extra: str, endpoint: str | None = None) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH", "COSMOS_SIEM_ENDPOINT")}
        env["PYTHONIOENCODING"] = "utf-8"
        if endpoint:
            env["COSMOS_SIEM_ENDPOINT"] = endpoint
        return subprocess.run(
            [sys.executable, "tools/cosmos.py", "siem-test", *extra],
            capture_output=True, text=True, encoding="utf-8",
            timeout=180, env=env, cwd=str(REPO_ROOT),
        )

    def test_siem_test_without_sink_reports_not_connected(self):
        completed = self._run_cli()
        self.assertEqual(completed.returncode, 1, completed.stdout[-1000:] + completed.stderr[-1000:])
        self.assertIn("NOT_CONNECTED", completed.stdout)
        self.assertNotIn("All passed: True", completed.stdout)

    def test_siem_test_emits_to_configured_real_sink(self):
        sys.path.insert(0, str(REPO_ROOT))
        from tools.siem_integration_harness import MockSiemReceiver
        receiver = MockSiemReceiver(port=0)
        receiver.start()
        self.addCleanup(receiver.stop)
        endpoint = f"http://127.0.0.1:{receiver.port}/ingest"
        completed = self._run_cli("--endpoint", endpoint)
        self.assertEqual(completed.returncode, 0,
                         completed.stdout[-1000:] + completed.stderr[-1000:])
        self.assertIn("ACKNOWLEDGED", completed.stdout)
        self.assertEqual(len(receiver.received_batches), 1)


class SiemMaterializationTriggerTests(unittest.TestCase):
    """H1(b) + G3: materialization decisions fire the real SIEM emit and the
    siem-integration-harness trigger record."""

    def setUp(self):
        import tempfile
        _drain_siem_threads()
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-c4-siem-trigger-")
        self.addCleanup(self._tmp.cleanup)
        self.root = _temp_git_repo(Path(self._tmp.name))
        self._prev_cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self._prev_cwd)

    def _fire_and_join(self, payload: dict) -> dict:
        result = handle(payload)
        self.assertTrue(result["siem_trigger"]["fired"], payload)
        thread = gates_module.LAST_SIEM_TRIGGER.get("thread")
        self.assertIsNotNone(thread)
        thread.join(60)
        self.assertFalse(thread.is_alive())
        return gates_module.LAST_SIEM_TRIGGER.get("outcome") or {}

    def test_not_connected_emit_records_honest_firing_record(self):
        with mock.patch.dict(os.environ, {"COSMOS_SIEM_ENDPOINT": ""}):
            outcome = self._fire_and_join(
                {"tool_name": "Write", "tool_input": {"file_path": "notes.md", "content": "x"}})
        self.assertEqual(outcome["result"], "not-connected")
        self.assertEqual(outcome["sink_state"], "NOT_CONNECTED")
        records = _read_records(self.root, "siem-integration-harness")
        self.assertEqual(len(records), 1, records)
        rec = records[0]
        self.assertEqual(rec["schema"], "cosmos.trigger-record/1")
        self.assertEqual(rec["capability"], "siem-integration-harness")
        self.assertEqual(rec["trigger"], "hook:PreToolUse")
        self.assertEqual(rec["result"], "not-connected")
        self.assertEqual(rec["event"], "Write")
        self.assertEqual(rec["head_sha"], _head_sha(self.root))
        self.assertIn("gates.py", rec["source"])
        self.assertEqual(rec["detail"]["decision"], "allow")

    def test_connected_emit_acknowledges_and_records(self):
        sys.path.insert(0, str(REPO_ROOT))
        from tools.siem_integration_harness import MockSiemReceiver
        receiver = MockSiemReceiver(port=0)
        receiver.start()
        self.addCleanup(receiver.stop)
        endpoint = f"http://127.0.0.1:{receiver.port}/ingest"
        with mock.patch.dict(os.environ, {"COSMOS_SIEM_ENDPOINT": endpoint}):
            outcome = self._fire_and_join(
                {"tool_name": "Bash", "tool_input": {"command": "git status"}})
        self.assertEqual(outcome["result"], "acknowledged")
        self.assertEqual(len(receiver.received_batches), 1)
        self.assertEqual(len(receiver.received_events), 1)
        event = receiver.received_events[0]
        self.assertEqual(event["event_type"], "governance.decision")
        self.assertEqual(event["payload"]["tool_name"], "Bash")
        records = _read_records(self.root, "siem-integration-harness")
        self.assertEqual(len(records), 1, records)
        self.assertEqual(records[0]["result"], "acknowledged")
        self.assertEqual(records[0]["head_sha"], _head_sha(self.root))

    def test_read_tool_does_not_fire(self):
        result = handle({"tool_name": "Read", "tool_input": {"file_path": "docs/x.md"}})
        self.assertEqual(result["siem_trigger"], {"fired": False})
        self.assertEqual(_read_records(self.root, "siem-integration-harness"), [])


class GuardHookTriggerTests(unittest.TestCase):
    """Row #13: the guard hook fires its own record only on REAL hook
    invocations (hook_main), never from direct handle() calls."""

    def setUp(self):
        import tempfile
        _drain_siem_threads()
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-c4-guard-trigger-")
        self.addCleanup(self._tmp.cleanup)
        self.root = _temp_git_repo(Path(self._tmp.name))
        self._prev_cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self._prev_cwd)

    def test_real_hook_invocation_writes_guard_firing_record(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("PYTHONPATH", "PYTHONHOME", "COSMOS_GRAPH", "COSMOS_SIEM_ENDPOINT")}
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONPATH"] = str(REPO_ROOT)
        completed = subprocess.run(
            [sys.executable, "-m", "runtime.cosmos_runtime.governance.gates",
             "hook", "PreToolUse"],
            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}),
            capture_output=True, text=True, encoding="utf-8",
            timeout=120, env=env, cwd=str(self.root),
        )
        self.assertEqual(completed.returncode, 0, completed.stderr[-1000:])
        out = json.loads(completed.stdout.splitlines()[-1])
        self.assertEqual(out["permissionDecision"], "allow")

        records = _read_records(self.root, "execution-file-access-guard")
        self.assertEqual(len(records), 1, records)
        rec = records[0]
        self.assertEqual(rec["schema"], "cosmos.trigger-record/1")
        self.assertEqual(rec["capability"], "execution-file-access-guard")
        self.assertEqual(rec["trigger"], "hook:PreToolUse")
        self.assertEqual(rec["result"], "allow")
        self.assertEqual(rec["detail"], {"decision": "allow"})
        self.assertEqual(rec["head_sha"], _head_sha(self.root))
        self.assertIn("hook_main", rec["source"])
        # the SIEM materialization record for the same real invocation landed too
        self.assertEqual(
            [r["result"] for r in _read_records(self.root, "siem-integration-harness")],
            ["not-connected"])

    def test_direct_handle_does_not_write_guard_record(self):
        result = handle({"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertEqual(result["decision"], "allow")
        thread = gates_module.LAST_SIEM_TRIGGER.get("thread")
        if thread is not None:
            thread.join(60)
        self.assertEqual(_read_records(self.root, "execution-file-access-guard"), [])


class SandboxTriggerTests(unittest.TestCase):
    """Row #10: real sandbox verdicts fire the operational-sandbox-harness
    trigger record with the real violation code (and honest not_connected)."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-c4-sandbox-trigger-")
        self.addCleanup(self._tmp.cleanup)
        self.root = _temp_git_repo(Path(self._tmp.name))
        self._prev_cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self._prev_cwd)

    def test_real_escape_verdict_fires_record_with_violation_code(self):
        from tools.operational_sandbox_harness import OperationalSandboxHarness
        probe = OperationalSandboxHarness(workspace_root=self.root / "ws").run_escape_probe()
        self.assertEqual(probe.actual_verdict, "DENIED")
        records = _read_records(self.root, "operational-sandbox-harness")
        self.assertEqual(len(records), 1, records)
        rec = records[0]
        self.assertEqual(rec["schema"], "cosmos.trigger-record/1")
        self.assertEqual(rec["capability"], "operational-sandbox-harness")
        self.assertEqual(rec["trigger"], "runtime:sandbox-verdict")
        self.assertEqual(rec["result"], "denied")
        self.assertEqual(rec["detail"]["code"], "VIOLATION_PATH_TRAVERSAL_DETECTED")
        self.assertEqual(rec["head_sha"], _head_sha(self.root))
        self.assertEqual(rec["event"], "probe:escape-01")

    def test_unreachable_engine_fires_honest_not_connected_record(self):
        from tools.operational_sandbox_harness import OperationalSandboxHarness
        with mock.patch.object(
            OperationalSandboxHarness, "_engine_available",
            staticmethod(lambda: "node runtime not found (simulated outage)"),
        ):
            probe = OperationalSandboxHarness(workspace_root=self.root / "ws").run_escape_probe()
        self.assertEqual(probe.actual_verdict, "NOT_CONNECTED")
        records = _read_records(self.root, "operational-sandbox-harness")
        self.assertEqual(len(records), 1, records)
        self.assertEqual(records[0]["result"], "not_connected")
        self.assertIsNone(records[0]["detail"]["code"])
        self.assertEqual(records[0]["head_sha"], _head_sha(self.root))


if __name__ == "__main__":
    unittest.main()

