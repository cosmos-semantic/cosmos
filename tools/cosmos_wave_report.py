"""LC0.7 — deterministic wave-closure report (schema + validator).

A wave-closure report is a *deterministic projection* of canonical repository
and obligation/evidence state — never a hand-authored status and never a second
source of truth. ``generate`` and ``validate`` share ONE derivation
(``derive``), so a generated report always validates, and a tampered report is
rejected because the validator recomputes every field from canonical inputs:

* base/head SHAs are verified (real commits, base ancestor of head), not
  caller-asserted;
* work-unit ids are resolved against the governed wave/task model (obligations
  ledger + aliases);
* changed files come from the actual ``git diff base..head`` range;
* evidence receipts must be durable (tracked), bound (digest verifies and the
  file names its own receipt id), and reachable (target commit ancestor of
  head) — missing / mismatched / stale receipts are surfaced as failures;
* test/check results are read from the receipts' ``gate_verdict`` (or ``NO_DATA``),
  never converted to PASS when data is absent;
* capability deltas are computed from ``docs/CAPABILITIES.md`` parsed at base
  vs head (commissioned register);
* unresolved obligations come from the durable ledger (not CERTIFIED/CANCELLED);
* regressions are the explicit ``ratchet.new_failures`` of the cited receipts;
* the verifier records its governed identity/source.

The validator rejects malformed, contradictory, stale, or incomplete reports
rather than producing an authoritative closure. There are no timestamps or
nondeterministic values: the same canonical state yields byte-stable output.

CLI::

    python tools/cosmos_wave_report.py generate --root . --base <sha> --head <sha>
    python tools/cosmos_wave_report.py validate --root . --report <file> --base <sha> --head <sha>
"""
from __future__ import annotations

import argparse
import json
import re
from tools import cosmos_proc as subprocess
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import cosmos_obligations as obl
from tools.cosmos_capability_health import CAPABILITIES_DOC, _parse_commissioned_text
from tools.cosmos_check_runner import RECEIPT_SCHEMA, seal_receipt, verify_receipt

WAVE_REPORT_SCHEMA = "cosmos.wave-report/1"
WAVE_REPORT_SCHEMA_RELATIVE = Path("schemas") / "cosmos-wave-report.schema.json"
VERIFIER_SOURCES = ("deterministic-kernel", "ci-receipt", "operator-attestation", "governed-authority")
DEFAULT_VERIFIER_IDENTITY = "tools/cosmos_wave_report.py"
RESOLVED_STATES = ("CERTIFIED", "CANCELLED")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
WORK_UNIT_TRAILER_RE = re.compile(r"^Work-Unit:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
DERIVED_FIELDS = (
    "work_unit_ids",
    "changed_files",
    "evidence_receipts",
    "test_check_results",
    "capability_deltas",
    "unresolved_obligations",
    "regressions",
)


class WaveReportError(Exception):
    """A malformed / contradictory / stale / incomplete input that must fail
    validation rather than yield an authoritative closure report."""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )


def _resolve_sha(root: Path, ref: str) -> str:
    """Verify a reference is a real commit and return its full 40-hex SHA."""
    if not isinstance(ref, str) or not ref:
        raise WaveReportError("base/head reference is missing (not caller-asserted)")
    proc = _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if proc.returncode != 0:
        raise WaveReportError(f"reference {ref!r} does not resolve to a commit (wrong base/head)")
    return proc.stdout.strip()


def _is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    return _git(root, "merge-base", "--is-ancestor", ancestor, descendant).returncode == 0


def _git_show(root: Path, ref: str, path: str) -> str:
    """Text of ``path`` at ``ref``, or '' when absent (a file legitimately
    absent at base simply contributes no rows to the delta)."""
    proc = _git(root, "show", f"{ref}:{path}")
    return proc.stdout if proc.returncode == 0 else ""


def _resolve_obligation(registry: dict[str, obl.Obligation], root: Path, unit: str):
    if unit in registry:
        return registry[unit]
    for obligation in registry.values():
        if obligation.local_id == unit:
            return obligation
    for source in obl.load_sources(root):
        target = (source.get("aliases") or {}).get(unit)
        if target and target in registry:
            return registry[target]
    return None


def _changed_files(root: Path, base_sha: str, head_sha: str) -> list[str]:
    proc = _git(root, "diff", "--name-only", f"{base_sha}..{head_sha}")
    if proc.returncode != 0:
        raise WaveReportError(f"git diff {base_sha[:12]}..{head_sha[:12]} failed (unverifiable range)")
    return sorted(line for line in proc.stdout.splitlines() if line.strip())


def _work_unit_ids(root: Path, base_sha: str, head_sha: str) -> list[str]:
    proc = _git(root, "rev-list", f"{base_sha}..{head_sha}")
    if proc.returncode != 0:
        raise WaveReportError(f"git rev-list {base_sha[:12]}..{head_sha[:12]} failed (unverifiable range)")
    registry = obl.load_registry(root)
    units: set[str] = set()
    for sha in reversed([s for s in proc.stdout.split() if s]):
        msg = _git(root, "log", "-1", "--format=%B", sha)
        if msg.returncode != 0:
            raise WaveReportError(f"commit {sha[:12]} message could not be read (unverifiable)")
        for match in WORK_UNIT_TRAILER_RE.findall(msg.stdout):
            units.update(p for p in re.split(r"[,\s]+", match.strip()) if p)
    resolved = sorted(units)
    for unit in resolved:
        if _resolve_obligation(registry, root, unit) is None:
            raise WaveReportError(
                f"work-unit {unit!r} bound in the range does not resolve in the governed wave/task model"
            )
    return resolved


def _load_evidence_receipts(root: Path, work_unit_ids: list[str], head_sha: str) -> dict[str, dict[str, Any]]:
    registry = obl.load_registry(root)
    receipts: dict[str, dict[str, Any]] = {}
    for unit in work_unit_ids:
        obligation = _resolve_obligation(registry, root, unit)
        if obligation is None:
            raise WaveReportError(f"work-unit {unit!r} does not resolve in the governed wave/task model")
        if obligation.state != obl.CERTIFIED:
            continue  # uncertified work units carry no receipt; they surface in unresolved_obligations
        evidence = (obligation.closure or {}).get("evidence") or {}
        rid = str(evidence.get("receipt_id") or "")
        if not rid:
            raise WaveReportError(f"certified obligation {obligation.obligation_id} has no receipt evidence (incomplete)")
        path = root / obl.DURABLE_RECEIPTS_RELATIVE / f"{rid}.json"
        if not path.is_file():
            raise WaveReportError(f"evidence receipt {rid} is missing (no durable tracked copy at {path.as_posix()})")
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WaveReportError(f"evidence receipt {rid} is unreadable: {exc}") from exc
        if receipt.get("receipt_id") != rid:
            raise WaveReportError(
                f"evidence receipt {rid} file names a different receipt ({receipt.get('receipt_id')!r}): mismatched"
            )
        valid, reason = verify_receipt(receipt)
        if not valid:
            raise WaveReportError(f"evidence receipt {rid} failed verification ({reason}): mismatched")
        target = str((receipt.get("target") or {}).get("commit") or "")
        if not SHA40_RE.match(target) or not _is_ancestor(root, target, head_sha):
            raise WaveReportError(
                f"evidence receipt {rid} target {target[:12]} is not reachable from head (stale)"
            )
        receipts[rid] = receipt
    return receipts


def _test_check_results(receipts: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    results = []
    for rid in sorted(receipts):
        verdict = receipts[rid].get("gate_verdict") or receipts[rid].get("verdict")
        if verdict not in ("PASS", "FAIL", "UNKNOWN"):
            verdict = "NO_DATA"  # never convert absent evidence into PASS
        results.append({"receipt_id": rid, "verdict": verdict, "source": "check-receipt"})
    return results


def _regressions(receipts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    regressions = []
    for rid in sorted(receipts):
        new_failures = (receipts[rid].get("ratchet") or {}).get("new_failures") or {}
        if new_failures:
            regressions.append({"receipt_id": rid, "new_failures": new_failures})
    return regressions


def _capability_deltas(root: Path, base_sha: str, head_sha: str) -> dict[str, list[Any]]:
    def caps(ref: str) -> dict[str, dict[str, Any]]:
        return {r["name"]: r for r in _parse_commissioned_text(_git_show(root, ref, CAPABILITIES_DOC.as_posix()))}
    base_caps = caps(base_sha)
    head_caps = caps(head_sha)
    added = sorted(set(head_caps) - set(base_caps))
    removed = sorted(set(base_caps) - set(head_caps))
    changed = [
        {"name": name,
         "from_verification": base_caps[name]["verification"],
         "to_verification": head_caps[name]["verification"]}
        for name in sorted(set(base_caps) & set(head_caps))
        if base_caps[name]["verification"] != head_caps[name]["verification"]
    ]
    return {"added": added, "removed": removed, "changed": changed}


def _unresolved_obligations(root: Path) -> list[str]:
    registry = obl.load_registry(root)
    return sorted(
        o.obligation_id for o in registry.values() if o.state not in RESOLVED_STATES
    )


def derive(root: Path, *, base: str, head: str) -> dict[str, Any]:
    """Recompute every report field from canonical state (the shared kernel).
    Raises ``WaveReportError`` on malformed/contradictory/stale/incomplete inputs."""
    base_sha = _resolve_sha(root, base)
    head_sha = _resolve_sha(root, head)
    if not _is_ancestor(root, base_sha, head_sha):
        raise WaveReportError(f"base {base_sha[:12]} is not an ancestor of head {head_sha[:12]} (wrong base/head)")
    work_unit_ids = _work_unit_ids(root, base_sha, head_sha)
    receipts = _load_evidence_receipts(root, work_unit_ids, head_sha)
    return {
        "base_sha": base_sha,
        "head_sha": head_sha,
        "work_unit_ids": work_unit_ids,
        "changed_files": _changed_files(root, base_sha, head_sha),
        "evidence_receipts": sorted(receipts),
        "test_check_results": _test_check_results(receipts),
        "capability_deltas": _capability_deltas(root, base_sha, head_sha),
        "unresolved_obligations": _unresolved_obligations(root),
        "regressions": _regressions(receipts),
    }


def generate(
    root: Path,
    *,
    base: str,
    head: str,
    verifier_identity: str = DEFAULT_VERIFIER_IDENTITY,
    verifier_source: str = "deterministic-kernel",
) -> dict[str, Any]:
    """Produce the deterministic wave-closure report for ``base..head``."""
    if verifier_source not in VERIFIER_SOURCES:
        raise WaveReportError(f"verifier source {verifier_source!r} is not a governed authority {VERIFIER_SOURCES}")
    if not isinstance(verifier_identity, str) or not verifier_identity.strip():
        raise WaveReportError("verifier identity is required (missing verifier identity/source)")
    derived = derive(root, base=base, head=head)
    return {
        "schema": WAVE_REPORT_SCHEMA,
        **derived,
        "verifier": {"identity": verifier_identity, "source": verifier_source},
    }


def load_schema() -> dict[str, Any]:
    path = Path(__file__).resolve().parent.parent / WAVE_REPORT_SCHEMA_RELATIVE
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WaveReportError(f"wave-report schema {WAVE_REPORT_SCHEMA_RELATIVE.as_posix()} is missing or unreadable: {exc}") from exc


def dumps(report: dict[str, Any]) -> str:
    """Byte-stable canonical serialization (sorted keys, no timestamps)."""
    return json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def validate(root: Path, report: Any, *, expected_base: str, expected_head: str) -> tuple[bool, str]:
    """Recompute canonical reality and reject any report that disagrees.

    Returns ``(ok, reason)``. Every field is checked against ``derive``; the
    verifier identity/source must be present and a governed authority; base/head
    must match the expected range. Malformed / contradictory / stale /
    incomplete reports fail closed.
    """
    try:
        if not isinstance(report, dict):
            return False, "report is not an object (malformed)"
        if report.get("schema") != WAVE_REPORT_SCHEMA:
            return False, f"unexpected schema {report.get('schema')!r} (expected {WAVE_REPORT_SCHEMA})"
        schema = load_schema()
        for field in schema.get("required", []):
            if field not in report:
                return False, f"missing required field {field!r} (incomplete)"
        verifier = report.get("verifier")
        if (
            not isinstance(verifier, dict)
            or not str(verifier.get("identity") or "").strip()
            or verifier.get("source") not in VERIFIER_SOURCES
        ):
            return False, "verifier identity/source missing or not a governed authority"
        exp_base = _resolve_sha(root, expected_base)
        exp_head = _resolve_sha(root, expected_head)
        if report.get("base_sha") != exp_base:
            return False, f"base_sha {report.get('base_sha')!r} does not match expected {exp_base} (wrong base)"
        if report.get("head_sha") != exp_head:
            return False, f"head_sha {report.get('head_sha')!r} does not match expected {exp_head} (wrong head)"
        derived = derive(root, base=exp_base, head=exp_head)
    except WaveReportError as exc:
        return False, str(exc)
    for field in DERIVED_FIELDS:
        if report.get(field) != derived[field]:
            return (
                False,
                f"{field} mismatch (claimed {report.get(field)!r} != recomputed canonical {derived[field]!r})",
            )
    return True, "wave report matches recomputed canonical reality"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos-wave-report", description="LC0.7 deterministic wave-closure report")
    parser.add_argument("--root", default=".", help="project root (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="generate the deterministic wave-closure report for base..head")
    gen.add_argument("--base", required=True)
    gen.add_argument("--head", required=True)
    gen.add_argument("--verifier-identity", default=DEFAULT_VERIFIER_IDENTITY)
    gen.add_argument("--verifier-source", default="deterministic-kernel", choices=VERIFIER_SOURCES)
    val = sub.add_parser("validate", help="validate a report against recomputed canonical reality")
    val.add_argument("--report", required=True, help="path to a report JSON file")
    val.add_argument("--base", required=True)
    val.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.command == "generate":
            report = generate(
                root, base=args.base, head=args.head,
                verifier_identity=args.verifier_identity, verifier_source=args.verifier_source,
            )
            sys.stdout.write(dumps(report))
            return 0
        try:
            report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Error: report unreadable: {exc}", file=sys.stderr)
            return 1
        ok, reason = validate(root, report, expected_base=args.base, expected_head=args.head)
        print(f"[{'ok' if ok else 'FAIL'}] {reason}")
        return 0 if ok else 1
    except WaveReportError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
