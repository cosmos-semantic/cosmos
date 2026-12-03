"""Scope changes need the owner (X-028; owner decision 2026-10-17: only the owner changes scope).

A PR may not add, remove, narrow or move a backlog item, a handover duty or a wave slot of the plan of record unless the
owner approved that change for the exact head (the same per-SHA approval a trust-path PR needs). The check is
``gate:scope``. It compares main (the merge base) with the PR head:

* backlog items (docs/backlog.json): an item removed, its kind, title or "now possible" changed (narrowed or moved), a status
  set to anything but ``open`` by hand (a retraction or deferral; ``done`` is refused elsewhere, only the gate sets it), or a
  feature or peripheral item added. New failure items (``X-``) are intake and stay free: AGENTS.md requires them;
* handover duties (docs/handover.json): a duty whose text, backlog item or authority changed, or whose takeover mechanism
  was reworded (a removed duty is refused by the ledger check as well). A new duty is a disclosure and stays free;
* wave slots: every row of the plan's wave table (docs/plans/2026-10-10-PRODUCT-FIRST-PLAN.md) is a slot; a row that is
  dropped, added or whose owner, features or duties changed is a scope change.

The gate's own bookkeeping and lessons PRs are judged by their content checks and carry no scope check. All functions are
pure: the gate supplies the file contents at the base and at the head.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from tools import cosmos_gate_backlog as backlog

PLAN_PATH = "docs/plans/2026-10-10-PRODUCT-FIRST-PLAN.md"
SCOPE_FILES = (PLAN_PATH,)
BACKLOG_SCOPE_KEYS = ("kind", "title", "now_possible")
DUTY_SCOPE_KEYS = ("duty", "backlog", "authority", "taken_over_by")
_WAVE_ROW = re.compile(r"^\|\s*(\d+\+?)\s*\|(.*)\|\s*$")


def _items(text: Optional[str]) -> dict[str, dict[str, Any]]:
    return backlog.parse_backlog(text)


def _duties(text: Optional[str]) -> dict[str, dict[str, Any]]:
    if not text:
        return {}
    data = json.loads(backlog.normal(text))
    rows = data.get("duties", []) if isinstance(data, dict) else []
    return {str(row["id"]): row for row in rows if isinstance(row, dict) and "id" in row}


def wave_slots(plan_text: Optional[str]) -> dict[str, str]:
    """The plan's wave table rows, by wave label, each row's cells with whitespace collapsed."""
    slots: dict[str, str] = {}
    for line in backlog.normal(plan_text).split("\n"):
        match = _WAVE_ROW.match(line.strip())
        if match:
            cells = [" ".join(cell.split()) for cell in match.group(2).split("|")]
            slots[match.group(1)] = " | ".join(cells)
    return slots


def scope_changes(base_backlog: Optional[str], head_backlog: Optional[str], base_handover: Optional[str],
                  head_handover: Optional[str], base_plan: Optional[str], head_plan: Optional[str]) -> list[str]:
    """Every scope change between the base and the head, each as one sentence naming it."""
    changes: list[str] = []
    base, head = _items(base_backlog), _items(head_backlog)
    for item_id, before in base.items():
        after = head.get(item_id)
        if after is None:
            changes.append(f"backlog item {item_id} is removed")
            continue
        for key in BACKLOG_SCOPE_KEYS:
            if before.get(key) != after.get(key):
                changes.append(f"backlog item {item_id}: {key} is changed")
        if before.get("status") != after.get("status") and after.get("status") not in ("open", "done"):
            changes.append(f"backlog item {item_id}: status is set to {after.get('status')}")
    if base:  # a first adoption of the backlog is judged by the adoption rule, not here
        for item_id in head:
            if item_id not in base and not item_id.startswith("X-"):
                changes.append(f"backlog item {item_id} is added")
    old_duties, new_duties = _duties(base_handover), _duties(head_handover)
    for duty_id, before in old_duties.items():
        after = new_duties.get(duty_id)
        if after is None:
            changes.append(f"duty {duty_id} is removed")
            continue
        for key in DUTY_SCOPE_KEYS:
            if before.get(key) != after.get(key):
                changes.append(f"duty {duty_id}: {key} is changed")
    old_slots, new_slots = wave_slots(base_plan), wave_slots(head_plan)
    for label, row in old_slots.items():
        if label not in new_slots:
            changes.append(f"wave {label} is dropped from the plan")
        elif new_slots[label] != row:
            changes.append(f"wave {label} of the plan is changed (owner, features or duties)")
    for label in new_slots:
        if label not in old_slots and old_slots:
            changes.append(f"wave {label} is added to the plan")
    return changes


def scope_result(base_backlog: Optional[str], head_backlog: Optional[str], base_handover: Optional[str],
                 head_handover: Optional[str], base_plan: Optional[str], head_plan: Optional[str],
                 approved: bool) -> dict[str, Any]:
    """gate:scope: a scope change passes only with the owner's per-SHA approval of this head."""
    changes = scope_changes(base_backlog, head_backlog, base_handover, head_handover, base_plan, head_plan)
    if not changes:
        tail, status = "no backlog item, duty or wave slot was added, removed, narrowed or moved", "pass"
    elif approved:
        tail, status = "the owner approved these scope changes for this SHA: " + "; ".join(changes[:8]), "pass"
    else:
        tail = ("scope changes need the owner's per-SHA approval (cosmos gate approve): " + "; ".join(changes[:8])
                + (f"; and {len(changes) - 8} more" if len(changes) > 8 else ""))
        status = "fail"
    return {"name": "gate:scope", "kind": "required", "class": "governance", "status": status, "seconds": 0.0,
            "tail": tail}
