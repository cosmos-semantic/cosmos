"""Cosmos packaging & billing policy gate (LC1.32 / LC1.33 G8 row 2).

Real, bounded entry point for the commissioned capability
**Packaging & billing policy** (docs/CAPABILITIES.md §6 — "Community free /
Team Cloud / Enterprise; no local World paywall"; P7.04 evidence). The recensus
found the row SPECIFIED-only: its citation resolved to an evidence pointer, not
a checkable implementation path. This command *is* that path:

    python tools/cosmos_packaging_billing_gate.py [--root PATH] [--json]

Checks (read-only, deterministic, no network):
  tier-policy            the approved packaging matrix declares the three
                         commissioned tiers (Community, Team Cloud, Enterprise)
                         and the never-billed free-tier guarantees; the approved
                         billing policy declares "local Worlds are always free",
                         "export is always free" and the never-billed list.
  free-tier-surfaces     the guaranteed free surfaces actually exist: the local
                         CLI (tools/cosmos.py) dispatches init/status/
                         validate/doctor/delta/report, and the local (BYOM)
                         model gateway surface exists.
  no-local-paywall       no paywall/subscription/payment enforcement construct
                         exists anywhere in the local operation paths (tools/,
                         runtime/, scripts/, integrations/, install scripts,
                         root smoke scripts). Enforcement-shaped identifiers are
                         matched (`paywall… =`, `paywall…(`, require_payment,
                         billing_gate, entitlement_gate, subscription_required,
                         payment_required, seat_gate, Stripe SDK imports —
                         static, multi-module, dynamic (`import_module`,
                         `__import__`, JS `import(...)`) and backslash-continued
                         — and `stripe.<api>` references); prose that merely
                         *describes* a paywall does not match.

Exit codes: 0 = PASS (no violations), 1 = FAIL (violations), 2 = usage/internal.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

MATRIX_PATH = "docs/verification/COSMOS-1.6-P7.04-PACKAGING-MATRIX.md"
BILLING_PATH = "docs/verification/COSMOS-1.6-P7.04-BILLING-POLICY.md"

# The commissioned tier definitions in the approved packaging matrix.
TIERS = ("Community", "Team Cloud", "Enterprise")

# Free-tier guarantees that must be reachable through the local CLI dispatch:
# World creation (init), CLI status/conformance (status, validate, doctor),
# audit/provenance inspection (delta, report). The Studio `open` command is
# retired with the browser UI (X-170).
REQUIRED_DISPATCH = ("init", "status", "validate", "doctor", "delta", "report")
LOCAL_GATEWAY_SURFACE = "integrations/model-gateways/local"

SKIP_DIRS = {
    ".git",
    ".claude",
    ".cosmos",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
    "build",
}

# Local operation paths scanned for paywall enforcement (never docs/, evidence
# fixtures, or enterprise/* — this row guarantees *local* operations stay free).
SCAN_DIRS = ("tools", "runtime", "scripts", "integrations")
SCAN_ROOT_GLOBS = ("install.sh", "install.ps1", "smoke_*.py")
SCAN_EXTS = frozenset({".py", ".sh", ".ps1", ".ts", ".js", ".mjs", ".cjs"})
# A scanner excludes itself and its own test fixtures from its own scan.
SCAN_SKIP_FILES = frozenset(
    {
        "cosmos_packaging_billing_gate.py",
        "test_cosmos_packaging_billing_gate.py",
    }
)

# Enforcement-shaped constructs only: an identifier being assigned, compared or
# called — not prose that mentions a paywall.
PAYWALL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("paywall", re.compile(r"\bpaywall\w*\s*[=:(]", re.IGNORECASE)),
    ("require_payment", re.compile(r"\brequire_payment\b", re.IGNORECASE)),
    ("payment_required", re.compile(r"\bpayment_required\b", re.IGNORECASE)),
    ("subscription_required", re.compile(r"\bsubscription_required\b", re.IGNORECASE)),
    ("billing_gate", re.compile(r"\bbilling_gate\b", re.IGNORECASE)),
    ("entitlement_gate", re.compile(r"\bentitlement_gate\b", re.IGNORECASE)),
    ("seat_gate", re.compile(r"\bseat_gate\b", re.IGNORECASE)),
    # A bare `\bstripe\b` flags prose ("Billing uses Stripe") in demo scripts.
    # Only SDK-shaped constructs are enforcement: Python static, multi-module,
    # dynamic and continued imports; JS/TS static, dynamic and subpath imports;
    # and module member access such as `stripe.api_key` or
    # `stripe.PaymentIntent.create`. Dynamic imports only match a literal string
    # naming `stripe` or a `stripe.` submodule — a variable argument is not a
    # statically provable SDK import and is left unflagged.
    (
        "stripe",
        re.compile(
            # Python static imports: `import stripe`, `import stripe.api_resources`,
            # multi-module lists (`import os, stripe[.api_resources] [as x]`),
            # and `from stripe... import ...`.
            r"\bimport\s+stripe\b"
            r"|\bimport\s+(?:[\w.]+\s*(?:as\s+\w+)?\s*,\s*)+stripe\b"
            r"|\bfrom\s+stripe(?:\.\w+)*\s+import\b"
            # Python dynamic imports with a literal stripe module argument:
            # `importlib.import_module("stripe")`, `...import_module(name="stripe.api_resources")`,
            # `__import__("stripe")`.
            r"|\bimport_module\s*\(\s*(?:name\s*=\s*)?['\"]stripe(?:\.\w+)*['\"]"
            r"|\b__import__\s*\(\s*['\"]stripe(?:\.\w+)*['\"]"
            # JS/TS static, dynamic and subpath import shapes:
            # `import("stripe")`, `import("stripe/...")`, `require("stripe/...")`,
            # `from "stripe/..."`.
            r"|\bimport\s*\(\s*['\"]stripe(?:/[\w./-]+)?['\"]"
            r"|\brequire\s*\(\s*['\"]stripe(?:/[\w./-]+)?['\"]"
            r"|\bfrom\s+['\"]stripe(?:/[\w./-]+)?['\"]"
            # Stripe SDK member access (`stripe.api_key`, ...).
            r"|\bstripe\s*\.\s*[A-Za-z_]\w*",
            re.IGNORECASE,
        ),
    ),
)


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def check_tier_policy(root: Path) -> list[str]:
    violations: list[str] = []
    matrix = root / MATRIX_PATH
    if not matrix.is_file():
        violations.append(f"{MATRIX_PATH}: packaging matrix missing")
    else:
        text = matrix.read_text(encoding="utf-8", errors="replace")
        for tier in TIERS:
            if not re.search(rf"(?m)^#+\s+{re.escape(tier)}\b", text):
                violations.append(f"{MATRIX_PATH}: tier definition missing: {tier}")
        if "never billed" not in text:
            violations.append(f"{MATRIX_PATH}: free-tier guarantees (never-billed list) missing")
    billing = root / BILLING_PATH
    if not billing.is_file():
        violations.append(f"{BILLING_PATH}: billing policy missing")
    else:
        text = billing.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"(?i)local worlds are always free", text):
            violations.append(f"{BILLING_PATH}: 'local Worlds are always free' principle missing")
        if not re.search(r"(?i)export is always free", text):
            violations.append(f"{BILLING_PATH}: 'export is always free' guarantee missing")
        if "never billed" not in text:
            violations.append(f"{BILLING_PATH}: never-billed free-tier list missing")
    return violations


def check_free_tier_surfaces(root: Path) -> list[str]:
    violations: list[str] = []
    cli = root / "tools" / "cosmos.py"
    if not cli.is_file():
        violations.append("tools/cosmos.py: local CLI missing")
    else:
        text = cli.read_text(encoding="utf-8", errors="replace")
        dispatch = set(re.findall(r"add_parser\(\s*\"([a-z0-9\-_]+)\"", text))
        for command in REQUIRED_DISPATCH:
            if command not in dispatch:
                violations.append(
                    f"tools/cosmos.py: free-tier command `{command}` not registered in the local CLI dispatch"
                )
    if not (root / LOCAL_GATEWAY_SURFACE).is_dir():
        violations.append(
            f"{LOCAL_GATEWAY_SURFACE}: local (BYOM) model gateway surface missing — free-tier guarantee has no surface"
        )
    return violations


def _logical_lines(text: str) -> list[tuple[int, str]]:
    """Join backslash-continued physical lines, keeping the starting line number.

    A continued statement is one logical line, so `import \\` + newline +
    `stripe` and `from stripe \\` + newline + `import ...` must be scanned as a
    unit. The reported line is the first physical line of the logical line.
    """
    logical: list[tuple[int, str]] = []
    parts: list[str] = []
    start = 1
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not parts:
            start = line_no
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            parts.append(stripped[:-1])
            continue
        parts.append(line)
        logical.append((start, "".join(parts)))
        parts = []
    if parts:
        logical.append((start, "".join(parts)))
    return logical


def _scan_file(root: Path, path: Path) -> list[str]:
    matches: list[str] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return matches
    rel = _rel(root, path)
    for line_no, line in _logical_lines(text):
        for label, pattern in PAYWALL_PATTERNS:
            if pattern.search(line):
                matches.append(f"{rel}:{line_no}: {label} enforcement construct in a local operation path")
    return matches


def check_no_local_paywall(root: Path) -> list[str]:
    violations: list[str] = []
    for dirname in SCAN_DIRS:
        base = root / dirname
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for name in sorted(filenames):
                if name in SCAN_SKIP_FILES:
                    continue
                if Path(name).suffix.lower() not in SCAN_EXTS:
                    continue
                violations.extend(_scan_file(root, Path(dirpath) / name))
    for pattern in SCAN_ROOT_GLOBS:
        for path in sorted(root.glob(pattern)):
            if path.name not in SCAN_SKIP_FILES:
                violations.extend(_scan_file(root, path))
    return violations


def run_gate(root: Path) -> dict[str, Any]:
    root = root.resolve()
    tier_violations = check_tier_policy(root)
    surface_violations = check_free_tier_surfaces(root)
    paywall_violations = check_no_local_paywall(root)
    checks = [
        {
            "id": "tier-policy",
            "passed": not tier_violations,
            "violations": tier_violations,
        },
        {
            "id": "free-tier-surfaces",
            "passed": not surface_violations,
            "violations": surface_violations,
        },
        {
            "id": "no-local-paywall",
            "passed": not paywall_violations,
            "violations": paywall_violations,
            "patterns": [label for label, _ in PAYWALL_PATTERNS],
        },
    ]
    violations = sum(len(check["violations"]) for check in checks)
    return {
        "schema": "cosmos.packaging-billing-gate/1",
        "capability": "packaging-billing-policy",
        "root": str(root),
        "checks": checks,
        "violations": violations,
        "verdict": "PASS" if violations == 0 else "FAIL",
    }


def _print_human(report: dict[str, Any]) -> None:
    print(f"cosmos packaging & billing gate — {report['root']}")
    for check in report["checks"]:
        mark = "ok  " if check["passed"] else "FAIL"
        print(f"  [{mark}] {check['id']}")
        for violation in check["violations"]:
            print(f"      - {violation}")
    print(f"verdict: {report['verdict']} ({report['violations']} violation(s))")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos-packaging-billing-gate",
        description="Packaging & billing policy verification: tier definitions, free-tier surfaces, no local paywall.",
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root to verify")
    parser.add_argument("--json", action="store_true", dest="as_json", help="emit the full JSON report")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    if not root.is_dir():
        print(f"error: root {root} is not a directory", file=sys.stderr)
        return 2
    try:
        report = run_gate(root)
    except Exception as exc:  # fail closed on internal errors
        print(f"internal error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _print_human(report)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
