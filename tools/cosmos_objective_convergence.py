#!/usr/bin/env python3
"""Objective convergence checker (LOOP-2 / DEC-2026-0920-08).

The investigation (docs/investigations/2026-09-20-PERSISTENT-INTELLIGENCE-AND-
AUTONOMOUS-EXECUTION.md §G) found "what to do next" and "done" represented in
several places that can silently drift apart — the exact "silent confidence"
failure class Cosmos exists to kill. LOOP-2 converges them behind the **obligation
ledger as the durable spine**: a runtime task carries a back-reference
(`metadata["obligation_ref"]`, set via ``SQLiteRuntimeStore.link_obligation``) to
the obligation it executes.

This module makes drift *visible*: it cross-checks linked runtime tasks against
the obligation ledger and reports divergences. It never raises — a missing
runtime store or ledger is reported as "not present", not an error, so it is
safe to run as a health probe on any checkout.

One commissioned side effect (LC1.33 G3, LP3 handoff row "Objective
convergence"): every real verdict appends one best-effort firing record through
``tools.cosmos_session_start.record_trigger`` → the gitignored
``.cosmos/triggers/objective-convergence.jsonl`` (schema
``cosmos.trigger-record/1``), so the convergence verdict is recorded on the
production path that computed it — health probe, CLI, MCP or intake — instead of
only being observed on demand. The record is best-effort: it can never raise
into the caller, and this module still writes nothing else (never the ledger,
never the store).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SCHEMA = "cosmos.objective-convergence/1"
RUNTIME_DB_RELATIVE = Path(".cosmos") / "runtime.sqlite3"

# Divergence kinds.
MISSING_OBLIGATION = "missing_obligation"   # task links an obligation not in the ledger
STATE_DRIFT = "state_drift"                 # task COMPLETED but its obligation still OPEN

# LC1.33 G3 / LP3 handoff row "Objective convergence": commissioned auto-trigger
# firing record for a verdict this checker computes.
TRIGGER_CAPABILITY = "objective-convergence"
TRIGGER_KIND = "runtime:objective-convergence"
TRIGGER_SOURCE = "tools/cosmos_objective_convergence.py check"


def _fire_convergence(root: Path, report: dict[str, Any]) -> None:
    """Append one firing record for the verdict just computed (best-effort)."""
    try:
        from tools.cosmos_session_start import record_trigger
        divergences = report.get("divergences") or []
        record_trigger(
            root, TRIGGER_CAPABILITY, TRIGGER_KIND,
            "converged" if not divergences else "not-converged",
            source=TRIGGER_SOURCE,
            detail={
                "divergences": len(divergences),
                "kinds": sorted({d.get("kind") for d in divergences if d.get("kind")}),
                "linked": report.get("linked", 0),
                "unlinked": report.get("unlinked", 0),
                "runtime_store_present": bool(report.get("runtime_store_present")),
                "ledger_present": bool(report.get("ledger_present")),
            },
        )
    except Exception:  # noqa: BLE001 - the firing record is a side effect only
        return


def check(root: Path | str | None = None) -> dict[str, Any]:
    """Cross-check linked runtime tasks against the obligation ledger.

    Returns a report: whether each side is present, how many runtime tasks are
    linked vs. unlinked to an obligation, and any divergences. Never raises.
    Each real run also appends one best-effort ``runtime:objective-convergence``
    firing record (LC1.33 G3).
    """
    resolved = Path(root or Path.cwd()).resolve()
    report = _build_report(resolved)
    _fire_convergence(resolved, report)
    return report


def _build_report(root: Path) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema": SCHEMA, "root": str(root),
        "runtime_store_present": False, "ledger_present": False,
        "runtime_tasks": 0, "linked": 0, "unlinked": 0,
        "divergences": [], "detail": "",
    }

    db = root / RUNTIME_DB_RELATIVE
    if not db.is_file():
        report["detail"] = "no runtime store on this checkout (nothing executed via the runtime yet)"
        return report
    report["runtime_store_present"] = True

    try:
        from runtime.cosmos_runtime.model import TaskState
        from runtime.cosmos_runtime.store import SQLiteRuntimeStore
        tasks = SQLiteRuntimeStore(db).list_tasks()
    except Exception as exc:  # noqa: BLE001 - unreadable store is reported, not raised
        report["detail"] = f"runtime store unreadable ({type(exc).__name__}: {exc})"
        return report
    report["runtime_tasks"] = len(tasks)

    obligations: dict[str, Any] = {}
    if (root / "governance" / "obligations" / "sources.json").is_file():
        try:
            from tools import cosmos_obligations as O
            obligations = O.load_registry(root)
            report["ledger_present"] = True
        except Exception as exc:  # noqa: BLE001
            report["detail"] = f"obligation ledger unreadable ({type(exc).__name__}: {exc})"

    for task in tasks:
        obl_ref = (task.metadata or {}).get("obligation_ref")
        if not obl_ref:
            report["unlinked"] += 1
            continue
        report["linked"] += 1
        if not report["ledger_present"]:
            continue
        obl = obligations.get(obl_ref)
        if obl is None:
            report["divergences"].append({
                "kind": MISSING_OBLIGATION, "task_ref": task.task_ref,
                "obligation_ref": obl_ref,
                "detail": "runtime task links an obligation absent from the ledger",
            })
            continue
        # Execution done but the commitment never advanced past OPEN = drift.
        if task.task_state is TaskState.COMPLETED and getattr(obl, "state", "") == "OPEN":
            report["divergences"].append({
                "kind": STATE_DRIFT, "task_ref": task.task_ref, "obligation_ref": obl_ref,
                "task_state": task.task_state.value, "obligation_state": "OPEN",
                "detail": "runtime task completed but its obligation is still OPEN",
            })

    n = len(report["divergences"])
    report["detail"] = report["detail"] or (
        f"{report['linked']} linked, {report['unlinked']} unlinked runtime task(s); "
        f"{n} divergence(s)")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Objective convergence: runtime tasks vs. obligation ledger")
    ap.add_argument("--root", default=".")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    report = check(Path(args.root))
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"Objective convergence — {report['detail']}")
        for d in report["divergences"]:
            print(f"  [{d['kind']}] {d['task_ref']} -> {d['obligation_ref']}: {d['detail']}")
    return 1 if report["divergences"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
