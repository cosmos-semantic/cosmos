"""Cosmos 2.0 Participant Consent Management & Meeting Security Workflow (Task 2M.07).

Guarantees:
1. Multi-party meeting consent: Capture requires 100% consent of all registered participants.
2. Immediate fail-closed revocation: If any participant revokes consent, recording halts instantly.
3. No ambient capture: Default state for newly joined participants is PENDING.
4. Auditable provenance: Every consent grant/revoke records timestamp and participant identity as
   a plain (unsigned, unhashed) event. Route these events through `SecurityAuditLedger`
   (audit.py) for the hash-chained, tamper-evident record — this module alone does not sign or hash.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Tuple


class ConsentStatus(str, Enum):
    PENDING = "PENDING"
    GRANTED = "GRANTED"
    REVOKED = "REVOKED"


class ParticipantConsentRequiredError(PermissionError):
    """Raised when audio capture is attempted without full participant consent."""

    def __init__(self, message: str, pending_participants: List[str]) -> None:
        super().__init__(f"FAIL_CLOSED: E_PARTICIPANT_CONSENT_REQUIRED: {message} (Pending/Revoked: {pending_participants})")
        self.pending_participants = pending_participants


@dataclass
class Participant:
    participant_id: str
    name: str
    role: str = "attendee"
    consent_status: ConsentStatus = ConsentStatus.PENDING
    consented_at: Optional[str] = None
    revoked_at: Optional[str] = None
    metadata: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, str | Optional[str]]:
        return {
            "participant_id": self.participant_id,
            "name": self.name,
            "role": self.role,
            "consent_status": self.consent_status.value,
            "consented_at": self.consented_at,
            "revoked_at": self.revoked_at,
        }


@dataclass(frozen=True)
class ConsentDecisionEvent:
    event_id: str
    session_id: str
    participant_id: str
    action: str  # "GRANT" | "REVOKE" | "REGISTER"
    status_after: ConsentStatus
    timestamp: str
    all_consented: bool


class ParticipantConsentManager:
    """Manages active participant consent for meeting sessions and voice interactions."""

    def __init__(self, session_id: str, auto_consent_single_user: bool = False) -> None:
        self.session_id = session_id
        self.auto_consent_single_user = auto_consent_single_user
        self._participants: Dict[str, Participant] = {}
        self._events: List[ConsentDecisionEvent] = []

    def register_participant(
        self,
        participant_id: str,
        name: str,
        role: str = "attendee",
        auto_grant: bool = False,
    ) -> Participant:
        status = ConsentStatus.GRANTED if (auto_grant or (self.auto_consent_single_user and not self._participants)) else ConsentStatus.PENDING
        consented_at = datetime.datetime.now(datetime.timezone.utc).isoformat() if status == ConsentStatus.GRANTED else None

        participant = Participant(
            participant_id=participant_id,
            name=name,
            role=role,
            consent_status=status,
            consented_at=consented_at,
        )
        self._participants[participant_id] = participant
        self._record_event(participant_id, "REGISTER", status)
        return participant

    def grant_consent(self, participant_id: str) -> Participant:
        if participant_id not in self._participants:
            raise KeyError(f"Participant '{participant_id}' not registered in session '{self.session_id}'")

        p = self._participants[participant_id]
        p.consent_status = ConsentStatus.GRANTED
        p.consented_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        p.revoked_at = None
        self._record_event(participant_id, "GRANT", ConsentStatus.GRANTED)
        return p

    def revoke_consent(self, participant_id: str) -> Participant:
        if participant_id not in self._participants:
            raise KeyError(f"Participant '{participant_id}' not registered in session '{self.session_id}'")

        p = self._participants[participant_id]
        p.consent_status = ConsentStatus.REVOKED
        p.revoked_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._record_event(participant_id, "REVOKE", ConsentStatus.REVOKED)
        return p

    def is_capture_permitted(self) -> Tuple[bool, List[str]]:
        if not self._participants:
            return False, ["no_participants_registered"]

        unconsented = [
            p.participant_id
            for p in self._participants.values()
            if p.consent_status != ConsentStatus.GRANTED
        ]
        return len(unconsented) == 0, unconsented

    def assert_capture_permitted(self) -> None:
        permitted, unconsented = self.is_capture_permitted()
        if not permitted:
            raise ParticipantConsentRequiredError(
                "Voice capture blocked: unanimous participant consent required",
                unconsented,
            )

    def get_participants(self) -> List[Participant]:
        return list(self._participants.values())

    def get_events(self) -> List[ConsentDecisionEvent]:
        return list(self._events)

    def _record_event(self, participant_id: str, action: str, status_after: ConsentStatus) -> None:
        permitted, _ = self.is_capture_permitted()
        event = ConsentDecisionEvent(
            event_id=f"cns_evt:{len(self._events) + 1}",
            session_id=self.session_id,
            participant_id=participant_id,
            action=action,
            status_after=status_after,
            timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            all_consented=permitted,
        )
        self._events.append(event)
