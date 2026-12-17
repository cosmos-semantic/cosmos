"""Cosmos supply-chain security gate (LC1.32 / LC1.33 G8 row 1).

Real, bounded entry point for the commissioned capability
**Supply-chain security** (docs/CAPABILITIES.md §6 — "Dependency pinning, SBOMs,
license review, vulnerability response"; contract cosmos.supply-chain-security/1,
P5.06). The recensus found the row SPECIFIED-only: its citation resolved to an
evidence pointer, not a checkable implementation path. This command *is* that
path:

    python tools/cosmos_supply_chain_gate.py [--root PATH] [--json]

Checks (read-only, deterministic, no network):
  license-policy         root LICENSE declares the Apache License; every
                         package.json declares a license on the approved list;
                         prohibited (GPL/AGPL/LGPL/GFDL), restricted (BUSL/SSPL)
                         and unlicensed manifests are violations. The policy
                         list mirrors enterprise/supply-chain/src/license-policy.ts
                         (LicensePolicyEngine DEFAULT_* lists).
  dependency-pinning     every pnpm-lock.yaml declares lockfileVersion, carries
                         only sha512 integrity hashes for registry resolutions,
                         and is fresh against its sibling package.json in both
                         directions (stale or missing entries are violations);
                         every enterprise/* package.json is lockfile-backed.
  sbom                   a deterministic SBOM inventory (all manifests + lockfile
                         sha256 digests), rebuilt twice and required byte-equal;
                         the digest is part of the report.
  vulnerability-response SECURITY.md exists and declares a reporting section, a
                         private channel, an acknowledgment timeframe and a
                         coordinated-disclosure policy.

Advisories (surfaced, never fatal): node manifests with registry dependencies
but no sibling lockfile, and Python requirements pinned by range instead of
exact == in pyproject.toml.

Exit codes: 0 = PASS (no violations), 1 = FAIL (violations), 2 = usage/internal.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# Directories never walked (state, vendored, build output, nested checkouts).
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

MANIFEST_SECTIONS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
)

# Mirrors LicensePolicyEngine in
# enterprise/supply-chain/src/license-policy.ts (SCS-007..SCS-009).
APPROVED_LICENSES = frozenset(
    {
        "MIT",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "ISC",
        "Python-2.0",
        "PostgreSQL",
        "Unicode-DFS-2016",
        "Unicode-3.0",
        "CNU-VSCPL",
        "W3C",
        "W3C-19980720",
        "W3C-20150513",
        "Zlib",
        "MPL-2.0",
        "Unlicense",
        "CC0-1.0",
        "0BSD",
        "AFL-2.1",
        "AFL-3.0",
    }
)
PROHIBITED_LICENSES = frozenset(
    {
        "GPL-2.0-only",
        "GPL-2.0-or-later",
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "LGPL-2.1-only",
        "LGPL-2.1-or-later",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "GFDL-1.1-only",
        "GFDL-1.1-or-later",
        "GFDL-1.2-only",
        "GFDL-1.2-or-later",
        "GFDL-1.3-only",
        "GFDL-1.3-or-later",
        "Commons-Clause",
    }
)
RESTRICTED_LICENSES = frozenset({"BUSL-1.1", "SSPL-1.0", "SourceGuardian"})

_INTEGRITY_RE = re.compile(r"sha512-[A-Za-z0-9+/=]+")
_SHA512_TOKEN_RE = re.compile(r"integrity:\s*([^\s}]+)")
_SPECIFIER_RE = re.compile(r"(?m)^\s*specifier:\s*(\S+)")
_LOCKFILE_VERSION_RE = re.compile(r"(?m)^lockfileVersion:\s*(\S+)")


def _walk(root: Path) -> list[Path]:
    """Collect every file under root with SKIP_DIRS pruned, deterministically."""
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            found.append(Path(dirpath) / name)
    return found


def _collect(root: Path) -> dict[str, list[Path]]:
    wanted = {"package.json": [], "pnpm-lock.yaml": [], "SECURITY.md": [], "pyproject.toml": []}
    for path in _walk(root):
        if path.name in wanted:
            wanted[path.name].append(path)
    return wanted


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def check_license_policy(root: Path, found: dict[str, list[Path]]) -> list[str]:
    violations: list[str] = []
    license_file = root / "LICENSE"
    if not license_file.is_file():
        violations.append("LICENSE: missing at repository root")
    elif "Apache License" not in license_file.read_text(encoding="utf-8", errors="replace"):
        violations.append("LICENSE: root LICENSE does not declare the Apache License")
    for manifest in found["package.json"]:
        rel = _rel(root, manifest)
        try:
            data = _read_json(manifest)
        except (OSError, json.JSONDecodeError) as exc:
            violations.append(f"{rel}: unreadable manifest ({exc})")
            continue
        license_id = data.get("license")
        if not isinstance(license_id, str) or not license_id.strip():
            violations.append(f"{rel}: no declared license (unlicensed dependency)")
        elif license_id in PROHIBITED_LICENSES:
            violations.append(f"{rel}: prohibited license {license_id}")
        elif license_id in RESTRICTED_LICENSES:
            violations.append(f"{rel}: restricted license {license_id} (no approval recorded)")
        elif license_id not in APPROVED_LICENSES:
            violations.append(f"{rel}: license {license_id} is not on the approved list")
    return violations


def check_dependency_pinning(root: Path, found: dict[str, list[Path]]) -> list[str]:
    violations: list[str] = []
    for lock in found["pnpm-lock.yaml"]:
        rel = _rel(root, lock)
        try:
            text = lock.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            violations.append(f"{rel}: unreadable lockfile ({exc})")
            continue
        if not _LOCKFILE_VERSION_RE.search(text):
            violations.append(f"{rel}: no lockfileVersion declared")
        for raw in _SHA512_TOKEN_RE.findall(text):
            if not _INTEGRITY_RE.fullmatch(raw):
                violations.append(f"{rel}: integrity entry is not a sha512 hash ({raw[:32]}…)")
        specifiers = {spec.strip("'\"") for spec in _SPECIFIER_RE.findall(text)}
        manifest = lock.parent / "package.json"
        if not manifest.is_file():
            violations.append(f"{rel}: lockfile has no sibling package.json")
            continue
        try:
            data = _read_json(manifest)
        except (OSError, json.JSONDecodeError) as exc:
            violations.append(f"{_rel(root, manifest)}: unreadable manifest ({exc})")
            continue
        declared: set[str] = set()
        for section in MANIFEST_SECTIONS:
            section_data = data.get(section)
            if isinstance(section_data, dict):
                declared.update(str(value) for value in section_data.values())
        for spec in sorted(specifiers - declared):
            violations.append(
                f"{rel}: lockfile specifier {spec} no longer declared in package.json (stale lockfile)"
            )
        for spec in sorted(declared - specifiers):
            violations.append(
                f"{rel}: declared dependency {spec} missing from lockfile (refresh with pnpm install)"
            )
    for manifest in found["package.json"]:
        rel = _rel(root, manifest)
        if rel == "enterprise" or rel.startswith("enterprise/"):
            if not (manifest.parent / "pnpm-lock.yaml").is_file():
                violations.append(f"{rel}: enterprise package has no pnpm-lock.yaml (pinning gap)")
    return violations


def build_sbom(root: Path, found: dict[str, list[Path]]) -> dict[str, Any]:
    """Deterministic SPDX-shaped inventory of declared packages + lockfile digests."""
    packages: list[dict[str, Any]] = []
    for manifest in found["package.json"]:
        try:
            data = _read_json(manifest)
        except (OSError, json.JSONDecodeError):
            data = {}
        entry: dict[str, Any] = {
            "path": _rel(root, manifest),
            "name": data.get("name"),
            "version": data.get("version"),
            "license": data.get("license"),
        }
        for section in MANIFEST_SECTIONS[:2]:
            section_data = data.get(section)
            entry[section] = dict(sorted(section_data.items())) if isinstance(section_data, dict) else {}
        packages.append(entry)
    packages.sort(key=lambda item: item["path"])

    lockfiles: list[dict[str, Any]] = []
    for lock in found["pnpm-lock.yaml"]:
        text = lock.read_text(encoding="utf-8", errors="replace")
        match = _LOCKFILE_VERSION_RE.search(text)
        lockfiles.append(
            {
                "path": _rel(root, lock),
                "lockfileVersion": match.group(1).strip("'\"") if match else None,
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
        )
    lockfiles.sort(key=lambda item: item["path"])
    return {
        "schema": "cosmos.supply-chain-sbom/1",
        "packages": packages,
        "lockfiles": lockfiles,
    }


def check_sbom(root: Path, found: dict[str, list[Path]]) -> tuple[list[str], dict[str, Any]]:
    first = build_sbom(root, found)
    second = build_sbom(root, found)
    canonical = json.dumps(first, sort_keys=True, separators=(",", ":"))
    repeat = json.dumps(second, sort_keys=True, separators=(",", ":"))
    violations: list[str] = []
    if canonical != repeat:
        violations.append("sbom: generation is not deterministic across two builds")
    return violations, first


def check_vulnerability_response(root: Path) -> list[str]:
    path = root / "SECURITY.md"
    if not path.is_file():
        return ["SECURITY.md: missing — no vulnerability response policy"]
    text = path.read_text(encoding="utf-8", errors="replace")
    violations: list[str] = []
    if not re.search(r"(?im)^#+\s+.*report.*vulnerab", text):
        violations.append("SECURITY.md: no vulnerability reporting section")
    if not (
        re.search(r"(?i)private vulnerability reporting", text)
        or re.search(r"(?i)do not open a public", text)
        or re.search(r"(?i)report vulnerabilities privately", text)
    ):
        violations.append("SECURITY.md: no private reporting channel declared")
    if not re.search(r"(?i)acknowledge[^.]*within\s+\*{0,2}\d+\s+hours", text):
        violations.append("SECURITY.md: no acknowledgment timeframe (response SLA)")
    if not re.search(r"(?i)coordinated disclosure", text):
        violations.append("SECURITY.md: no coordinated disclosure policy")
    return violations


def collect_advisories(root: Path, found: dict[str, list[Path]]) -> list[str]:
    advisories: list[str] = []
    for manifest in found["package.json"]:
        if (manifest.parent / "pnpm-lock.yaml").is_file():
            continue
        rel = _rel(root, manifest)
        if rel == "enterprise" or rel.startswith("enterprise/"):
            continue  # already a violation in dependency-pinning
        try:
            data = _read_json(manifest)
        except (OSError, json.JSONDecodeError):
            continue
        registry_deps = 0
        for section in MANIFEST_SECTIONS:
            section_data = data.get(section)
            if not isinstance(section_data, dict):
                continue
            for value in section_data.values():
                text = str(value)
                if not text.startswith((".", "file:", "link:", "workspace:")):
                    registry_deps += 1
        if registry_deps:
            advisories.append(
                f"{rel}: no sibling pnpm-lock.yaml — {registry_deps} registry dependency specifier(s) not lockfile-pinned"
            )
    for pyproject in found["pyproject.toml"]:
        rel = _rel(root, pyproject)
        try:
            text = pyproject.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            import tomllib  # Python 3.11+
        except ImportError:  # pragma: no cover - 3.10 fallback
            try:
                import tomli as tomllib  # type: ignore[no-redef]
            except ImportError:
                break
        try:
            project = tomllib.loads(text).get("project", {})
        except Exception:
            continue
        requirements = project.get("dependencies") or []
        unpinned = [
            req
            for req in requirements
            if isinstance(req, str) and not re.search(r"==\s*[0-9]", req.split(";")[0])
        ]
        if unpinned and not (root / "requirements.lock").is_file():
            advisories.append(
                f"{rel}: {len(unpinned)} of {len(requirements)} Python requirement(s) are ranges, not exact == pins (no committed lockfile)"
            )
        break
    return advisories


def run_gate(root: Path) -> dict[str, Any]:
    root = root.resolve()
    found = _collect(root)

    license_violations = check_license_policy(root, found)
    pinning_violations = check_dependency_pinning(root, found)
    sbom_violations, sbom = check_sbom(root, found)
    response_violations = check_vulnerability_response(root)

    checks = [
        {
            "id": "license-policy",
            "passed": not license_violations,
            "violations": license_violations,
            "manifests": len(found["package.json"]),
        },
        {
            "id": "dependency-pinning",
            "passed": not pinning_violations,
            "violations": pinning_violations,
            "lockfiles": len(found["pnpm-lock.yaml"]),
        },
        {
            "id": "sbom",
            "passed": not sbom_violations,
            "violations": sbom_violations,
            "packages": len(sbom["packages"]),
            "lockfiles": len(sbom["lockfiles"]),
            "digest": hashlib.sha256(
                json.dumps(sbom, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest(),
        },
        {
            "id": "vulnerability-response",
            "passed": not response_violations,
            "violations": response_violations,
        },
    ]
    violations = sum(len(check["violations"]) for check in checks)
    advisories = collect_advisories(root, found)
    return {
        "schema": "cosmos.supply-chain-gate/1",
        "capability": "supply-chain-security",
        "root": str(root),
        "checks": checks,
        "advisories": advisories,
        "violations": violations,
        "verdict": "PASS" if violations == 0 else "FAIL",
    }


def _print_human(report: dict[str, Any]) -> None:
    print(f"cosmos supply-chain gate — {report['root']}")
    for check in report["checks"]:
        mark = "ok  " if check["passed"] else "FAIL"
        extra = []
        for key in ("manifests", "lockfiles", "packages", "digest"):
            if key in check:
                value = check[key]
                extra.append(f"{key}={value[:12] + '…' if key == 'digest' else value}")
        print(f"  [{mark}] {check['id']}" + (f" ({', '.join(extra)})" if extra else ""))
        for violation in check["violations"]:
            print(f"      - {violation}")
    if report["advisories"]:
        print(f"  advisories ({len(report['advisories'])}):")
        for advisory in report["advisories"]:
            print(f"      ~ {advisory}")
    print(f"verdict: {report['verdict']} ({report['violations']} violation(s))")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos-supply-chain-gate",
        description="Supply-chain security verification: pinning, SBOM, license policy, vulnerability response.",
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root to verify")
    parser.add_argument("--json", action="store_true", dest="as_json", help="emit the full JSON report")
    parser.add_argument("--print-sbom", action="store_true", help="emit the deterministic SBOM inventory")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    if not root.is_dir():
        print(f"error: root {root} is not a directory", file=sys.stderr)
        return 2
    try:
        report = run_gate(root)
        sbom = build_sbom(root, _collect(root)) if args.print_sbom else None
    except Exception as exc:  # fail closed on internal errors
        print(f"internal error: {exc}", file=sys.stderr)
        return 2

    if sbom is not None:
        print(json.dumps(sbom, indent=2, sort_keys=True))
    elif args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _print_human(report)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
