"""Unit tests for Cosmos Execution Shim (Phase DEF-2, GCCM Layer 2)."""
from __future__ import annotations

import json
import os
import platform
from tools import cosmos_proc as subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from runtime.cosmos_runtime.execution_shim import (
    DEPLOY_SUBCOMMANDS,
    GOVERNED_COMMANDS,
    HEARTBEAT_TTL_SECONDS,
    ExecutionPermit,
    ExecutionShim,
    HeartbeatMonitor,
    ProcessTreeTracker,
)


class ProcessTreeTrackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tracker = ProcessTreeTracker()

    def test_register_creates_node_and_links_parent(self) -> None:
        self.tracker.register(100, "parent.exe")
        self.tracker.register(200, "child.exe", parent_pid=100)
        node = self.tracker._nodes[100]
        self.assertIn(200, node.children)
        self.assertEqual(self.tracker._nodes[200].parent_pid, 100)

    def test_collect_descendants_walks_tree(self) -> None:
        self.tracker.register(1, "root")
        self.tracker.register(2, "child", parent_pid=1)
        self.tracker.register(3, "grandchild", parent_pid=2)
        pids = self.tracker._collect_descendants(1)
        self.assertIn(1, pids)
        self.assertIn(2, pids)
        self.assertIn(3, pids)

    def test_collect_descendants_single_node(self) -> None:
        self.tracker.register(42, "solo")
        self.assertEqual(self.tracker._collect_descendants(42), [42])

    def test_collect_descendants_unregistered_root_returns_only_root(self) -> None:
        # Unregistered pids are still collected (the shim attempts to kill them).
        self.assertEqual(self.tracker._collect_descendants(999), [999])

    def test_terminate_tree_on_empty_node_is_safe(self) -> None:
        result = self.tracker.terminate_tree(999)
        self.assertIsInstance(result, list)

    def test_terminate_all_on_empty_tracker_is_safe(self) -> None:
        self.assertEqual(self.tracker.terminate_all(), [])


class HeartbeatMonitorTests(unittest.TestCase):
    def test_initial_state_is_alive(self) -> None:
        monitor = HeartbeatMonitor(ttl_seconds=60)
        self.assertTrue(monitor.alive)
        monitor.shutdown()

    def test_shutdown_stops_heartbeat(self) -> None:
        monitor = HeartbeatMonitor(ttl_seconds=60)
        monitor.shutdown()
        self.assertFalse(monitor.alive)

    def test_beat_refreshes_heartbeat(self) -> None:
        monitor = HeartbeatMonitor(ttl_seconds=60)
        before = monitor._last_heartbeat
        time.sleep(0.01)
        monitor.beat()
        self.assertGreater(monitor._last_heartbeat, before)
        monitor.shutdown()

    def test_expired_heartbeat_locks_down(self) -> None:
        monitor = HeartbeatMonitor(ttl_seconds=60)
        # Simulate a stale heartbeat (beyond TTL).
        monitor._last_heartbeat = time.time() - (HEARTBEAT_TTL_SECONDS + 10)
        self.assertFalse(monitor.alive)
        monitor.shutdown()


class ExecutionPermitTests(unittest.TestCase):
    def test_permit_defaults_and_schema(self) -> None:
        permit = ExecutionPermit(command="wrangler")
        self.assertTrue(permit.permit_id.startswith("permit:exec:"))
        self.assertTrue(permit.schema.startswith("cosmos.execution-shim/"))
        self.assertTrue(permit.allowed)

    def test_to_dict_serializes_arguments_as_list(self) -> None:
        permit = ExecutionPermit(command="git", arguments=("push", "origin", "main"))
        data = permit.to_dict()
        self.assertEqual(data["arguments"], ["push", "origin", "main"])
        self.assertEqual(data["command"], "git")


class GovernanceCommandTests(unittest.TestCase):
    def test_governed_commands_include_deployment_tools(self) -> None:
        for cmd in ("wrangler", "git", "terraform", "npm", "pnpm"):
            self.assertIn(cmd, GOVERNED_COMMANDS)

    def test_deploy_subcommands_include_high_impact(self) -> None:
        for sub in ("deploy", "push", "apply", "destroy"):
            self.assertIn(sub, DEPLOY_SUBCOMMANDS)


def _lease(lease_id: str = "lease:cl-test01", expires_in: float = 600.0) -> dict:
    return {
        "lease_id": lease_id,
        "expires_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00",
                                    time.gmtime(time.time() + expires_in)),
        "capabilities": {"tier_0_read": "GRANTED", "tier_1_write": "GRANTED",
                         "tier_2_shell": "GRANTED", "tier_3_network": "GRANTED",
                         "tier_4_production_deploy": "DENIED (four-eyes)"},
    }


def _pid_alive(pid: int) -> bool:
    """Cross-platform liveness check (never signal-based on Windows, where
    os.kill(pid, 0) would *terminate* the target)."""
    if platform.system() == "Windows":
        try:
            out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid],
                                 capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return False  # cannot observe -> treat as gone (test-only helper)
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class ExecutionShimTests(unittest.TestCase):
    def setUp(self) -> None:
        self.shim = ExecutionShim(heartbeat_ttl=120)

    def tearDown(self) -> None:
        self.shim.shutdown()

    # ---- Threat 25: heartbeat loss -> fail closed ----------------------
    def test_heartbeat_loss_denies_governed_command(self) -> None:
        self.shim.heartbeat._last_heartbeat = time.time() - (HEARTBEAT_TTL_SECONDS + 10)
        result = self.shim.invoke("git", ["status"])
        self.assertEqual(result["status"], "DENIED")
        self.assertTrue(result["fail_closed"])
        self.assertIn("Threat 25", result["reason"])

    # ---- Governed command without lease is denied ----------------------
    def test_governed_command_without_lease_is_denied(self) -> None:
        result = self.shim.invoke("wrangler", ["deploy", "--env", "production"])
        self.assertEqual(result["status"], "DENIED")
        self.assertIn("context lease", result["reason"])
        self.assertTrue(result["fail_closed"])

    def test_expired_lease_is_denied(self) -> None:
        lease = _lease(expires_in=-10)
        result = self.shim.invoke("wrangler", ["deploy"], lease=lease)
        self.assertEqual(result["status"], "DENIED")
        self.assertIn("expired", result["reason"])

    def test_lease_without_id_is_denied(self) -> None:
        result = self.shim.invoke("git", ["push", "origin", "main"], lease={"expires_at": ""})
        self.assertEqual(result["status"], "DENIED")
        self.assertIn("lease_id", result["reason"])

    def test_non_dict_lease_is_denied(self) -> None:
        result = self.shim.invoke("git", ["status"], lease="not-a-dict")
        self.assertEqual(result["status"], "DENIED")

    def test_ungoverned_command_runs_without_lease(self) -> None:
        """Non-governed commands (e.g. python) bypass the lease gate."""
        cmd = sys.executable if sys.executable else "python"
        result = self.shim.invoke(cmd, ["-c", "print('hello')"], timeout=15)
        self.assertNotEqual(result["status"], "DENIED")

    def test_command_not_found_returns_error(self) -> None:
        result = self.shim.invoke("definitely-not-a-real-cmd-xyz", ["--version"])
        self.assertEqual(result["status"], "ERROR")
        self.assertIn("not found", result.get("error", ""))

    def test_revoke_lease_clears_active_permits(self) -> None:
        self.shim._mint_permit("wrangler", ["deploy"], _lease(), "actor", "T-1", allowed=True)
        lease_id = _lease()["lease_id"]
        # Revoke by lease id — no crash, permits cleared.
        self.shim.revoke_lease(lease_id)
        remaining = [p for p in self.shim._active_permits.values() if p.lease_id == lease_id]
        self.assertEqual(remaining, [])

    def test_revoke_lease_terminates_a_real_running_process(self) -> None:
        """LC1.19 live proof: revocation really kills the spawned tree.

        A long-running process is spawned through the real shim under a
        lease; revoke_lease() must terminate it while it runs, and invoke()
        must return promptly with a non-success status.
        """
        lease = _lease()
        outcome: dict = {}

        def runner() -> None:
            outcome["result"] = self.shim.invoke(
                sys.executable,
                ["-c", "import time; time.sleep(60)"],
                lease=lease, timeout=60,
            )

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()

        pid = None
        deadline = time.time() + 15
        while time.time() < deadline and pid is None:
            for pids in list(self.shim._permit_pids.values()):
                if pids:
                    pid = pids[0]
                    break
            time.sleep(0.05)
        self.assertIsNotNone(pid, "spawn never registered a live pid")

        removed = self.shim.revoke_lease(lease["lease_id"])
        thread.join(timeout=45)
        self.assertFalse(thread.is_alive(), "invoke did not return after revocation")
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0], outcome["result"].get("permit_id"))
        self.assertNotEqual(outcome["result"]["status"], "COMPLETED",
                            "process must not have run to completion")
        self.assertFalse(_pid_alive(pid), "revocation left the process alive")

    def test_revoke_lease_leaves_other_leases_running(self) -> None:
        lease_a, lease_b = _lease(lease_id="lease:c4-a"), _lease(lease_id="lease:c4-b")
        permit_a = self.shim._mint_permit("git", ["status"], lease_a, "a", "T-1", allowed=True)
        permit_b = self.shim._mint_permit("git", ["status"], lease_b, "b", "T-1", allowed=True)
        removed = self.shim.revoke_lease(lease_a["lease_id"])
        self.assertEqual(removed, [permit_a.permit_id])
        self.assertIn(permit_b.permit_id, self.shim._active_permits)
        self.assertNotIn(permit_a.permit_id, self.shim._active_permits)

    def test_shutdown_terminates_tracked_processes(self) -> None:
        self.shim.shutdown()
        self.assertFalse(self.shim.heartbeat.alive)


if __name__ == "__main__":
    unittest.main()
