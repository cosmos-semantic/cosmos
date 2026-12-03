"""Focused tests for the packaging & billing policy gate (LC1.32 LP6 / G8 row 2).

Proves the entry point resolves, runs, and enforces:
  * liveness: the real repository passes the gate end to end (subprocess),
  * enforcement: missing tier, missing free-tier guarantee, a free-tier command
    dropped from the local CLI dispatch, and an injected paywall enforcement
    construct each fail closed with exit code 1,
  * prose that merely *describes* a paywall is not flagged (false-positive
    resistance against the real repository's curation copy).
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
    from tools.cosmos_packaging_billing_gate import (
        check_no_local_paywall,
        main as gate_main,
        run_gate,
    )
except ImportError:  # pragma: no cover - distribution import guard
    raise unittest.SkipTest(
        "tools.cosmos_packaging_billing_gate is a private monorepo module not present in this distribution"
    )

GATE_SCRIPT = REPO_ROOT / "tools" / "cosmos_packaging_billing_gate.py"

MATRIX_TEMPLATE = """# P7.04 — Packaging Matrix

## 1. Tier definitions

### Community (free, open-source)

Local capabilities are free.

### Team Cloud (paid)

Seat-based.

### Enterprise (paid, annual contract)

Site license.

## 3. Free tier guarantees

The following are **never billed**, in any tier, for any reason.
"""

BILLING_TEMPLATE = """# P7.04 — Billing Policy

## 1. Billing principles

Local Worlds are always free.
Export is always free.

## 5. Free tier guarantees

The following are **never billed**, in any tier:

1. Local World creation, reading, writing, and export.
"""

CLI_TEMPLATE = '''"""Fixture local CLI."""
import argparse


def build_parser():
    parser = argparse.ArgumentParser(prog="cosmos")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="x")
    open_ = sub.add_parser("open", help="x")
    status_ = sub.add_parser("status", help="x")
    validate = sub.add_parser("validate", help="x")
    doctor = sub.add_parser("doctor", help="x")
    delta = sub.add_parser("delta", help="x")
    report_ = sub.add_parser("report", help="x")
    return parser
'''


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _minimal_repo(root: Path) -> None:
    _write(root / "docs" / "verification" / "COSMOS-1.6-P7.04-PACKAGING-MATRIX.md", MATRIX_TEMPLATE)
    _write(root / "docs" / "verification" / "COSMOS-1.6-P7.04-BILLING-POLICY.md", BILLING_TEMPLATE)
    _write(root / "tools" / "cosmos.py", CLI_TEMPLATE)
    (root / "integrations" / "model-gateways" / "local").mkdir(parents=True, exist_ok=True)


class PackagingBillingGateFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-packaging-billing-gate-")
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
            ["tier-policy", "free-tier-surfaces", "no-local-paywall"],
        )

    def test_missing_tier_definition_is_a_violation(self) -> None:
        matrix = MATRIX_TEMPLATE.replace("### Team Cloud (paid)", "### Something Else")
        _write(self.root / "docs" / "verification" / "COSMOS-1.6-P7.04-PACKAGING-MATRIX.md", matrix)
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "tier-policy")
        self.assertTrue(any("tier definition missing: Team Cloud" in v for v in failing["violations"]))

    def test_missing_export_guarantee_is_a_violation(self) -> None:
        billing = BILLING_TEMPLATE.replace("Export is always free.", "Export may be billed.")
        _write(self.root / "docs" / "verification" / "COSMOS-1.6-P7.04-BILLING-POLICY.md", billing)
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "tier-policy")
        self.assertTrue(any("'export is always free' guarantee missing" in v for v in failing["violations"]))

    def test_missing_billing_policy_is_a_violation(self) -> None:
        (self.root / "docs" / "verification" / "COSMOS-1.6-P7.04-BILLING-POLICY.md").unlink()
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "tier-policy")
        self.assertTrue(any("billing policy missing" in v for v in failing["violations"]))

    def test_free_tier_command_dropped_from_dispatch_is_a_violation(self) -> None:
        cli = CLI_TEMPLATE.replace('sub.add_parser("doctor", help="x")\n', "")
        _write(self.root / "tools" / "cosmos.py", cli)
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "free-tier-surfaces")
        self.assertTrue(any("`doctor` not registered" in v for v in failing["violations"]))

    def test_missing_local_gateway_surface_is_a_violation(self) -> None:
        import shutil

        shutil.rmtree(self.root / "integrations")
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "free-tier-surfaces")
        self.assertTrue(any("model-gateways/local" in v for v in failing["violations"]))

    def test_injected_paywall_enforcement_is_a_violation(self) -> None:
        _write(
            self.root / "tools" / "evil_billing.py",
            'def gate(user):\n    if require_payment(user):\n        return "blocked"\n',
        )
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "no-local-paywall")
        self.assertFalse(failing["passed"])
        self.assertTrue(any("evil_billing.py" in v and "require_payment" in v for v in failing["violations"]))

    def test_paywall_identifier_assignment_is_a_violation(self) -> None:
        _write(self.root / "scripts" / "tiers.py", 'PAYWALL_GATE = True\n')
        code, report = self._run()
        self.assertEqual(code, 1)
        failing = next(c for c in report["checks"] if c["id"] == "no-local-paywall")
        self.assertTrue(any("tiers.py" in v and "paywall" in v for v in failing["violations"]))

    def test_descriptive_prose_is_not_flagged(self) -> None:
        # The real repository's curation copy *describes* a paywall without
        # enforcing one; enforcement-shaped matching must not flag it.
        _write(
            self.root / "tools" / "curator.py",
            'DESCRIPTION = "Paywalls model access behind monthly subscriptions and proprietary cloud routers."\n',
        )
        code, report = self._run()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["verdict"], "PASS")

    def test_demo_prose_mentioning_stripe_is_not_a_paywall_violation(self) -> None:
        # Review Focus #2 / live defect: a demo script under scripts/demo/ that
        # merely *describes* a fictional project using Stripe must not trip the
        # no-local-paywall check. Only SDK-shaped constructs are enforcement.
        _write(
            self.root / "scripts" / "demo" / "fictional_project.py",
            '''
"""Demo: the fictional "Cosmos Billing Playground" sample app.

This sample project is a tiny task tracker. In the real product the paid team
tier is billed through Stripe, but that integration lives in the hosted cloud
service and is outside the scope of this local, always-free demo. This file
only prints a few rows of sample data and never talks to Stripe.
"""

DEMO_NOTE = "Stripe handles card payments for the hosted service; this demo is free."
''',
        )
        violations = check_no_local_paywall(self.root)
        self.assertEqual(violations, [])
        code, report = self._run()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["verdict"], "PASS")

    def test_real_stripe_sdk_construct_in_local_path_still_fails(self) -> None:
        # Review Focus #2 positive control: tightening the stripe pattern must
        # NOT disable real paywall detection. Import calls, Stripe SDK API
        # references, and require_payment() in tools/ and scripts/ all fail.
        _write(
            self.root / "tools" / "billing_probe.py",
            'import stripe\nstripe.api_key = "sk_test_demo"\n',
        )
        _write(
            self.root / "scripts" / "charge_probe.py",
            'pi = stripe.PaymentIntent.create(amount=100, currency="usd")\n',
        )
        _write(
            self.root / "scripts" / "gate_probe.py",
            'def checkout(user):\n    if require_payment(user):\n        return "blocked"\n',
        )
        violations = check_no_local_paywall(self.root)
        self.assertTrue(any("tools/billing_probe.py" in v and "stripe" in v for v in violations), violations)
        self.assertTrue(
            any("scripts/charge_probe.py" in v and "stripe" in v for v in violations),
            violations,
        )
        self.assertTrue(
            any("scripts/gate_probe.py" in v and "require_payment" in v for v in violations),
            violations,
        )
        _, report = self._run()
        self.assertEqual(report["verdict"], "FAIL")

    # X-144: one focused fixture per Stripe SDK import form, so a regression in
    # one form cannot hide behind a combined fixture.
    def _assert_stripe_violation(self, relpath: str, source: str, line: int = 1) -> None:
        _write(self.root / relpath, source)
        violations = check_no_local_paywall(self.root)
        matching = [v for v in violations if v.startswith(f"{relpath}:{line}:")]
        self.assertTrue(matching, f"expected {relpath}:{line} to be reported, got {violations}")
        self.assertTrue(any("stripe" in v for v in matching), matching)
        code, report = self._run()
        self.assertEqual(code, 1, report)
        self.assertEqual(report["verdict"], "FAIL")
        failing = next(c for c in report["checks"] if c["id"] == "no-local-paywall")
        self.assertFalse(failing["passed"])
        self.assertTrue(any(relpath in v for v in failing["violations"]))

    def test_stripe_python_static_import_fails(self) -> None:
        self._assert_stripe_violation("scripts/stripe_import.py", "import stripe\n")

    def test_stripe_python_dotted_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_dotted_import.py", "import stripe.api_resources\n"
        )

    def test_stripe_python_multi_module_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_multi_module_import.py",
            "import os, stripe.api_resources as api\n",
        )

    def test_stripe_python_from_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_from_import.py",
            "from stripe.api_resources import PaymentIntent\n",
        )

    def test_stripe_python_import_module_dynamic_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_import_module.py",
            'import importlib\nstripe = importlib.import_module("stripe")\n',
            line=2,
        )

    def test_stripe_python_import_module_submodule_dynamic_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_import_module_submodule.py",
            'import importlib\napi = importlib.import_module("stripe.api_resources")\n',
            line=2,
        )

    def test_stripe_python_import_module_keyword_dynamic_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_import_module_keyword.py",
            'import importlib\napi = importlib.import_module(name="stripe.api_resources")\n',
            line=2,
        )

    def test_stripe_python_dunder_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_dunder_import.py",
            'stripe = __import__("stripe")\n',
        )

    def test_stripe_python_continued_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_continued_import.py", "import \\\n    stripe\n"
        )

    def test_stripe_python_continued_from_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_continued_from_import.py",
            "from stripe \\\n    import PaymentIntent\n",
        )

    def test_stripe_python_continued_from_submodule_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_continued_from_submodule_import.py",
            "from stripe.api_resources \\\n    import PaymentIntent\n",
        )

    def test_stripe_javascript_dynamic_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_dynamic_import.js",
            'const stripe = await import("stripe");\n',
        )

    def test_stripe_javascript_dynamic_subpath_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_dynamic_subpath_import.ts",
            'const api = await import("stripe/api_resources");\n',
        )

    def test_stripe_javascript_subpath_require_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_subpath_require.js",
            'const stripe = require("stripe/api_resources");\n',
        )

    def test_stripe_javascript_named_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_named_import.js",
            'import Stripe from "stripe";\n',
        )

    def test_stripe_javascript_named_subpath_import_fails(self) -> None:
        self._assert_stripe_violation(
            "scripts/stripe_named_subpath_import.ts",
            'import { PaymentIntent } from "stripe/api_resources";\n',
        )

    def test_stripe_prose_only_is_not_flagged(self) -> None:
        _write(
            self.root / "scripts" / "stripe_notes.py",
            'NOTE = "the local demo never talks to Stripe"\n'
            'DETAIL = "Stripe handles card payments for the hosted service; this demo is free."\n',
        )
        violations = check_no_local_paywall(self.root)
        self.assertEqual(violations, [])
        code, report = self._run()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["verdict"], "PASS")

    def test_bad_root_is_usage_error(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = gate_main(["--root", str(self.root / "does-not-exist")])
        self.assertEqual(code, 2)


class PackagingBillingGateLivenessTests(unittest.TestCase):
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
        self.assertEqual(report["schema"], "cosmos.packaging-billing-gate/1")
        self.assertEqual(report["capability"], "packaging-billing-policy")
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["violations"], 0)
        paywall = next(c for c in report["checks"] if c["id"] == "no-local-paywall")
        self.assertEqual(paywall["violations"], [])


if __name__ == "__main__":
    unittest.main()
