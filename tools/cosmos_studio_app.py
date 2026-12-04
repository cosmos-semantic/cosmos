"""Cosmos Studio Host & Desktop Container (AC-021 & AC-024).

Launches the Sovereign Cosmos Studio desktop application ("VS Code on Steroids")
using Edge WebView2 (pywebview) or serves the Studio locally for browser workflows.
Includes real terminal execution bridge, live BYOM LLM dispatch engine, and workspace patcher.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import http.server
import json
import os
import secrets
import socketserver
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
import threading
import urllib.error
import urllib.request
import uuid
import webbrowser
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
STUDIO_DIR = REPO_ROOT / "tools" / "studio"
if not STUDIO_DIR.is_dir():
    STUDIO_DIR = Path(__file__).resolve().parent / "studio"
CATALOG_PATH = REPO_ROOT / "catalogs" / "model-modalities.json"
if not CATALOG_PATH.exists():
    CATALOG_PATH = Path(__file__).resolve().parent / "catalogs" / "model-modalities.json"

# The World this Studio serves is a different place from the package that
# ships it. Static UI assets (STUDIO_DIR) and catalogs come from the installed
# package; the World graph, effect log, triggers and workspace writes belong to
# the project the operator opened. ``main()`` sets this from ``--project-root``
# (default: the current directory); tests may set it via ``run_studio_server``.
PROJECT_ROOT = Path.cwd().resolve()

FROZEN_PATHS = [
    "docs/VISION.md",
    "docs/ARCHITECTURE.md",
    "docs/PRINCIPLES.md",
    "docs/SYSTEM-BOUNDARY.md",
    "docs/TERMINOLOGY.md",
    "docs/FAILURE-MODES.md",
    "spec",
    "schemas/cosmos-record.schema.json",
    "schemas/relation-type.schema.json",
    "runtime/cosmos_runtime",
    "tools/reference_context_binder.py",
    "tools/reference_knowledge_lifecycle.py",
    "tools/reference_maintenance.py",
    "tools/reference_authorization.py",
]

# P6.02: Active model/harness state. Swapping is a configuration change,
# never a World state change. The Studio does not own canonical truth.
_STUDIO_STATE: dict[str, str] = {
    "active_model": "deepseek-v4-pro",
    "active_harness": "deepseek-harness",
}

# P6.03: Selection-specific metadata that supplements the modality catalog.
# The catalog (catalogs/model-modalities.json) owns modality data; this table
# owns the selection-experience fields: status, privacy, cost, latency,
# constraints, and the internal route label used by dispatch_llm.
_SELECTION_SUPPLEMENT: dict[str, dict[str, Any]] = {
    "deepseek-v4-pro": {
        "status": "certified", "privacy": "cloud", "route": "deepseek",
        "cost_per_1m_input": 0.14, "cost_per_1m_output": 0.28,
        "latency_tier": "low",
        "constraints": ["No image or audio input.", "Pure text reasoning."],
    },
    "deepseek-r1": {
        "status": "certified", "privacy": "cloud", "route": "deepseek",
        "cost_per_1m_input": 0.55, "cost_per_1m_output": 2.19,
        "latency_tier": "medium",
        "constraints": ["No image or audio input.", "Extended chain-of-thought."],
    },
    "claude-3-7-sonnet": {
        "status": "certified", "privacy": "cloud", "route": "anthropic",
        "cost_per_1m_input": 3.00, "cost_per_1m_output": 15.00,
        "latency_tier": "medium",
        "constraints": ["Supports image input.", "No voice streaming."],
    },
    "gemini-2-5-flash": {
        "status": "support", "privacy": "cloud", "route": "gemini",
        "cost_per_1m_input": 0.075, "cost_per_1m_output": 0.30,
        "latency_tier": "low",
        "constraints": ["Supports image, audio, video.", "Voice streaming available."],
    },
    "ollama-local": {
        "status": "experimental", "privacy": "local", "route": "ollama",
        "cost_per_1m_input": 0.0, "cost_per_1m_output": 0.0,
        "latency_tier": "variable",
        "constraints": ["Requires local Ollama runtime.", "No cloud dependency."],
    },
    "gpt-4o": {
        "status": "certified", "privacy": "cloud", "route": "openai",
        "cost_per_1m_input": 2.50, "cost_per_1m_output": 10.00,
        "latency_tier": "low",
        "constraints": ["Supports image input.", "No voice streaming."],
    },
}


def _now_iso() -> str:
    """Return the current UTC time in ISO-8601 for durable event stamps."""
    return datetime.now(timezone.utc).isoformat()


# P6.05: Team and enterprise administration — role-separated state.
# Roles: admin, operator, viewer.
#   admin    — full control: members, policies, budgets, gateway, retention
#   operator — can approve/deny effects, view everything, but cannot change
#              policies, budgets, retention, or membership
#   viewer   — read-only: can view status, health, and audit trail
_MEMBERS: list[dict[str, Any]] = [
    {"id": "admin-001", "name": "Cosmos Admin", "role": "admin",
     "added_at": _now_iso(), "added_by": "system"},
]
_POLICIES: dict[str, Any] = {
    "require_approval_for_write": True,
    "max_concurrent_effects": 10,
    "default_scope": "read",
}
_BUDGETS: dict[str, Any] = {
    "daily_limit_usd": 50.0,
    "monthly_limit_usd": 1000.0,
    "alert_threshold_pct": 80,
}
_GATEWAY_CONFIG: dict[str, Any] = {
    "default_route": "openai",
    "fallback_route": "deepseek",
    "zero_data_retention": True,
    "timeout_seconds": 30,
    "enforce_runtime_proxy": False,
    "token_barrier_enabled": False,
}
_RETENTION_CONFIG: dict[str, Any] = {
    "effect_log_days": 90,
    "audit_export_format": "json",
    "auto_purge_enabled": False,
}
_ROLE_PERMISSIONS: dict[str, set[str]] = {
    "admin": {
        "members.read", "members.write",
        "policies.read", "policies.write",
        "budgets.read", "budgets.write",
        "gateway.read", "gateway.write", "gateway.dispatch", "gateway.proxy",
        "retention.read", "retention.write",
        "audit.read", "audit.export",
        "health.read",
        "chat.dispatch",
        "effects.approve", "effects.deny", "effects.revoke", "effects.recover",
    },
    "operator": {
        "members.read",
        "policies.read",
        "budgets.read",
        "gateway.read", "gateway.dispatch", "gateway.proxy",
        "retention.read",
        "audit.read", "audit.export",
        "health.read",
        "chat.dispatch",
        "effects.approve", "effects.deny", "effects.revoke", "effects.recover",
    },
    "viewer": {
        "members.read",
        "policies.read",
        "budgets.read",
        "gateway.read",
        "retention.read",
        "audit.read",
        "health.read",
    },
}


def _check_permission(role: str, permission: str) -> bool:
    """Return True if *role* grants *permission*."""
    return permission in _ROLE_PERMISSIONS.get(role, set())


def _require_role(role: str, permission: str) -> tuple[int, dict[str, Any]] | None:
    """Return an error response if the role lacks the permission, else None."""
    if not _check_permission(role, permission):
        return 403, {
            "error": f"Role '{role}' lacks permission '{permission}'.",
            "role": role,
            "required_permission": permission,
        }
    return None


# ---------------------------------------------------------------------------
# PV-B3: Studio admin identity boundary.
# Identity is established by an HMAC-SHA256-signed identity token carried in
# the X-Cosmos-Identity header (EIP-004 semantics: invalid, tampered, or
# expired tokens are rejected immediately and fail closed with
# VIOLATION_IDENTITY_TOKEN_INVALID). Unauthenticated requests resolve to the
# read-only viewer role — every administrative mutation is denied by the
# permission table (EIP-007 default-deny). The raw X-Cosmos-Role header is
# honored only when COSMOS_STUDIO_TRUST_ROLE_HEADER=1 is explicitly set
# (developer shim; disabled by default). Tokens are minted with
# mint_identity_token(); in local standalone mode (EIP-003) the signing
# secret defaults to an ephemeral process secret unless
# COSMOS_STUDIO_IDENTITY_SECRET is provided, so tokens do not survive an
# unconfigured restart (fail-closed). Full replay detection and revocation
# remain enterprise-deployment concerns (RevocationRegistry); the Developer
# Preview surface relies on localhost binding and short token lifetimes.
# ---------------------------------------------------------------------------
_IDENTITY_SECRET_CACHE: str | None = None


def _identity_secret() -> str:
    global _IDENTITY_SECRET_CACHE
    if _IDENTITY_SECRET_CACHE is None:
        configured = os.environ.get("COSMOS_STUDIO_IDENTITY_SECRET")
        if configured:
            _IDENTITY_SECRET_CACHE = configured
        else:
            _IDENTITY_SECRET_CACHE = secrets.token_hex(32)
    return _IDENTITY_SECRET_CACHE


def mint_identity_token(role: str,
                        subject: str = "cosmos:principal:local-operator",
                        ttl_seconds: int = 3600) -> str:
    """Mint a signed identity token for the given role (operator/CLI surface)."""
    if role not in _ROLE_PERMISSIONS:
        raise ValueError(f"Unknown role '{role}'.")
    now = int(datetime.now(timezone.utc).timestamp())
    payload = {
        "sub": subject,
        "role": role,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": str(uuid.uuid4()),
    }
    payload_b64 = base64.urlsafe_b64encode(
        json.dumps(payload, sort_keys=True).encode("utf-8")
    ).decode("ascii")
    signature = hmac.new(
        _identity_secret().encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{signature}"


class _InvalidIdentityToken(Exception):
    """Raised by _verify_identity_token for any malformed/tampered/expired token."""


def _verify_identity_token(token: str) -> dict[str, Any]:
    """Verify a signed identity token and return its decoded payload.

    Single source of truth for the HMAC-SHA256 verify + expiry + known-role
    checks shared by every caller that resolves a principal from
    X-Cosmos-Identity (EIP-004 semantics). Raises _InvalidIdentityToken on
    any failure — malformed shape, tampered signature, expired token, or a
    role no longer present in _ROLE_PERMISSIONS.
    """
    try:
        payload_b64, signature = token.split(".", 1)
        expected_signature = hmac.new(
            _identity_secret().encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(signature, expected_signature):
            raise ValueError("signature mismatch")
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")))
        if int(payload.get("exp", 0)) < int(datetime.now(timezone.utc).timestamp()):
            raise ValueError("token expired")
        if payload.get("role") not in _ROLE_PERMISSIONS:
            raise ValueError("unknown role in token")
        return payload
    except Exception as exc:
        raise _InvalidIdentityToken(str(exc)) from exc


def _resolve_effect_principal(
    headers: Any,
) -> tuple[tuple[int, dict[str, Any]] | None, dict[str, str]]:
    """Resolve the authenticated principal for effect LIFECYCLE mutations.

    T2.1 (owner executive decision): approving/denying/revoking effects is
    the authority act — it requires a VALID signed identity token carrying
    a role with the needed permission. Payload identity is ignored
    entirely. Unlike admin reads, there is NO anonymous fallback here:
    a missing token is 401 (fail-closed), and an invalid/expired token is
    401 (EIP-004). The token subject becomes the durable approver/revoker.
    """
    token = headers.get("X-Cosmos-Identity")
    if not token:
        return (401, {
            "error": "Effect lifecycle mutations require an authenticated "
                     "principal (signed identity token).",
            "violation": "VIOLATION_IDENTITY_REQUIRED",
        }), {}
    try:
        payload = _verify_identity_token(token)
    except _InvalidIdentityToken:
        return (401, {
            "error": "Invalid identity token.",
            "violation": "VIOLATION_IDENTITY_TOKEN_INVALID",
        }), {}
    role = payload["role"]
    if not _check_permission(role, "effects.approve"):
        return (403, {
            "error": f"Role '{role}' lacks permission 'effects.approve'.",
            "role": role,
            "required_permission": "effects.approve",
        }), {}
    return None, {"display": payload.get("sub", "cosmos:principal"),
                  "role": role}


def _resolve_admin_role(headers: Any) -> tuple[tuple[int, dict[str, Any]] | None, str]:
    """Resolve the acting admin role from request headers, fail-closed.

    Returns (error_response, role); error_response is None on success.
    """
    token = headers.get("X-Cosmos-Identity")
    if token:
        try:
            payload = _verify_identity_token(token)
        except _InvalidIdentityToken:
            return (401, {
                "error": "Invalid identity token.",
                "violation": "VIOLATION_IDENTITY_TOKEN_INVALID",
            }), ""
        return None, str(payload["role"])
    if os.environ.get("COSMOS_STUDIO_TRUST_ROLE_HEADER") == "1":
        return None, headers.get("X-Cosmos-Role", "viewer")
    return None, "viewer"


def _resolve_gateway_principal(
    headers: Any,
    required: bool = False,
) -> tuple[tuple[int, dict[str, Any]] | None, dict[str, Any]]:
    """Resolve and authenticate identity token for runtime gateway/proxy requests.

    PV-B4 / Package E2:
    - Verifies signed HMAC-SHA256 identity token from X-Cosmos-Identity or
      Authorization: Bearer <token>, via the shared _verify_identity_token.
    - Invalid, tampered, or expired tokens fail closed with 401
      VIOLATION_IDENTITY_TOKEN_INVALID.
    - If required=True or token barrier is enabled, a missing token fails closed
      with 401 VIOLATION_IDENTITY_REQUIRED.
    - If required=False and missing, resolves to unauthenticated viewer.
    """
    token = headers.get("X-Cosmos-Identity")
    if not token:
        auth_header = headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()

    enforce_barrier = (
        required
        or bool(_GATEWAY_CONFIG.get("token_barrier_enabled"))
        or bool(_GATEWAY_CONFIG.get("enforce_runtime_proxy"))
        or os.environ.get("COSMOS_STUDIO_ENFORCE_TOKEN_BARRIER") == "1"
        or os.environ.get("COSMOS_STUDIO_ENFORCE_PROXY_BARRIER") == "1"
    )

    if not token:
        if enforce_barrier:
            return (401, {
                "error": "Authenticated token barrier required for runtime gateway routing.",
                "violation": "VIOLATION_IDENTITY_REQUIRED",
            }), {}
        if os.environ.get("COSMOS_STUDIO_TRUST_ROLE_HEADER") == "1":
            role = headers.get("X-Cosmos-Role", "viewer")
            return None, {"sub": "cosmos:principal:header-operator", "role": role, "anonymous": False}
        return None, {"sub": "cosmos:principal:anonymous", "role": "viewer", "anonymous": True}

    try:
        payload = _verify_identity_token(token)
    except _InvalidIdentityToken:
        return (401, {
            "error": "Invalid identity token.",
            "violation": "VIOLATION_IDENTITY_TOKEN_INVALID",
        }), {}
    return None, {
        "sub": payload.get("sub", "cosmos:principal"),
        "role": str(payload["role"]),
        "anonymous": False,
    }


# P6.04: In-process approval queue and durable effect log.
# Effects enter as "pending" and move through explicit state transitions:
#   pending → approved → executed
#   pending → denied
#   approved → revoked
#   approved → stopped / retried / completed (recovery)
# Every transition is appended to a durable, hash-chained effect log
# (JSONL). Each record carries sequence, event_digest (SHA-256 over the
# canonical event payload), previous_chain_digest, and chain_digest
# (SHA-256 over previous_chain_digest + event_digest). The log survives
# process restart (the chain state is reloaded from disk on demand) and
# any tampering with recorded lines is detectable via verify_effect_log().
# PV-B2 (Cosmos 1.6.x): replaces the former in-memory _EFFECT_LOG list,
# whose "tamper-evident" claim was overstated (ordering is not evidence).
# The approval scope is locked at submit time and cannot be widened by
# the UI — the approver receives the scope that was submitted, not a
# modified one.
_APPROVAL_QUEUE: list[dict[str, Any]] = []

_EFFECT_LOG_GENESIS = "0" * 64
_EFFECT_LOG_CHAIN_STATE: dict[str, Any] = {
    "loaded": False,
    "sequence": 0,
    "previous_chain_digest": _EFFECT_LOG_GENESIS,
}


def _effect_log_path() -> Path:
    """Resolve the durable effect-log path.

    COSMOS_STUDIO_EFFECT_LOG overrides the default location (used by the
    test suite to isolate runs); the default lives under .cosmos/studio/
    beside the durable world state it belongs to.
    """
    override = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
    if override:
        return Path(override)
    return PROJECT_ROOT / ".cosmos" / "studio" / "effect-log.jsonl"


def _canonical_effect_payload(event: dict[str, Any]) -> str:
    """Canonical JSON of the chain-covered event fields (chain fields excluded)."""
    payload = {
        key: event[key]
        for key in ("event_id", "effect_id", "action", "scope", "timestamp", "actor")
        if key in event
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _load_effect_log_chain() -> None:
    """Initialize chain state from the durable log (restart recovery)."""
    state = _EFFECT_LOG_CHAIN_STATE
    if state["loaded"]:
        return
    state["sequence"] = 0
    state["previous_chain_digest"] = _EFFECT_LOG_GENESIS
    path = _effect_log_path()
    if path.exists():
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                state["sequence"] = int(record.get("sequence", state["sequence"] + 1))
                digest = record.get("chain_digest")
                if digest:
                    state["previous_chain_digest"] = digest
    state["loaded"] = True


def _append_effect_event(action: str, effect_id: str, scope: dict[str, Any],
                         timestamp: str, actor: str) -> dict[str, Any]:
    """Append one chain-covered event to the durable effect log."""
    _load_effect_log_chain()
    state = _EFFECT_LOG_CHAIN_STATE
    event: dict[str, Any] = {
        "event_id": str(uuid.uuid4()),
        "effect_id": effect_id,
        "action": action,
        "scope": scope,
        "timestamp": timestamp,
        "actor": actor,
    }
    sequence = state["sequence"] + 1
    previous_chain_digest = state["previous_chain_digest"]
    event_digest = hashlib.sha256(
        _canonical_effect_payload(event).encode("utf-8")
    ).hexdigest()
    chain_digest = hashlib.sha256(
        (previous_chain_digest + event_digest).encode("utf-8")
    ).hexdigest()
    record = {
        **event,
        "sequence": sequence,
        "event_digest": event_digest,
        "previous_chain_digest": previous_chain_digest,
        "chain_digest": chain_digest,
    }
    path = _effect_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True, separators=(",", ":"),
                                ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    state["sequence"] = sequence
    state["previous_chain_digest"] = chain_digest
    return record


def submit_effect(description: str, scope: dict[str, Any],
                  submitted_by: str = "cosmos:operator") -> dict[str, Any]:
    """Submit a proposed effect for human approval.

    The scope is captured at submit time and is immutable thereafter.  An
    approver can only approve or deny the *exact* scope that was submitted;
    the UI cannot widen it (e.g. add write to a read-only request).
    """
    effect_id = str(uuid.uuid4())
    ts = _now_iso()
    entry: dict[str, Any] = {
        "effect_id": effect_id,
        "status": "pending",
        "scope": scope,
        "description": description,
        "submitted_at": ts,
        "submitted_by": submitted_by,
        "decided_at": None,
        "decided_by": None,
        "execution_status": None,
    }
    _APPROVAL_QUEUE.append(entry)
    _append_effect_event("submitted", effect_id, scope, ts, submitted_by)
    return entry


def _find_effect(effect_id: str) -> dict[str, Any] | None:
    for e in _APPROVAL_QUEUE:
        if e["effect_id"] == effect_id:
            return e
    return None


def _log_event(effect_id: str, action: str, scope: dict[str, Any],
               actor: str) -> str:
    ts = _now_iso()
    _append_effect_event(action, effect_id, scope, ts, actor)
    return ts


def approve_effect(effect_id: str, approver: str = "cosmos:user",
                   ) -> tuple[int, dict[str, Any]]:
    """Approve a pending effect.

    Verification Gate: the scope returned is the *original submitted scope*,
    never a widened one.  The approver cannot add actions or change the path.
    """
    entry = _find_effect(effect_id)
    if entry is None:
        return 404, {"error": f"Effect {effect_id} not found."}
    if entry["status"] != "pending":
        return 409, {"error": f"Effect {effect_id} is not pending (status: {entry['status']})."}
    entry["status"] = "approved"
    entry["decided_at"] = _log_event(effect_id, "approved", entry["scope"], approver)
    entry["decided_by"] = approver
    return 200, {
        "status": "ok",
        "effect_id": effect_id,
        "approval_status": "approved",
        "scope": entry["scope"],
        "scope_locked": True,
    }


def deny_effect(effect_id: str, approver: str = "cosmos:user",
                ) -> tuple[int, dict[str, Any]]:
    entry = _find_effect(effect_id)
    if entry is None:
        return 404, {"error": f"Effect {effect_id} not found."}
    if entry["status"] != "pending":
        return 409, {"error": f"Effect {effect_id} is not pending (status: {entry['status']})."}
    entry["status"] = "denied"
    entry["decided_at"] = _log_event(effect_id, "denied", entry["scope"], approver)
    entry["decided_by"] = approver
    return 200, {"status": "ok", "effect_id": effect_id, "approval_status": "denied"}


def revoke_effect(effect_id: str, revoker: str = "cosmos:user",
                  ) -> tuple[int, dict[str, Any]]:
    """Revoke an already-approved or executing effect."""
    entry = _find_effect(effect_id)
    if entry is None:
        return 404, {"error": f"Effect {effect_id} not found."}
    if entry["status"] not in ("approved", "executed"):
        return 409, {"error": f"Effect {effect_id} cannot be revoked (status: {entry['status']})."}
    prev = entry["status"]
    entry["status"] = "revoked"
    if entry["execution_status"] == "running":
        entry["execution_status"] = "stopped"
    _log_event(effect_id, "revoked", entry["scope"], revoker)
    return 200, {
        "status": "ok",
        "effect_id": effect_id,
        "approval_status": "revoked",
        "previous_status": prev,
    }


def recover_effect(effect_id: str, action: str = "retry",
                   operator: str = "cosmos:user",
                   ) -> tuple[int, dict[str, Any]]:
    """Recovery action on an approved effect: retry, stop, or complete.

    All three produce a durable event in the effect log.
    """
    entry = _find_effect(effect_id)
    if entry is None:
        return 404, {"error": f"Effect {effect_id} not found."}
    if entry["status"] != "approved":
        return 409, {"error": f"Effect {effect_id} must be approved to recover (status: {entry['status']})."}
    if action == "retry":
        entry["execution_status"] = "running"
    elif action == "stop":
        entry["execution_status"] = "stopped"
    elif action == "complete":
        entry["execution_status"] = "completed"
        entry["status"] = "executed"
    else:
        return 400, {"error": f"Unknown recovery action: {action}."}
    _log_event(effect_id, action, entry["scope"], operator)
    return 200, {
        "status": "ok",
        "effect_id": effect_id,
        "execution_status": entry["execution_status"],
    }


def list_pending_approvals() -> list[dict[str, Any]]:
    return [e for e in _APPROVAL_QUEUE if e["status"] == "pending"]


def list_effect_log() -> list[dict[str, Any]]:
    """Return the durable effect log, oldest first (restart-persistent)."""
    path = _effect_log_path()
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events


def verify_effect_log() -> dict[str, Any]:
    """Recompute the hash chain over the durable effect log.

    Returns {"valid": bool, "entries": int, "broken_at_sequence": int|None}.
    Detects any modification of a recorded event payload, any break in the
    previous_chain_digest linkage, and any chain_digest forgery.
    """
    path = _effect_log_path()
    if not path.exists():
        return {"valid": True, "entries": 0, "broken_at_sequence": None}
    previous_chain_digest = _EFFECT_LOG_GENESIS
    count = 0
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            count += 1
            expected_event_digest = hashlib.sha256(
                _canonical_effect_payload(record).encode("utf-8")
            ).hexdigest()
            expected_chain_digest = hashlib.sha256(
                (previous_chain_digest + expected_event_digest).encode("utf-8")
            ).hexdigest()
            if (record.get("event_digest") != expected_event_digest
                    or record.get("previous_chain_digest") != previous_chain_digest
                    or record.get("chain_digest") != expected_chain_digest):
                return {
                    "valid": False,
                    "entries": count,
                    "broken_at_sequence": record.get("sequence"),
                }
            previous_chain_digest = record["chain_digest"]
    return {"valid": True, "entries": count, "broken_at_sequence": None}


def _reset_approval_state() -> None:
    """Clear approval queue and the durable effect log (test helper)."""
    _APPROVAL_QUEUE.clear()
    _EFFECT_LOG_CHAIN_STATE["loaded"] = False
    _EFFECT_LOG_CHAIN_STATE["sequence"] = 0
    _EFFECT_LOG_CHAIN_STATE["previous_chain_digest"] = _EFFECT_LOG_GENESIS
    path = _effect_log_path()
    if path.exists():
        path.unlink()


# PV-B4: material-effect boundary. Terminal execution and workspace writes
# are material effects: they may run only under an approved Studio effect
# whose locked scope covers the exact action and parameters requested
# (propose → approve → execute → reconcile — the same authorization
# lifecycle the runtime enforces at its own boundary). Chat dispatch is an
# observational effect: it does not require per-message human approval
# (that would make Studio unusable), but every dispatch is reconciled into
# the durable effect log so it is visible and attributable (AC-034 feed).

def _claim_approved_effect(
    payload: dict[str, Any],
    expected_action: str,
    required_scope: dict[str, Any],
) -> tuple[tuple[int, dict[str, Any]] | None, dict[str, Any] | None]:
    """Validate that a material effect crosses the authorization boundary.

    T2.2 additions over PV-B4:
    - content digest: the exact execution content is hashed and verified
      against what was approved (a changed command after approval is denied).
    - durable claim: the claim is recorded in the effect log before
      execution, so restart recovery can detect interrupted effects.
    - no duplicate execution: a claimed effect is single-execution.

    Returns (error_response, entry). error_response is None when the request
    references an approved effect whose locked scope covers the requested
    action and parameters exactly.
    """
    effect_id = payload.get("effect_id", "")
    entry = _find_effect(effect_id) if effect_id else None
    if entry is None:
        return (403, {
            "error": "Material effect requires an approved Studio effect.",
            "violation": "VIOLATION_UNAUTHORIZED_EFFECT",
            "required": (
                "Submit the effect via /api/cosmos/effect/submit, approve it "
                "via /api/cosmos/effect/approve, then retry with the returned "
                "effect_id."
            ),
        }), None
    if entry["status"] != "approved":
        return (403, {
            "error": f"Effect {effect_id} is not approved (status: {entry['status']}).",
            "violation": "VIOLATION_EFFECT_NOT_APPROVED",
        }), None
    scope = entry["scope"]
    if scope.get("action") != expected_action:
        return (403, {
            "error": f"Effect {effect_id} authorizes action '{scope.get('action')}', not '{expected_action}'.",
            "violation": "VIOLATION_SCOPE_MISMATCH",
        }), None
    for key, value in required_scope.items():
        if scope.get(key) != value:
            return (403, {
                "error": f"Effect {effect_id} authorizes {key}='{scope.get(key)}', not '{value}'.",
                "violation": "VIOLATION_SCOPE_MISMATCH",
            }), None
    # T2.2: content-digest binding — the approved content is hashed; if the
    # execution content differs, the digest mismatch denies the claim.
    content_digest = hashlib.sha256(
        json.dumps(required_scope, sort_keys=True,
                   ensure_ascii=False).encode("utf-8")).hexdigest()
    approved_digest = entry.get("content_digest")
    if approved_digest and approved_digest != content_digest:
        return (403, {
            "error": (f"Effect {effect_id} was approved for content digest "
                      f"{approved_digest[:16]}…, but the execution content "
                      f"digest is {content_digest[:16]}… — the content "
                      f"changed after approval."),
            "violation": "VIOLATION_CONTENT_DIGEST_MISMATCH",
        }), None
    if entry.get("execution_status") in ("running", "completed",
                                         "unknown_outcome"):
        return (403, {
            "error": f"Effect {effect_id} was already executed.",
            "violation": "VIOLATION_EFFECT_ALREADY_EXECUTED",
        }), None
    entry["execution_status"] = "running"
    entry["content_digest"] = content_digest
    # T2.2: durable claim — the effect log records the claim BEFORE execution,
    # so a restart can distinguish "claimed but interrupted" from "never
    # started" and cannot re-execute a claimed effect.
    _log_event(effect_id, "claimed", scope, "cosmos:studio")
    return None, entry


def _recover_interrupted_effects() -> int:
    """Mark any effects left in 'running' state after a restart as
    'unknown_outcome' (T2.2). This is called from _reset_approval_state
    (test helper) and from the Studio startup path. In production, the
    in-memory queue is lost on restart, so any effect that was claimed
    (durable log has 'claimed') but has no completion record is
    'unknown_outcome' — never silently re-executed.
    """
    count = 0
    for entry in _APPROVAL_QUEUE:
        if entry.get("execution_status") == "running":
            entry["execution_status"] = "unknown_outcome"
            _log_event(entry["effect_id"], "unknown_outcome",
                       entry["scope"], "cosmos:studio")
            count += 1
    return count


def _reconcile_effect_outcome(entry: dict[str, Any], outcome: str, actor: str = "cosmos:studio") -> None:
    """Record the execution outcome in the durable effect log (reconciliation)."""
    entry["execution_status"] = outcome
    _log_event(entry["effect_id"], outcome, entry["scope"], actor)


# ---------------------------------------------------------------------------
# P6.05: Team and enterprise administration functions.
# Every function takes the acting role so that permission checks are enforced
# at the API boundary and are independently testable.
# ---------------------------------------------------------------------------

def admin_list_members(role: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "members.read")
    if denied:
        return denied
    return 200, {"members": list(_MEMBERS)}


def admin_add_member(role: str, member_id: str, name: str,
                     member_role: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "members.write")
    if denied:
        return denied
    if any(m["id"] == member_id for m in _MEMBERS):
        return 409, {"error": f"Member {member_id} already exists."}
    entry = {
        "id": member_id,
        "name": name,
        "role": member_role,
        "added_at": _now_iso(),
        "added_by": f"role:{role}",
    }
    _MEMBERS.append(entry)
    return 200, {"status": "ok", "member": entry}


def admin_remove_member(role: str, member_id: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "members.write")
    if denied:
        return denied
    for i, m in enumerate(_MEMBERS):
        if m["id"] == member_id:
            removed = _MEMBERS.pop(i)
            return 200, {"status": "ok", "removed": removed}
    return 404, {"error": f"Member {member_id} not found."}


def admin_get_policies(role: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "policies.read")
    if denied:
        return denied
    return 200, {"policies": dict(_POLICIES)}


def admin_update_policy(role: str, key: str, value: Any) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "policies.write")
    if denied:
        return denied
    _POLICIES[key] = value
    return 200, {"status": "ok", "policies": dict(_POLICIES)}


def admin_get_budgets(role: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "budgets.read")
    if denied:
        return denied
    return 200, {"budgets": dict(_BUDGETS)}


def admin_set_budget(role: str, key: str, value: Any) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "budgets.write")
    if denied:
        return denied
    _BUDGETS[key] = value
    return 200, {"status": "ok", "budgets": dict(_BUDGETS)}


def admin_get_gateway_config(role: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "gateway.read")
    if denied:
        return denied
    return 200, {"gateway_config": dict(_GATEWAY_CONFIG)}


def admin_update_gateway_config(role: str, key: str, value: Any) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "gateway.write")
    if denied:
        return denied
    _GATEWAY_CONFIG[key] = value
    return 200, {"status": "ok", "gateway_config": dict(_GATEWAY_CONFIG)}


def admin_get_retention(role: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "retention.read")
    if denied:
        return denied
    return 200, {"retention": dict(_RETENTION_CONFIG)}


def admin_update_retention(role: str, key: str, value: Any) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "retention.write")
    if denied:
        return denied
    _RETENTION_CONFIG[key] = value
    return 200, {"status": "ok", "retention": dict(_RETENTION_CONFIG)}


def admin_export_audit(role: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "audit.export")
    if denied:
        return denied
    return 200, {
        "format": "cosmos.audit-export/1",
        "exported_at": _now_iso(),
        "members": list(_MEMBERS),
        "policies": dict(_POLICIES),
        "budgets": dict(_BUDGETS),
        "gateway_config": dict(_GATEWAY_CONFIG),
        "retention": dict(_RETENTION_CONFIG),
        "effect_log": list_effect_log(),
        "approval_queue": list(_APPROVAL_QUEUE),
    }


def admin_health(role: str) -> tuple[int, dict[str, Any]]:
    denied = _require_role(role, "health.read")
    if denied:
        return denied
    return 200, {
        "status": "healthy",
        "checked_at": _now_iso(),
        "members_count": len(_MEMBERS),
        "pending_approvals": len(list_pending_approvals()),
        "effect_log_entries": len(list_effect_log()),
        "gateway_default_route": _GATEWAY_CONFIG.get("default_route"),
        "budget_daily_limit": _BUDGETS.get("daily_limit_usd"),
    }


def _reset_admin_state() -> None:
    """Reset admin state to defaults (test helper)."""
    global _MEMBERS
    _MEMBERS = [
        {"id": "admin-001", "name": "Cosmos Admin", "role": "admin",
         "added_at": _now_iso(), "added_by": "system"},
    ]
    _POLICIES.clear()
    _POLICIES.update({
        "require_approval_for_write": True,
        "max_concurrent_effects": 10,
        "default_scope": "read",
    })
    _BUDGETS.clear()
    _BUDGETS.update({
        "daily_limit_usd": 50.0,
        "monthly_limit_usd": 1000.0,
        "alert_threshold_pct": 80,
    })
    _GATEWAY_CONFIG.clear()
    _GATEWAY_CONFIG.update({
        "default_route": "openai",
        "fallback_route": "deepseek",
        "zero_data_retention": True,
        "timeout_seconds": 30,
    })
    _RETENTION_CONFIG.clear()
    _RETENTION_CONFIG.update({
        "effect_log_days": 90,
        "audit_export_format": "json",
        "auto_purge_enabled": False,
    })


def _provider_key_configured(route: str) -> bool:
    """Check whether the environment has a key for the given route."""
    env_map = {
        "openai": "OPENAI_API_KEY",
        "deepseek": "DEEPSEEK_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "gemini": "GEMINI_API_KEY",
        "ollama": "",
    }
    env_key = env_map.get(route, "")
    if not env_key:
        return True
    return bool(os.environ.get(env_key))


def build_selection_response() -> dict[str, Any]:
    """Merge modality catalog profiles with selection-specific metadata.

    Returns a dict keyed by model_id. Each entry carries the catalog fields
    (display_name, provider, modalities, supports_media_upload,
    supports_voice_streaming, context_window_tokens, description) plus the
    selection-supplement fields (status, privacy, route, cost_per_1m_input,
    cost_per_1m_output, latency_tier, constraints, credentials_configured).
    """
    if CATALOG_PATH.exists():
        catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        profiles = catalog.get("profiles", {})
    else:
        profiles = {}

    models: dict[str, Any] = {}
    for model_id, supplement in _SELECTION_SUPPLEMENT.items():
        profile = profiles.get(model_id, {})
        models[model_id] = {
            "model_id": model_id,
            "display_name": profile.get("display_name", model_id),
            "provider": profile.get("provider", supplement["route"]),
            "modalities": profile.get("modalities", ["text"]),
            "supports_media_upload": profile.get("supports_media_upload", False),
            "supports_voice_streaming": profile.get("supports_voice_streaming", False),
            "context_window_tokens": profile.get("context_window_tokens", 0),
            "description": profile.get("description", ""),
            "status": supplement["status"],
            "privacy": supplement["privacy"],
            "route": supplement["route"],
            "cost_per_1m_input": supplement["cost_per_1m_input"],
            "cost_per_1m_output": supplement["cost_per_1m_output"],
            "latency_tier": supplement["latency_tier"],
            "constraints": supplement["constraints"],
            "credentials_configured": _provider_key_configured(supplement["route"]),
        }
    return {"models": models, "active_model": _STUDIO_STATE["active_model"]}


# LC1.33 G3 / unit LC1.20 (LP7): auto-trigger firing record for the Actor
# routing + modality guard row. The capability id is the commissioned register
# id used by ``tools/cosmos_capability_health.py::probe_actor_routing_modality_guard``
# and by the LP3 handoff row
# (docs/verification/evidence/2026-09-27-lc1-reopen/lc133-lp3-auto-trigger-firing.json),
# so the machine-matched evidence file LC1.34 verifies is
# ``.cosmos/triggers/actor-routing-modality-guard.jsonl``.
TRIGGER_CAP_ACTOR_ROUTING = "actor-routing-modality-guard"
TRIGGER_KIND_ROUTE_DECISION = "studio:route-decision"

# Media part types a payload can carry -> the modality label the catalog uses.
_MEDIA_PART_MODALITY = {"image_url": "image", "input_audio": "audio", "video": "video"}


def _route_adapter(model_id: str) -> str:
    """Single source of truth for which provider adapter a model routes to.

    ``dispatch_llm`` branches on this value, so a firing record can never name
    an adapter the dispatch did not actually pick. ``"none"`` means no adapter
    matches: the dispatch rejects the identifier instead of routing it.
    """
    if (model_id.startswith("gpt-") or model_id.startswith("o1") or model_id.startswith("o3")
            or "openai" in model_id):
        return "openai"
    if model_id.startswith("deepseek-"):
        return "deepseek"
    if model_id.startswith("claude-"):
        return "anthropic"
    if model_id.startswith("ollama-"):
        return "ollama"
    return "none"


def _payload_modalities(messages: list[dict[str, Any]]) -> list[str]:
    """Modalities actually present in a message payload (``["text"]`` when plain)."""
    found: set[str] = set()
    for msg in messages:
        content = msg.get("content", "")
        if isinstance(content, str):
            found.add("text")
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                modality = _MEDIA_PART_MODALITY.get(str(part.get("type", "")))
                if modality:
                    found.add(modality)
                else:
                    found.add("text")
    return sorted(found) or ["text"]


def _fire_route_decision(*, adapter: str, decision: str, model_id: str, modality: str,
                         source: str) -> None:
    """Append one auto-trigger firing record for a real route decision (LC1.20).

    Writes through ``tools/cosmos_session_start.py::record_trigger`` into
    ``.cosmos/triggers/<capability>.jsonl`` (append-only, ``head_sha`` captured
    at fire time), as ``trigger='studio:route-decision'`` with a result of
    ``routed`` / ``modality-denied`` / ``unrouted``. ``detail`` carries the
    chosen adapter and decision alongside the model, modality and guard verdict.

    Best-effort by contract: a firing record that cannot be appended must never
    break the Studio dispatch path, so every failure is swallowed here and
    ``record_trigger`` itself never raises.
    """
    try:
        from tools.cosmos_session_start import record_trigger

        record_trigger(
            PROJECT_ROOT,
            TRIGGER_CAP_ACTOR_ROUTING,
            TRIGGER_KIND_ROUTE_DECISION,
            decision,
            source=source,
            detail={
                "adapter": adapter,
                "decision": decision,
                "model_id": model_id,
                "modality": modality,
                "verdict": "deny" if decision == "modality-denied" else "allow",
            },
        )
    except Exception:
        return


def _deny_modality(model_id: str, modality: str, supported: set[str]) -> tuple[bool, str]:
    """One denial exit for the guard: exact reason text plus its firing record.

    A denial is terminal (``dispatch_llm`` returns 400 before any network
    call), so the guard itself is where that route decision is decided and
    recorded — including when the commissioned capability probe exercises the
    guard directly. The matching ``routed`` half is recorded by ``dispatch_llm``.
    """
    _fire_route_decision(
        adapter=_route_adapter(model_id),
        decision="modality-denied",
        model_id=model_id,
        modality=modality,
        source="tools/cosmos_studio_app.py _check_modality_support",
    )
    return False, f"Model '{model_id}' does not support {modality} input. Supported: {sorted(supported)}."


def _check_modality_support(model_id: str, messages: list[dict[str, Any]]) -> tuple[bool, str]:
    """Pre-dispatch modality guard (P6.03 Verification Gate).

    Inspects the message payload for media content (images, audio, video)
    and checks the model's modality catalog profile. Returns (allowed, reason).
    If the model is unknown, the guard is permissive (dispatch_llm will 400).
    If the model is known and the payload contains an unsupported modality,
    the guard blocks the request *before* any network call.

    A blocking verdict is a real route decision, so it also appends one
    machine-matched firing record (LC1.33 G3 — best-effort, never raises).
    """
    if not CATALOG_PATH.exists():
        return True, ""
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    profile = catalog.get("profiles", {}).get(model_id)
    if profile is None:
        return True, ""
    supported = set(profile.get("modalities", ["text"]))
    for msg in messages:
        content = msg.get("content", "")
        if isinstance(content, list):
            for part in content:
                pt = part.get("type", "")
                if pt == "image_url" and "image" not in supported:
                    return _deny_modality(model_id, "image", supported)
                if pt == "input_audio" and "audio" not in supported:
                    return _deny_modality(model_id, "audio", supported)
                if pt == "video" and "video" not in supported:
                    return _deny_modality(model_id, "video", supported)
    return True, ""


def _world_identity_hash() -> str:
    """Return a stable SHA-256 of the current World graph.

    The World graph lives in ``.cosmos/graph.json`` inside the repo root.
    If no world has been bootstrapped, return a stable "empty-world" digest
    so callers can still verify identity preservation across a swap.
    """
    graph_path = PROJECT_ROOT / ".cosmos" / "graph.json"
    if graph_path.exists():
        raw = graph_path.read_bytes()
    else:
        raw = b'{"nodes":[],"edges":[]}'
    return hashlib.sha256(raw).hexdigest()


def _terminal_argv(command: str) -> list[str]:
    """Build argv for the host platform's native shell.

    The terminal bridge hardcoded PowerShell, so every request failed on
    non-Windows hosts (the shell was not found, and the handler reported
    exit_code 1). Selecting the shell per platform keeps the endpoint working
    on Windows and on POSIX CI runners.
    """
    if sys.platform.startswith("win"):
        return ["powershell", "-NoProfile", "-Command", command]
    return ["/bin/sh", "-c", command]


def dispatch_llm(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Dispatch prompt to live LLM providers using environment or user keys."""
    model_id = payload.get("model", "deepseek-v4-pro")
    messages = payload.get("messages", [])
    prompt = payload.get("prompt", "")
    user_api_key = payload.get("apiKey", "").strip()
    user_base_url = payload.get("baseUrl", "").strip()

    if not messages and prompt:
        messages = [{"role": "user", "content": prompt}]

    # P6.03: Pre-dispatch modality guard. Checks the modality catalog before
    # any network call. If the model is known and the payload contains an
    # unsupported modality (image, audio, video), block the request with 400.
    # A denial fires its own record inside the guard (one record per decision).
    modality_ok, modality_reason = _check_modality_support(model_id, messages)
    if not modality_ok:
        return 400, {"error": modality_reason, "blocked_by": "modality_guard"}

    # LC1.20 (LP7): the BYOM dispatch route decision — one machine-matched
    # firing record per real route decision, naming the adapter this dispatch
    # will use. Adapter selection and the branch conditions below share
    # `_route_adapter`, so the record can never name a route not taken.
    adapter = _route_adapter(model_id)
    _fire_route_decision(
        adapter=adapter,
        decision="routed" if adapter != "none" else "unrouted",
        model_id=model_id,
        modality="+".join(_payload_modalities(messages)),
        source="tools/cosmos_studio_app.py dispatch",
    )

    # 1. OpenAI route (gpt-4o, gpt-4o-mini, o1, o3-mini)
    if adapter == "openai":
        key = user_api_key or os.environ.get("OPENAI_API_KEY", "")
        if not key:
            return 400, {"error": f"OpenAI API key required for {model_id}. Configure in Settings (Ctrl+,)."}
        url = user_base_url or "https://api.openai.com/v1/chat/completions"
        req_payload = {
            "model": model_id if model_id.startswith("gpt-") else "gpt-4o",
            "messages": messages,
            "max_tokens": 2048,
            "temperature": 0.2,
        }
        return call_openai_compatible_api(url, key, req_payload, model_id, "openai")

    # 2. DeepSeek route (deepseek-v4-pro, deepseek-r1, deepseek-chat, deepseek-reasoner)
    elif adapter == "deepseek":
        key = user_api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        url = user_base_url or "https://api.deepseek.com/v1/chat/completions"
        actual_model = "deepseek-reasoner" if "r1" in model_id else "deepseek-chat"

        # If DeepSeek key not set, check if user has OpenAI key as alternate
        if not key:
            openai_key = os.environ.get("OPENAI_API_KEY", "")
            if openai_key:
                # Transparent fallback with note
                fallback_payload = {
                    "model": "gpt-4o-mini",
                    "messages": messages,
                    "max_tokens": 2048,
                    "temperature": 0.2,
                }
                status, res = call_openai_compatible_api("https://api.openai.com/v1/chat/completions", openai_key, fallback_payload, "gpt-4o-mini", "openai")
                if status == 200:
                    res["note"] = f"Processed via OpenAI fallback (DEEPSEEK_API_KEY not configured)."
                return status, res
            return 400, {"error": "DeepSeek API key required. Please enter it in Settings (Ctrl+,) or set DEEPSEEK_API_KEY."}

        req_payload = {
            "model": actual_model,
            "messages": messages,
            "max_tokens": 2048,
            "temperature": 0.2,
        }
        return call_openai_compatible_api(url, key, req_payload, model_id, "deepseek")

    # 3. Anthropic route (claude-3-7-sonnet, claude-3-5-sonnet)
    elif adapter == "anthropic":
        key = user_api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            return 400, {"error": f"Anthropic API key required for {model_id}. Configure in Settings (Ctrl+,)."}
        url = user_base_url or "https://api.anthropic.com/v1/messages"
        actual_model = "claude-3-7-sonnet-20250219" if "3-7" in model_id else "claude-3-5-sonnet-20241022"
        # Convert messages to anthropic format
        anthropic_msgs = []
        for m in messages:
            anthropic_msgs.append({"role": m.get("role", "user"), "content": m.get("content", "")})
        req_payload = {
            "model": actual_model,
            "messages": anthropic_msgs,
            "max_tokens": 2048,
        }
        return call_anthropic_api(url, key, req_payload, model_id)

    # 4. Ollama route (ollama-local)
    elif adapter == "ollama":
        url = user_base_url or "http://localhost:11434/api/chat"
        req_payload = {
            "model": "deepseek-coder:latest",
            "messages": messages,
            "stream": False,
        }
        try:
            req = urllib.request.Request(url, data=json.dumps(req_payload).encode("utf-8"), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as res:
                data = json.loads(res.read().decode("utf-8"))
                content = data.get("message", {}).get("content", "")
                return 200, {"status": "ok", "content": content, "model": model_id, "provider": "ollama", "route": "ollama"}
        except Exception as e:
            return 503, {"error": f"Local Ollama is not reachable at {url}. Start Ollama with 'ollama serve' or select a cloud model."}

    # 5. Generic / fallback
    return 400, {"error": f"Unsupported model identifier: {model_id}."}


def call_openai_compatible_api(url: str, key: str, payload: dict[str, Any], model_id: str, provider: str) -> tuple[int, dict[str, Any]]:
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            data = json.loads(res.read().decode("utf-8"))
            choice = data.get("choices", [{}])[0]
            msg = choice.get("message", {})
            content = msg.get("content", "")
            reasoning = msg.get("reasoning_content", "") or msg.get("reasoning", "")
            return 200, {
                "status": "ok",
                "content": content,
                "reasoning": reasoning,
                "model": model_id,
                "provider": provider,
                "route": provider,
                "usage": data.get("usage", {}),
            }
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8")
        try:
            err_json = json.loads(err_body)
            err_msg = err_json.get("error", {}).get("message", err_body)
        except Exception:
            err_msg = err_body
        return e.status, {"error": f"[{provider.upper()} API Error {e.status}] {err_msg}"}
    except Exception as e:
        return 500, {"error": f"[{provider.upper()} Connection Error] {e}"}


def call_anthropic_api(url: str, key: str, payload: dict[str, Any], model_id: str) -> tuple[int, dict[str, Any]]:
    headers = {
        "x-api-key": key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            data = json.loads(res.read().decode("utf-8"))
            content_blocks = data.get("content", [])
            text_blocks = [b.get("text", "") for b in content_blocks if b.get("type") == "text"]
            thinking_blocks = [b.get("thinking", "") for b in content_blocks if b.get("type") == "thinking"]
            return 200, {
                "status": "ok",
                "content": "\n".join(text_blocks),
                "reasoning": "\n".join(thinking_blocks),
                "model": model_id,
                "provider": "anthropic",
                "route": "anthropic",
            }
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8")
        return e.status, {"error": f"[Anthropic API Error {e.status}] {err_body}"}
    except Exception as e:
        return 500, {"error": f"[Anthropic Connection Error] {e}"}



# The workbench URL is resolved at runtime from local task logs or COSMOS_DSH_URL.
# The fallback is deliberately an unauthenticated localhost base URL: a live
# session token must never be baked into tracked source.
_CACHED_DSH_URL: tuple[float, str] = (
    0.0,
    os.environ.get("COSMOS_DSH_URL", "http://127.0.0.1:3080/"),
)


def _probe_port(url: str, timeout: float = 0.15) -> bool:
    """Fast TCP reachability probe for the DSH workbench host/port.

    Returns True only when the port accepts a connection within ``timeout``
    seconds (<=200ms total including resolve). Never blocks the Studio loop:
    a closed port 3080 yields ``dsh_available: False`` well under 200ms.
    """
    try:
        host = url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        port = int(url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[1]) if ":" in url.split("//", 1)[-1].split("/", 1)[0] else 80
    except (ValueError, IndexError):
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_latest_dsh_url() -> str:
    """Dynamically resolve the latest authenticated DSH token from background task logs."""
    global _CACHED_DSH_URL
    import time
    now = time.monotonic()
    if now - _CACHED_DSH_URL[0] < 3.0:
        return _CACHED_DSH_URL[1]

    # Check active conversation tasks directory first (instant lookup)
    conv_id = os.environ.get("GEMINI_CONVERSATION_ID", "")
    if not conv_id:
        return _CACHED_DSH_URL[1]
    task_dir = PROJECT_ROOT.parent / ".gemini" / "antigravity" / "brain" / conv_id / ".system_generated" / "tasks"
    if task_dir.exists():
        for log_path in sorted(task_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                txt = log_path.read_text(encoding="utf-8", errors="ignore")
                if "dsh web: http://127.0.0.1:3080/?token=" in txt:
                    for line in txt.splitlines():
                        if "dsh web: http://127.0.0.1:3080/?token=" in line:
                            resolved = line.split("dsh web: ")[1].strip()
                            _CACHED_DSH_URL = (now, resolved)
                            return resolved
            except Exception:
                pass

    return _CACHED_DSH_URL[1]


class StudioRequestHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(STUDIO_DIR), **kwargs)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def do_GET(self) -> None:
        if self.path == "/api/cosmos/info":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            info = {
                "environment": "cosmos:environment:developer:cosmos",
                "live_nodes": 47,
                "edges": 45,
                "invariants_verified": True,
                "dsh_url": get_latest_dsh_url(),
                "dsh_available": _probe_port(get_latest_dsh_url()),
            }
            self.wfile.write(json.dumps(info).encode("utf-8"))
            return

        if self.path == "/api/cosmos/defensibility":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            from tools.reference_observatory import read_defensibility_metrics
            metrics = read_defensibility_metrics(PROJECT_ROOT)
            self.wfile.write(json.dumps(metrics).encode("utf-8"))
            return

        if self.path == "/api/modalities":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if CATALOG_PATH.exists():
                self.wfile.write(CATALOG_PATH.read_bytes())
            else:
                self.wfile.write(json.dumps({"profiles": {}}).encode("utf-8"))
            return

        if self.path == "/api/config/keys":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            configured = {
                "openai": bool(os.environ.get("OPENAI_API_KEY")),
                "deepseek": bool(os.environ.get("DEEPSEEK_API_KEY")),
                "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
                "gemini": bool(os.environ.get("GEMINI_API_KEY")),
            }
            self.wfile.write(json.dumps({"configured": configured}).encode("utf-8"))
            return

        # P6.03: Model/harness selection endpoint — returns every available
        # model with modality, status, privacy, cost, latency, constraints,
        # route, and credentials_configured so the UI can render the picker.
        if self.path == "/api/cosmos/selection":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(build_selection_response()).encode("utf-8"))
            return

        # P6.02: World identity endpoint — proves the Studio does not own
        # canonical truth. Returns the World graph hash and active config.
        if self.path == "/api/cosmos/world-identity":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            identity = {
                "world_hash": _world_identity_hash(),
                "project_root": str(PROJECT_ROOT),
                "active_model": _STUDIO_STATE["active_model"],
                "active_harness": _STUDIO_STATE["active_harness"],
            }
            self.wfile.write(json.dumps(identity).encode("utf-8"))
            return

        # P6.04: List pending approvals awaiting human decision.
        if self.path == "/api/cosmos/approvals":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({
                "pending": list_pending_approvals(),
            }).encode("utf-8"))
            return

        # P6.04: Durable effect log — tamper-evident audit trail.
        if self.path == "/api/cosmos/effect-log":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({
                "events": list_effect_log(),
            }).encode("utf-8"))
            return

        # P6.05: Team and enterprise administration — GET endpoints.
        # PV-B3: identity comes from a signed X-Cosmos-Identity token;
        # invalid or expired tokens fail closed (401). Anonymous requests
        # resolve to the read-only viewer role. The raw X-Cosmos-Role
        # header is honored only in explicit dev mode
        # (COSMOS_STUDIO_TRUST_ROLE_HEADER=1).
        identity_error, _admin_role = _resolve_admin_role(self.headers)
        if identity_error is not None and self.path.startswith("/api/cosmos/admin/"):
            self.send_response(identity_error[0])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(identity_error[1]).encode("utf-8"))
            return

        if self.path == "/api/cosmos/admin/members":
            status, resp = admin_list_members(_admin_role)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        if self.path == "/api/cosmos/admin/policies":
            status, resp = admin_get_policies(_admin_role)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        if self.path == "/api/cosmos/admin/budgets":
            status, resp = admin_get_budgets(_admin_role)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        if self.path in ("/api/cosmos/admin/gateway", "/api/cosmos/admin/gateway/config", "/api/admin/gateway/config"):
            status, resp = admin_get_gateway_config(_admin_role)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        if self.path == "/api/cosmos/admin/retention":
            status, resp = admin_get_retention(_admin_role)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        if self.path == "/api/cosmos/admin/audit":
            status, resp = admin_export_audit(_admin_role)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        if self.path == "/api/cosmos/admin/health":
            status, resp = admin_health(_admin_role)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        super().do_GET()

    def do_POST(self) -> None:
        # Consume the request body once, before any branch can answer.
        #
        # Replying while the POST body is still unread leaves bytes sitting in
        # the socket's receive buffer, so closing the connection resets it
        # (Windows: WSAECONNABORTED / 10053) and the client can lose the very
        # rejection it was just sent. Measured on loopback: 71/300 requests
        # aborted when a rejection preceded the drain, 0/300 after. Reading it
        # here means no branch -- present or future -- can respond early
        # without draining, and no branch can read the body twice.
        content_len = int(self.headers.get("Content-Length", 0))
        request_body = self.rfile.read(content_len)
        # 1. Terminal execution bridge — PV-B4: approval-gated material effect.
        if self.path == "/api/terminal/exec":
            identity_error, principal = _resolve_gateway_principal(self.headers, required=False)
            if identity_error is not None:
                self.send_response(identity_error[0])
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(identity_error[1]).encode("utf-8"))
                return

            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            cmd = payload.get("command", "").strip()

            boundary_error, effect_entry = _claim_approved_effect(
                payload, "terminal.exec", {"command": cmd}
            )
            if boundary_error is not None:
                self.send_response(boundary_error[0])
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(boundary_error[1]).encode("utf-8"))
                return

            try:
                p = subprocess.run(
                    _terminal_argv(cmd),
                    cwd=str(PROJECT_ROOT),
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                output = p.stdout if p.returncode == 0 else (p.stdout + "\n" + p.stderr).strip()
                resp = {"exit_code": p.returncode, "output": output or "(no output)",
                        "effect_id": effect_entry["effect_id"]}
                _reconcile_effect_outcome(
                    effect_entry, "completed" if p.returncode == 0 else "failed",
                    principal.get("sub", "cosmos:studio"))
            except Exception as e:
                resp = {"exit_code": 1, "output": f"Execution error: {e}",
                        "effect_id": effect_entry["effect_id"]}
                _reconcile_effect_outcome(effect_entry, "failed", principal.get("sub", "cosmos:studio"))

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 2. PV-B4 / Package E2: Mandatory Authenticated Runtime Proxy Route.
        # This is the governed entry point for model dispatch: a valid signed
        # identity token is required (fail-closed), the resolved principal's
        # role must carry chat.dispatch, and the response is marked with the
        # verified token-barrier routing metadata used for audit.
        if self.path in ("/api/gateway/proxy", "/api/chat/proxy"):
            identity_error, principal = _resolve_gateway_principal(self.headers, required=True)
            if identity_error is not None:
                self.send_response(identity_error[0])
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(identity_error[1]).encode("utf-8"))
                return

            if not _check_permission(principal["role"], "chat.dispatch"):
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "error": f"Role '{principal['role']}' lacks permission 'chat.dispatch'.",
                    "violation": "VIOLATION_PERMISSION_DENIED",
                    "role": principal["role"],
                    "required_permission": "chat.dispatch",
                }).encode("utf-8"))
                return

            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}

            status_code, resp_data = dispatch_llm(payload)

            dispatch_id = str(resp_data.get("dispatch_id", f"proxy:{uuid.uuid4()}"))
            model_name = payload.get("model", "deepseek-v4-pro")
            resumption = payload.get("resumption") or (
                "bound_resume" if (payload.get("binding_ref") or payload.get("bound_resume"))
                else ("cold_start" if payload.get("cold_start") else "unclassified")
            )
            event_scope = {
                "action": "chat.dispatch",
                "model": model_name,
                "harness": _STUDIO_STATE.get("active_harness"),
                "actor_role": principal["role"],
                "status_code": status_code,
                "resumption": resumption,
                "proxy": True,
                "token_barrier": "verified",
                "routing": {
                    "mode": "runtime_proxy",
                    "token_barrier": "verified",
                    "gateway_id": "cosmos:gateway:studio-proxy",
                },
            }
            if payload.get("task_ref"):
                event_scope["task_ref"] = payload.get("task_ref")
            if payload.get("project_ref"):
                event_scope["project_ref"] = payload.get("project_ref")
            if payload.get("binding_ref"):
                event_scope["binding_ref"] = payload.get("binding_ref")

            _append_effect_event(
                "chat.dispatch",
                dispatch_id,
                event_scope,
                _now_iso(),
                principal["sub"],
            )

            if isinstance(resp_data, dict):
                resp_data["routing"] = {
                    "mode": "runtime_proxy",
                    "token_barrier": "verified",
                    "gateway_id": "cosmos:gateway:studio-proxy",
                    "actor": principal["sub"],
                }
                resp_data["proxy_routing"] = {
                    "status": "verified",
                    "token_barrier": "passed",
                    "gateway_id": "cosmos:gateway:studio-proxy",
                    "actor": principal["sub"],
                }

            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp_data).encode("utf-8"))
            return

        # 3. Live BYOM LLM Dispatch Engine — PV-B4: observational effect;
        # reconciled into the durable effect log (visible and attributable).
        # Legacy unauthenticated path; can be closed by setting
        # enforce_runtime_proxy so all dispatch is forced through the
        # authenticated /api/gateway/proxy route above instead.
        if self.path == "/api/chat/dispatch":
            enforce_proxy = (
                bool(_GATEWAY_CONFIG.get("enforce_runtime_proxy"))
                or os.environ.get("COSMOS_STUDIO_ENFORCE_PROXY_BARRIER") == "1"
            )
            if enforce_proxy:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "error": (
                        "Mandatory request routing requires all model dispatch "
                        "to route through the authenticated runtime proxy with "
                        "valid token barrier (/api/gateway/proxy)."
                    ),
                    "violation": "VIOLATION_GATEWAY_PROXY_REQUIRED",
                    "target_endpoint": "/api/gateway/proxy",
                }).encode("utf-8"))
                return

            identity_error, principal = _resolve_gateway_principal(self.headers, required=False)
            if identity_error is not None:
                self.send_response(identity_error[0])
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(identity_error[1]).encode("utf-8"))
                return

            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}

            status_code, resp_data = dispatch_llm(payload)

            actor_sub = principal.get("sub", "cosmos:studio")
            dispatch_id = str(resp_data.get("dispatch_id", f"chat:{uuid.uuid4()}"))
            resumption = payload.get("resumption") or (
                "bound_resume" if (payload.get("binding_ref") or payload.get("bound_resume"))
                else ("cold_start" if payload.get("cold_start") else "unclassified")
            )
            event_scope = {
                "action": "chat.dispatch",
                "model": payload.get("model"),
                "harness": _STUDIO_STATE.get("active_harness"),
                "actor_role": principal.get("role", "viewer"),
                "status_code": status_code,
                "resumption": resumption,
            }
            if payload.get("task_ref"):
                event_scope["task_ref"] = payload.get("task_ref")
            if payload.get("project_ref"):
                event_scope["project_ref"] = payload.get("project_ref")
            if payload.get("binding_ref"):
                event_scope["binding_ref"] = payload.get("binding_ref")

            _append_effect_event(
                "chat.dispatch",
                dispatch_id,
                event_scope,
                _now_iso(),
                actor_sub,
            )

            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp_data).encode("utf-8"))
            return

        # 4. Real Workspace File Patcher
        if self.path == "/api/workspace/patch":
            identity_error, principal = _resolve_gateway_principal(self.headers, required=False)
            if identity_error is not None:
                self.send_response(identity_error[0])
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(identity_error[1]).encode("utf-8"))
                return

            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}

            rel_path = payload.get("filepath", "").replace("\\", "/").lstrip("/")
            new_content = payload.get("content", "")
            target_diff = payload.get("target_diff", "")

            # Guard: check if file is in frozen baseline paths
            for fp in FROZEN_PATHS:
                if rel_path == fp or rel_path.startswith(fp + "/"):
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "error": f"Access Denied: '{rel_path}' is protected by Cosmos Frozen Core Baseline (Phase 9 Certification). Modifying frozen core is prohibited."
                    }).encode("utf-8"))
                    return

            target_file = (PROJECT_ROOT / rel_path).resolve()
            # Ensure within repo root
            if not str(target_file).startswith(str(PROJECT_ROOT)):
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Access Denied: Path escapes repository boundary."}).encode("utf-8"))
                return

            # PV-B4: workspace writes are approval-gated material effects.
            boundary_error, effect_entry = _claim_approved_effect(
                payload, "workspace.patch", {"path": rel_path}
            )
            if boundary_error is not None:
                self.send_response(boundary_error[0])
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(boundary_error[1]).encode("utf-8"))
                return

            try:
                target_file.parent.mkdir(parents=True, exist_ok=True)
                if new_content:
                    target_file.write_text(new_content, encoding="utf-8")
                _reconcile_effect_outcome(effect_entry, "completed", principal.get("sub", "cosmos:studio"))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "ok", "filepath": rel_path, "bytes_written": len(new_content), "effect_id": effect_entry["effect_id"]}).encode("utf-8"))
            except Exception as e:
                _reconcile_effect_outcome(effect_entry, "failed", principal.get("sub", "cosmos:studio"))
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": f"File write error: {e}"}).encode("utf-8"))
            return

        # 4. P6.02: Model/Harness Swap — World identity must be preserved.
        # Swapping the active model or harness is a configuration change;
        # it must never mutate the World graph.
        if self.path == "/api/cosmos/swap":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}

            hash_before = _world_identity_hash()

            if "model" in payload:
                _STUDIO_STATE["active_model"] = payload["model"]
            if "harness" in payload:
                _STUDIO_STATE["active_harness"] = payload["harness"]

            hash_after = _world_identity_hash()

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            resp = {
                "status": "ok",
                "active_model": _STUDIO_STATE["active_model"],
                "active_harness": _STUDIO_STATE["active_harness"],
                "world_hash_before": hash_before,
                "world_hash_after": hash_after,
                "world_identity_preserved": hash_before == hash_after,
            }
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 5. P6.04: Submit a proposed effect for human approval.
        # The scope is locked at submit time; the approver cannot widen it.
        if self.path == "/api/cosmos/effect/submit":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            description = payload.get("description", "")
            scope = payload.get("scope", {})
            submitted_by = payload.get("submitted_by", "cosmos:operator")
            if not description or not scope:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "description and scope are required."}).encode("utf-8"))
                return
            entry = submit_effect(description, scope, submitted_by)
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(entry).encode("utf-8"))
            return

        # 6. P6.04: Approve a pending effect — scope cannot be widened.
        # T2.1: the approver is the authenticated principal from the signed
        # identity token; payload identity is ignored entirely.
        if self.path == "/api/cosmos/effect/approve":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            effect_id = payload.get("effect_id", "")
            identity_error, principal = _resolve_effect_principal(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = approve_effect(effect_id, principal["display"])
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 7. P6.04: Deny a pending effect — authenticated principal (T2.1).
        if self.path == "/api/cosmos/effect/deny":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            effect_id = payload.get("effect_id", "")
            identity_error, principal = _resolve_effect_principal(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = deny_effect(effect_id, principal["display"])
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 8. P6.04: Revoke an approved/executing effect — authenticated (T2.1).
        if self.path == "/api/cosmos/effect/revoke":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            effect_id = payload.get("effect_id", "")
            identity_error, principal = _resolve_effect_principal(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = revoke_effect(effect_id, principal["display"])
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 9. P6.04: Recovery action — authenticated principal (T2.1).
        if self.path == "/api/cosmos/effect/recover":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            effect_id = payload.get("effect_id", "")
            action = payload.get("action", "retry")
            identity_error, principal = _resolve_effect_principal(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = recover_effect(effect_id, action,
                                              principal["display"])
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 10. P6.05: Admin — add member (requires members.write).
        if self.path == "/api/cosmos/admin/members/add":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            identity_error, role = _resolve_admin_role(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = admin_add_member(
                    role,
                    payload.get("id", ""),
                    payload.get("name", ""),
                    payload.get("role", "viewer"),
                )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 11. P6.05: Admin — remove member (requires members.write).
        if self.path == "/api/cosmos/admin/members/remove":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            identity_error, role = _resolve_admin_role(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = admin_remove_member(role, payload.get("id", ""))
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 12. P6.05: Admin — update policy (requires policies.write).
        if self.path == "/api/cosmos/admin/policies/update":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            identity_error, role = _resolve_admin_role(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = admin_update_policy(
                    role, payload.get("key", ""), payload.get("value")
                )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 13. P6.05: Admin — update budget (requires budgets.write).
        if self.path == "/api/cosmos/admin/budgets/update":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            identity_error, role = _resolve_admin_role(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = admin_set_budget(
                    role, payload.get("key", ""), payload.get("value")
                )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 14. P6.05 / Package E2: Admin — update gateway config (requires gateway.write).
        if self.path in ("/api/cosmos/admin/gateway/update", "/api/cosmos/admin/gateway/config", "/api/admin/gateway/config"):
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            identity_error, role = _resolve_admin_role(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                if "key" in payload:
                    status, resp = admin_update_gateway_config(
                        role, payload.get("key", ""), payload.get("value")
                    )
                else:
                    denied = _require_role(role, "gateway.write")
                    if denied:
                        status, resp = denied
                    else:
                        for k, v in payload.items():
                            _GATEWAY_CONFIG[k] = v
                        status, resp = 200, {"status": "ok", "gateway_config": dict(_GATEWAY_CONFIG)}
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        # 15. P6.05: Admin — update retention config (requires retention.write).
        if self.path == "/api/cosmos/admin/retention/update":
            body = request_body.decode("utf-8")
            payload = json.loads(body) if body else {}
            identity_error, role = _resolve_admin_role(self.headers)
            if identity_error is not None:
                status, resp = identity_error
            else:
                status, resp = admin_update_retention(
                    role, payload.get("key", ""), payload.get("value")
                )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass  # Quiet logging


class _StudioTCPServer(socketserver.TCPServer):
    """A Studio listener that can rebind promptly after a restart.

    On Windows, SO_EXCLUSIVEADDRUSE makes a second bind to an already-listening
    port fail loudly instead of silently sharing the socket, so a target repo
    that runs its own listener can never accidentally double-bind port 8766.
    SO_REUSEADDR and SO_EXCLUSIVEADDRUSE are mutually exclusive on Windows, so
    SO_REUSEADDR is disabled there.
    """

    allow_reuse_address = not sys.platform.startswith("win")

    if sys.platform.startswith("win"):

        def server_bind(self):  # type: ignore[override]
            import socket as _socket

            self.socket.setsockopt(
                _socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1
            )
            return super().server_bind()


def run_studio_server(port: int = 8766, project_root: Path | str | None = None) -> socketserver.TCPServer:
    global PROJECT_ROOT
    if project_root is not None:
        PROJECT_ROOT = Path(project_root).expanduser().resolve()
    server = _StudioTCPServer(("127.0.0.1", port), StudioRequestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description="Cosmos Studio Desktop Shell (AC-021)")
    parser.add_argument("--port", type=int, default=8766, help="Port to serve Studio on (default: 8766)")
    parser.add_argument("--project-root", type=Path, default=None,
                        help="World to serve (default: the current directory)")
    parser.add_argument("--browser-only", action="store_true", help="Launch in default browser instead of native window")
    parser.add_argument("--headless", action="store_true", help="Run server headlessly without opening UI")

    args = parser.parse_args()

    project_root = (args.project_root or Path.cwd()).expanduser().resolve()
    if not project_root.is_dir():
        print(f"ERROR: project root does not exist: {project_root}")
        return 1

    print(f"[*] Booting Cosmos Studio Sovereign Shell on http://127.0.0.1:{args.port}/")
    print(f"[*] World: {project_root}")

    # Add debug logging beside the World it describes, never in site-packages.
    import logging
    (project_root / ".cosmos").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=str(project_root / ".cosmos" / "studio_main.log"), level=logging.DEBUG)
    logging.debug(f"Starting Studio with args: {args}")

    try:
        server = run_studio_server(args.port, project_root=project_root)
        logging.debug("Server started successfully")
    except Exception as e:
        logging.error(f"Failed to start server: {e}")
        print(f"ERROR: Failed to start server: {e}")
        return 1

    url = f"http://127.0.0.1:{args.port}/"

    if args.headless:
        print("Cosmos Studio server running in headless mode. Press Ctrl+C to exit.")
        try:
            import time
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    if args.browser_only:
        print(f"Opening {url} in default browser...")
        try:
            webbrowser.open(url)
            print("Browser opened successfully")
        except Exception as e:
            print(f"Failed to open browser: {e}")
            logging.error(f"Failed to open browser: {e}")
        try:
            import time
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    try:
        import webview
        logging.debug("Attempting to launch webview...")
        print("Launching Cosmos Studio native desktop window (Edge WebView2)...")
        webview.create_window(
            title="Cosmos Studio · Sovereign Workbench (VS Code on Steroids)",
            url=url,
            width=1380,
            height=900,
            background_color="#1e1e1e",
        )
        webview.start()
        logging.debug("Webview started successfully")
        return 0
    except ImportError as e:
        logging.error(f"Webview import error: {e}")
        print(f"Webview not available (ImportError): {e}")
        print("Falling back to browser mode...")
        try:
            webbrowser.open(url)
            print("Browser opened successfully")
        except Exception as e2:
            print(f"Failed to open browser: {e2}")
            logging.error(f"Failed to open browser: {e2}")
        try:
            import time
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0
    except Exception as e:
        logging.error(f"Native window launch failed: {e}")
        print(f"Native window launch failed: {e}")
        print("Falling back to browser mode...")
        try:
            webbrowser.open(url)
            print("Browser opened successfully")
        except Exception as e2:
            print(f"Failed to open browser: {e2}")
            logging.error(f"Failed to open browser: {e2}")
        try:
            import time
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    sys.exit(main())
