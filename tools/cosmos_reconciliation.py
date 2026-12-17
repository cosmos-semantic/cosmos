#!/usr/bin/env python3
"""LC1.3 — obligation reconciliation (truth-reconciliation, read-only).

Reconciles every canonical obligation across eight truth dimensions using the
*existing* canonical machinery as authority — never a second registry, state
machine, alternative ledger, or manual obligation database:

* **source truth**        — ``load_sources`` / citation identity, fingerprint, state, missing, conflicting
* **ledger truth**        — ``read_events`` sequence, ``load_registry`` replay, closure, duplicate
                            closure events, reopen state, ``verify_ledger`` chain integrity
* **work-unit provenance**— ``authorized_work_units``, reachable commits carrying the trailers,
                            commits cited by certification evidence, trailer mismatches
* **receipt truth**       — durable existence, ``verify_receipt`` digest, gate PASS, committed
                            target, reachability, work_unit_commits carrying an authorized trailer
* **cancellation truth**  — committed decision content, ``Status: ATTESTED``, names the obligation
* **claim-state truth**   — explicit CLAIMED_UNCERTIFIED inventory; "source says done" is never
                            converted to CERTIFIED or CANCELLED here
* **identity/duplicate truth** — duplicate ids/local_ids, governed aliases, invalid alias targets
* **source-coverage truth** — ``sources.json`` vs the LC1.2 plan census; unregistered documents with
                            deterministic obligation-shaped commitments become *candidates*, never
                            auto-created obligations

Findings are multi-flag: one obligation may carry several defects at once (no
forced mutually-exclusive buckets).

Read-only: this module never certifies, cancels, reopens, syncs, adds sources,
or rewrites plans.

CLI::

    python tools/cosmos_reconciliation.py --root . [--json] [--output <path>]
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
from tools.cosmos_obligations import CANCELLED, CERTIFIED, IN_PROGRESS, OPEN  # state constants (distinct from the flag names above)

SCHEMA = "cosmos.obligation-reconciliation/1"
UNAVAILABLE = "UNAVAILABLE"

# Required classifications (may co-occur as flags on one record).
CONSISTENT_OPEN = "CONSISTENT_OPEN"
CONSISTENT_CERTIFIED = "CONSISTENT_CERTIFIED"
CONSISTENT_CANCELLED = "CONSISTENT_CANCELLED"
CLAIMED_UNCERTIFIED = "CLAIMED_UNCERTIFIED"
SOURCE_MISSING = "SOURCE_MISSING"
CONFLICTING_CITATIONS = "CONFLICTING_CITATIONS"
DUPLICATE_IDENTITY = "DUPLICATE_IDENTITY"
ALIAS_VALID = "ALIAS_VALID"
ALIAS_INVALID = "ALIAS_INVALID"
RECEIPT_MISSING = "RECEIPT_MISSING"
RECEIPT_INVALID = "RECEIPT_INVALID"
RECEIPT_UNREACHABLE = "RECEIPT_UNREACHABLE"
RECEIPT_WORK_UNIT_MISMATCH = "RECEIPT_WORK_UNIT_MISMATCH"
CANCELLATION_INVALID = "CANCELLATION_INVALID"
MISSING_SOURCE_COVERAGE = "MISSING_SOURCE_COVERAGE"
UNKNOWN = "UNKNOWN/INSUFFICIENT_EVIDENCE"
# Additional surface flags (beyond the required set).
DUPLICATE_CLOSURE = "DUPLICATE_CLOSURE"
REOPENED = "REOPENED"

DECISION_PATH_RE = re.compile(r"^\**Status:?\**:\s*\**ATTESTED\b", re.IGNORECASE | re.MULTILINE)


def _git(root: Path, *args: str, timeout: int = 45) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


# --------------------------------------------------------------------------- cancellation truth
def check_cancellation(root: Path, obligation_id: str, evidence: dict[str, Any]) -> list[str]:
    """Cancellation truth: committed decision content, ATTESTED, names the obligation.

    Checked from the committed file content — never from filename or prose alone.
    Returns defect flags (empty == CONSISTENT_CANCELLED).
    """
    flags: list[str] = []
    decision_rel = evidence.get("decision") or evidence.get("path")
    if not decision_rel:
        return [CANCELLATION_INVALID]
    rel = Path(str(decision_rel))
    if rel.is_absolute() or ".." in rel.parts or rel.parts[:2] != ("governance", "decisions") or rel.suffix != ".md":
        return [CANCELLATION_INVALID]
    if _git(root, "cat-file", "-e", f"HEAD:{rel.as_posix()}") is None or _git(root, "cat-file", "-e", f"HEAD:{rel.as_posix()}").returncode != 0:
        return [CANCELLATION_INVALID]
    show = _git(root, "show", f"HEAD:{rel.as_posix()}")
    if show is None or show.returncode != 0:
        return [CANCELLATION_INVALID]
    text = show.stdout
    if not DECISION_PATH_RE.search(text):
        flags.append(CANCELLATION_INVALID)  # draft / unattested decision is not authority
    if obligation_id not in text:
        flags.append(CANCELLATION_INVALID)
    return flags


# --------------------------------------------------------------------------- receipt truth
def check_receipt(root: Path, obligation_id: str, evidence: dict[str, Any],
                  authorized: set[str]) -> tuple[list[str], dict[str, Any]]:
    """Receipt truth for one CERTIFIED closure. Returns (flags, details)."""
    flags: list[str] = []
    rid = str(evidence.get("receipt_id") or "")
    details: dict[str, Any] = {"receipt_id": rid, "checked": False}
    if not rid:
        return [RECEIPT_MISSING], details
    path = root / obl.DURABLE_RECEIPTS_RELATIVE / f"{rid}.json"
    if not path.is_file():
        return [RECEIPT_MISSING], details
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [RECEIPT_INVALID], details
    details["checked"] = True
    from tools.cosmos_check_runner import verify_receipt
    valid, reason = verify_receipt(receipt)
    if not valid:
        flags.append(RECEIPT_INVALID)
        details["digest"] = reason
    if receipt.get("gate_verdict") != "PASS":
        flags.append(RECEIPT_INVALID)
        details["gate_verdict"] = receipt.get("gate_verdict")
    target = receipt.get("target") or {}
    commit = str(target.get("commit") or "")
    if target.get("includes_uncommitted") or not re.fullmatch(r"[0-9a-f]{40}", commit):
        flags.append(RECEIPT_INVALID)
        details["target"] = commit or "missing"
    else:
        anc = _git(root, "merge-base", "--is-ancestor", commit, "HEAD")
        if anc is None or anc.returncode != 0:
            flags.append(RECEIPT_UNREACHABLE)
            details["target"] = commit
    # work_unit_commits must exist and actually carry an authorized trailer.
    cited = list(evidence.get("work_unit_commits") or [])
    details["work_unit_commits"] = cited
    if authorized and not cited:
        flags.append(RECEIPT_WORK_UNIT_MISMATCH)
    for sha in cited:
        log = _git(root, "log", "-1", "--format=%B", sha)
        if log is None or log.returncode != 0:
            flags.append(RECEIPT_WORK_UNIT_MISMATCH)
            details.setdefault("missing_commits", []).append(sha)
            continue
        bodies = log.stdout
        trailers = set(obl._work_unit_trailers(bodies))
        if not (trailers & set(authorized)):
            flags.append(RECEIPT_WORK_UNIT_MISMATCH)
            details.setdefault("trailer_mismatch", []).append(
                {"commit": sha, "trailers": sorted(trailers), "authorized": sorted(authorized)})
    return flags, details


# --------------------------------------------------------------------------- source coverage
def _deterministic_citations(text: str, path: str) -> list[Any]:
    try:
        return obl.extract_text(text, path=path, namespace="COVERAGE",
                                extractors=["checkbox", "work-unit-bullet", "work-unit-table", "ruling-table"])
    except Exception:  # noqa: BLE001 - a malformed document must not crash reconciliation
        return []


def check_source_coverage(root: Path) -> list[dict[str, Any]]:
    """Candidate missing-source coverage: tracked planning documents with
    deterministic obligation-shaped commitments that are not a registered
    source. Candidates only — never auto-created obligations."""
    registered = {str(s.get("path")).replace("\\", "/") for s in obl.load_sources(root)}
    candidates: list[dict[str, Any]] = []
    try:
        from tools.cosmos_plan_census import planning_kind
    except Exception:  # noqa: BLE001
        return candidates
    listing = _git(root, "ls-files", "*.md")
    if listing is None or listing.returncode != 0:
        return candidates
    for identity in sorted(line.strip() for line in listing.stdout.splitlines() if line.strip()):
        if not planning_kind(identity) or identity in registered:
            continue
        try:
            text = (root / identity).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        citations = _deterministic_citations(text, identity)
        if not citations:
            continue
        ids = sorted({c.local_id for c in citations if c.local_id})
        candidates.append({
            "path": identity,
            "kind": planning_kind(identity),
            "deterministic_citations": len(citations),
            "sample_local_ids": ids[:8],
            "flags": [MISSING_SOURCE_COVERAGE],
            "note": "candidate missing-source coverage — NOT auto-created as an obligation",
        })
    return candidates


# --------------------------------------------------------------------------- collect
def collect(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    registry = obl.load_registry(root)          # replayed ledger truth
    events = obl.read_events(root)              # raw event sequence
    sources = obl.load_sources(root)            # source registry
    chain = obl.verify_ledger(root)             # chain integrity
    pending, plan_sync_missing = obl.plan_sync(root)   # read-only
    try:
        lc03 = obl.reconcile(root)              # LC0.3 reconcile = ONE input
    except Exception as exc:  # noqa: BLE001
        lc03 = {"error": str(exc)}

    # ---- identity / duplicate truth (from RAW events: dict keys are unique, so
    # a duplicated obligation id is only visible in the event sequence)
    local_id_owner: dict[tuple[str, str], list[str]] = {}
    for ob in registry.values():
        if ob.local_id:
            local_id_owner.setdefault((ob.namespace, ob.local_id), []).append(ob.obligation_id)
    opened_tally: dict[str, int] = {}
    for event in events:
        if event.get("event") == "OPENED":
            oid = str(event.get("obligation_id"))
            opened_tally[oid] = opened_tally.get(oid, 0) + 1
    duplicate_ids = sorted(oid for oid, n in opened_tally.items() if n > 1)
    duplicate_local = [f"{ns}/{lid}" for (ns, lid), owners in sorted(local_id_owner.items()) if len(owners) > 1]

    alias_flags: list[dict[str, Any]] = []
    for source in sources:
        for canonical, target in (source.get("aliases") or {}).items():
            exists = target in registry
            alias_flags.append({
                "canonical": str(canonical), "target": str(target),
                "flags": [ALIAS_VALID] if exists else [ALIAS_INVALID],
                "source_path": str(source.get("path")),
            })

    # ---- per-obligation reconciliation
    records: list[dict[str, Any]] = []
    receipt_checked = receipt_invalid = 0
    cancellation_checked = cancellation_invalid = 0
    wu_mismatches = 0
    for oid in sorted(registry):
        ob = registry[oid]
        flags: list[str] = []
        details: dict[str, Any] = {}

        # source truth
        if ob.missing_citations:
            flags.append(SOURCE_MISSING)
            details["missing_citations"] = list(ob.missing_citations)
        if ob.conflicting_citations:
            flags.append(CONFLICTING_CITATIONS)

        # ledger truth: closure events / reopen
        own_events = [e for e in events if e.get("obligation_id") == oid]
        closures = [e for e in own_events if e.get("event") in ("CERTIFIED", "CANCELLED")]
        reopens = [e for e in own_events if e.get("event") == "REOPENED"]
        if len(closures) > 1:
            flags.append(DUPLICATE_CLOSURE)
            details["closure_events"] = len(closures)
        if reopens:
            flags.append(REOPENED)
            details["reopen_events"] = len(reopens)
        details["event_sequence"] = [e.get("event") for e in own_events]

        # claim-state / state truth
        if ob.state == CLAIMED_UNCERTIFIED:
            flags.append(CLAIMED_UNCERTIFIED)
        elif ob.state in (OPEN, IN_PROGRESS, "WAITING_OPERATOR", "WAITING"):
            flags.append(CONSISTENT_OPEN)

        authorized = obl.authorized_work_units(root, ob)

        # receipt truth
        if ob.state == CERTIFIED:
            evidence = (ob.closure or {}).get("evidence") or {}
            rflags, rdetails = check_receipt(root, oid, evidence, authorized)
            if rdetails.get("checked"):
                receipt_checked += 1
            if any(f in rflags for f in (RECEIPT_MISSING, RECEIPT_INVALID, RECEIPT_UNREACHABLE, RECEIPT_WORK_UNIT_MISMATCH)):
                receipt_invalid += 1
            flags.extend(rflags)
            details["receipt"] = rdetails
            if RECEIPT_WORK_UNIT_MISMATCH in rflags:
                wu_mismatches += 1
            if not rflags:
                flags.append(CONSISTENT_CERTIFIED)

        # cancellation truth
        if ob.state == CANCELLED:
            evidence = (ob.closure or {}).get("evidence") or {}
            cancellation_checked += 1
            cflags = check_cancellation(root, oid, evidence)
            if cflags:
                flags.extend(cflags)
                cancellation_invalid += 1
            else:
                flags.append(CONSISTENT_CANCELLED)

        if not flags:
            flags.append(UNKNOWN)

        records.append({
            "obligation_id": oid, "namespace": ob.namespace, "local_id": ob.local_id,
            "kind": ob.kind, "state": ob.state, "source_state": ob.source_state,
            "authorized_work_units": sorted(authorized),
            "flags": sorted(set(flags)), "details": details,
        })

    coverage = check_source_coverage(root)

    # ---- counts
    states = {"OPEN": 0, "IN_PROGRESS": 0, "WAITING_OPERATOR": 0,
              "CLAIMED_UNCERTIFIED": 0, "CERTIFIED": 0, "CANCELLED": 0, "OTHER": 0}
    for ob in registry.values():
        if ob.state in states:
            states[ob.state] += 1
        else:
            states["OTHER"] += 1
    flag_counts: dict[str, int] = {}
    for rec in records:
        for f in rec["flags"]:
            flag_counts[f] = flag_counts.get(f, 0) + 1

    counts = {
        "total_obligations": len(registry),
        "by_state": states,
        "ledger_chain_valid": bool(chain.get("chain_valid")),
        "ledger_events": chain.get("events"),
        "plan_sync_pending": len(pending),
        "source_missing": flag_counts.get(SOURCE_MISSING, 0),
        "conflicting_citations": flag_counts.get(CONFLICTING_CITATIONS, 0),
        "duplicate_identity": len(duplicate_ids) + len(duplicate_local),
        "alias_valid": sum(1 for a in alias_flags if ALIAS_VALID in a["flags"]),
        "alias_invalid": sum(1 for a in alias_flags if ALIAS_INVALID in a["flags"]),
        "certified_receipts_checked": receipt_checked,
        "certified_receipts_invalid": receipt_invalid,
        "cancellations_checked": cancellation_checked,
        "cancellations_invalid": cancellation_invalid,
        "work_unit_binding_mismatch": wu_mismatches,
        "missing_source_coverage": len(coverage),
        "claimed_uncertified_count": states["CLAIMED_UNCERTIFIED"],
        "duplicate_closure_events": flag_counts.get(DUPLICATE_CLOSURE, 0),
    }

    return {
        "schema": SCHEMA,
        "read_only": True,
        "counts": counts,
        "mandatory_checks": {
            "verify_ledger": chain,
            "plan_sync": {"pending_events": len(pending), "pending": pending,
                          "missing_sources": plan_sync_missing},
            "lc03_reconcile": lc03,
        },
        "aliases": alias_flags,
        "duplicate_identity": {"duplicate_ids": duplicate_ids, "duplicate_local_ids": duplicate_local},
        "claimed_uncertified": sorted(o.obligation_id for o in registry.values()
                                      if o.state == CLAIMED_UNCERTIFIED),
        "linux_investigation": _linux_investigation_note(root),
        "source_coverage_candidates": coverage,
        "records": records,
        "unobservable": _unobservable(records, chain, plan_sync_missing),
    }


def _linux_investigation_note(root: Path) -> dict[str, Any]:
    """Honest inventory of the recovered Linux investigation's obligation-source
    relationship: scheduled research, no implementation authority, no LC work-unit."""
    path = "docs/investigations/2026-09-23-COSMOS-UNIVERSAL-NAMESPACE-LINUX-TASK.md"
    p = root / path
    if not p.is_file():
        return {"path": path, "status": "ABSENT_ON_CANONICAL", "registered_source": False}
    registered = {str(s.get("path")).replace("\\", "/") for s in obl.load_sources(root)}
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"path": path, "registered_source": False, "note": "unreadable"}
    citations = _deterministic_citations(text, path)
    return {
        "path": path,
        "registered_source": path in registered,
        "deterministic_citations": len(citations),
        "stated_status": "DEFERRED / SCHEDULED - RESEARCH ONLY",
        "implementation_authority": "NONE",
        "execution_state": "SCHEDULED_NOT_EXECUTED",
        "new_lc_work_unit_created": False,
        "note": "scheduled research / not executed; inventoried only, not converted to an obligation; research not begun",
    }


def _unobservable(records: list[dict[str, Any]], chain: dict[str, Any], pending: list[Any]) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    if not chain.get("chain_valid"):
        found.append({"item": "ledger_chain", "status": UNAVAILABLE,
                      "reason": "; ".join(chain.get("errors", []))[:300] or "chain invalid"})
    if pending:
        found.append({"item": "plan_sync", "status": UNAVAILABLE,
                      "reason": f"{len(pending)} pending events (ledger behind sources)"})
    return found


def render_summary(c: dict[str, Any]) -> str:
    n = c["counts"]
    return "\n".join([
        f"obligations: {n['total_obligations']} | chain_valid={n['ledger_chain_valid']} "
        f"events={n['ledger_events']} | plan_sync pending={n['plan_sync_pending']}",
        f"states: {json.dumps(n['by_state'], sort_keys=True)}",
        f"source_missing={n['source_missing']} conflicting={n['conflicting_citations']} "
        f"duplicate_identity={n['duplicate_identity']} alias_valid={n['alias_valid']} "
        f"alias_invalid={n['alias_invalid']}",
        f"receipts checked={n['certified_receipts_checked']} invalid={n['certified_receipts_invalid']} "
        f"cancellations={n['cancellations_checked']}/{n['cancellations_invalid']} "
        f"wu_mismatch={n['work_unit_binding_mismatch']}",
        f"missing_source_coverage={n['missing_source_coverage']} "
        f"duplicate_closure={n['duplicate_closure_events']}",
        f"lc03_reconcile clean={c['mandatory_checks']['lc03_reconcile'].get('clean')}",
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos-reconciliation", description="LC1.3 obligation reconciliation (read-only)")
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
