"""Cosmos 2.0 Cryptographic Security Audit Ledger (Task 2M.12).

Guarantees:
1. Append-only tamper-evident hash-chain: Every entry is bound by SHA-256 to its predecessor.
2. Complete audit trail: Captures consent changes, mic events, injections, approvals, and purges.
3. Cryptographic integrity verifier: Detects tampering, reordering, omission, or substitution.
4. Tenant isolation: Ledger queries are strictly scoped by tenant identifier.
"""

from __future__ import annotations

import datetime
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class SecurityAuditEntry:
    entry_id: str
    ordinal: int
    timestamp: str
    tenant_id: str
    event_type: str
    actor_id: str
    details: Dict[str, Any]
    prev_hash: str
    entry_hash: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "ordinal": self.ordinal,
            "timestamp": self.timestamp,
            "tenant_id": self.tenant_id,
            "event_type": self.event_type,
            "actor_id": self.actor_id,
            "details": self.details,
            "prev_hash": self.prev_hash,
            "entry_hash": self.entry_hash,
        }


class SecurityAuditLedger:
    """Cryptographic hash-chained security audit ledger."""

    GENESIS_PREV_HASH = "0" * 64

    def __init__(self, tenant_id: str = "tenant:default") -> None:
        self.tenant_id = tenant_id
        self._entries: List[SecurityAuditEntry] = []

    def record_event(
        self,
        event_type: str,
        actor_id: str,
        details: Dict[str, Any],
        tenant_id: Optional[str] = None,
        timestamp: Optional[str] = None,
    ) -> SecurityAuditEntry:
        """Append a new security event to the hash chain."""
        t_id = tenant_id or self.tenant_id
        ts = timestamp or datetime.datetime.now(datetime.timezone.utc).isoformat()
        ordinal = len(self._entries)
        prev_hash = self._entries[-1].entry_hash if self._entries else self.GENESIS_PREV_HASH
        entry_id = f"aud_{t_id}_{ordinal:08d}"

        raw_payload = {
            "entry_id": entry_id,
            "ordinal": ordinal,
            "timestamp": ts,
            "tenant_id": t_id,
            "event_type": event_type,
            "actor_id": actor_id,
            "details": details,
            "prev_hash": prev_hash,
        }
        serialized = json.dumps(raw_payload, sort_keys=True)
        entry_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()

        entry = SecurityAuditEntry(
            entry_id=entry_id,
            ordinal=ordinal,
            timestamp=ts,
            tenant_id=t_id,
            event_type=event_type,
            actor_id=actor_id,
            details=details,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        self._entries.append(entry)
        return entry

    def verify_integrity(self) -> Tuple[bool, Optional[str]]:
        """Cryptographically walk the chain from genesis, asserting unbroken SHA-256 lineage."""
        expected_prev = self.GENESIS_PREV_HASH

        for i, entry in enumerate(self._entries):
            if entry.ordinal != i:
                return False, f"Ordinal mismatch at index {i}: entry ordinal is {entry.ordinal}"

            if entry.prev_hash != expected_prev:
                return False, f"Broken chain link at ordinal {entry.ordinal}: expected prev_hash {expected_prev}, got {entry.prev_hash}"

            raw_payload = {
                "entry_id": entry.entry_id,
                "ordinal": entry.ordinal,
                "timestamp": entry.timestamp,
                "tenant_id": entry.tenant_id,
                "event_type": entry.event_type,
                "actor_id": entry.actor_id,
                "details": entry.details,
                "prev_hash": entry.prev_hash,
            }
            computed_hash = hashlib.sha256(json.dumps(raw_payload, sort_keys=True).encode("utf-8")).hexdigest()
            if entry.entry_hash != computed_hash:
                return False, f"Tampered entry hash at ordinal {entry.ordinal}: expected {computed_hash}, got {entry.entry_hash}"

            expected_prev = entry.entry_hash

        return True, None

    def get_entries(self, event_type: Optional[str] = None, tenant_id: Optional[str] = None) -> List[SecurityAuditEntry]:
        """Query entries with optional tenant and event type filtering."""
        target_tenant = tenant_id or self.tenant_id
        results = []
        for e in self._entries:
            if e.tenant_id != target_tenant:
                continue
            if event_type and e.event_type != event_type:
                continue
            results.append(e)
        return results

    def export_json(self) -> List[Dict[str, Any]]:
        """Export ledger entries for audit verification."""
        return [e.to_dict() for e in self._entries]
