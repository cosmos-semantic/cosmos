"""Cosmos 1.5 session-brief command.

Emits a compact, human-readable summary of a Cosmos environment pack so
that an actor (or a human) can grasp what is the world right now
without parsing the full graph or running a separate reachability report.

The session-brief is the surface that realizes the Cosmos presents the
world instead of waiting to be asked UX. It is the thing that gets
written into CLAUDE.local.md (or any other actor doorway) and shown at
session-open.

Hard lines:
    - Read-only. Never mutates the world.
    - No agent calls, no model calls. The brief is a pure function of
      the pack plus the reachability signal.
    - Output is for a human or a doorway, not for an LLM context dump.
      Short. Structured. Pointer-rich, not content-rich.

Reuses:
    - reference_self_hosting.repository_root()
    - reference_environment_harness.load_environment_pack()
    - cosmos_reachability.compute_reachability()
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from reference_self_hosting import repository_root  # noqa: E402
from reference_environment_harness import load_environment_pack  # noqa: E402
from cosmos_reachability import (  # noqa: E402
    WORLDS,
    WINDOW_DAYS_DEFAULT,
    _resolve_pack_location,
    _recent_activity,
    compute_reachability,
    _now,
)

def _available_worlds() -> tuple[str, ...]:
    """Worlds the brief can actually emit for right now.

    Reads from cosmos_reachability.WORLDS but filters to those whose
    resolved pack location exists on disk. self_hosting is registered
    upstream as a runtime-only world (no fixture directory is shipped);
    it is excluded here rather than presented as a choice that would
    fail with PackValidationError at run-time.
    """
    repo_root = repository_root()
    available = []
    for world in WORLDS:
        try:
            location = _resolve_pack_location(world, None)
        except SystemExit:
            continue
        if not location.exists():
            continue
        available.append(world)
    return tuple(available)


WORLD_CHOICES = _available_worlds()

DEFAULT_TOP_N = 5
DEFAULT_RECENT_ACTIVITY_DAYS = 7


def _split_records(graph):
    if isinstance(graph, dict) and "nodes" in graph:
        nodes = list(graph.get("nodes", []))
        edges = list(graph.get("edges", []))
        return nodes, edges
    nodes = [r for r in graph if r.get("record_type", "node") == "node"]
    edges = [r for r in graph if r.get("record_type") == "edge"]
    return nodes, edges


def _count_by(nodes, key):
    counter = Counter()
    for n in nodes:
        value = n.get(key)
        if isinstance(value, str) and value:
            counter[value] += 1
    return dict(counter)


def _recent_activity_nodes(nodes, cutoff):
    seen = []
    for n in nodes:
        if _recent_activity(n, cutoff):
            seen.append(n)
    return seen


def _top_warnings(verdicts, *, top_n):
    ranking = {
        "quarantined_candidate": 0,
        "superseded": 1,
        "stale": 2,
        "cold": 3,
    }
    interesting = [v for v in verdicts if v.get("verdict") in ranking]
    interesting.sort(
        key=lambda v: (
            ranking.get(v.get("verdict", ""), 99),
            -int(v.get("inbound_count", 0)),
            v.get("node_id", ""),
        )
    )
    return interesting[:top_n]


def build_brief(
    pack,
    *,
    window_days=WINDOW_DAYS_DEFAULT,
    recent_activity_days=DEFAULT_RECENT_ACTIVITY_DAYS,
    top_n=DEFAULT_TOP_N,
):
    nodes, edges = _split_records(pack.graph)
    reach = compute_reachability(pack, window_days=window_days)

    by_node_type = _count_by(nodes, "node_type")
    by_lifecycle = _count_by(nodes, "lifecycle_state")

    cutoff = _now() - dt.timedelta(days=recent_activity_days)
    recent = _recent_activity_nodes(nodes, cutoff)
    recent.sort(key=lambda n: n.get("id", ""))
    recent_top = [
        {
            "node_id": n.get("id", ""),
            "node_type": n.get("node_type", ""),
            "display_name": n.get("display_name", ""),
        }
        for n in recent[:top_n]
    ]

    warnings = _top_warnings(reach.get("verdicts", []), top_n=top_n)
    totals = reach.get("totals", {})

    return {
        "command": "session_brief",
        "environment_id": pack.manifest.get("environment_id"),
        "environment_kind": pack.manifest.get("environment_kind"),
        "pack_version": pack.manifest.get("pack_version"),
        "window_days": window_days,
        "generated_at": _now().isoformat(),
        "totals": {
            "nodes": len(nodes),
            "edges": len(edges),
            "live": totals.get("live", 0),
            "duplicates_flagged": totals.get("duplicates_flagged", 0),
            "by_verdict": totals.get("by_verdict", {}),
            "by_node_type": by_node_type,
            "by_lifecycle_state": by_lifecycle,
        },
        "activity": {
            "window_days": recent_activity_days,
            "recent_node_count": len(recent),
            "recent_nodes": recent_top,
        },
        "warnings": warnings,
    }


def render_markdown(brief, *, top_n=DEFAULT_TOP_N):
    env_id = brief.get("environment_id", "(no environment_id)")
    env_kind = brief.get("environment_kind", "(no environment_kind)")
    pack_version = brief.get("pack_version", "(no pack_version)")
    totals = brief.get("totals", {})
    activity = brief.get("activity", {})
    warnings = brief.get("warnings", [])

    lines = []
    lines.append("# Cosmos session brief — " + str(env_id))
    lines.append("")
    lines.append(
        "- kind: " + str(env_kind) + "    pack: " + str(pack_version) + "    "
        "generated: " + str(brief.get("generated_at", "")) + ""
    )
    lines.append(
        "- nodes: **" + str(totals.get("nodes", 0)) + "**    "
        "edges: **" + str(totals.get("edges", 0)) + "**    "
        "live: **" + str(totals.get("live", 0)) + "**    "
        "duplicates flagged: **" + str(totals.get("duplicates_flagged", 0)) + "**"
    )
    by_v = totals.get("by_verdict") or {}
    if by_v:
        verdict_line = "    ".join(
            k + ": " + str(v) for k, v in sorted(by_v.items(), key=lambda kv: -kv[1])
        )
        lines.append("- verdicts: " + verdict_line)

    by_t = totals.get("by_node_type") or {}
    if by_t:
        type_line = "    ".join(
            k + ": " + str(v) for k, v in sorted(by_t.items(), key=lambda kv: -kv[1])
        )
        lines.append("- by node_type: " + type_line)

    lines.append("")
    lines.append("## Recent activity (last " + str(activity.get("window_days", 0)) + " days)")
    lines.append("")
    if activity.get("recent_node_count", 0) == 0:
        lines.append("_No nodes with recent activity in this window._")
    else:
        lines.append(
            "_" + str(activity.get("recent_node_count", 0)) + " nodes had activity. "
            "Top " + str(len(activity.get("recent_nodes", []))) + " below._"
        )
        for n in activity.get("recent_nodes", []):
            lines.append(
                "- " + str(n.get("node_id", "")) + " — " + str(n.get("node_type", "")) + ": "
                + str(n.get("display_name", ""))
            )

    lines.append("")
    lines.append("## Top " + str(len(warnings)) + " housekeeping signals")
    lines.append("")
    if not warnings:
        lines.append("_Nothing cold, stale, superseded, or quarantined in this world._")
    else:
        for w in warnings:
            lines.append(
                "- " + str(w.get("node_id", "")) + " — **" + str(w.get("verdict", "")) + "** "
                "(" + str(w.get("reason", "")) + ") — " + str(w.get("display_name", ""))
            )

    lines.append("")
    lines.append(
        "_Brief is read-only. Reachability verdicts come from "
        "cosmos_reachability. For full graph, query the world._"
    )
    return "\n".join(lines) + "\n"


def _resolve(world, pack):
    if pack is not None:
        return pack
    return _resolve_pack_location(world, None)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="cosmos_session_brief",
        description=(
            "Emit a compact worldview summary for a Cosmos environment pack. "
            "Read-only. Designed to be embedded into CLAUDE.local.md at session-open."
        ),
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--world", choices=WORLD_CHOICES, help="Resolve a built-in fixture world.")
    source.add_argument("--pack", type=Path, help="Path to a pack manifest file or its directory.")
    parser.add_argument("--window-days", type=int, default=WINDOW_DAYS_DEFAULT)
    parser.add_argument(
        "--recent-activity-days",
        type=int,
        default=DEFAULT_RECENT_ACTIVITY_DAYS,
    )
    parser.add_argument("--top", type=int, default=DEFAULT_TOP_N)
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="markdown",
        help="Output format. Default: markdown (embeddable in CLAUDE.local.md).",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional output file.")
    args = parser.parse_args(argv)

    location = _resolve(args.world, args.pack)
    pack = load_environment_pack(location)
    brief = build_brief(
        pack,
        window_days=args.window_days,
        recent_activity_days=args.recent_activity_days,
        top_n=args.top,
    )

    if args.format == "json":
        payload = json.dumps(brief, indent=2, ensure_ascii=False)
    else:
        payload = render_markdown(brief, top_n=args.top)

    if args.out is None:
        sys.stdout.write(payload)
        if not payload.endswith("\n"):
            sys.stdout.write("\n")
    else:
        args.out.write_text(payload, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())