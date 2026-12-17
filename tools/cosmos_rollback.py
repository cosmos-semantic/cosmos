"""cosmos-rollback: one-shot operator command to revert the world graph.

Side-store convention
---------------------
State-changing operator commands (bootstrap, apply, future writers) snapshot
the current ``.cosmos/graph.json`` to ``.cosmos/revisions/<UTC>.json``
BEFORE mutating. ``cosmos-rollback`` lists those snapshots, validates the
candidate against the ontology, and atomic-swaps it back into place.

This is intentionally a graph-state primitive. It does NOT touch the
attached Git repository — that is the *authority* for source files, not
something Cosmos rewrites. Rollback is "the world says a less-good state
was committed earlier; restore the better one."

Authority model
---------------
Rollback requires the same authority as a fresh operator apply. It emits
a ``cosmos.event/1`` record tagged ``rollback-applied`` so the rollback
itself is auditable in-world.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, List, Optional, Tuple

# Cosmos-side imports. Falls back to direct-path execution when the package
# isn't on sys.path (e.g. running from tools/ without `py -m`).
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from runtime.cosmos_runtime.ids import new_cosmos_id  # noqa: E402
from tools.validate_ontology import validate_graph  # noqa: E402


# Exit codes (kept stable; smoke and humans rely on them).
EX_OK = 0
EX_USAGE = 64
EX_NO_GRAPH = 2
EX_REVISION_NOT_FOUND = 2
EX_CANDIDATE_INVALID = 3
EX_ATOMIC_WRITE_FAIL = 4
EX_IO = 5


def _utc_slug() -> str:
    """UTC timestamp slug used in snapshot filenames."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _read_graph(graph_path: Path) -> List[dict]:
    if not graph_path.exists():
        raise FileNotFoundError(f"graph not found: {graph_path}")
    with graph_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError(f"graph root is not a list: {graph_path}")
    return data


def _atomic_write_graph(graph_path: Path, records: List[dict]) -> None:
    """Duplicate of the primitive in cosmos_capture_hook / cosmos_fs_watcher.

    Intentional duplication per layering convention: rollback must not
    depend on the hook modules to keep blast radius small.
    """
    graph_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = graph_path.with_suffix(graph_path.suffix + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            json.dump(records, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, graph_path)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def _revisions_dir(graph_path: Path) -> Path:
    return graph_path.parent / "revisions"


def snapshot_graph(graph_path: Path, *, label: Optional[str] = None) -> Path:
    """Copy the current graph to the revisions side-store.

    Returns the snapshot path. The caller is responsible for deciding WHEN
    to call this (i.e. immediately before a state-changing write).
    """
    rdir = _revisions_dir(graph_path)
    rdir.mkdir(parents=True, exist_ok=True)
    slug = _utc_slug()
    suffix = f"-{label}" if label else ""
    snap = rdir / f"{slug}{suffix}.json"
    records = _read_graph(graph_path)
    # Snapshot is a full copy, not a delta — restore is a single file swap.
    _atomic_write_graph(snap, records)
    return snap


def _list_revisions(graph_path: Path) -> List[Path]:
    rdir = _revisions_dir(graph_path)
    if not rdir.exists():
        return []
    return sorted(rdir.glob("*.json"))


def _display_name(path: Path) -> str:
    return path.stem  # YYYYMMDDTHHMMSSZ[-label]


def _summarize(records: List[dict]) -> Tuple[int, int, Optional[str]]:
    """Return (record_count, event_count, latest_head_sha_or_None)."""
    n = len(records)
    events = sum(1 for r in records if r.get("record_type") == "event")
    head = None
    # Prefer the most recent environment-record graph_revision if present.
    for r in reversed(records):
        if r.get("record_type") == "node" and r.get("entity_type") == "core.environment":
            rev = r.get("initial_state", {}).get("graph_revision")
            if rev:
                head = rev
                break
    return n, events, head


def cmd_list(graph_path: Path) -> int:
    snaps = _list_revisions(graph_path)
    if not snaps:
        print(f"no revisions in {_revisions_dir(graph_path)}", file=sys.stderr)
        return EX_OK
    print(f"revisions under {_revisions_dir(graph_path)}:")
    for snap in snaps:
        try:
            records = _read_graph(snap)
            n, events, head = _summarize(records)
            head_part = f" head={head}" if head else ""
            print(
                f"  {_display_name(snap)}  records={n} events={events}{head_part}"
            )
        except (OSError, ValueError) as exc:
            print(f"  {_display_name(snap)}  (unreadable: {exc})", file=sys.stderr)
    return EX_OK


def cmd_show(graph_path: Path, revision: str) -> int:
    snap = _resolve_snapshot(graph_path, revision)
    if snap is None:
        print(f"revision not found: {revision}", file=sys.stderr)
        return EX_REVISION_NOT_FOUND
    try:
        records = _read_graph(snap)
    except (OSError, ValueError) as exc:
        print(f"cannot read snapshot {snap}: {exc}", file=sys.stderr)
        return EX_IO
    n, events, head = _summarize(records)
    print(
        json.dumps(
            {
                "snapshot": str(snap),
                "records": n,
                "events": events,
                "graph_revision": head,
            },
            indent=2,
        )
    )
    return EX_OK


def _resolve_snapshot(graph_path: Path, revision: str) -> Optional[Path]:
    """Accept either a slug ('20251127T120000Z') or a full file stem."""
    rdir = _revisions_dir(graph_path)
    # Try exact match first.
    candidate = rdir / f"{revision}.json"
    if candidate.exists():
        return candidate
    # Then any snapshot whose stem starts with the prefix.
    matches = sorted(rdir.glob(f"{revision}*.json"))
    if matches:
        return matches[0]
    return None


def _validate_or_die(records: List[dict], graph_path: Path) -> int:
    errors = validate_graph(records)
    if errors:
        print(
            f"candidate failed ontology validation ({len(errors)} error(s)):",
            file=sys.stderr,
        )
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return EX_CANDIDATE_INVALID
    return EX_OK


def _emit_rollback_event(
    snapshot_path: Path,
    previous_records: List[dict],
    snapshot_records: List[dict],
) -> dict:
    """A schema-compliant cosmos.event/1 record documenting the rollback.

    The subject of the event is the world being restored -- represented by
    a real record ID drawn from the candidate (snapshot) graph. Picking a
    real record keeps subject_refs resolvable by validate_ontology's
    internal-reference check; using a real record from the candidate
    (rather than the freshly-emitted event itself) avoids trivial
    self-references and makes the event semantically about the restored
    world, not about the act of rolling back.

    Provenance and authority reference the rollback operator via
    {system, uri} object form rather than a real cosmos actor node --
    the operator is a process, not a node in the world.
    """
    snap_stem = _display_name(snapshot_path)
    # Deterministic subject_ref: the first record in the candidate that
    # has a cosmos:-prefixed id. Falls back to a synthetic but stable
    # hash-derived id only if the candidate is empty or has no eligible
    # records (which should not happen in practice -- a snapshot with
    # zero records is invalid).
    subject_id = None
    for rec in snapshot_records:
        rid = rec.get("id") if isinstance(rec, dict) else None
        if isinstance(rid, str) and rid.startswith("cosmos:"):
            subject_id = rid
            break
    if subject_id is None:
        import hashlib

        seed = hashlib.sha256(snap_stem.encode("utf-8")).digest()
        timestamp_ms = int(datetime.now(timezone.utc).timestamp() * 1000) & ((1 << 48) - 1)
        rand_a = int.from_bytes(seed[0:2], "big") & 0xFFF
        rand_b = int.from_bytes(seed[2:10], "big") & ((1 << 62) - 1)
        value = (
            (timestamp_ms << 80)
            | (0x7 << 76)
            | (rand_a << 64)
            | (0b10 << 62)
            | rand_b
        )
        subject_id = f"cosmos:{uuid.UUID(int=value)}"

    event_id = f"cosmos:{new_cosmos_id().split(':', 1)[1]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    return {
        "id": event_id,
        "schema": "cosmos.event/1",
        "record_type": "node",
        "node_type": "event",
        "event_type": "core.operator_action",
        "occurred_at": now_iso,
        "subject_refs": [subject_id],
        "authority": {
            "class": "cosmos",
            "source": {
                "system": "cosmos-rollback",
                "uri": snapshot_path.resolve().as_uri(),
                "display": f"cosmos-rollback operator ({snap_stem})",
            },
            "scope": "cosmos.rollback",
        },
        "provenance": [
            {
                "relation": "asserted_by",
                "source": {
                    "system": "cosmos-rollback",
                    "uri": snapshot_path.resolve().as_uri(),
                    "display": f"cosmos-rollback operator ({snap_stem})",
                },
                "observed_at": now_iso,
            }
        ],
        "temporal": {"created_at": now_iso},
        "summary": (
            f"Restored world graph from snapshot {snap_stem} "
            f"({len(snapshot_records)} records). "
            f"Pre-rollback graph had {len(previous_records)} records."
        ),
        "payload": {
            "action": "cosmos.rollback.applied",
            "outcome": "success",
            "evidence_refs": [snap_stem],
            "tags": ["rollback-applied", f"snapshot:{snap_stem}"],
            "previous_record_count": len(previous_records),
            "restored_record_count": len(snapshot_records),
            "snapshot_stem": snap_stem,
        },
    }


def cmd_rollback(
    graph_path: Path,
    revision: Optional[str],
    *,
    dry_run: bool,
    yes: bool,
) -> int:
    if not graph_path.exists():
        print(f"graph not found: {graph_path}", file=sys.stderr)
        return EX_NO_GRAPH

    # Snapshot the current graph first so the rollback itself is reversible.
    pre_snap = snapshot_graph(graph_path, label="pre-rollback")

    if revision is None:
        # No-arg: show latest snapshot and ask for confirmation.
        snaps = _list_revisions(graph_path)
        # Filter out the pre-rollback snapshot we just made.
        snaps = [s for s in snaps if s != pre_snap]
        if not snaps:
            print(
                "no revisions available to roll back to "
                f"(checked {_revisions_dir(graph_path)})",
                file=sys.stderr,
            )
            return EX_REVISION_NOT_FOUND
        target = snaps[-1]
    else:
        target = _resolve_snapshot(graph_path, revision)
        if target is None:
            print(f"revision not found: {revision}", file=sys.stderr)
            return EX_REVISION_NOT_FOUND

    # Load + validate candidate.
    try:
        candidate_records = _read_graph(target)
    except (OSError, ValueError) as exc:
        print(f"cannot read candidate {target}: {exc}", file=sys.stderr)
        return EX_IO

    rc = _validate_or_die(candidate_records, graph_path)
    if rc != EX_OK:
        return rc

    # Validate current too (so we know pre-state was good).
    current_records = _read_graph(graph_path)
    rc = _validate_or_die(current_records, graph_path)
    if rc != EX_OK:
        print(
            "warning: current graph fails ontology validation; "
            "rollback will still proceed because the candidate is valid",
            file=sys.stderr,
        )

    n_target, events_target, head_target = _summarize(candidate_records)
    n_current, events_current, _ = _summarize(current_records)

    print(f"would restore snapshot: {target.name}")
    print(
        f"  records: {n_target} (events: {events_target}, head: {head_target or 'unknown'})"
    )
    print(f"  current graph has: {n_current} records ({events_current} events)")
    print(f"  pre-rollback safety snapshot: {pre_snap.name}")

    if dry_run and not yes:
        print("dry-run: not writing (pass --yes to apply)")
        return EX_OK

    if not yes:
        # Belt and suspenders: even with --apply semantics, require --yes.
        print(
            "refusing to write without --yes (this is a destructive operator command)",
            file=sys.stderr,
        )
        return EX_USAGE

    # Compose final graph: candidate + a rollback-applied event record.
    final = list(candidate_records) + [
        _emit_rollback_event(target, current_records, candidate_records)
    ]

    try:
        _atomic_write_graph(graph_path, final)
    except OSError as exc:
        print(f"atomic write failed: {exc}", file=sys.stderr)
        return EX_ATOMIC_WRITE_FAIL

    print(f"rolled back to {target.name} (graph now has {len(final)} records)")
    print(f"pre-rollback snapshot preserved at {pre_snap}")
    return EX_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cosmos-rollback",
        description=(
            "Restore the world graph (.cosmos/graph.json) to a previously "
            "snapshotted revision. Read-only against the attached project; "
            "only the Cosmos world is rewound."
        ),
    )
    p.add_argument(
        "--graph",
        default=".cosmos/graph.json",
        help="path to the world graph (default: .cosmos/graph.json)",
    )
    group = p.add_mutually_exclusive_group()
    group.add_argument(
        "--list",
        action="store_true",
        help="list available revisions and exit",
    )
    group.add_argument(
        "--show",
        metavar="REVISION",
        help="show summary of one revision (slug or stem) and exit",
    )
    p.add_argument(
        "revision",
        nargs="?",
        default=None,
        help="revision slug (e.g. 20251127T120000Z) to restore. Omit to use latest.",
    )
    p.add_argument(
        "--yes",
        action="store_true",
        help="actually apply the rollback (default: dry-run, prints plan only)",
    )
    return p


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    graph_path = Path(args.graph).resolve()

    if args.list:
        return cmd_list(graph_path)
    if args.show:
        return cmd_show(graph_path, args.show)
    return cmd_rollback(
        graph_path,
        args.revision,
        dry_run=not args.yes,
        yes=args.yes,
    )


if __name__ == "__main__":
    raise SystemExit(main())
