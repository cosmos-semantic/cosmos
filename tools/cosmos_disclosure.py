"""Local disclosure metadata and text minimization (PV-F2.2; T1.2/T2.3).

Extracted unchanged from the retired local visibility policy (X-170): the
same approved register, the same limitations, and the same credential-marker
suppression. This is an allowlisted, read-only projection, NOT an
authorization service, tenant boundary, or general PII scrubber. Approved
business text is still business data. Never use this local-owner profile for
shared/remote exposure.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

REGISTER_PATH = Path(__file__).resolve().parents[1] / "spec/delta/reveal-register.json"
if not REGISTER_PATH.exists():
    REGISTER_PATH = Path(__file__).resolve().parent / "spec" / "reveal-register.json"
_REGISTER = json.loads(REGISTER_PATH.read_text(encoding="utf-8"))
_CREDENTIAL_MARKERS = re.compile(
    r"(?i)(?:\bBearer\s+\S+|-----BEGIN (?:[A-Z ]*PRIVATE KEY)-----|"
    r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|"
    r"AKIA[A-Z0-9]{16})\b|"
    r"\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret|"
    r"authorization)\s*[\"']?\s*[:=]\s*\S+)"
)


def disclosure_metadata() -> dict[str, Any]:
    """Fresh metadata; callers cannot change the shared policy."""
    return {"policy": _REGISTER["version"], "profile": _REGISTER["profile"],
            "limitations": list(_REGISTER["limitations"])}


def safe_text(value: Any, *, limit: int = 1200) -> str | None:
    """Bound text and suppress recognizable credentials, without a PII claim.

    These markers are defense in depth, not the confidentiality boundary:
    unreviewed payloads are omitted structurally regardless of their contents.
    """
    if not isinstance(value, str):
        return None
    if _CREDENTIAL_MARKERS.search(value):
        return "[redacted]"
    return "".join(c for c in value if c >= " " or c in "\n\t")[:max(0, limit)]
