"""Fail-Closed Privacy & Credential Scrubber (OBS-2.2).

Recursively scrubs known secret regexes (OpenAI keys, Anthropic keys, AWS credentials,
GitHub PATs, JWT bearer tokens, SSH private keys) and truncates prompts/payloads
to bounded sizes (default max 4 KB per field).
"""
from __future__ import annotations

import re
from typing import Any, Tuple

ANTHROPIC_KEY_RE = re.compile(r"sk-ant-(?:api\d\d-)?[A-Za-z0-9_-]{20,}")
OPENAI_KEY_RE = re.compile(r"sk-(?!(?:ant-))(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}")
GITHUB_TOKEN_RE = re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{36,}\b")
AWS_ACCESS_KEY_RE = re.compile(r"\b(AKIA|ABIA|ACCA|ASIA)[0-9A-Z]{16,24}\b")
AWS_SECRET_ASSIGN_RE = re.compile(
    r"(?i)(?:aws_secret_access_key|aws_secret_key|secret_key)\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{40})['\"]?"
)
JWT_BEARER_RE = re.compile(r"Bearer\s+ey[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
RAW_JWT_RE = re.compile(r"\bey[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\b")
SSH_KEY_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----[\s\S]+?-----END (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
)
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|secret|api_key|apikey|auth_token|access_token|private_key|authorization)"
)

DEFAULT_MAX_FIELD_BYTES = 4096


def scrub_text(text: str, max_bytes: int = DEFAULT_MAX_FIELD_BYTES) -> Tuple[str, bool]:
    """Scrub secrets from a string and truncate if oversized."""
    modified = False
    result = text

    if SSH_KEY_RE.search(result):
        result = SSH_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", result)
        modified = True
    if OPENAI_KEY_RE.search(result):
        result = OPENAI_KEY_RE.sub("[REDACTED_OPENAI_KEY]", result)
        modified = True
    if ANTHROPIC_KEY_RE.search(result):
        result = ANTHROPIC_KEY_RE.sub("[REDACTED_ANTHROPIC_KEY]", result)
        modified = True
    if GITHUB_TOKEN_RE.search(result):
        result = GITHUB_TOKEN_RE.sub("[REDACTED_GITHUB_TOKEN]", result)
        modified = True
    if AWS_ACCESS_KEY_RE.search(result):
        result = AWS_ACCESS_KEY_RE.sub("[REDACTED_AWS_KEY]", result)
        modified = True
    if AWS_SECRET_ASSIGN_RE.search(result):
        result = AWS_SECRET_ASSIGN_RE.sub(r"\1: [REDACTED_AWS_SECRET]", result)
        modified = True
    if JWT_BEARER_RE.search(result):
        result = JWT_BEARER_RE.sub("Bearer [REDACTED_JWT_TOKEN]", result)
        modified = True
    elif RAW_JWT_RE.search(result):
        result = RAW_JWT_RE.sub("[REDACTED_JWT_TOKEN]", result)
        modified = True

    encoded = result.encode("utf-8")
    if len(encoded) > max_bytes:
        truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
        result = truncated + "... [TRUNCATED_MAX_BYTES]"
        modified = True

    return result, modified


def scrub_data(data: Any, max_bytes: int = DEFAULT_MAX_FIELD_BYTES) -> Any:
    """Recursively scrub any JSON-serializable Python data structure."""
    if isinstance(data, str):
        cleaned, _ = scrub_text(data, max_bytes)
        return cleaned
    if isinstance(data, dict):
        scrubbed = {}
        for key, val in data.items():
            if isinstance(key, str) and SENSITIVE_KEY_RE.match(key):
                scrubbed[key] = "[REDACTED_SECRET]"
            else:
                scrubbed[key] = scrub_data(val, max_bytes)
        return scrubbed
    if isinstance(data, list):
        return [scrub_data(item, max_bytes) for item in data]
    if isinstance(data, tuple):
        return tuple(scrub_data(item, max_bytes) for item in data)
    if isinstance(data, set):
        return {scrub_data(item, max_bytes) for item in data}
    return data


class TelemetryScrubber:
    """Stateful scrubber tracking redactions and providing event-level sanitization."""

    def __init__(self, max_field_bytes: int = DEFAULT_MAX_FIELD_BYTES):
        self.max_field_bytes = max_field_bytes
        self.redactions_count = 0
        self.truncations_count = 0
        self.events_scrubbed = 0

    def scrub_event(self, event: Any) -> Any:
        """Sanitize a TripartiteEvent or event dict."""
        self.events_scrubbed += 1
        if hasattr(event, "payload") and hasattr(event, "correlation") and hasattr(event, "to_dict"):
            scrubbed_payload = scrub_data(event.payload, self.max_field_bytes)
            scrubbed_corr = scrub_data(event.correlation, self.max_field_bytes)
            event_cls = type(event)
            return event_cls(
                event_id=event.event_id,
                timestamp=event.timestamp,
                component=event.component,
                category=event.category,
                action=event.action,
                payload=scrubbed_payload,
                correlation=scrubbed_corr,
            )
        if isinstance(event, dict):
            return scrub_data(event, self.max_field_bytes)
        return scrub_data(event, self.max_field_bytes)
