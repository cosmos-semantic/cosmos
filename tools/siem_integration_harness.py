"""SIEM Integration & Persistence Recovery Harness (T6.2).

Validates end-to-end audit event export, receiver acknowledgement, and
outage/retry/reconciliation behavior per docs/operations/T6.2-SIEM-INTEGRATION.md.

LC1.19 ("Live Means Live"): the harness distinguishes its two modes
honestly. ``MockSiemReceiver`` is a *protocol test double* used by unit
tests and the outage/retry test — never presented as product-live proof.
Product mode (``main()``) targets the **real sink contract** configured via
``--endpoint`` or ``COSMOS_SIEM_ENDPOINT`` and performs a real emit; with no
real sink configured it reports ``NOT_CONNECTED`` and exits non-zero instead
of spinning up an in-process receiver and calling that a pass.
"""

from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import socketserver
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

SINK_STATE_ENV = "COSMOS_SIEM_ENDPOINT"


@dataclass
class SiemExportEvent:
    sequence_number: int
    event_id: str
    event_type: str
    actor_ref: str
    timestamp: str
    payload: dict[str, Any]
    event_digest: str
    previous_digest: str | None = None


@dataclass
class SiemExportBatch:
    batch_id: str
    start_sequence: int
    end_sequence: int
    event_count: int
    batch_digest: str
    events: list[SiemExportEvent]


@dataclass
class SiemVerificationResult:
    test_id: str
    name: str
    passed: bool
    status: str
    details: str
    duration_ms: float
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class SiemHarnessReport:
    report_id: str
    environment: str
    started_at: str
    completed_at: str
    total_tests: int
    passed_tests: int
    failed_tests: int
    all_passed: bool
    results: list[SiemVerificationResult]
    metadata: dict[str, Any] = field(default_factory=dict)


class MockSiemReceiver:
    """In-memory mock SIEM HTTP server that records batches and simulates outages."""

    def __init__(self, port: int = 0):
        self.port = port
        self.received_batches: list[dict[str, Any]] = []
        self.received_events: list[dict[str, Any]] = []
        self.outage_active: bool = False
        self._server: socketserver.TCPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self):
        handler_self = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass  # Suppress console log spam

            def do_POST(self):
                # Drain the body before any response: answering the 503
                # outage path with unread POST bytes still queued lets the
                # close race the client's read and drop the response
                # (same defect class as the studio/control-center drains).
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length)

                if handler_self.outage_active:
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b'{"status":"error","message":"SIEM collector unavailable"}')
                    return
                try:
                    payload = json.loads(body.decode("utf-8"))
                    handler_self.received_batches.append(payload)
                    events = payload.get("events", [])
                    handler_self.received_events.extend(events)

                    # Compute receipt acknowledgement digest
                    ack_hash = hashlib.sha256(body).hexdigest()
                    response = {
                        "status": "acknowledged",
                        "receipt_id": f"ack-{len(handler_self.received_batches)}",
                        "events_received": len(events),
                        "ack_digest": ack_hash,
                    }
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(response).encode("utf-8"))
                except Exception as ex:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(f'{{"error":"{ex}"}}'.encode("utf-8"))

        self._server = socketserver.TCPServer(("127.0.0.1", self.port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()


class SiemIntegrationHarness:
    """Verifies SIEM export, acknowledgement, and outage recovery."""

    def __init__(self, endpoint_url: str):
        self.endpoint_url = endpoint_url

    @staticmethod
    def resolve_endpoint(explicit: str | None = None) -> str | None:
        """The real sink endpoint: explicit argument, then COSMOS_SIEM_ENDPOINT."""
        if explicit and explicit.strip():
            return explicit.strip()
        env = os.environ.get(SINK_STATE_ENV, "")
        return env.strip() or None

    def post_batch(self, batch: SiemExportBatch) -> dict[str, Any]:
        data = asdict(batch)
        body = json.dumps(data).encode("utf-8")
        req = Request(self.endpoint_url, data=body, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def run_acknowledgement_test(self) -> SiemVerificationResult:
        t0 = time.perf_counter()
        events = [
            SiemExportEvent(
                sequence_number=1,
                event_id="ev:001",
                event_type="governance.decision",
                actor_ref="cosmos:operator",
                timestamp=datetime.now(timezone.utc).isoformat(),
                payload={"action": "approve"},
                event_digest=hashlib.sha256(b"ev1").hexdigest(),
            )
        ]
        batch = SiemExportBatch(
            batch_id="batch:test-ack",
            start_sequence=1,
            end_sequence=1,
            event_count=1,
            batch_digest=hashlib.sha256(b"batch1").hexdigest(),
            events=events,
        )

        try:
            resp = self.post_batch(batch)
            elapsed = (time.perf_counter() - t0) * 1000.0
            if resp.get("status") == "acknowledged" and "ack_digest" in resp:
                return SiemVerificationResult(
                    test_id="siem:ack-01",
                    name="SIEM Receiver Real Acknowledgement",
                    passed=True,
                    status="ACKNOWLEDGED",
                    details=f"Received real acknowledgement receipt: {resp.get('receipt_id')}, digest={resp.get('ack_digest')[:16]}...",
                    duration_ms=elapsed,
                )
            else:
                return SiemVerificationResult(
                    test_id="siem:ack-01",
                    name="SIEM Receiver Real Acknowledgement",
                    passed=False,
                    status="INVALID_ACK",
                    details=f"Response missing acknowledgment or digest: {resp}",
                    duration_ms=elapsed,
                )
        except Exception as ex:
            return SiemVerificationResult(
                test_id="siem:ack-01",
                name="SIEM Receiver Real Acknowledgement",
                passed=False,
                status="FAILED",
                details=f"Failed to post batch to SIEM endpoint: {ex}",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )

    def run_outage_and_retry_test(self, receiver: MockSiemReceiver) -> SiemVerificationResult:
        """Simulates collector outage, verifies retry failure, restores, and verifies reconciliation."""
        t0 = time.perf_counter()
        receiver.outage_active = True

        event = SiemExportEvent(
            sequence_number=2,
            event_id="ev:002",
            event_type="governance.decision",
            actor_ref="cosmos:operator",
            timestamp=datetime.now(timezone.utc).isoformat(),
            payload={"action": "reconcile"},
            event_digest=hashlib.sha256(b"ev2").hexdigest(),
        )
        batch = SiemExportBatch(
            batch_id="batch:test-outage",
            start_sequence=2,
            end_sequence=2,
            event_count=1,
            batch_digest=hashlib.sha256(b"batch2").hexdigest(),
            events=[event],
        )

        # 1. Attempt post during outage (expect failure / 503)
        initial_failed = False
        try:
            self.post_batch(batch)
        except Exception:
            initial_failed = True

        # 2. Restore receiver
        receiver.outage_active = False

        # 3. Retry post
        retry_success = False
        try:
            resp = self.post_batch(batch)
            if resp.get("status") == "acknowledged":
                retry_success = True
        except Exception:
            retry_success = False

        elapsed = (time.perf_counter() - t0) * 1000.0
        passed = initial_failed and retry_success

        return SiemVerificationResult(
            test_id="siem:outage-recovery-01",
            name="SIEM Collector Outage and Retry Reconciliation",
            passed=passed,
            status="RECONCILED" if passed else "FAILED",
            details=(
                f"Outage fail-closed detected: {initial_failed}; "
                f"Reconciliation on restore succeeded: {retry_success}"
            ),
            duration_ms=elapsed,
        )

    def run_all(self, receiver: MockSiemReceiver) -> SiemHarnessReport:
        started = datetime.now(timezone.utc).isoformat()
        results = [
            self.run_acknowledgement_test(),
            self.run_outage_and_retry_test(receiver),
        ]
        completed = datetime.now(timezone.utc).isoformat()
        passed = sum(1 for r in results if r.passed)
        failed = len(results) - passed

        return SiemHarnessReport(
            report_id=f"t6.2-siem-{int(time.time())}",
            environment=sys.platform,
            started_at=started,
            completed_at=completed,
            total_tests=len(results),
            passed_tests=passed,
            failed_tests=failed,
            all_passed=(failed == 0),
            results=results,
            metadata={
                "endpoint_url": self.endpoint_url,
                # Honest labeling: this suite runs against the in-process
                # protocol double, never presented as product-live evidence.
                "sink_state": "MOCK",
                "note": ("in-process protocol test double; product-live proof "
                         "requires a real configured sink (main() / "
                         f"{SINK_STATE_ENV})"),
            },
        )


def build_not_connected_report() -> SiemHarnessReport:
    """Honest report when no real SIEM sink is configured (LC1.19)."""
    started = datetime.now(timezone.utc).isoformat()
    result = SiemVerificationResult(
        test_id="siem:sink-01",
        name="Real SIEM sink connection",
        passed=False,
        status="NOT_CONNECTED",
        details=(
            f"No real SIEM sink configured ({SINK_STATE_ENV} unset, no --endpoint). "
            "The in-process mock receiver is a protocol test double and is NOT used "
            "as product-live proof."
        ),
        duration_ms=0.0,
    )
    return SiemHarnessReport(
        report_id=f"t6.2-siem-{int(time.time())}",
        environment=sys.platform,
        started_at=started,
        completed_at=datetime.now(timezone.utc).isoformat(),
        total_tests=1,
        passed_tests=0,
        failed_tests=1,
        all_passed=False,
        results=[result],
        metadata={"endpoint_url": None, "sink_state": "NOT_CONNECTED"},
    )


def run_real_sink_suite(endpoint: str) -> SiemHarnessReport:
    """Emit to the configured real sink (contract: JSON batch POST ->
    ``{"status": "acknowledged", "receipt_id", "events_received",
    "ack_digest"}``) and report only what actually happened."""
    started = datetime.now(timezone.utc).isoformat()
    harness = SiemIntegrationHarness(endpoint)
    ack = harness.run_acknowledgement_test()
    results = [ack]
    passed = sum(1 for r in results if r.passed)
    sink_state = "CONNECTED" if (ack.passed and ack.status == "ACKNOWLEDGED") else "EMIT_FAILED"
    return SiemHarnessReport(
        report_id=f"t6.2-siem-{int(time.time())}",
        environment=sys.platform,
        started_at=started,
        completed_at=datetime.now(timezone.utc).isoformat(),
        total_tests=len(results),
        passed_tests=passed,
        failed_tests=len(results) - passed,
        all_passed=(passed == len(results)),
        results=results,
        metadata={
            "endpoint_url": endpoint,
            "sink_state": sink_state,
            "note": ("real emit against the configured sink; outage/retry "
                     "reconciliation is a protocol test that requires an "
                     "in-process receiver (runtime/tests/"
                     "test_siem_integration_harness.py)"),
        },
    )


def _print_report(report: SiemHarnessReport) -> None:
    print(f"SIEM Integration & Recovery Verification [{report.report_id}]")
    print(f"Endpoint: {report.metadata.get('endpoint_url')} | "
          f"Sink state: {report.metadata.get('sink_state')} | "
          f"Started: {report.started_at}")
    print("-" * 65)
    for r in report.results:
        status_icon = "PASS" if r.passed else "FAIL"
        print(f"[{status_icon}] {r.test_id:<25} {r.name}")
        print(f"       Status:   {r.status} ({r.duration_ms:.2f}ms)")
        print(f"       Details:  {r.details}")
    print("-" * 65)
    print(f"Summary: {report.passed_tests}/{report.total_tests} passed. All passed: {report.all_passed}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SIEM Integration Test Harness (T6.2)")
    parser.add_argument("--json-out", type=Path, help="Path to write JSON evidence report")
    parser.add_argument("--endpoint", type=str, default=None,
                        help=f"Real SIEM ingest endpoint (default: ${SINK_STATE_ENV})")
    args = parser.parse_args(argv)

    endpoint = SiemIntegrationHarness.resolve_endpoint(args.endpoint)
    if not endpoint:
        report = build_not_connected_report()
        _print_report(report)
        print(f"SIEM sink: NOT_CONNECTED - set {SINK_STATE_ENV} or --endpoint to emit "
              "to the real sink. No mock pass is reported as product-live.")
    else:
        report = run_real_sink_suite(endpoint)
        _print_report(report)

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(asdict(report), f, indent=2)
        print(f"Evidence written to: {args.json_out}")

    return 0 if report.all_passed else 1


if __name__ == "__main__":
    sys.exit(main())

