"""Cosmos 2.0 Observable Microphone Controller & Indicator State Machine (Task 2M.06).

Guarantees:
1. Complete visibility: All microphone capture state changes emit synchronous indicator events.
2. Safe defaults: Initializes strictly in MUTED state (RED indicator).
3. Fail-closed: Capturing cannot occur without verified active indicator state.
4. Hardware mute override: Software state cannot force capture if hardware mute is detected.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from enum import Enum
from typing import Callable, List, Optional


class MicrophoneState(str, Enum):
    MUTED = "MUTED"
    LISTENING = "LISTENING"
    ENGAGED = "ENGAGED"


class MicrophoneIndicatorColor(str, Enum):
    RED = "RED"          # Capture severed / hardware muted / inactive
    AMBER = "AMBER"      # Passive VAD / listening for wake word / no recording persisted
    GREEN = "GREEN"      # Active conversational capture / transcribing utterance


@dataclass(frozen=True)
class MicrophoneStateEvent:
    session_id: str
    previous_state: MicrophoneState
    new_state: MicrophoneState
    indicator_color: MicrophoneIndicatorColor
    timestamp: str
    reason: str
    hardware_mute_detected: bool = False


class MicrophoneController:
    """Manages microphone capture states with mandatory observable indicators."""

    def __init__(
        self,
        session_id: str,
        initial_state: MicrophoneState = MicrophoneState.MUTED,
        on_indicator_change: Optional[Callable[[MicrophoneStateEvent], None]] = None,
    ) -> None:
        self.session_id = session_id
        self._state = MicrophoneState.MUTED
        self._hardware_mute_active = False
        self._indicator_confirmed = True
        self._listeners: List[Callable[[MicrophoneStateEvent], None]] = []
        self._history: List[MicrophoneStateEvent] = []

        if on_indicator_change:
            self._listeners.append(on_indicator_change)

        # Transition to initial state if not MUTED and hardware mute is clear
        if initial_state != MicrophoneState.MUTED:
            self.set_state(initial_state, reason="Initial session startup")

    @property
    def state(self) -> MicrophoneState:
        return self._state

    @property
    def indicator_color(self) -> MicrophoneIndicatorColor:
        if self._state == MicrophoneState.MUTED or self._hardware_mute_active:
            return MicrophoneIndicatorColor.RED
        if self._state == MicrophoneState.LISTENING:
            return MicrophoneIndicatorColor.AMBER
        return MicrophoneIndicatorColor.GREEN

    @property
    def is_capturing_active(self) -> bool:
        """True only if state is ENGAGED, indicator is confirmed, and hardware mute is OFF."""
        return (
            self._state == MicrophoneState.ENGAGED
            and not self._hardware_mute_active
            and self._indicator_confirmed
        )

    def add_indicator_listener(self, listener: Callable[[MicrophoneStateEvent], None]) -> None:
        """Register a callback to be notified synchronously of indicator changes."""
        self._listeners.append(listener)

    def set_hardware_mute(self, is_muted: bool) -> None:
        """Inform controller of hardware/OS-level mute switch state."""
        self._hardware_mute_active = is_muted
        if is_muted and self._state != MicrophoneState.MUTED:
            self.mute(reason="Hardware mute switch detected")

    def set_indicator_health(self, is_confirmed: bool) -> None:
        """Report whether the physical or UI indicator display is functioning."""
        self._indicator_confirmed = is_confirmed
        if not is_confirmed and self._state != MicrophoneState.MUTED:
            self.mute(reason="Fail-closed: Indicator display offline or unconfirmed")

    def mute(self, reason: str = "Explicit mute command") -> MicrophoneStateEvent:
        """Sever audio capture and transition to MUTED (RED)."""
        return self._transition_to(MicrophoneState.MUTED, reason)

    def start_listening(self, reason: str = "Passive wake-word listening enabled") -> MicrophoneStateEvent:
        """Transition to passive listening (AMBER)."""
        return self.set_state(MicrophoneState.LISTENING, reason)

    def engage(self, reason: str = "Active voice turn engaged") -> MicrophoneStateEvent:
        """Transition to active conversational capture (GREEN)."""
        return self.set_state(MicrophoneState.ENGAGED, reason)

    def set_state(self, new_state: MicrophoneState, reason: str = "State update") -> MicrophoneStateEvent:
        """Transition to a new microphone state with security validation."""
        if self._hardware_mute_active and new_state != MicrophoneState.MUTED:
            raise PermissionError("Cannot activate microphone while hardware/OS mute is active")

        if not self._indicator_confirmed and new_state != MicrophoneState.MUTED:
            raise RuntimeError("Cannot activate microphone when visual indicator cannot be confirmed (fail-closed)")

        return self._transition_to(new_state, reason)

    def _transition_to(self, new_state: MicrophoneState, reason: str) -> MicrophoneStateEvent:
        prev = self._state
        self._state = new_state
        event = MicrophoneStateEvent(
            session_id=self.session_id,
            previous_state=prev,
            new_state=new_state,
            indicator_color=self.indicator_color,
            timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            reason=reason,
            hardware_mute_detected=self._hardware_mute_active,
        )
        self._history.append(event)
        for listener in self._listeners:
            try:
                listener(event)
            except Exception:
                # Listener failures must not bypass state record
                pass
        return event

    def get_history(self) -> List[MicrophoneStateEvent]:
        return list(self._history)
