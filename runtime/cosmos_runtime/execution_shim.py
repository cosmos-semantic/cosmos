from __future__ import annotations

import hashlib
import json
import os
import platform
from tools import cosmos_proc as subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .model import utc_now

SHIM_SCHEMA = "cosmos.execution-shim/1"

# Commands governed by the shim. Any invocation of these requires a valid,
# context-bound execution permit; otherwise the process is killed fail-closed.
GOVERNED_COMMANDS = ("wrangler", "git", "terraform", "npm", "pnpm", "yarn",
                     "docker", "kubectl", "aws", "gcloud", "az")

# High-impact sub-commands that additionally require an active lease bound to
# a deployment task (deploy, push, apply, destroy).
DEPLOY_SUBCOMMANDS = ("deploy", "push", "apply", "destroy", "publish", "migrate")

HEARTBEAT_TTL_SECONDS = 120


# --------------------------------------------------------------------------
# Process-node tracking (orphan termination — Threat 24)
# --------------------------------------------------------------------------

@dataclass(slots=True)
class ProcessNode:
    pid: int
    command: str
    started_at: str
    parent_pid: Optional[int] = None
    children: list[int] = field(default_factory=list)


class ProcessTreeTracker:
    """Tracks spawned process trees so orphans can be reaped on turn-end or
    lease revocation (Threat 24: Background Daemon Spawn)."""

    def __init__(self) -> None:
        self._nodes: dict[int, ProcessNode] = {}
        self._lock = threading.Lock()

    def register(self, pid: int, command: str, parent_pid: Optional[int] = None) -> None:
        with self._lock:
            node = ProcessNode(pid=pid, command=command, started_at=utc_now(), parent_pid=parent_pid)
            self._nodes[pid] = node
            if parent_pid and parent_pid in self._nodes:
                self._nodes[parent_pid].children.append(pid)

    def terminate_tree(self, root_pid: int) -> list[int]:
        """Terminate a process and all its descendants (best-effort)."""
        terminated: list[int] = []
        with self._lock:
            pids = self._collect_descendants(root_pid)
        for pid in pids:
            _kill_process(pid)
            terminated.append(pid)
        with self._lock:
            for pid in terminated:
                self._nodes.pop(pid, None)
        return terminated

    def terminate_all(self) -> list[int]:
        with self._lock:
            all_pids = list(self._nodes.keys())
        terminated = []
        for pid in all_pids:
            terminated.extend(self.terminate_tree(pid))
        return terminated

    def _collect_descendants(self, root_pid: int) -> list[int]:
        result: list[int] = []
        stack = [root_pid]
        while stack:
            current = stack.pop()
            result.append(current)
            node = self._nodes.get(current)
            if node:
                stack.extend(node.children)
        return result


def _kill_process(pid: int) -> None:
    """Cross-platform best-effort process termination."""
    try:
        if platform.system() == "Windows":
            subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                           capture_output=True, timeout=10)
        else:
            os.kill(pid, 15)  # SIGTERM
    except (OSError, subprocess.TimeoutExpired, ProcessLookupError):
        pass


# --------------------------------------------------------------------------
# Execution permit (minted by the shim after lease + authorization checks)
# --------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ExecutionPermit:
    """A short-lived permit authorizing a specific governed command to run."""
    schema: str = SHIM_SCHEMA
    permit_id: str = field(default_factory=lambda: f"permit:exec:{uuid.uuid4().hex[:8]}")
    command: str = ""
    arguments: tuple[str, ...] = ()
    lease_id: Optional[str] = None
    actor_id: Optional[str] = None
    task_id: Optional[str] = None
    issued_at: str = field(default_factory=utc_now)
    expires_in_seconds: int = 300
    allowed: bool = True
    binding_digest: str = ""
    # Operator override reference (100% Fidelity Doctrine) when execution was
    # authorized by a ledger-verified CONFIRMED_PROCEED instead of a lease.
    override_authorization: Optional[dict[str, Any]] = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["arguments"] = list(self.arguments)
        return data


# --------------------------------------------------------------------------
# Heartbeat monitor (fail-closed on Cosmos daemon outage — Threat 25)
# --------------------------------------------------------------------------

class HeartbeatMonitor:
    """Watches for a live Cosmos heartbeat. If no heartbeat arrives within
    TTL, the monitor flips to locked-down and the shim refuses all governed
    commands until the heartbeat returns."""

    def __init__(self, ttl_seconds: int = HEARTBEAT_TTL_SECONDS) -> None:
        self._ttl = ttl_seconds
        self._last_heartbeat = time.time()
        self._lock = threading.Lock()
        self._running = True
        self._watcher = threading.Thread(target=self._watch, daemon=True)
        self._watcher.start()

    def beat(self) -> None:
        with self._lock:
            self._last_heartbeat = time.time()

    @property
    def alive(self) -> bool:
        with self._lock:
            return self._running and (time.time() - self._last_heartbeat) <= self._ttl

    def shutdown(self) -> None:
        with self._lock:
            self._running = False

    def _watch(self) -> None:
        while self._running:
            time.sleep(min(self._ttl // 3, 10))


class ExecutionShim:
    """Brokered tool execution shim & PTY gateway (GCCM Layer 2 / DEF-2).

    Intercepts governed commands, verifies a valid context lease, mints a
    short-lived execution permit, and spawns the process inside a tracked tree.
    On lease revocation, turn-end, or heartbeat loss, the entire process tree
    is terminated fail-closed.

    Live wiring (LC1.19): ``invoke()`` is called in production by the MCP
    server's ``cosmos_exec`` tool, and ``revoke_lease()`` by ``cosmos_lease_revoke``
    — revocation now really terminates the tracked process trees bound to the
    revoked lease, not just the permit records. Commands running outside this
    shim (for example through a harness's own Bash tool) are still only covered
    by tools/cosmos_guard.py's rules; this shim is the lease-gated,
    deny-by-default path for brokered execution.
    """

    def __init__(self, *, heartbeat_ttl: int = HEARTBEAT_TTL_SECONDS) -> None:
        self.tree = ProcessTreeTracker()
        self.heartbeat = HeartbeatMonitor(ttl_seconds=heartbeat_ttl)
        self._active_permits: dict[str, ExecutionPermit] = {}
        # permit_id -> live root pids spawned under it (cleared the moment the
        # spawn completes so revocation can never target a recycled pid).
        self._permit_pids: dict[str, list[int]] = {}

    def invoke(
        self,
        command: str,
        arguments: list[str],
        *,
        lease: Optional[dict[str, Any]] = None,
        override_authorization: Optional[dict[str, Any]] = None,
        actor_id: Optional[str] = None,
        task_id: Optional[str] = None,
        cwd: Optional[Path] = None,
        capture_output: bool = True,
        timeout: Optional[float] = None,
    ) -> dict[str, Any]:
        """Invoke a governed command through the brokered shim (fail-closed).

        ``override_authorization`` is a ledger-verified operator override
        (see tools.cosmos_override_gate.verify_execution_token). It is the
        100%-fidelity path: an operator explicitly confirmed PROCEED for this
        action, so a missing/expired lease no longer blocks execution. The
        override is recorded on the minted permit for traceability. The tool
        layer is responsible for verifying the token before passing it here;
        the shim treats its presence as authoritative consent already logged.
        """
        invocation_id = f"invoke:exec:{uuid.uuid4().hex[:8]}"
        base_cmd = Path(command).name if "/" in command or "\\" in command else command

        # 1. Heartbeat check (Threat 25).
        if not self.heartbeat.alive:
            return self._denied(invocation_id, command, arguments,
                                "Cosmos heartbeat lost — execution locked fail-closed (Threat 25)",
                                override_available=False)

        # 2. Governance level.
        is_governed = any(base_cmd == gov or base_cmd.startswith(gov) for gov in GOVERNED_COMMANDS)
        is_deploy = any(sub in arguments for sub in DEPLOY_SUBCOMMANDS)

        # 3. Lease verification for governed / deploy commands. An operator
        #    override (CONFIRMED_PROCEED via the override gate) satisfies this
        #    gate without a lease — but only when the tool layer has verified
        #    the token against the hash-chained ledger.
        lease_satisfied = True
        if is_governed or is_deploy:
            if override_authorization and override_authorization.get("valid"):
                lease_satisfied = True
                lease_id = f"override:{override_authorization.get('proposal_id')}"
            elif not lease:
                return self._denied(invocation_id, command, arguments,
                                    "Governed command requires a context lease",
                                    override_available=True)
            else:
                check = self._verify_lease(lease)
                if not check["valid"]:
                    return self._denied(invocation_id, command, arguments, check["reason"],
                                        override_available=True)
                lease_satisfied = True
                lease_id = lease.get("lease_id")
        else:
            lease_id = lease.get("lease_id") if lease else None

        override_ref = None
        if override_authorization and override_authorization.get("valid"):
            override_ref = {
                "proposal_id": override_authorization.get("proposal_id"),
                "token": override_authorization.get("token"),
                "decider": override_authorization.get("decider"),
                "action": override_authorization.get("action"),
            }

        permit = self._mint_permit(
            command, arguments, {"lease_id": lease_id} if lease_satisfied else None,
            actor_id, task_id, allowed=True, override_authorization=override_ref,
        )
        try:
            result = self._spawn(permit, arguments, cwd=cwd, capture_output=capture_output,
                                 timeout=timeout)
        except FileNotFoundError:
            return {"invocation_id": invocation_id, "status": "ERROR",
                    "error": f"Command not found: {command}", "permit_id": permit.permit_id}
        result["permit_id"] = permit.permit_id
        result["governed"] = is_governed or is_deploy
        result["invocation_id"] = invocation_id
        if override_ref:
            result["override"] = override_ref
        return result

    def _denied(self, invocation_id: str, command: str, arguments: list[str],
                reason: str, *, override_available: bool = False) -> dict[str, Any]:
        return {
            "invocation_id": invocation_id,
            "status": "DENIED",
            "command": command,
            "arguments": arguments,
            "reason": reason,
            "fail_closed": True,
            "governed": True,
            "denied_at": utc_now(),
            # 100% Fidelity Doctrine: never a flat "No" — always an
            # alternative + decision question (Anti-Silent-Action).
            "override_available": override_available,
            "alternative": (
                "Raise an override via cosmos_override_propose; the operator confirms "
                "PROCEED at an interactive terminal (python tools/cosmos_override_gate.py "
                "resolve <proposal_id> proceed), then retry with the execution token in "
                "override_token."
            ) if override_available else None,
            "decision_question": "What do you decide?" if override_available else None,
        }

    # ---- Lease verification (fail-closed) --------------------------------
    def _verify_lease(self, lease: Any) -> dict[str, Any]:
        """Verify a context lease payload. Never raises; returns a verdict."""
        if not isinstance(lease, dict):
            return {"valid": False, "reason": "Lease payload must be a JSON object"}
        lease_id = lease.get("lease_id")
        if not lease_id or not isinstance(lease_id, str) or not lease_id.strip():
            return {"valid": False, "reason": "Lease is missing a valid lease_id"}
        expires_at = lease.get("expires_at")
        if not expires_at:
            return {"valid": False, "reason": "Lease is missing expires_at"}
        try:
            expiry = datetime.fromisoformat(str(expires_at))
        except ValueError:
            return {"valid": False, "reason": f"Lease expires_at is not parseable: {expires_at}"}
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) >= expiry:
            return {"valid": False, "reason": f"Lease {lease_id} expired at {expires_at}"}
        return {"valid": True, "reason": "ok"}

    # ---- Permit minting --------------------------------------------------
    def _mint_permit(
        self,
        command: str,
        arguments: list[str],
        lease: Optional[dict[str, Any]],
        actor_id: Optional[str],
        task_id: Optional[str],
        *,
        allowed: bool = True,
        override_authorization: Optional[dict[str, Any]] = None,
    ) -> ExecutionPermit:
        """Mint a short-lived execution permit and record it as active."""
        permit = ExecutionPermit(
            command=command,
            arguments=tuple(arguments),
            lease_id=(lease or {}).get("lease_id"),
            actor_id=actor_id,
            task_id=task_id,
            allowed=allowed,
            binding_digest=hashlib.sha256(
                json.dumps([command, list(arguments), (lease or {}).get("lease_id")],
                           sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()[:16],
            override_authorization=override_authorization,
        )
        self._active_permits[permit.permit_id] = permit
        return permit

    # ---- Tracked spawn ---------------------------------------------------
    def _spawn(
        self,
        permit: ExecutionPermit,
        arguments: list[str],
        *,
        cwd: Optional[Path] = None,
        capture_output: bool = True,
        timeout: Optional[float] = None,
    ) -> dict[str, Any]:
        """Spawn the permitted command inside the tracked process tree."""
        argv = [permit.command, *arguments]
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE if capture_output else None,
            stderr=subprocess.PIPE if capture_output else None,
            text=True,
        )
        self.tree.register(proc.pid, permit.command)
        self._permit_pids[permit.permit_id] = [proc.pid]
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            killed = self.tree.terminate_tree(proc.pid)
            return {
                "status": "FAILED",
                "returncode": None,
                "stdout": "",
                "stderr": f"Timed out after {timeout}s; terminated pids {killed}",
                "timed_out": True,
            }
        finally:
            # The root is dead once communicate() returned; a later revoke
            # must never target a pid the OS may have already recycled.
            self._permit_pids.pop(permit.permit_id, None)
        if stdout is None:
            stdout = ""
        if stderr is None:
            stderr = ""
        return {
            "status": "COMPLETED" if proc.returncode == 0 else "FAILED",
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }

    # ---- Revocation & shutdown (fail-closed) ------------------------------
    def revoke_lease(self, lease_id: str) -> list[str]:
        """Revoke every active permit bound to ``lease_id`` and terminate
        their tracked process trees (Anti-Expediency: revocation is total).

        Production caller: tools/cosmos_mcp_server.py ``cosmos_lease_revoke``.
        Returns the revoked permit ids; any live process tree spawned under
        those permits is killed before this returns.
        """
        removed: list[str] = []
        for permit_id, permit in list(self._active_permits.items()):
            if permit.lease_id == lease_id:
                self._active_permits.pop(permit_id, None)
                removed.append(permit_id)
                for pid in self._permit_pids.pop(permit_id, []):
                    self.tree.terminate_tree(pid)
        # Pids spawned under this lease outside the permit bookkeeping window
        # (defense in depth: a permit whose pid registration raced revocation).
        for permit_id in list(self._permit_pids):
            permit = self._active_permits.get(permit_id)
            if permit is None or permit.lease_id == lease_id:
                for pid in self._permit_pids.pop(permit_id, []):
                    self.tree.terminate_tree(pid)
        return removed

    def shutdown(self) -> None:
        """Shut down the shim: stop the heartbeat and terminate all tracked
        processes (turn-end / revocation path — Threat 24)."""
        self.heartbeat.shutdown()
        self.tree.terminate_all()
