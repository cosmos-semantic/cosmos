"""The gate's closure rules: a done mark follows verified proof, and every view of the backlog is derived from it.

docs/backlog.json is the single source of status. When the gate closes items (its bookkeeping PR) it also derives
docs/TIERS.md from the backlog (``sync_tiers_text``): the Today cell of every row follows the status of the items the
row names, so the bookkeeping PR passes ``test_tiers_doc`` by construction (X-050). Nothing else in the page changes;
the same function is the check (``tiers_result``), so a hand-edited page cannot pass it.

Pure functions over file contents; tools/cosmos_gate.py supplies the text.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

TIERS_PATH = "docs/TIERS.md"
ITEM_REF = re.compile(r"\b[FXP]-\d{3}\b")
# a table row of docs/TIERS.md: | ... | Shipped / Planned / Not tracked | F-001 [, F-002] |
ROW = re.compile(r"^(?P<head>\|.*\|\s*)(?P<status>Shipped|Planned|Not tracked)(?P<mid>\s*\|\s*)(?P<ref>[^|]+?)(?P<tail>\s*\|\s*)$")


def _statuses(backlog_text: Optional[str]) -> dict[str, str]:
    if not backlog_text:
        return {}
    data = json.loads(backlog_text)
    return {str(i["id"]): str(i.get("status")) for i in data.get("items", []) if isinstance(i, dict) and "id" in i}


def sync_tiers_text(tiers_text: str, backlog_text: Optional[str]) -> str:
    """docs/TIERS.md with the Today cell of every Shipped/Planned row derived from the backlog: Shipped when every item
    the row names is done, Planned when any is open. A row that names an item the backlog does not have, and every
    Not tracked row, is left alone (test_tiers_doc reports those)."""
    status = _statuses(backlog_text)
    out: list[str] = []
    for line in tiers_text.split("\n"):
        match = ROW.match(line)
        if match and match.group("status") != "Not tracked":
            ids = ITEM_REF.findall(match.group("ref"))
            if ids and all(item in status for item in ids):
                today = "Shipped" if all(status[item] == "done" for item in ids) else "Planned"
                line = f"{match.group('head')}{today}{match.group('mid')}{match.group('ref')}{match.group('tail')}"
        out.append(line)
    return "\n".join(out)


def tiers_result(base_tiers: Optional[str], head_tiers: Optional[str], head_backlog: Optional[str]) -> dict[str, Any]:
    """gate:tiers-derived: the bookkeeping PR's docs/TIERS.md is exactly the base page derived from the head backlog."""
    problems: list[str] = []
    if base_tiers is not None:
        want = sync_tiers_text(base_tiers, head_backlog)
        if head_tiers != want:
            problems.append(f"{TIERS_PATH} is not derived from docs/backlog.json: the Today cell of every row must follow "
                            "the status of the items it names, and nothing else in the page may change")
    return {"name": "gate:tiers-derived", "kind": "required", "class": "governance",
            "status": "fail" if problems else "pass", "seconds": 0.0,
            "tail": "; ".join(problems) if problems else f"{TIERS_PATH} is derived from the backlog"}
