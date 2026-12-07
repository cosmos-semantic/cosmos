#!/usr/bin/env python3
"""Cosmos endpoint/session/harness identity contract (W1.03, LC1.20).

Answers one question with machine evidence: **which real harness
endpoint/session consumed this World/task binding?**

Why this exists (the defect it repairs)
--------------------------------------
``cosmos.trigger-record/1`` made identity OPTIONAL: ``session_id`` was only
written when a caller passed one, and the OpenCode plugin
(``.opencode/plugins/cosmos-binding.ts``) explicitly sent
``{"session_id": null}``. A v1 record can therefore prove *that a trigger
fired*, but it cannot say *who consumed the binding* — a harness name is not
a session id, and no field was required, so a v1 record (or a v1-shaped
record with null identity) could never be distinguished from a real
identified consumption.

The contract
------------
``cosmos.endpoint-identity/1`` is a versioned record with SIX required,
non-null, non-empty fields, each answering a question that must not be
masqueraded by another:

===========================  ===================================================
field                        question it alone may answer
===========================  ===================================================
``harness``                  which harness product ("claude-code", "opencode")
``session_id``               which session of that harness
``endpoint_id``              which endpoint (process/connection) consumed it
``trigger_id``               which source/trigger event produced it
``head_sha``                 which HEAD the binding was projected against
``work_unit`` / ``task``     which binding/work-unit identity it consumed
===========================  ===================================================

``endpoint_id`` is a DERIVED value, never an invented one.

WHAT IT ACTUALLY IDENTIFIES (stated precisely, because the earlier wording
overclaimed it): it is a **session-scoped harness endpoint** — the
(harness, working directory, session) triple that consumed the binding. It is
NOT a process id, NOT a connection id, and NOT a stable endpoint *instance*
across session restarts. Read-only inspection of both commissioned harness
surfaces on 2026-10-02 established that:

* OpenCode V2's ``context`` hook event carries only
  ``sessionID``/``messages``/``agent``/``type`` — no pid, connection or
  instance handle. The v1 ``PluginInput`` surface does expose ``serverUrl``,
  but that is a connection *address* shared by every session of a server, and
  this repository's V2 default-export ``setup(ctx)`` does not receive it.
* Claude Code's lifecycle payloads supply ``session_id``, ``source``,
  ``model``, ``transcript_path`` and ``cwd`` — again no process/connection
  handle.

So no real endpoint-instance identity is available on either commissioned
harness. Rather than manufacture one, ``endpoint_id`` is derived from the real
material that *is* supplied (``harness`` + directory + ``session_id``) and
labelled ``endpoint_kind: "session-scoped"``. Consequence, which is the point
of stating it: two distinct sessions in one checkout get DISTINCT endpoint
ids, and repeated events from one session keep a STABLE id.

The derivation inputs are recorded alongside the id so a verifier recomputes
it and detects forgery. With no session or no directory there is no endpoint
material, ``endpoint_id`` stays ``None`` and the record is NOT admitted —
never faked with a timestamp, PID, constant or random UUID.

Admission is production-real
----------------------------
:func:`admit_identity` is the single admission boundary used by production
consumers. A record that is missing required identity, carries null/empty
identity, a malformed or forged endpoint, a harness/endpoint mismatch, or a
superseded schema is returned as ``admitted: False`` with machine-readable
reasons. The caller decides what to do; the *validator* never invents,
repairs or defaults identity.

Historical records
------------------
``cosmos.trigger-record/1`` lines remain immutable history. Presenting one to
:func:`admit_identity` yields ``admitted: False`` with reason
``superseded-schema`` — they still prove a trigger fired, and can never
satisfy current identity admission.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

IDENTITY_SCHEMA = "cosmos.endpoint-identity/1"
SUPERSEDED_TRIGGER_SCHEMA = "cosmos.trigger-record/1"
TRIGGER_RECORD_SCHEMA = SUPERSEDED_TRIGGER_SCHEMA  # historical, immutable

#: Fields required, non-null and non-empty on an admitted record.
REQUIRED_IDENTITY_FIELDS = (
    "harness",
    "session_id",
    "endpoint_id",
    "trigger_id",
    "head_sha",
    "work_unit",
)

#: Known harness products. An unknown harness is NOT admitted: a name alone
#: that matches nothing commissioned is not proven identity.
KNOWN_HARNESSES = ("claude-code", "opencode")

_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_ENDPOINT_ID = re.compile(r"^ep[0-9a-f]{32}$")
_SESSION_ID = re.compile(r"^[A-Za-z0-9_.:-]{4,128}$")

#: Vocabulary guard: "unknown"/"null"/"none" are NOT identity. They are the
#: values the old code produced, and admitting them would make a missing
#: identity look like a proven one.
_NON_IDENTITY_TOKENS = frozenset(
    {"", "unknown", "null", "none", "nil", "n/a", "na", "-", "undefined", "?"}
)


#: What ``endpoint_id`` actually identifies. Deliberately explicit: it is a
#: session-scoped harness endpoint, NOT a process or connection identity.
ENDPOINT_KIND = "session-scoped"


def derive_endpoint_id(harness: str, directory: str, session_id: str) -> str | None:
    """Derive the session-scoped endpoint id from real harness material.

    ``harness`` is the harness product, ``directory`` the location it operates
    in and ``session_id`` the session that consumed the binding — all three are
    values the harness itself supplies. Returns ``None`` when any of them is
    absent, so callers record unproven identity instead of a fabricated id.
    """
    if not harness or not directory or not session_id:
        return None
    material = f"{harness}\x1f{directory}\x1f{session_id}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"ep{digest[:32]}"


def is_identity_token(value: Any) -> bool:
    """True when ``value`` is a non-empty string that is not a fake placeholder."""
    return (
        isinstance(value, str)
        and value.strip().lower() not in _NON_IDENTITY_TOKENS
    )


def build_identity(
    *,
    harness: str,
    session_id: Any,
    endpoint_directory: str | None,
    trigger_id: str,
    head_sha: str | None,
    work_unit: str | None,
    task: str | None = None,
    world_id: str | None = None,
) -> dict[str, Any]:
    """Build one identity block from REAL harness material only.

    Any field the harness did not supply stays ``None``. This function never
    substitutes a timestamp, PID, constant or random UUID for a missing
    identity — that is precisely the v1 defect being repaired.
    """
    harness_name = str(harness).strip() if isinstance(harness, str) else None
    session = session_id.strip() if isinstance(session_id, str) else None
    endpoint = derive_endpoint_id(harness_name or "", endpoint_directory or "", session or "")
    return {
        "schema": IDENTITY_SCHEMA,
        "harness": harness_name or None,
        "session_id": session or None,
        "endpoint_id": endpoint,
        # What the id identifies, stated so it can never be read as a process or
        # connection handle.
        "endpoint_kind": ENDPOINT_KIND if endpoint else None,
        "endpoint_material": {
            # derivation inputs, so a verifier can recompute endpoint_id
            "directory": endpoint_directory or None,
            "session_id": session or None,
            "derivation": "sha256(harness + 0x1f + directory + 0x1f + session_id)[:32], prefixed 'ep'",
            "identifies": ("session-scoped harness endpoint (harness + directory + session); "
                           "NOT a process, connection or endpoint-instance identity"),
        } if endpoint else None,
        "trigger_id": str(trigger_id).strip() if trigger_id else None,
        "head_sha": head_sha.lower() if isinstance(head_sha, str) else None,
        "work_unit": work_unit.strip() if isinstance(work_unit, str) and work_unit.strip() else None,
        "task": task,
        "world_id": world_id,
    }


def admit_identity(record: Any) -> dict[str, Any]:
    """The production admission boundary for current identity proof.

    Returns ``{"admitted": bool, "reasons": [...], "identity": {...}}``.
    ``reasons`` is machine-readable and stable:

    ``not-an-object``            the record is not a mapping
    ``missing-schema``           no identity schema at all
    ``superseded-schema``        a historical ``cosmos.trigger-record/1`` line
    ``unknown-schema``           a schema this validator does not implement
    ``missing-field:<name>``     required field absent or null/empty
    ``placeholder-identity``     a required field holds "unknown"/"null"/etc.
    ``malformed-session-id``     session id is not a plausible identifier
    ``malformed-endpoint-id``    endpoint id is not the derived shape
    ``malformed-head-sha``       head is not a 40-hex commit id
    ``endpoint-forged``          endpoint id does not match its own material
    ``harness-endpoint-mismatch`` harness is unknown / not commissioned
    """
    reasons: list[str] = []

    if not isinstance(record, dict):
        return {"admitted": False, "reasons": ["not-an-object"], "identity": None}

    schema = record.get("schema")
    if schema is None:
        return {"admitted": False, "reasons": ["missing-schema"], "identity": None}
    if schema == SUPERSEDED_TRIGGER_SCHEMA:
        # Historical firing record: it may prove that a trigger fired, and it
        # is retained verbatim, but it can never satisfy current identity.
        return {"admitted": False, "reasons": ["superseded-schema"],
                "identity": None, "schema": schema}
    if schema != IDENTITY_SCHEMA:
        return {"admitted": False, "reasons": ["unknown-schema"], "identity": None,
                "schema": schema}

    for field in REQUIRED_IDENTITY_FIELDS:
        value = record.get(field)
        if value is None:
            reasons.append(f"missing-field:{field}")
        elif not is_identity_token(value):
            reasons.append(f"placeholder-identity:{field}")

    session = record.get("session_id")
    if is_identity_token(session) and not _SESSION_ID.match(str(session)):
        reasons.append("malformed-session-id")

    endpoint = record.get("endpoint_id")
    if is_identity_token(endpoint):
        if not _ENDPOINT_ID.match(str(endpoint)):
            reasons.append("malformed-endpoint-id")
        else:
            material = record.get("endpoint_material") or {}
            directory = material.get("directory") if isinstance(material, dict) else None
            harness = record.get("harness")
            session = record.get("session_id")
            if directory and harness and session:
                # The recorded derivation material must agree with the top-level
                # session_id, or the provenance is misleading: an id recomputed
                # from one session while claiming another is forgery.
                material_session = material.get("session_id")
                if material_session is not None and str(material_session) != str(session):
                    reasons.append("endpoint-material-session-mismatch")
                elif derive_endpoint_id(str(harness), str(directory), str(session)) != endpoint:
                    reasons.append("endpoint-forged")
            elif not directory:
                # no derivation material recorded: the id cannot be verified
                reasons.append("malformed-endpoint-id")

        # Pin the endpoint semantics in ADMISSION, not only in the field. A
        # label that is absent, unknown, or claims a stronger identity than the
        # derivation can support (a process or connection instance) is refused:
        # neither commissioned harness exposes such an identifier, so admitting
        # one would be a fabricated claim.
        kind = record.get("endpoint_kind")
        if kind is None or not is_identity_token(kind):
            # absent, empty, or a placeholder like "unknown": not a kind at all
            reasons.append("missing-field:endpoint_kind")
        elif kind != ENDPOINT_KIND:
            reasons.append("endpoint-kind-not-session-scoped")

    head = record.get("head_sha")
    if is_identity_token(head) and not _HEX40.match(str(head).lower()):
        reasons.append("malformed-head-sha")

    harness = record.get("harness")
    if is_identity_token(harness) and harness not in KNOWN_HARNESSES:
        reasons.append("harness-endpoint-mismatch")

    return {
        "admitted": not reasons,
        "reasons": reasons,
        "identity": record,
        "schema": schema,
    }


def identity_status(record: Any) -> str:
    """One-word status used by callers that must not block a session.

    ``ADMITTED`` / ``NOT-ADMITTED`` / ``STALE-FOR-IDENTITY``.
    """
    verdict = admit_identity(record)
    if verdict["admitted"]:
        return "ADMITTED"
    if "superseded-schema" in verdict["reasons"]:
        return "STALE-FOR-IDENTITY"
    return "NOT-ADMITTED"
