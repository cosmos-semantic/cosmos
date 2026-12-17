"""Cosmos 2.0 Security, Privacy & Epistemic Isolation Package.

Note: `redteam.py` (RedTeamHarness, task 2M.14) is intentionally not part of this package.
It hard-depends on `runtime.cosmos_runtime.voice.explainer.WorldExplainer` and
`runtime.cosmos_runtime.voice.session.VoiceSession`, and the `voice/` subsystem is dormant /
not approved for implementation per docs/versions/COSMOS-2.0.md. Importing redteam here would
make this entire package fail to import on main. Land it alongside voice/ if that scope is
ever ratified, not before.
"""

from .audit import SecurityAuditEntry, SecurityAuditLedger
from .consent import (
    ConsentDecisionEvent,
    ConsentStatus,
    Participant,
    ParticipantConsentManager,
    ParticipantConsentRequiredError,
)
from .encryption import EncryptedEnvelope, SecurityEncryptionProvider
from .enterprise_fence import (
    EnterpriseIPAccessDeniedError,
    EnterpriseIPFence,
    IPBoundaryViolation,
)
from .injection_detector import InjectionDetector, ThreatDetectionResult
from .microphone import (
    MicrophoneController,
    MicrophoneIndicatorColor,
    MicrophoneState,
    MicrophoneStateEvent,
)
from .retention import (
    AudioRetentionPolicy,
    PurgeReceipt,
    RetentionManager,
    RetentionTier,
    StoredTranscript,
)
from .tenant import (
    TenantIsolationGuard,
    TenantIsolationViolationError,
    TenantSecurityContext,
)

__all__ = [
    "AudioRetentionPolicy",
    "ConsentDecisionEvent",
    "ConsentStatus",
    "EncryptedEnvelope",
    "EnterpriseIPAccessDeniedError",
    "EnterpriseIPFence",
    "IPBoundaryViolation",
    "InjectionDetector",
    "MicrophoneController",
    "MicrophoneIndicatorColor",
    "MicrophoneState",
    "MicrophoneStateEvent",
    "Participant",
    "ParticipantConsentManager",
    "ParticipantConsentRequiredError",
    "PurgeReceipt",
    "RetentionManager",
    "RetentionTier",
    "SecurityAuditEntry",
    "SecurityAuditLedger",
    "SecurityEncryptionProvider",
    "StoredTranscript",
    "TenantIsolationGuard",
    "TenantIsolationViolationError",
    "TenantSecurityContext",
    "ThreatDetectionResult",
]
