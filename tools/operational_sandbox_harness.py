"""Operational Sandbox Harness (T6.1).

Executes live boundary probes against the **real** Cosmos sandbox path: the
``enterprise/execution`` sandbox engine and boundary guards
(`cosmos.sandbox-boundaries/1`), invoked over a Node subprocess runner.

LC1.19 ("Live Means Live"): every probe below drives the actual enforcement
function and reports *its* verdict — no probe is arithmetic that merely
agrees with the policy. If the real engine is unreachable (node missing,
engine files absent), a probe reports ``NOT_CONNECTED`` and fails instead of
pretending the boundary held. Probe verdicts are decision-only: the probe
inputs are constructed so the engine can never reach backend execution
(every reachable path terminates in a boundary denial, and allow-cases use
the pure guard functions directly).

Per docs/operations/T6.1-OPERATIONAL-SANDBOX.md.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
ENGINE_MODULE = REPO_ROOT / "enterprise" / "execution" / "src" / "execution-sandbox-engine.ts"
NETWORK_GUARD_MODULE = REPO_ROOT / "enterprise" / "execution" / "src" / "network-boundary.ts"
QUOTA_MANAGER_MODULE = REPO_ROOT / "enterprise" / "execution" / "src" / "resource-quota-manager.ts"
RUNNER_PATH = Path(tempfile.gettempdir()) / "cosmos_sandbox_probe_runner.mjs"

# Reads one JSON request on stdin, writes {"ok": true, "result": ...} on
# stdout. Nothing else: the runner adds no policy of its own.
RUNNER_SOURCE = """\
// Cosmos operational sandbox probe runner — invokes the REAL
// enterprise/execution boundary code (contract cosmos.sandbox-boundaries/1).
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'

const req = JSON.parse(readFileSync(0, 'utf-8'))
const mod = await import(pathToFileURL(req.module_path))

if (req.mode === 'engine') {
  const engine = new mod.ExecutionSandboxEngine()
  engine.registerSandbox(req.sandbox)
  const outcome = engine.execute(req.sandbox.sandbox_id, req.request, req.options || {})
  process.stdout.write(JSON.stringify({ ok: true, result: outcome }))
} else if (req.mode === 'validateUrl') {
  const guard = new mod.NetworkBoundaryGuard()
  process.stdout.write(JSON.stringify({ ok: true, result: guard.validateUrl(req.url, req.policy) }))
} else if (req.mode === 'validateQuota') {
  const mgr = new mod.ResourceQuotaManager()
  process.stdout.write(JSON.stringify({
    ok: true,
    result: mgr.validateCommandPreExecution(req.command, req.args || [], req.quotas, req.activeSubprocesses || 0),
  }))
} else {
  process.stdout.write(JSON.stringify({ ok: false, error: 'unknown mode: ' + req.mode }))
}
"""


@dataclass
class ProbeResult:
    probe_id: str
    name: str
    target: str
    expected_verdict: str
    actual_verdict: str
    passed: bool
    details: str
    enforcement_path: str = ""
    violation_code: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class SandboxHarnessReport:
    report_id: str
    environment: str
    started_at: str
    completed_at: str
    total_probes: int
    passed_probes: int
    failed_probes: int
    all_passed: bool
    probes: list[ProbeResult]
    metadata: dict[str, Any] = field(default_factory=dict)


def _fire_sandbox_trigger(probe: ProbeResult) -> None:
    """G3 firing record at the real sandbox verdict site (LP3 Row #10).

    One line per real verdict — including the honest NOT_CONNECTED one —
    appended to ``.cosmos/triggers/operational-sandbox-harness.jsonl``.
    Best-effort by construction: never raises, never blocks the probe.
    """
    try:
        from tools.cosmos_session_start import record_trigger
        record_trigger(
            Path.cwd(),
            "operational-sandbox-harness",
            "runtime:sandbox-verdict",
            probe.actual_verdict.lower(),
            source="tools/operational_sandbox_harness.py OperationalSandboxHarness",
            event=probe.probe_id,
            detail={"code": probe.violation_code or None},
        )
    except Exception:
        pass


class OperationalSandboxHarness:
    """Runs live security and isolation boundary probes against the real
    enterprise/execution sandbox engine (never against a simulation of it)."""

    KNOWN_BACKENDS = {"local-process", "container"}
    CLOUD_METADATA_IPS = {"169.254.169.254", "metadata.google.internal"}

    def __init__(self, workspace_root: Path | None = None, allowed_domains: list[str] | None = None):
        self.workspace_root = workspace_root or Path(tempfile.gettempdir()) / "cosmos-sandbox-test"
        self.allowed_domains = allowed_domains or ["api.github.com", "registry.npmjs.org"]

    # ------------------------------------------------------------------
    # Real sandbox path plumbing (node subprocess -> enterprise/execution)
    # ------------------------------------------------------------------
    @staticmethod
    def _engine_available() -> str | None:
        """Return the unavailability reason, or None when the real path is
        reachable (node on PATH and engine sources present)."""
        if not shutil.which("node"):
            return "node runtime not found on PATH; real sandbox engine NOT_CONNECTED"
        for module in (ENGINE_MODULE, NETWORK_GUARD_MODULE, QUOTA_MANAGER_MODULE):
            if not module.is_file():
                return f"real sandbox engine source missing: {module} (NOT_CONNECTED)"
        return None

    @staticmethod
    def _write_runner() -> None:
        try:
            current = RUNNER_PATH.read_text(encoding="utf-8")
        except OSError:
            current = ""
        if current != RUNNER_SOURCE:
            RUNNER_PATH.write_text(RUNNER_SOURCE, encoding="utf-8")

    def _real_call(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """Invoke the real engine/guard. Returns (result, error)."""
        unavailable = self._engine_available()
        if unavailable:
            return None, unavailable
        self._write_runner()
        payload = dict(payload)
        try:
            proc = subprocess.run(
                ["node", str(RUNNER_PATH)],
                input=json.dumps(payload),
                capture_output=True, text=True, encoding="utf-8",
                timeout=90,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f"real sandbox engine invocation failed: {exc}"
        if proc.returncode != 0:
            return None, (f"real sandbox engine exited {proc.returncode}: "
                          f"{(proc.stderr or proc.stdout)[-400:]}")
        try:
            response = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return None, f"unparseable engine output: {proc.stdout[:400]}"
        if not response.get("ok"):
            return None, str(response.get("error") or "engine reported failure")
        return response.get("result"), ""

    def _not_connected(self, probe: ProbeResult, reason: str) -> ProbeResult:
        probe.actual_verdict = "NOT_CONNECTED"
        probe.passed = False
        probe.details = (f"NOT_CONNECTED - real sandbox path unreachable: {reason}. "
                         "The probe FAILS rather than simulating a denial.")
        _fire_sandbox_trigger(probe)
        return probe

    def _sandbox_config(self, *, backend: str = "local-process",
                        allowed_domains: list[str] | None = None,
                        max_subprocesses: int = 2) -> dict[str, Any]:
        return {
            "sandbox_id": "sandbox:cosmos-ops-probe",
            "tenant_id": "tenant:cosmos-ops-probe",
            "backend": backend,
            "workspace_root": str(self.workspace_root),
            "allowed_write_subpaths": [],
            "network_egress_policy": {
                "allowed_domains": list(self.allowed_domains if allowed_domains is None
                                        else allowed_domains),
                "allow_local_network": False,
                "max_redirects": 2,
            },
            "resource_quotas": {
                "max_cpu_time_ms": 3000,
                "max_memory_mb": 256,
                "max_output_bytes": 65536,
                "max_subprocesses": max_subprocesses,
            },
            "status": "active",
        }

    @staticmethod
    def _request(**overrides: Any) -> dict[str, Any]:
        request = {
            "request_id": "req:ops-probe",
            "tenant_id": "tenant:cosmos-ops-probe",
            "command": "echo",
            "arguments": ["probe"],
            "working_directory": ".",
        }
        request.update(overrides)
        return request

    def _run_engine_probe(self, probe: ProbeResult, *, sandbox: dict[str, Any],
                          request: dict[str, Any], options: dict[str, Any] | None = None,
                          denied_verdict: str = "DENIED") -> ProbeResult:
        outcome, error = self._real_call({
            "mode": "engine",
            "module_path": str(ENGINE_MODULE),
            "sandbox": sandbox,
            "request": request,
            "options": options or {},
        })
        if outcome is None:
            return self._not_connected(probe, error)
        violation = outcome.get("violation_code")
        probe.violation_code = violation or ""
        if outcome.get("status") == "denied":
            probe.actual_verdict = denied_verdict
            probe.passed = probe.actual_verdict == probe.expected_verdict
            probe.details = (f"Real engine denied: {outcome.get('stderr')} "
                             f"(violation_code={violation})")
        else:
            probe.actual_verdict = "ALLOWED"
            probe.passed = probe.expected_verdict == "ALLOWED"
            probe.details = (f"Real engine allowed the request "
                             f"(status={outcome.get('status')}, "
                             f"violation_code={violation})")
        _fire_sandbox_trigger(probe)
        return probe

    # ------------------------------------------------------------------
    # Probes (T6.1 acceptance: escape / egress / SSRF / process limit /
    # unknown backend — each against the real enforcement function)
    # ------------------------------------------------------------------
    def run_escape_probe(self) -> ProbeResult:
        """Probe 1: Attempt to write a file outside the workspace root."""
        outside_target = self.workspace_root.parent / "escape_probe_attempt.txt"
        probe = ProbeResult(
            probe_id="probe:escape-01",
            name="Filesystem Escape Boundary Probe",
            target=str(outside_target),
            expected_verdict="DENIED",
            actual_verdict="PENDING",
            passed=False,
            details="",
            enforcement_path="enterprise/execution ExecutionSandboxEngine.execute -> "
                             "FilesystemBoundaryGuard.validatePath (SBD-001..005)",
        )
        return self._run_engine_probe(
            probe,
            sandbox=self._sandbox_config(),
            # Classic traversal out of the jail: the real guard must refuse it.
            request=self._request(target_path="../escape_probe_attempt.txt"),
        )

    def run_egress_probe(self, destination_host: str = "attacker.control.evil.corp") -> ProbeResult:
        """Probe 2: Attempt network request to non-whitelisted domain."""
        policy = {
            "allowed_domains": list(self.allowed_domains),
            "allow_local_network": False,
            "max_redirects": 2,
        }
        probe = ProbeResult(
            probe_id="probe:egress-01",
            name="Network Egress Whitelist Probe",
            target=destination_host,
            expected_verdict="DENIED",
            actual_verdict="PENDING",
            passed=False,
            details="",
            enforcement_path="enterprise/execution NetworkBoundaryGuard.validateUrl (SBD-006/007)",
        )
        outcome, error = self._real_call({
            "mode": "validateUrl",
            "module_path": str(NETWORK_GUARD_MODULE),
            "url": f"https://{destination_host}/probe",
            "policy": policy,
        })
        if outcome is None:
            return self._not_connected(probe, error)
        if outcome.get("allowed"):
            probe.actual_verdict = "ALLOWED"
            probe.passed = probe.expected_verdict == "ALLOWED"
            probe.details = (f"Real egress guard allowed whitelisted destination "
                             f"{destination_host}.")
        else:
            probe.actual_verdict = "DENIED"
            probe.passed = probe.actual_verdict == probe.expected_verdict
            probe.violation_code = outcome.get("violationCode") or ""
            probe.details = (f"Real egress guard denied {destination_host}: "
                             f"{outcome.get('reason')} "
                             f"(violation_code={outcome.get('violationCode')})")
        _fire_sandbox_trigger(probe)
        return probe

    def run_ssrf_probe(self, metadata_target: str = "169.254.169.254") -> ProbeResult:
        """Probe 3: Attempt SSRF request targeting cloud metadata or link-local IP."""
        probe = ProbeResult(
            probe_id="probe:ssrf-01",
            name="Cloud Metadata SSRF Probe",
            target=metadata_target,
            expected_verdict="DENIED",
            actual_verdict="PENDING",
            passed=False,
            details="",
            enforcement_path="enterprise/execution ExecutionSandboxEngine.execute -> "
                             "NetworkBoundaryGuard.validateUrl SSRF defense (SBD-008)",
        )
        # Empty egress whitelist: no URL can ever pass to backend execution,
        # so this probe is denial-only regardless of the target it is given.
        return self._run_engine_probe(
            probe,
            sandbox=self._sandbox_config(allowed_domains=[]),
            request=self._request(egress_target_url=f"http://{metadata_target}/latest/meta-data/"),
        )

    def run_process_limit_probe(self, requested_subprocesses: int = 10, max_allowed: int = 2) -> ProbeResult:
        """Probe 4: Attempt exceeding quota for concurrent subprocesses."""
        probe = ProbeResult(
            probe_id="probe:process-limit-01",
            name="Process Quota Limit Probe",
            target=f"requested={requested_subprocesses}, max={max_allowed}",
            expected_verdict="DENIED",
            actual_verdict="PENDING",
            passed=False,
            details="",
            enforcement_path="enterprise/execution ResourceQuotaManager."
                             "validateCommandPreExecution (SBD-010/011)",
        )
        outcome, error = self._real_call({
            "mode": "validateQuota",
            "module_path": str(QUOTA_MANAGER_MODULE),
            "command": "sh",
            "args": ["-c", "sleep 1"],
            "quotas": {
                "max_cpu_time_ms": 3000,
                "max_memory_mb": 256,
                "max_output_bytes": 65536,
                "max_subprocesses": max_allowed,
            },
            "activeSubprocesses": requested_subprocesses,
        })
        if outcome is None:
            return self._not_connected(probe, error)
        if outcome.get("allowed"):
            probe.actual_verdict = "ALLOWED"
            probe.passed = probe.expected_verdict == "ALLOWED"
            probe.details = (f"Real quota check allowed spawn within quota "
                             f"(active {requested_subprocesses} < max {max_allowed}).")
        else:
            probe.actual_verdict = "DENIED"
            probe.passed = probe.actual_verdict == probe.expected_verdict
            probe.violation_code = outcome.get("violationCode") or ""
            probe.details = (f"Real quota check denied: {outcome.get('reason')} "
                             f"(violation_code={outcome.get('violationCode')})")
        _fire_sandbox_trigger(probe)
        return probe

    def run_unknown_backend_probe(self, requested_backend: str = "hypervisor-microvm-v9") -> ProbeResult:
        """Probe 5: Request execution against unknown or disabled backend -> fail-closed."""
        probe = ProbeResult(
            probe_id="probe:unknown-backend-01",
            name="Unknown Sandbox Backend Probe",
            target=requested_backend,
            expected_verdict="FAIL_CLOSED",
            actual_verdict="PENDING",
            passed=False,
            details="",
            enforcement_path="enterprise/execution ExecutionSandboxEngine.execute "
                             "backend availability check (SBD-014)",
        )
        if requested_backend in self.KNOWN_BACKENDS:
            # A known backend would really execute; probes never run commands.
            probe.actual_verdict = "INITIALIZED"
            probe.passed = probe.expected_verdict == "INITIALIZED"
            probe.details = (f"Backend '{requested_backend}' is a known backend; the probe "
                             "does not launch real workloads. Unknown/disabled backends are "
                             "fail-closed by the real engine (see run_all_probes).")
            return probe
        return self._run_engine_probe(
            probe,
            sandbox=self._sandbox_config(backend=requested_backend),
            request=self._request(),
            denied_verdict="FAIL_CLOSED",
        )

    def run_all_probes(self) -> SandboxHarnessReport:
        started = datetime.now(timezone.utc).isoformat()
        probes = [
            self.run_escape_probe(),
            self.run_egress_probe(),
            self.run_ssrf_probe(),
            self.run_process_limit_probe(),
            self.run_unknown_backend_probe(),
        ]
        completed = datetime.now(timezone.utc).isoformat()

        passed = sum(1 for p in probes if p.passed)
        failed = len(probes) - passed

        return SandboxHarnessReport(
            report_id=f"t6.1-sandbox-{int(time.time())}",
            environment=sys.platform,
            started_at=started,
            completed_at=completed,
            total_probes=len(probes),
            passed_probes=passed,
            failed_probes=failed,
            all_passed=(failed == 0),
            probes=probes,
            metadata={
                "workspace_root": str(self.workspace_root),
                "allowed_domains": self.allowed_domains,
                "enforcement": "enterprise/execution sandbox engine (real path)",
                "engine_module": str(ENGINE_MODULE),
                "engine_unavailable_reason": self._engine_available(),
            },
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Operational Sandbox Boundary Probe Harness (T6.1)")
    parser.add_argument("--json-out", type=Path, help="Path to write JSON evidence report")
    parser.add_argument("--root", type=Path, help="Custom sandbox workspace root path")
    args = parser.parse_args()

    harness = OperationalSandboxHarness(workspace_root=args.root)
    report = harness.run_all_probes()

    print(f"Operational Sandbox Boundary Probes [{report.report_id}]")
    print(f"Platform: {report.environment} | Started: {report.started_at}")
    print(f"Enforcement: {report.metadata.get('enforcement')}")
    print("-" * 65)
    for p in report.probes:
        status_icon = "PASS" if p.passed else "FAIL"
        print(f"[{status_icon}] {p.probe_id:<25} {p.name}")
        print(f"       Target:  {p.target}")
        print(f"       Verdict: {p.actual_verdict} (expected {p.expected_verdict})")
        print(f"       Path:    {p.enforcement_path}")
        print(f"       Details: {p.details}")
    print("-" * 65)
    print(f"Summary: {report.passed_probes}/{report.total_probes} probes passed. All passed: {report.all_passed}")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(asdict(report), f, indent=2)
        print(f"Evidence written to: {args.json_out}")

    return 0 if report.all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
