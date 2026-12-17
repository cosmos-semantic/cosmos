"""Cosmos Cross-Harness Continuity & Handoff Module (OBS-5)."""
from __future__ import annotations

from runtime.cosmos_runtime.continuity.handoff import (
    HandoffEnvelope,
    compute_checkpoint_hash,
    create_handoff,
    resume_handoff,
)

__all__ = [
    "HandoffEnvelope",
    "compute_checkpoint_hash",
    "create_handoff",
    "resume_handoff",
]
