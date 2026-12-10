#!/usr/bin/env python3
"""LC1.4 — capability reconciliation (read-only, composed over health machinery).

Recomputes every commissioned capability against actual implementation path,
integration path, and live probe — never trusting ``CAPABILITIES.md`` labels.
This is a **composition layer** over the canonical health machinery, not an
alternative parser/probe engine:

* ``parse_commissioned`` / ``_parse_commissioned_text`` — the commissioned claims
* ``_cited_paths`` / ``_path_present`` / ``claim_drift`` — implementation-path evidence
* ``run_all`` + ``PROBES`` — bounded live probes (governed semantics preserved:
  WORKING/DEGRADED/NOT_CONNECTED/DISABLED/ERROR/UNKNOWN)
* ``_PROBE_MAP`` (exactly the ``reconcile()`` match) — commission→probe binding,
  so the 17 mapped rows are never generalized to the other 47 and no loose
  name-substring mapping is introduced to inflate live-provable counts
* LC1.1 repository truth for candidate-HEAD path presence

Orthogonal fields are kept separate (never collapsed): implementation presence
is not integration; integration is not live operation; tests are not a live
probe; a VERIFIED label contributes no evidence.

Read-only: repairs nothing, adds no probes/integrations, never rewrites
CAPABILITIES.md. Stale/false labels are findings (LC1.8 owns truth-drift).

CLI::

    python tools/cosmos_capability_reconciliation.py --root . [--json] [--output <path>]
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

from tools import cosmos_capability_health as H

SCHEMA = "cosmos.capability-reconciliation/1"

# Governed integration-surface entrypoints. A reference here is deterministic
# integration evidence; absence is reported, never guessed.
INTEGRATION_SURFACES: dict[str, list[str]] = {
    "cli_dispatch": ["tools/cosmos.py"],
    "mcp_registration": ["tools/cosmos_mcp_server.py"],
    "hook_configuration": [".githooks/commit-msg", ".githooks/pre-push", ".githooks/pre-commit"],
    "api_routes": [],
    "runtime_wiring": [],          # filled from runtime/cosmos_runtime/*.py
    "serving_plane": ["tools/cosmos_serving.py"],
    "plugin_adapter": [],
}

# Observed status ladder.
IMPL_MISSING = "IMPLEMENTATION_MISSING"
UNINTEGRATED = "IMPLEMENTED_UNINTEGRATED"
INTEGRATION_UNPROVEN = "IMPLEMENTED_INTEGRATION_UNPROVEN"
BUILT_UNPROVABLE = "BUILT_UNPROVABLE"
LIVE = {
    "WORKING": "LIVE_WORKING",
    "DEGRADED": "LIVE_DEGRADED",
    "NOT_CONNECTED": "LIVE_NOT_CONNECTED",
    "DISABLED": "LIVE_DISABLED",
    "ERROR": "LIVE_ERROR",
    "UNKNOWN": "LIVE_UNKNOWN",
}

CLAIM_CONSISTENT = "CLAIM_CONSISTENT"
CLAIM_OVERSTATED = "CLAIM_OVERSTATED"
CLAIM_UNDERSTATED = "CLAIM_UNDERSTATED"
CLAIM_NOT_LIVE_PROVABLE = "CLAIM_NOT_LIVE_PROVABLE"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


def _git_ls_files(root: Path, pattern: str = "*") -> list[str]:
    try:
        proc = subprocess.run(["git", "-C", str(root), "ls-files", pattern],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def _surface_texts(root: Path) -> dict[str, dict[str, str]]:
    """Read each governed integration surface once (file -> text)."""
    surfaces: dict[str, dict[str, str]] = {}
    runtime_files = [p for p in _git_ls_files(root, "runtime/cosmos_runtime/*.py")]
    plugin_files = [p for p in _git_ls_files(root, "tools/*adapter*.py")] + \
                   [p for p in _git_ls_files(root, "tools/*plugin*.py")]
    patterns = dict(INTEGRATION_SURFACES)
    patterns["runtime_wiring"] = runtime_files
    patterns["plugin_adapter"] = plugin_files
    for name, files in patterns.items():
        text: dict[str, str] = {}
        for rel in files:
            try:
                text[rel] = (root / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        surfaces[name] = text
    return surfaces


def _cited_modules(paths: list[str]) -> list[str]:
    """Derive importable module tokens from cited concrete repo paths."""
    modules: set[str] = set()
    for p in paths:
        rel = str(p)
        if not (rel.startswith("tools/") or rel.startswith("runtime/")):
            continue
        base = Path(rel).name
        if base.endswith(".py"):
            modules.add(base[:-3])
        else:  # `tools/pkg.module` style citation
            parts = rel.split("/")
            if len(parts) >= 2:
                modules.add(parts[-1].split(".")[0])
                if len(parts) >= 3:
                    modules.add(parts[1].split(".")[0])
    return sorted(modules)


def _sections(root: Path, row_names: set[str]) -> dict[str, str]:
    """Map commissioned row name -> nearest preceding heading (light augmentation
    over the canonical table convention; does not fork the parser)."""
    try:
        text = (root / "docs" / "CAPABILITIES.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    section = ""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith("#"):
            section = re.sub(r"^#+\s*", "", line).strip()
            continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) == 5 and cells[0] in row_names:
                out[cells[0]] = section
    return out


def _integration_status(root: Path, paths: list[str], surfaces: dict[str, dict[str, str]]) -> tuple[str, str, str]:
    """Returns (status, entrypoint, evidence_source). Never guesses."""
    modules = _cited_modules(paths)
    if not modules:
        return "UNPROVEN", "", "no concrete integration-module citation"
    for sname, files in surfaces.items():
        for rel, text in files.items():
            for mod in modules:
                if re.search(rf"(?<![\w.]){re.escape(mod)}(?![\w])", text):
                    return "CONFIRMED", rel, f"{sname}: references {mod} ({rel})"
    # Referenced somewhere outside the governed entrypoint surfaces -> unproven.
    tracked = [p for p in _git_ls_files(root, "*.py")] + [p for p in _git_ls_files(root, "*.md")]
    surface_files = {rel for files in surfaces.values() for rel in files}
    for rel in tracked:
        if rel in surface_files:
            continue
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for mod in modules:
            if re.search(rf"(?<![\w.]){re.escape(mod)}(?![\w])", text):
                return "UNPROVEN", "", f"reference only outside a governed entrypoint ({rel})"
    return "UNINTEGRATED", "", "no reference found in tracked sources"


def _claim_relation(stated: str, observed: str, mapped_probe: bool, probe_status: str) -> str:
    # Implementation truth first: a VERIFIED/PARTIAL claim over missing
    # implementation evidence is overstated regardless of probe mapping.
    if observed == IMPL_MISSING:
        return CLAIM_OVERSTATED if stated in ("VERIFIED", "PARTIAL") else INSUFFICIENT_EVIDENCE
    if not mapped_probe:
        return CLAIM_NOT_LIVE_PROVABLE
    if observed == "LIVE_WORKING":
        return CLAIM_CONSISTENT if stated in ("VERIFIED", "PARTIAL") else CLAIM_UNDERSTATED
    if observed in ("LIVE_DEGRADED", "LIVE_NOT_CONNECTED", "LIVE_UNKNOWN", "LIVE_ERROR", "LIVE_DISABLED"):
        return CLAIM_OVERSTATED if stated == "VERIFIED" else CLAIM_NOT_LIVE_PROVABLE
    if observed in (UNINTEGRATED, INTEGRATION_UNPROVEN, BUILT_UNPROVABLE):
        return CLAIM_OVERSTATED if stated == "VERIFIED" else CLAIM_NOT_LIVE_PROVABLE
    return INSUFFICIENT_EVIDENCE


def collect(root: Path | str, *, per_probe_timeout: float = 15.0,
            probe_report: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(root)
    rows = H.parse_commissioned(root)
    row_names = {r["name"] for r in rows}
    sections = _sections(root, row_names)
    # probe_report lets tests inject deterministic probe results; production runs
    # the governed bounded probes exactly as governed.
    report = probe_report if probe_report is not None else H.run_all(root, per_probe_timeout=per_probe_timeout)
    probe_by_id = {c.get("id"): c for c in report.get("capabilities", [])}
    drift_by_name = {d["name"]: d.get("missing_paths", []) for d in H.claim_drift(root)}
    surfaces = _surface_texts(root)

    records: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    counts = {k: 0 for k in [
        "commissioned_total", "stated_VERIFIED", "stated_PARTIAL", "stated_PENDING", "stated_FUTURE",
        "implementation_present", "implementation_missing",
        "integration_confirmed", "integration_unproven", "integration_not_connected",
        "probe_mapped", "probe_unmapped",
        # live-probe dimension (probe truth — preserves the governed distinctions)
        "live_WORKING", "live_DEGRADED", "live_NOT_CONNECTED", "live_DISABLED", "live_ERROR",
        "live_UNKNOWN", "live_NO_LIVE_PROBE", "built_unprovable",
        "CLAIM_CONSISTENT", "CLAIM_OVERSTATED", "CLAIM_UNDERSTATED", "CLAIM_NOT_LIVE_PROVABLE", "INSUFFICIENT_EVIDENCE",
        "missing_path", "integration_gap", "probe_coverage_gap", "duplicate_identity",
    ]}
    observed_statuses: dict[str, int] = {}

    for row in rows:
        name = row["name"]
        duplicate = name in seen_names
        seen_names.add(name)
        counts["commissioned_total"] += 1
        stated = row["verification"]
        counts[f"stated_{stated}"] = counts.get(f"stated_{stated}", 0) + 1
        if duplicate:
            counts["duplicate_identity"] += 1

        citations = list(H._cited_paths(row["implementation"]))  # materialize: generators exhaust once
        present = [p for p in citations if H._path_present(root, p)]
        missing = [p for p in citations if not H._path_present(root, p)]
        drift_missing = drift_by_name.get(name, [])

        # Implementation status (presence ≠ implementation; spec/test-only is not implemented).
        if not citations:
            impl_status = "MISSING"
        elif not present:
            impl_status = "MISSING"
        else:
            real = [p for p in present if not _is_spec_or_test(p)]
            if real:
                impl_status = "PRESENT"
            elif any(p.startswith("docs/") or p.endswith(".md") for p in present):
                impl_status = "SPEC_ONLY"
            else:
                impl_status = "TEST_ONLY"
        if impl_status == "PRESENT":
            counts["implementation_present"] += 1
        else:
            counts["implementation_missing"] += 1

        # Integration (deterministic evidence only).
        if impl_status == "PRESENT":
            integ_status, entrypoint, integ_source = _integration_status(root, present, surfaces)
        else:
            integ_status, entrypoint, integ_source = "UNPROVEN", "", "implementation not present"
        if integ_status == "CONFIRMED":
            counts["integration_confirmed"] += 1
        elif integ_status == "UNINTEGRATED":
            counts["integration_not_connected"] += 1
        else:
            counts["integration_unproven"] += 1
        if integ_status != "CONFIRMED":
            counts["integration_gap"] += 1

        # Live probe: exactly the governed reconcile() match (never a looser one).
        probe_id = next((pid for key, pid in H._PROBE_MAP.items() if key in name.lower()), None)
        probe = probe_by_id.get(probe_id) if probe_id else None
        if probe_id and probe is not None:
            counts["probe_mapped"] += 1
            probe_status = probe.get("status", "UNKNOWN")
            probe_detail = probe.get("detail", "")
        else:
            counts["probe_unmapped"] += 1
            counts["probe_coverage_gap"] += 1
            probe_status = "NO_LIVE_PROBE"
            probe_detail = "no commissioned-row→live-probe mapping (BUILT_UNPROVABLE unless another canonical probe provides deterministic evidence)"

        # Observed status (orthogonal ladder; a VERIFIED label contributes nothing).
        if impl_status != "PRESENT":
            observed = IMPL_MISSING
        elif integ_status != "CONFIRMED":
            observed = UNINTEGRATED if integ_status == "UNINTEGRATED" else INTEGRATION_UNPROVEN
        elif probe_status == "NO_LIVE_PROBE":
            observed = BUILT_UNPROVABLE
        else:
            observed = LIVE.get(probe_status, "LIVE_UNKNOWN")
        # Live-probe dimension = the PROBE's own result (governed distinctions
        # preserved: DISABLED is never ERROR, missing coverage is never WORKING).
        if probe_status in ("WORKING", "DEGRADED", "NOT_CONNECTED", "DISABLED", "ERROR", "UNKNOWN"):
            counts[f"live_{probe_status}"] += 1
        else:  # NO_LIVE_PROBE
            counts["live_NO_LIVE_PROBE"] += 1
            counts["built_unprovable"] += 1
        counts["missing_path"] += len(missing)
        observed_statuses[observed] = observed_statuses.get(observed, 0) + 1

        relation = _claim_relation(stated, observed, bool(probe_id and probe), probe_status)
        counts[relation] = counts.get(relation, 0) + 1

        unavailable: list[str] = []
        if probe_status == "UNKNOWN":
            unavailable.append("probe could not run in this environment -> UNKNOWN (never PASS)")
        if probe_status == "NO_LIVE_PROBE":
            unavailable.append("no live-probe coverage -> BUILT_UNPROVABLE (never assumed working)")

        records.append({
            "name": name,
            "section": sections.get(name),
            "duplicate_identity": duplicate,
            "stated_verification": stated,
            "implementation_citations": citations,
            "actual_implementation_evidence": present,
            "missing_implementation_paths": sorted(set(missing) | set(drift_missing)),
            "implementation_status": impl_status,
            "integration_entrypoint": entrypoint,
            "integration_evidence_source": integ_source,
            "integration_status": integ_status,
            "live_probe_id": probe_id,
            "live_probe_result": probe_status,
            "probe_evidence_detail": probe_detail,
            "observed_status": observed,
            "claim_relation": relation,
            "unavailable_or_unprovable": unavailable,
        })

    records.sort(key=lambda r: r["name"])

    # Required reconciliation invariants. Population: 55 commissioned rows
    # (65 at LC1.4 through LC1.12, less the ten Studio/Observatory/Control
    # Center rows retired by X-170) with the label distribution
    # VERIFIED=40 / PARTIAL=15; the operator requires the capability
    # population to be exact, so every count here is swept with it.
    checks = {
        "exactly_55_commissioned_once": counts["commissioned_total"] == 55 and counts["duplicate_identity"] == 0,
        "stated_label_distribution_visible": counts.get("stated_VERIFIED", 0) == 40 and counts.get("stated_PARTIAL", 0) == 15,
        "probe_mapping_not_generalized": counts["probe_mapped"] + counts["probe_unmapped"] == 55,
        "verifed_label_contributes_no_evidence": all(
            r["observed_status"] != "LIVE_WORKING" or r["live_probe_result"] == "WORKING" for r in records),
        "no_label_determines_observed": all(
            r["observed_status"] not in ("LIVE_WORKING",) or r["stated_verification"] != "PENDING" for r in records),
        "probe_results_bound_to_capability": all(
            r["live_probe_id"] is None or probe_by_id.get(r["live_probe_id"], {}).get("id") == r["live_probe_id"]
            for r in records),
    }
    for key in counts:
        if key in ("commissioned_total",):
            continue

    return {
        "schema": SCHEMA,
        "read_only": True,
        "head": report.get("head"),
        "counts": counts,
        "required_checks": checks,
        "probe_summary": report.get("summary"),
        "observed_statuses": observed_statuses,
        "commissioned_total_rows": len(rows),
        "records": records,
        "claim_drift": H.claim_drift(root),
        "unobservable": [
            {"item": r["name"], "status": "UNAVAILABLE", "reason": reason}
            for r in records for reason in r["unavailable_or_unprovable"]
        ],
    }


def _is_spec_or_test(path: str) -> bool:
    p = path.replace("\\", "/")
    if p.endswith(".md"):
        return True
    if p.startswith("docs/") or p.startswith("spec/") or p.startswith("research/"):
        return True
    if p.startswith("runtime/tests/") or "/test_" in p or p.startswith("tests/"):
        return True
    return False


def render_summary(c: dict[str, Any]) -> str:
    n = c["counts"]
    return "\n".join([
        f"commissioned: {n['commissioned_total']} (stated VERIFIED={n['stated_VERIFIED']} PARTIAL={n['stated_PARTIAL']})",
        f"implementation present/missing: {n['implementation_present']}/{n['implementation_missing']} "
        f"| missing paths: {n['missing_path']}",
        f"integration confirmed/unproven/not-connected: {n['integration_confirmed']}/{n['integration_unproven']}"
        f"/{n['integration_not_connected']} | gaps: {n['integration_gap']}",
        f"probe mapped/unmapped: {n['probe_mapped']}/{n['probe_unmapped']} | coverage gap: {n['probe_coverage_gap']}",
        f"live WORKING={n['live_WORKING']} DEGRADED={n['live_DEGRADED']} NOT_CONNECTED={n['live_NOT_CONNECTED']} "
        f"DISABLED={n['live_DISABLED']} ERROR={n['live_ERROR']} UNKNOWN={n['live_UNKNOWN']} "
        f"BUILT_UNPROVABLE={n['built_unprovable']}",
        f"observed statuses: {json.dumps(c.get('observed_statuses', {}), sort_keys=True)}",
        f"claim consistent={n.get('CLAIM_CONSISTENT', 0)} overstated={n.get('CLAIM_OVERSTATED', 0)} "
        f"understated={n.get('CLAIM_UNDERSTATED', 0)} not-live-provable={n.get('CLAIM_NOT_LIVE_PROVABLE', 0)} "
        f"insufficient={n.get('INSUFFICIENT_EVIDENCE', 0)}",
        f"duplicate_identity={n['duplicate_identity']} | head={c.get('head')}",
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos-capability-reconciliation",
                                     description="LC1.4 capability reconciliation (read-only)")
    parser.add_argument("--root", default=".")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    result = collect(root)
    if args.output:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        sys.stdout.write(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(render_summary(result) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
