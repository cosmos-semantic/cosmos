"""Which check may replace which duty (X-029; owner rule: a duty is handed over only by a check that does its work).

``Hands over: H-xx (replacement: <check>)`` used to accept any required check that passed, so a duty could be "handed over" to
``compile``. The owner decides, per duty, which required check does that duty's work, and records it in
docs/handover-replacements.json:

    {"schema": "cosmos.handover-replacements/1", "replacements": {"H-03": ["demo:g_gate_run"], ...}}

The gate judges a claim against the map **as it is on main** (the merge base), never against the map in the PR's own head, so a
PR cannot grant itself a replacement. The file is a trust file: a PR that changes it needs the owner's per-SHA approval, and
the first PR that brings it (the map is absent at the merge base) is an adoption that needs the same approval. A duty the
owner keeps (``authority``) is never handed over, and a duty with no mapped replacement is not handed over until the owner
maps one. All functions are pure; the gate supplies the file contents.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from tools import cosmos_gate_backlog as backlog

MAP_PATH = "docs/handover-replacements.json"


def parse(text: Optional[str]) -> dict[str, list[str]]:
    """The map, duty id -> the required checks the owner accepts as its replacement. A missing file is an empty map; an
    unreadable one is an error (never silently empty)."""
    if not text:
        return {}
    data = json.loads(backlog.normal(text))
    rows = data.get("replacements", {}) if isinstance(data, dict) else {}
    return {str(duty): [str(check) for check in checks] for duty, checks in rows.items() if isinstance(checks, list)}


def map_change_refusals(base_text: Optional[str], head_text: Optional[str], approved: bool) -> list[str]:
    """The map may change, or be adopted, only with the owner's per-SHA approval."""
    if parse(base_text) == parse(head_text) and (base_text is None) == (head_text is None):
        return []
    if approved:
        return []
    what = "adopted" if base_text is None else "changed"
    return [f"{MAP_PATH} is {what} by this PR: which check replaces which duty is the owner's decision "
            "(cosmos gate approve)"]


def claim_refusals(claims: list[dict[str, str]], duties: dict[str, dict[str, Any]], base_text: Optional[str],
                   head_text: Optional[str], approved: bool) -> list[str]:
    """Each claim must name a replacement the owner mapped to that duty. The map in force is main's; when this PR adopts the
    map and the owner approved it for this SHA, the PR's own map is the one in force for the claims it brings."""
    in_force = parse(base_text)
    if base_text is None and head_text is not None and approved:
        in_force = parse(head_text)
    reasons: list[str] = []
    for claim in claims:
        duty_id, replacement = claim["duty"], claim["replacement"]
        duty = duties.get(duty_id) or {}
        if duty.get("authority"):
            reasons.append(f"{duty_id} is the owner's own duty ({duty.get('held_by', 'owner')}): it is never handed over")
            continue
        accepted = in_force.get(duty_id)
        if not accepted:
            reasons.append(f"{duty_id}: no replacement is mapped to this duty in {MAP_PATH}; the owner maps one first")
        elif replacement not in accepted:
            reasons.append(f"{duty_id}: {replacement!r} is not a check the owner mapped to this duty "
                           f"(mapped: {', '.join(accepted)})")
    return reasons
