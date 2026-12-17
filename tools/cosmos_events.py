"""Agents wake on events, not timers (F-017, owner directive 2026-10-12).

The gate service appends every event it produces to ~/.cosmos/events.jsonl, one JSON object per line:
{"at", "kind", "pr", "sha", "detail"}. ``cosmos wait`` blocks until an event matches (by PR and kind), prints it and exits
0; it exits 2 on timeout. It watches the local file only: no GitHub polling, and it sleeps between reads, so it costs no
CPU. An event that happened before the wait started, but at or after --since, counts, so nothing is missed.

Kinds: judged, merged, refused, needs_approval, profile_auto_approved, service_restarted, bookkeeping, skipped (a PR the
gate does not judge: labelled gate-ignore, or not into main; X-023).

COSMOS_EVENTS_FILE names another file (the demo and the tests use their own; nothing else changes the owner's file).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

KINDS = ("judged", "merged", "refused", "needs_approval", "profile_auto_approved", "service_restarted", "bookkeeping", "skipped")
ENV = "COSMOS_EVENTS_FILE"


def events_file() -> Path:
    raw = os.environ.get(ENV)
    return Path(raw) if raw else Path.home() / ".cosmos" / "events.jsonl"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _seconds(iso: str) -> float:
    """An event time or an --since time as seconds since the epoch: ISO UTC, with or without fractions."""
    text = iso.strip().rstrip("Z")
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    raise ValueError(f"not an ISO UTC time: {iso!r} (for example 2026-10-12T17:00:00Z)")


def record(kind: str, pr: Optional[int] = None, sha: Optional[str] = None, detail: str = "") -> dict[str, Any]:
    """Append one event. Never raises into the caller's work: a gate that cannot write its event log still judges."""
    if kind not in KINDS:
        raise ValueError(f"unknown event kind {kind!r}; kinds are {', '.join(KINDS)}")
    row = {"at": _iso(time.time()), "kind": kind, "pr": pr, "sha": sha, "detail": str(detail)[:500]}
    try:
        path = events_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except OSError:
        pass
    return row


def _matches(row: dict[str, Any], pr: Optional[int], kinds: Optional[tuple[str, ...]]) -> bool:
    return (pr is None or row.get("pr") == pr) and (not kinds or row.get("kind") in kinds)


def wait(pr: Optional[int] = None, kinds: Optional[tuple[str, ...]] = None, since: Optional[str] = None,
         timeout: float = 3600.0, poll: float = 0.25) -> Optional[dict[str, Any]]:
    """The first matching event at or after ``since`` (an ISO time, as the events record it), or None on timeout. Without
    ``since`` only events written after the call starts count."""
    path = events_file()
    since_s = _seconds(since) if since else None
    deadline = time.time() + timeout
    offset = 0 if since else (path.stat().st_size if path.is_file() else 0)
    pending = ""
    while True:
        if path.is_file():
            with open(path, encoding="utf-8") as handle:
                handle.seek(offset)
                chunk = handle.read()
                offset = handle.tell()
            pending += chunk
            *complete, pending = pending.split("\n")
            for line in complete:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) or (since_s is not None and _seconds(str(row.get("at", "0"))) < since_s):
                    continue
                if _matches(row, pr, kinds):
                    return row
        if time.time() >= deadline:
            return None
        time.sleep(poll)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos wait", description="block until a gate event matches, then print it")
    parser.add_argument("--pr", type=int, default=None, help="only events for this PR number")
    parser.add_argument("--until", default="", help="comma-separated kinds to wait for (default: any kind)")
    parser.add_argument("--since", default=None, help="also count events at or after this ISO time (UTC, ...Z)")
    parser.add_argument("--timeout", type=float, default=3600.0, help="seconds to wait before exiting 2")
    args = parser.parse_args(argv)
    kinds = tuple(k for k in (part.strip() for part in args.until.split(",")) if k) or None
    unknown = [k for k in (kinds or ()) if k not in KINDS]
    if unknown:
        print(json.dumps({"error": f"unknown kind(s): {', '.join(unknown)}", "kinds": list(KINDS)}), file=sys.stderr)
        return 1
    print(json.dumps({"watching": str(events_file()), "pr": args.pr, "until": list(kinds or ())}), file=sys.stderr,
          flush=True)  # ready: a caller may now produce the event it waits for
    row = wait(args.pr, kinds, args.since, args.timeout)
    if row is None:
        print(json.dumps({"timeout": True, "pr": args.pr, "until": list(kinds or ()), "seconds": args.timeout}))
        return 2
    print(json.dumps(row))
    from tools import cosmos_wake  # F-017: this wait's return opens a wake-latency record for the project
    cosmos_wake.note_wait_return(os.getcwd(), row["at"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
