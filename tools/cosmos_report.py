"""`cosmos progress`: the project's state and the owner's status report, generated, never hand-written (H-15, H-33).

Everything in the report is read from the places that are the source of truth, at the moment you ask:

* docs/backlog.json: what is done, what is open (features first, then failures), and the next item Cosmos would dispatch;
* docs/handover.json: how many agent-held duties remain, and which are handed over;
* the claims `cosmos next` holds: which agent session works on which item;
* the gate's event log (~/.cosmos/events.jsonl, or COSMOS_EVENTS_FILE): the latest state of each pull request the gate judged
  (judged, needs your approval, refused, merged) and the most recent events.

No status text is stored anywhere that a person has to keep current. ``--write FILE`` saves the same report (for a place
the owner reads), and ``--json`` prints it for tools.

    cosmos progress [--project DIR] [--json] [--write FILE] [--events N]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Optional

from tools import cosmos_events as events
from tools import cosmos_next as nxt

FINAL_STATES = ("merged", "refused", "needs_approval", "bookkeeping", "judged")


def _recent_events(limit: int) -> list[dict[str, Any]]:
    path = events.events_file()
    rows: list[dict[str, Any]] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows[-limit:] if limit else rows


def _pr_states(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The latest gate event of each pull request, in order of the PR number."""
    latest: dict[int, dict[str, Any]] = {}
    for row in rows:
        pr = row.get("pr")
        if isinstance(pr, int) and row.get("kind") in FINAL_STATES:
            latest[pr] = row
    return [{"pr": pr, "state": row["kind"], "sha": (row.get("sha") or "")[:12], "at": row.get("at"),
             "detail": str(row.get("detail") or "")[:160]} for pr, row in sorted(latest.items())]


def build(root: Path, event_limit: int = 200, now: Optional[float] = None) -> dict[str, Any]:
    items = nxt.backlog_items(root)
    by_status: dict[str, int] = {}
    for item in items:
        by_status[f"{item.get('kind')}:{item.get('status')}"] = by_status.get(f"{item.get('kind')}:{item.get('status')}", 0) + 1
    handover_path = root / "docs" / "handover.json"
    duties = json.loads(handover_path.read_text(encoding="utf-8")).get("duties", []) if handover_path.is_file() else []
    held = [d for d in duties if d.get("status") != "handed_over"]
    candidates = nxt.open_candidates(items)
    rows = _recent_events(event_limit)
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now if now is not None else time.time())),
        "project": str(root),
        "items": {"counts": by_status,
                  "done": [i["id"] for i in items if i.get("status") == "done" and i.get("kind") in nxt.WORK_KINDS],
                  "open_features": [{"id": i["id"], "title": i["title"]} for i in items
                                    if i.get("status") == "open" and i.get("kind") == "feature"],
                  "open_failures": [{"id": i["id"], "title": i["title"]} for i in items
                                    if i.get("status") == "open" and i.get("kind") == "failure"],
                  "next": ({"id": candidates[0]["id"], "title": candidates[0]["title"]} if candidates else None)},
        "duties": {"total": len(duties), "handed_over": len(duties) - len(held),
                   "remaining": [{"id": d["id"], "duty": d["duty"], "backlog": d.get("backlog"), "status": d.get("status")}
                                 for d in held]},
        "claims": nxt.live_claims(root),
        "gate": {"pull_requests": _pr_states(rows), "recent": rows[-8:]},
    }


def render(report: dict[str, Any]) -> str:
    items, duties, gate = report["items"], report["duties"], report["gate"]
    counts = items["counts"]
    lines = [f"Cosmos status for {report['project']} (generated {report['generated_at']}; nothing here is hand-written)", ""]
    lines.append(f"Features: {counts.get('feature:done', 0)} done, {counts.get('feature:open', 0)} open."
                 f"  Failures: {counts.get('failure:done', 0)} fixed, {counts.get('failure:open', 0)} open.")
    if items["next"]:
        lines.append(f"Next to build: {items['next']['id']} - {items['next']['title']}")
    else:
        lines.append("Next to build: nothing is open.")
    if items["open_features"]:
        lines.append("Open features: " + "; ".join(f"{i['id']} {i['title']}" for i in items["open_features"]))
    lines.append(f"Agent-held duties: {len(duties['remaining'])} of {duties['total']} remain; {duties['handed_over']} handed over to checks.")
    if report["claims"]:
        lines.append("Being worked on now: " + "; ".join(f"{c['item']} by {c['session']}" for c in report["claims"]))
    else:
        lines.append("Being worked on now: no live claims.")
    if gate["pull_requests"]:
        lines.append("Pull requests the gate has judged (latest state):")
        for pr in gate["pull_requests"][-12:]:
            lines.append(f"  #{pr['pr']}: {pr['state']}" + (f" at {pr['sha']}" if pr["sha"] else "") +
                         (f" ({pr['detail']})" if pr["detail"] else ""))
        waiting = [pr["pr"] for pr in gate["pull_requests"] if pr["state"] == "needs_approval"]
        if waiting:
            lines.append("Waiting for you: " + ", ".join(f"#{n}" for n in waiting) +
                         " need your approval (cosmos gate approve <pr> --sha <sha> --by <you>).")
    else:
        lines.append("The gate's event log has no pull request events.")
    return "\n".join(lines) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos progress", description="Generated project state and status report (H-15, H-33).")
    parser.add_argument("--project", help="the project folder (default: the working folder, else this Cosmos checkout)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--write", metavar="FILE", help="also save the text report to FILE")
    parser.add_argument("--events", type=int, default=200, help="how many recent gate events to read (default 200)")
    args = parser.parse_args(argv)
    root = nxt.project_root(args.project)
    report = build(root, args.events)
    text = render(report)
    if args.write:
        target = Path(args.write)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    print(json.dumps(report, indent=2) if args.json else text, end="" if not args.json else "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
