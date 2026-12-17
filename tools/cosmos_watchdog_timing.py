"""The watchdog's non-checkpoint latency, measured in one run against the original bar (owner directive, 2026-10-13).

Two bounds, both in the same single run, neither loosened (F-007):

- the absolute bound: the daemon's p95 per call stays at or under ABSOLUTE_P95_MS (100 ms);
- the relative bound: the p95 of the daemon's OVERHEAD over a no-op baseline stays at or under OVERHEAD_BOUND_MS (50 ms).

The baseline is a local no-op HTTP stub, measured in the same run as the daemon, call by call (the two sets are
interleaved), so the cost of the machine and of HTTP is in both sets. Machine load moves both together and cannot fail
the overhead bound; a slower daemon still does. There is no best-of: one run, and it is the run that is judged.

The daemon answers each event at once and does its work on a background worker (tools/cosmos_watchdog.py), which is what
lets a single run meet both bounds.
"""
from __future__ import annotations

import http.client
import json
import statistics
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional

ABSOLUTE_P95_MS = 100.0
OVERHEAD_BOUND_MS = 50.0
CALLS = 50


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[int(len(ordered) * 0.95) - 1]


def _round_trip(port: int, path: str, payload: dict[str, Any]) -> float:
    started = time.perf_counter()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", path, body=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    conn.getresponse().read()
    conn.close()
    return (time.perf_counter() - started) * 1000


class _Stub(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 - http.server's name
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        raw = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:  # silence the access log
        return


def event_payload(project: str) -> dict[str, Any]:
    """The payload the agent's hook posts for a non-checkpoint tool call (the daemon's answer is empty)."""
    return {"hook_event_name": "PostToolUse", "session_id": "timing", "cwd": project, "tool_name": "Read",
            "tool_input": {"file_path": "app.py"}}


def measure(daemon_port: int, project: str, calls: int = CALLS, event_path: str = "/cosmos-watchdog/event") -> dict[str, Any]:
    """One run of paired round trips to the stub and to the daemon. Returns the run, both bounds and ok (both must hold)."""
    stub = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    thread = threading.Thread(target=stub.serve_forever, daemon=True)
    thread.start()
    stub_port = stub.server_address[1]
    try:
        _round_trip(stub_port, "/baseline", {})  # warm the connection path on both sides
        _round_trip(daemon_port, event_path, event_payload(project))
        baseline: list[float] = []
        daemon: list[float] = []
        for _ in range(calls):
            baseline.append(_round_trip(stub_port, "/baseline", {}))
            daemon.append(_round_trip(daemon_port, event_path, event_payload(project)))
    finally:
        stub.shutdown()
        stub.server_close()
    paired = [d - b for d, b in zip(daemon, baseline)]
    run = {"daemon_p95": round(p95(daemon), 2), "baseline_p95": round(p95(baseline), 2),
           "overhead_median": round(statistics.median(paired), 2), "overhead_p95": round(p95(paired), 2),
           "daemon_median": round(statistics.median(daemon), 2), "daemon_max": round(max(daemon), 2), "calls": len(daemon)}
    absolute_ok = run["daemon_p95"] <= ABSOLUTE_P95_MS
    overhead_ok = run["overhead_p95"] <= OVERHEAD_BOUND_MS
    return {"run": run, "absolute_p95_ms": ABSOLUTE_P95_MS, "overhead_p95_bound_ms": OVERHEAD_BOUND_MS,
            "absolute_ok": absolute_ok, "overhead_ok": overhead_ok, "ok": absolute_ok and overhead_ok}


def main(argv: Optional[list[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    report = measure(int(args[0]), args[1])
    print(json.dumps(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
