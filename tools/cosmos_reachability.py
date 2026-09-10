"""Cosmos 1.5 reachability operator command.

Consumes a Cosmos environment pack and emits per-node reachability verdicts
without mutating the world. This is an output-only signal layer for the
cold-code / housekeeping problem (P1.08 research record).

Reuses:
    - reference_self_hosting.repository_root()
    - reference_environment_harness.load_environment_pack()

Verdicts (in priority order):
    1. Pass-through: if a node already carries a lifecycle_state or task_state,
       the verdict is that canonical value. Cosmos never overwrites authoritative
       state, only annotates.
    2. Live-set fixpoint: a node is live if (a) its own state is active /
       pending / blocked, OR (b) any inbound edge source is live, OR
       (c) it has recent temporal activity within --window-days.
    3. Cold default: not live AND no inbound edges at all -> cold.
    4. Duplicate flag: a cold node whose node_type matches a peer that is
       already superseded or stale, with overlapping display_name, is
       flagged as quarantined_candidate. Flag only. No mutation.

Output:
    Cosmos-shaped JSON on stdout. Verdicts are sorted by node id.

The command is read-only. It never mutates the world graph, never deletes
files, never judges usefulness. Quarantine is a flag, not a state.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Set, Tuple

THIS_FILE = Path(__file__).resolve()
if str(THIS_FILE.parent) not in sys.path:
    sys.path.insert(0, str(THIS_FILE.parent))

from reference_self_hosting import repository_root  # noqa: E402
from reference_environment_harness import load_environment_pack  # noqa: E402


WORLDS = ("personal", "developer", "company", "self_hosting")

LIFECYCLE_AUTHORITATIVE = {"candidate", "validated", "active", "stale", "superseded"}
TASK_AUTHORITATIVE = {"pending", "active", "blocked", "completed", "cancelled"}

LIVE_LIFECYCLE = {"active"}
LIVE_TASK = {"active", "pending", "blocked"}

WINDOW_DAYS_DEFAULT = 30


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _parse_iso(value: str) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    candidate = value.replace("Z", "+00:00")
    try:
        parsed = dt.datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def _display_overlap(a: str, b: str) -> bool:
    if not a or not b:
        return False
    a_l = a.lower()
    b_l = b.lower()
    if a_l == b_l:
        return True
    short_a = a_l.split("(")[0].strip()
    short_b = b_l.split("(")[0].strip()
    if not short_a or not short_b:
        return False
    if short_a == short_b:
        return True
    shorter, longer = (short_a, short_b) if len(short_a) <= len(short_b) else (short_b, short_a)
    if len(shorter) < 6:
        return False
    return shorter in longer


def _resolve_pack_location(world: str | None, path: Path | None) -> Path:
    if path is not None:
        return path
    if world is None:
        raise SystemExit("either --world or --pack must be supplied")
    if world not in WORLDS:
        raise SystemExit(f"unknown world {world!r}; expected one of {WORLDS}")
    repo_root = repository_root()
    if world == "self_hosting":
        return repo_root / "fixtures" / "self_hosting"
    fixture_dir = repo_root / "fixtures" / world
    # Prefer phase8-proof-manifest.json (the canonical pack per fixture), fall back
    # to manifest.json (which is the default expected by load_environment_pack).
    proof_manifest = fixture_dir / "phase8-proof-manifest.json"
    if proof_manifest.exists():
        return proof_manifest
    return fixture_dir / "manifest.json"


def _collect_inbound(nodes: List[Dict[str, Any]], edges: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    inbound: Dict[str, List[str]] = defaultdict(list)
    for edge in edges:
        src = edge.get("source")
        tgt = edge.get("target")
        if not src or not tgt:
            continue
        inbound[tgt].append(src)
    return inbound


def _authoritative_state(node: Dict[str, Any]) -> str | None:
    if "lifecycle_state" in node:
        value = node.get("lifecycle_state")
        if value in LIFECYCLE_AUTHORITATIVE:
            return value
    if "task_state" in node:
        value = node.get("task_state")
        if value in TASK_AUTHORITATIVE:
            return value
    return None


def _recent_activity(node: Dict[str, Any], cutoff: dt.datetime) -> bool:
    temporal = node.get("temporal") or {}
    for key in ("updated_at", "last_seen_at", "activated_at", "occurred_at", "created_at"):
        parsed = _parse_iso(temporal.get(key, ""))
        if parsed is None:
            continue
        if parsed >= cutoff:
            return True
    return False


def _build_index(nodes: List[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]:
    by_id: Dict[str, Dict[str, Any]] = {}
    by_type: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for node in nodes:
        nid = node.get("id")
        if not nid:
            continue
        by_id[nid] = node
        ntype = node.get("node_type", "")
        by_type[ntype].append(node)
    return by_id, by_type


def _live_set(
    nodes: List[Dict[str, Any]],
    inbound: Dict[str, List[str]],
    cutoff: dt.datetime,
) -> Set[str]:
    live: Set[str] = set()
    changed = True
    while changed:
        changed = False
        for node in nodes:
            nid = node.get("id")
            if not nid or nid in live:
                continue
            if _authoritative_state(node) in LIVE_LIFECYCLE or _authoritative_state(node) in LIVE_TASK:
                live.add(nid)
                changed = True
                continue
            if _recent_activity(node, cutoff):
                live.add(nid)
                changed = True
                continue
            if any(src in live for src in inbound.get(nid, [])):
                live.add(nid)
                changed = True
    return live


def _verdict_for(node: Dict[str, Any]) -> str:
    auth = _authoritative_state(node)
    if auth is not None:
        return auth
    return "unknown"


def _duplicate_flag(
    node: Dict[str, Any],
    by_id: Dict[str, Dict[str, Any]],
    by_type: Dict[str, List[Dict[str, Any]]],
) -> Tuple[bool, str | None]:
    nid = node.get("id")
    name = node.get("display_name", "")
    ntype = node.get("node_type", "")
    for peer in by_type.get(ntype, []):
        if peer.get("id") == nid:
            continue
        peer_state = _verdict_for(peer)
        if peer_state not in ("superseded", "stale"):
            continue
        if not _display_overlap(name, peer.get("display_name", "")):
            continue
        return True, peer.get("id")
    return False, None


def _split_records(graph: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return (nodes, edges) regardless of whether the graph is a list, a
    dict with separate keys, or a mix of record_types in a flat list."""
    if isinstance(graph, list):
        nodes = [r for r in graph if r.get("record_type") == "node"]
        edges = [r for r in graph if r.get("record_type") == "edge"]
        return nodes, edges
    if isinstance(graph, dict):
        return list(graph.get("nodes", [])), list(graph.get("edges", []))
    raise PackShapeError(f"unsupported graph shape: {type(graph).__name__}")


class PackShapeError(RuntimeError):
    pass


def compute_reachability(
    pack: Any,
    window_days: int = WINDOW_DAYS_DEFAULT,
) -> Dict[str, Any]:
    graph = pack.graph
    nodes, edges = _split_records(graph)

    by_id, by_type = _build_index(nodes)
    inbound = _collect_inbound(nodes, edges)

    cutoff = _now() - dt.timedelta(days=window_days)
    live = _live_set(nodes, inbound, cutoff)

    verdicts: List[Dict[str, Any]] = []
    counts: Dict[str, int] = defaultdict(int)
    duplicate_count = 0

    for node in sorted(nodes, key=lambda n: n.get("id", "")):
        nid = node.get("id")
        if not nid:
            continue
        auth = _authoritative_state(node)
        in_live = nid in live
        inbound_count = len(inbound.get(nid, []))

        if auth is not None:
            verdict = auth
            reason = "authoritative_state_passthrough"
        elif in_live:
            verdict = "live"
            reason = "live_set_reachability"
        elif inbound_count == 0:
            verdict = "cold"
            reason = "no_inbound_no_state"
        else:
            verdict = "cold"
            reason = "reachable_only_via_inactive_chain"

        is_dup, peer_id = _duplicate_flag(node, by_id, by_type)
        if is_dup:
            verdict = "quarantined_candidate"
            reason = f"duplicate_of_{peer_id}"
            duplicate_count += 1

        counts[verdict] += 1
        verdicts.append(
            {
                "node_id": nid,
                "node_type": node.get("node_type", ""),
                "display_name": node.get("display_name", ""),
                "verdict": verdict,
                "reason": reason,
                "inbound_count": inbound_count,
                "is_live": in_live,
                "authoritative_state": auth,
            }
        )

    return {
        "command": "reachability",
        "environment_id": pack.manifest.get("environment_id"),
        "environment_kind": pack.manifest.get("environment_kind"),
        "pack_version": pack.manifest.get("pack_version"),
        "window_days": window_days,
        "generated_at": _now().isoformat(),
        "totals": {
            "nodes": len(nodes),
            "edges": len(edges),
            "live": len(live),
            "duplicates_flagged": duplicate_count,
            "by_verdict": dict(counts),
        },
        "verdicts": verdicts,
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos_reachability",
        description=(
            "Emit per-node reachability verdicts for a Cosmos environment pack. "
            "Read-only. Does not mutate the world."
        ),
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--world", choices=WORLDS, help="Resolve a built-in fixture world.")
    source.add_argument("--pack", type=Path, help="Path to a pack manifest file or its directory.")
    parser.add_argument(
        "--window-days",
        type=int,
        default=WINDOW_DAYS_DEFAULT,
        help="Activity window for the live-set fixpoint (default: 30).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output file. Default: stdout.",
    )
    args = parser.parse_args(argv)

    location = _resolve_pack_location(args.world, args.pack)
    pack = load_environment_pack(location)
    result = compute_reachability(pack, window_days=args.window_days)

    payload = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out is None:
        print(payload)
    else:
        args.out.write_text(payload, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
