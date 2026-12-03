"""Cosmos 2.0 Transcript and Audio Retention Management (Tasks 2M.08 & 2M.09).

Guarantees:
1. Zero Audio Retention Default: Audio PCM chunks live in volatile memory and are zeroed on discard.
2. Transcript Retention Tiers: EPHEMERAL_ONLY, RETAIN_30_DAYS, RETAIN_90_DAYS, PERMANENT.
3. Cryptographic Purge Receipts: Deterministic SHA-256 receipt generated on record purging.
4. Data Minimization: Transcripts are scrubbed of secrets/PII before storage.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional


class RetentionTier(str, Enum):
    EPHEMERAL_ONLY = "EPHEMERAL_ONLY"
    RETAIN_30_DAYS = "RETAIN_30_DAYS"
    RETAIN_90_DAYS = "RETAIN_90_DAYS"
    PERMANENT = "PERMANENT"


class AudioRetentionPolicy(str, Enum):
    ZERO_AUDIO_RETENTION = "ZERO_AUDIO_RETENTION"
    ENCRYPTED_CMEK = "ENCRYPTED_CMEK"


@dataclass
class StoredTranscript:
    transcript_id: str
    session_id: str
    tenant_id: str
    speaker_id: str
    scrubbed_text: str
    created_at: str
    retention_tier: RetentionTier
    is_purged: bool = False
    purged_at: Optional[str] = None


@dataclass(frozen=True)
class PurgeReceipt:
    receipt_id: str
    timestamp: str
    tenant_id: str
    policy: RetentionTier
    purged_count: int
    purged_ids: List[str]
    receipt_hash: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "timestamp": self.timestamp,
            "tenant_id": self.tenant_id,
            "policy": self.policy.value,
            "purged_count": self.purged_count,
            "purged_ids": self.purged_ids,
            "receipt_hash": self.receipt_hash,
        }


class RetentionManager:
    """Enforces privacy retention lifecycles for conversational audio and transcripts."""

    def __init__(
        self,
        tenant_id: str = "tenant:default",
        transcript_tier: RetentionTier = RetentionTier.EPHEMERAL_ONLY,
        audio_policy: AudioRetentionPolicy = AudioRetentionPolicy.ZERO_AUDIO_RETENTION,
    ) -> None:
        self.tenant_id = tenant_id
        self.transcript_tier = transcript_tier
        self.audio_policy = audio_policy
        self._transcripts: Dict[str, StoredTranscript] = {}
        self._purge_receipts: List[PurgeReceipt] = []

    def validate_audio_storage_allowed(self) -> bool:
        return self.audio_policy != AudioRetentionPolicy.ZERO_AUDIO_RETENTION

    def wipe_audio_buffer(self, buffer: bytearray) -> None:
        for i in range(len(buffer)):
            buffer[i] = 0

    def store_transcript(
        self,
        transcript_id: str,
        session_id: str,
        speaker_id: str,
        text: str,
        timestamp: Optional[str] = None,
    ) -> StoredTranscript:
        created_at = timestamp or datetime.datetime.now(datetime.timezone.utc).isoformat()
        scrubbed = self._scrub_sensitive_patterns(text)

        stored = StoredTranscript(
            transcript_id=transcript_id,
            session_id=session_id,
            tenant_id=self.tenant_id,
            speaker_id=speaker_id,
            scrubbed_text=scrubbed,
            created_at=created_at,
            retention_tier=self.transcript_tier,
        )
        if self.transcript_tier != RetentionTier.EPHEMERAL_ONLY:
            self._transcripts[transcript_id] = stored
        return stored

    def purge_expired(self, current_time: Optional[datetime.datetime] = None) -> PurgeReceipt:
        now = current_time or datetime.datetime.now(datetime.timezone.utc)
        purged_ids: List[str] = []

        for tid, transcript in list(self._transcripts.items()):
            if transcript.is_purged:
                continue

            created = datetime.datetime.fromisoformat(transcript.created_at.replace("Z", "+00:00"))
            age_days = (now - created).total_seconds() / 86400.0

            should_purge = False
            if transcript.retention_tier == RetentionTier.EPHEMERAL_ONLY:
                should_purge = True
            elif transcript.retention_tier == RetentionTier.RETAIN_30_DAYS and age_days > 30.0:
                should_purge = True
            elif transcript.retention_tier == RetentionTier.RETAIN_90_DAYS and age_days > 90.0:
                should_purge = True

            if should_purge:
                transcript.is_purged = True
                transcript.purged_at = now.isoformat()
                purged_ids.append(tid)
                del self._transcripts[tid]

        receipt_data = {
            "tenant_id": self.tenant_id,
            "policy": self.transcript_tier.value,
            "purged_count": len(purged_ids),
            "purged_ids": sorted(purged_ids),
            "timestamp": now.isoformat(),
        }
        raw_hash = hashlib.sha256(json.dumps(receipt_data, sort_keys=True).encode("utf-8")).hexdigest()
        receipt = PurgeReceipt(
            receipt_id=f"prg_rcpt:{raw_hash[:16]}",
            timestamp=now.isoformat(),
            tenant_id=self.tenant_id,
            policy=self.transcript_tier,
            purged_count=len(purged_ids),
            purged_ids=sorted(purged_ids),
            receipt_hash=raw_hash,
        )
        self._purge_receipts.append(receipt)
        return receipt

    def get_purge_receipts(self) -> List[PurgeReceipt]:
        return list(self._purge_receipts)

    def _scrub_sensitive_patterns(self, text: str) -> str:
        scrubbed = text
        scrubbed = re.sub(r'(sk-[a-zA-Z0-9_\-]{20,})', '[REDACTED_API_KEY]', scrubbed)
        scrubbed = re.sub(r'Bearer\s+[a-zA-Z0-9_\-\.]{20,}', 'Bearer [REDACTED_TOKEN]', scrubbed)
        scrubbed = re.sub(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+', '[REDACTED_EMAIL]', scrubbed)
        scrubbed = re.sub(r'(vault_token|lic_salt_[a-zA-Z0-9_]+)', '[REDACTED_ENTERPRISE_SECRET]', scrubbed)
        return scrubbed
