"""Focused tests for the supply-chain security gate (LC1.32 LP6 / G8 row 1).

Proves the entry point resolves, runs, and enforces:
  * liveness: the real repository passes the gate end to end (subprocess),
  * enforcement: each tampered fixture fails closed with exit code 1,
  * advisories are surfaced without failing the gate,
  * the SBOM inventory is deterministic.
"""

from __future__ import annotations

import contextlib
import io
import json
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

try:  # unittest discover -s runtime/tests
    from tools.cosmos_supply_chain_gate import _collect, build_sbom, main as gate_main, run_gate
except ImportError:  # pragma: no cover - distribution import guard
    raise unittest.SkipTest("tools.cosmos_supply_chain_gate is a private monorepo module not present in this distribution")

GATE_SCRIPT = REPO_ROOT / "tools" / "cosmos_supply_chain_gate.py"

VALID_INTEGRITY = "sha512-" + "A" * 86 + "=="

SECURITY_TEMPLATE = """# Security Policy

## 1. Reporting a Vulnerability

Do not open a public issue. Report vulnerabilities privately through GitHub
Private Vulnerability Reporting.

## 2. Coordinated Disclosure Policy

We will acknowledge receipt of your vulnerability report within **48 hours**.
"""

LOCK_TEMPLATE = """lockfileVersion: '9.0'

importers:
  .:
    devDependencies:
      vitest:
        specifier: 3.2.4
        version: 3.2.4

packages:
  vitest@3.2.4:
    resolution: {integrity: %s}
"""

MANIFEST_TEMPLATE = {
    "name": "@cosmos/test-fixture",
    "version": "1.0.0",
    "license": "Apache-2.0",
    "devDependencies": {"vitest": "3.2.4"},
}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _minimal_repo(root: Path) -> None:
    _write(root / "LICENSE", "Apache License 2.0\n")
    _write(root / "SECURITY.md", SECURITY_TEMPLATE)
    _write(root / "package.json", json.dumps(MANIFEST_TEMPLATE, indent=2))
    _write(root / "pnpm-lock.yaml", LOCK_TEMPLATE % VALID_INTEGRITY)


class SupplyChainGateFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-supply-chain-gate-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        _minimal_repo(self.root)

    def _run(self) -> tuple[int, dict]:
        with contextlib.redirect_stdout(io.StringIO()):
            code = gate_main(["--root", str(self.root)])
        return code, run_gate(self.root)

    def test_clean_fixture_passes(self) -> None:
        code, report = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["violations"], 0)
        self.assertEqual(
            [check["id"] for check in report["checks"]],
            ["license-policy", "dependency-pinning", "sbom", "vulnerability-response"],
        )
        self.assertTrue(all(check["passed"] for check in report["checks"]))

    def test_prohibited_license_is_a_violation(self) -> None:
        manifest = dict(MANIFEST_TEMPLATE, license="GPL-3.0-only")
        _write(self.root / "package.json", json.dumps(manifest, indent=2))
        code, report = self._run()
        self.assertEqual(code, 1)
        self.assertEqual(report["verdict"], "FAIL")
        failing = next(c for c in report["checks"] if c["id"] == "license-policy")
        self.assertFalse(failing["passed"])
        self.assertTrue(any("prohibited license GPL-3.0-only" in v for v in failing["violations"]))

    def test_unlicensed_manifest_is_a_violation(self) -> None:
        manifest = {k: v for k, v in MANIFEST_TEMPLATE.items() if k != "license"}
        _write(self.root / "package.json", json.dumps(manifest, indent=2))
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "license-policy")
        self.assertTrue(any("unlicensed" in v for v in failing["violations"]))

    def test_stale_lockfile_is_a_violation(self) -> None:
        manifest = dict(MANIFEST_TEMPLATE, devDependencies={"vitest": "9.9.9"})
        _write(self.root / "package.json", json.dumps(manifest, indent=2))
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "dependency-pinning")
        self.assertFalse(failing["passed"])
        joined = " ".join(failing["violations"])
        self.assertIn("stale lockfile", joined)
        self.assertIn("missing from lockfile", joined)

    def test_non_sha512_integrity_is_a_violation(self) -> None:
        _write(
            self.root / "pnpm-lock.yaml",
            (LOCK_TEMPLATE % "sha1-deadbeefcafe").replace(
                "{integrity: sha1-deadbeefcafe}", "{integrity: sha1-deadbeefcafe}"
            ),
        )
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "dependency-pinning")
        self.assertTrue(any("not a sha512 hash" in v for v in failing["violations"]))

    def test_missing_lockfile_version_is_a_violation(self) -> None:
        text = (LOCK_TEMPLATE % VALID_INTEGRITY).replace("lockfileVersion: '9.0'\n", "")
        _write(self.root / "pnpm-lock.yaml", text)
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "dependency-pinning")
        self.assertTrue(any("no lockfileVersion" in v for v in failing["violations"]))

    def test_enterprise_package_without_lockfile_is_a_violation(self) -> None:
        _write(
            self.root / "enterprise" / "widget" / "package.json",
            json.dumps(
                {"name": "@cosmos/widget", "version": "0.0.1", "license": "Apache-2.0"},
                indent=2,
            ),
        )
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "dependency-pinning")
        self.assertTrue(any("enterprise package has no pnpm-lock.yaml" in v for v in failing["violations"]))

    def test_unlocked_non_enterprise_manifest_is_advisory_not_violation(self) -> None:
        _write(
            self.root / "plugins" / "loose" / "package.json",
            json.dumps(
                {
                    "name": "@cosmos/loose",
                    "version": "0.0.1",
                    "license": "Apache-2.0",
                    "dependencies": {"left-pad": "^1.3.0"},
                },
                indent=2,
            ),
        )
        code, report = self._run()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["verdict"], "PASS")
        self.assertTrue(any("not lockfile-pinned" in a for a in report["advisories"]))

    def test_missing_security_policy_is_a_violation(self) -> None:
        (self.root / "SECURITY.md").unlink()
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "vulnerability-response")
        self.assertTrue(any("no vulnerability response policy" in v for v in failing["violations"]))

    def test_missing_disclosure_policy_is_a_violation(self) -> None:
        text = SECURITY_TEMPLATE.replace("## 2. Coordinated Disclosure Policy", "## 2. Something Else")
        _write(self.root / "SECURITY.md", text)
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "vulnerability-response")
        self.assertTrue(any("coordinated disclosure" in v for v in failing["violations"]))

    def test_sbom_is_deterministic_and_scoped(self) -> None:
        report = run_gate(self.root)
        found = _collect(self.root)
        sbom_a = build_sbom(self.root, found)
        sbom_b = build_sbom(self.root, found)
        self.assertEqual(sbom_a, sbom_b)
        self.assertEqual(json.dumps(sbom_a, sort_keys=True), json.dumps(sbom_b, sort_keys=True))
        self.assertEqual(sbom_a["schema"], "cosmos.supply-chain-sbom/1")
        self.assertEqual([p["path"] for p in sbom_a["packages"]], ["package.json"])
        self.assertEqual(sbom_a["packages"][0]["license"], "Apache-2.0")
        self.assertEqual(len(sbom_a["lockfiles"]), 1)
        self.assertEqual(len(sbom_a["lockfiles"][0]["sha256"]), 64)
        self.assertEqual(report["verdict"], "PASS")

    def test_bad_root_is_usage_error(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = gate_main(["--root", str(self.root / "does-not-exist")])
        self.assertEqual(code, 2)


class SupplyChainGateLivenessTests(unittest.TestCase):
    """Machine-provable entry point: the command resolves, runs, and passes on the real tree."""

    def test_entry_point_runs_and_passes_on_real_repository(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(GATE_SCRIPT), "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["schema"], "cosmos.supply-chain-gate/1")
        self.assertEqual(report["capability"], "supply-chain-security")
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["violations"], 0)
        self.assertGreaterEqual(report["checks"][2]["packages"], 20)
        self.assertGreaterEqual(report["checks"][2]["lockfiles"], 7)


if __name__ == "__main__":
    unittest.main()
