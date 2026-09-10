"""Local Control Center display minimization (PV-F2.2; T1.2/T2.3).

This is an allowlisted, read-only projection, NOT an authorization service,
tenant boundary, or general PII scrubber. Approved business text is still
business data. Never use this local-owner profile for shared/remote exposure.
Build narratives, search indexes, groups and counts from this output, not raw
records. Original records are untouched; unknown fields/actions fail closed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REGISTER_PATH = Path(__file__).resolve().parents[1] / "spec/delta/reveal-register.json"
if not REGISTER_PATH.exists():
    REGISTER_PATH = Path(__file__).resolve().parent / "spec" / "reveal-register.json"
_REGISTER = json.loads(REGISTER_PATH.read_text(encoding="utf-8"))
_MISSING = object()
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


def _scalar(value: Any, kind: str) -> Any:
    if kind == "boolean":
        return value if type(value) is bool else _MISSING
    if kind == "integer":
        return value if type(value) is int and 0 <= value <= 2**53 - 1 else _MISSING
    if kind in ("text", "label", "ref"):
        text = safe_text(value, limit=_REGISTER["limits"][kind])
        if text is None:
            return _MISSING
        # References are identifiers, relative paths, or credential-free URLs.
        # Drop ambiguous URI credentials/query/fragment wholesale, not by regex.
        if kind == "ref" and "://" in text:
            try:
                parts = urlsplit(text)
                if (parts.scheme not in ("https", "http") or parts.username
                        or parts.password or parts.query or parts.fragment):
                    return _MISSING
            except ValueError:
                return _MISSING
        return text
    return _MISSING


def _project(value: Any, fields: dict[str, str]) -> tuple[dict[str, Any], bool]:
    if not isinstance(value, dict):
        return {}, True
    result: dict[str, Any] = {}
    redacted = any(key not in fields for key in value)
    for key, kind in fields.items():
        if key not in value:
            continue
        item, changed = _value(value[key], kind)
        redacted |= changed
        if item is not _MISSING:
            result[key] = item
    return result, redacted


def _value(value: Any, kind: str) -> tuple[Any, bool]:
    if kind.startswith("list:"):
        if not isinstance(value, list):
            return _MISSING, True
        limit = _REGISTER["limits"]["list"]
        result = []
        changed = len(value) > limit
        for item in value[:limit]:
            clean, item_changed = _value(item, kind[5:])
            changed |= item_changed
            if clean is not _MISSING:
                result.append(clean)
        return result, changed
    if kind in _REGISTER["objects"]:
        if not isinstance(value, dict):
            return _MISSING, True
        return _project(value, _REGISTER["objects"][kind])
    clean = _scalar(value, kind)
    return clean, clean is _MISSING or clean != value


def sanitize_event(event: Any) -> dict[str, Any]:
    """Allowlisted event envelope and action-specific business scope.

    Unknown actions retain only the envelope, never their opaque scope. Raw
    narrative/actor-display objects supplied by a producer are never trusted.
    """
    source = event if isinstance(event, dict) else {}
    envelope = {k: v for k, v in source.items() if k != "scope"}
    clean, redacted = _project(envelope, _REGISTER["envelope"])
    action = clean.get("action")
    fields = _REGISTER["action_scopes"].get(action)
    allowed_scope = ({**_REGISTER["scope_common"], **fields}
                     if fields is not None else {})
    scope, changed = _project(source.get("scope", {}), allowed_scope)
    clean["scope"] = scope
    clean["_disclosure"] = {**disclosure_metadata(),
                            "redacted": redacted or changed or source is not event}
    return clean


def sanitize_graph_record(record: Any) -> dict[str, Any]:
    """Keep reviewed graph identity, lifecycle and lineage; omit payloads."""
    clean, redacted = _project(record, _REGISTER["graph"])
    clean["_disclosure"] = {**disclosure_metadata(), "redacted": redacted}
    return clean
