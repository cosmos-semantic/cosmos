"""Lightweight In-Memory Event Bus & File Logging Subscriber (OBS-3.1).

Provides:
- TelemetryBus: Thread-safe pub-sub with in-memory non-blocking ring buffer.
- FileLogSubscriber: Flushes scrubbed JSONL events to disk (.cosmos/telemetry/events.jsonl
  by default via get_telemetry_bus() — deliberately not .cosmos/studio/effect-log.jsonl,
  which is main's own actively-used, hash-chained effect ledger; see get_telemetry_bus()).
- Global singleton: get_telemetry_bus().
"""
from __future__ import annotations

import json
import os
import threading
from collections import deque
from pathlib import Path
from typing import Any, Callable, List, Optional, Protocol

from runtime.cosmos_runtime.telemetry.events import (
    CorrelationContext,
    TripartiteComponent,
    TripartiteEvent,
)
from runtime.cosmos_runtime.telemetry.scrubber import TelemetryScrubber

DEFAULT_RING_BUFFER_SIZE = 10000
DEFAULT_MAX_FILE_BYTES = 50 * 1024 * 1024


class TelemetrySubscriber(Protocol):
    def on_event(self, event: TripartiteEvent) -> None:
        ...


class FileLogSubscriber:
    def __init__(
        self,
        log_path: Path | str,
        max_bytes: int = DEFAULT_MAX_FILE_BYTES,
        backup_count: int = 3,
        scrubber: Optional[TelemetryScrubber] = None,
    ):
        self.path = Path(log_path).resolve()
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self.scrubber = scrubber or TelemetryScrubber()
        self._lock = threading.Lock()

    def _rotate_if_needed(self) -> None:
        if not self.path.is_file():
            return
        try:
            if self.path.stat().st_size < self.max_bytes:
                return
        except OSError:
            return

        for i in range(self.backup_count - 1, 0, -1):
            s = self.path.with_suffix(f".{i}.jsonl")
            d = self.path.with_suffix(f".{i + 1}.jsonl")
            if s.exists():
                try:
                    s.rename(d)
                except OSError:
                    pass
        target1 = self.path.with_suffix(".1.jsonl")
        try:
            self.path.rename(target1)
        except OSError:
            pass

    def on_event(self, event: TripartiteEvent) -> None:
        scrubbed = self.scrubber.scrub_event(event)
        line = json.dumps(scrubbed.to_dict(), sort_keys=True) + "\n"
        with self._lock:
            self._rotate_if_needed()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line)



class TelemetryBus:
    def __init__(self, max_buffer_size: int = DEFAULT_RING_BUFFER_SIZE):
        self.max_buffer_size = max_buffer_size
        self._buffer: deque[TripartiteEvent] = deque(maxlen=max_buffer_size)
        self._subscribers: List[TelemetrySubscriber] = []
        self._listeners: List[Callable[[TripartiteEvent], None]] = []
        self._lock = threading.Lock()

    def subscribe(self, subscriber: TelemetrySubscriber) -> None:
        with self._lock:
            if subscriber not in self._subscribers:
                self._subscribers.append(subscriber)

    def unsubscribe(self, subscriber: TelemetrySubscriber) -> None:
        with self._lock:
            if subscriber in self._subscribers:
                self._subscribers.remove(subscriber)

    def add_listener(self, listener: Callable[[TripartiteEvent], None]) -> None:
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def remove_listener(self, listener: Callable[[TripartiteEvent], None]) -> None:
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    def publish(self, event: TripartiteEvent) -> None:
        with self._lock:
            self._buffer.append(event)
            subs = list(self._subscribers)
            listeners = list(self._listeners)

        for sub in subs:
            try:
                sub.on_event(event)
            except Exception:
                pass

        for fn in listeners:
            try:
                fn(event)
            except Exception:
                pass

    def emit(
        self,
        component: TripartiteComponent | str,
        category: str,
        action: str,
        payload: Optional[dict[str, Any]] = None,
        correlation: Optional[CorrelationContext | dict[str, Any]] = None,
    ) -> TripartiteEvent:
        event = TripartiteEvent.create(
            component=component,
            category=category,
            action=action,
            payload=payload,
            correlation=correlation,
        )
        self.publish(event)
        return event

    def get_recent(
        self,
        limit: int = 100,
        component: Optional[str] = None,
        category: Optional[str] = None,
    ) -> List[TripartiteEvent]:
        with self._lock:
            events = list(self._buffer)

        if component:
            events = [e for e in events if e.component.value == component]
        if category:
            events = [e for e in events if e.category == category]

        return events[-limit:]

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()


_GLOBAL_BUS: Optional[TelemetryBus] = None
_BUS_LOCK = threading.Lock()


def get_telemetry_bus(project_root: Optional[Path | str] = None) -> TelemetryBus:
    global _GLOBAL_BUS
    with _BUS_LOCK:
        if _GLOBAL_BUS is None:
            _GLOBAL_BUS = TelemetryBus()
            root = Path(project_root).resolve() if project_root else Path.cwd().resolve()
            # Deliberately NOT .cosmos/studio/effect-log.jsonl: that is main's
            # actively-used, hash-chained effect ledger (tools/cosmos_studio_app.py
            # _append_effect_event/verify_effect_log), consumed by cosmos_delta.py,
            # cosmos_lineage.py, cosmos_remediation.py, cosmos_blocker_gate.py and
            # more. TripartiteEvent.to_dict()'s schema (event_id/component/category/
            # action/payload/correlation) is structurally different from that
            # ledger's schema (effect_id/action/scope/...) — writing to the same
            # file would interleave incompatible records and could break
            # verify_effect_log() (found in PR #261 snapshot triage, 2026-09-18).
            telemetry_log = root / ".cosmos" / "telemetry" / "events.jsonl"
            _GLOBAL_BUS.subscribe(FileLogSubscriber(telemetry_log))
        return _GLOBAL_BUS


def reset_telemetry_bus() -> None:
    global _GLOBAL_BUS
    with _BUS_LOCK:
        if _GLOBAL_BUS is not None:
            _GLOBAL_BUS.clear()
            _GLOBAL_BUS = None

