"""Cosmos recommends one compliant option of a decision card, by the owner's recorded priorities (F-019, wave 2A).

The order of the criteria is data: docs/decision-priorities.json, which names its source (plan of record section 1b and the
owner's rules). This module only applies it. It is deterministic: the same options give the same ranking, and a tie on every
criterion is reported as a tie, never broken by a guess. A DENY option is never recommended; an option that drops any item —
including a decision Cosmos cannot evaluate, which must stay PENDING — is excluded; an option whose effects cannot be computed
cannot be ranked and is excluded with the reason. The count of pending decisions alone never changes the ranking.

The effects of each option are computed by tools/cosmos_check_proposal.py from the repository state (F-019); a caller's own
declared effects are ignored there.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
PRIORITIES = ROOT / "docs" / "decision-priorities.json"
EFFECTS = ("items_dropped", "pending_dropped", "features", "duties_handed_over", "owner_interruptions", "merges_added",
           "delay_hours", "pending")
DENY = "DENY WITH NOTES"
TIE_TEXT = "Cosmos: no recommendation (tie on all criteria): the owner decides"


def load_priorities(path: Path = PRIORITIES) -> list[dict[str, Any]]:
    """The ordered criteria, from the repository file. The exclude-unless-zero entries exclude options; only the rest rank."""
    data = json.loads(path.read_text(encoding="utf-8"))
    order = data.get("order")
    if not isinstance(order, list) or not order or order[0].get("criterion") != "items_dropped":
        raise ValueError(f"{path} must list items_dropped first, as the exclusion")
    return order


def _value(option: dict[str, Any], criterion: str, is_trust: Callable[[str], bool]) -> float:
    if criterion == "trust_path_files":
        return float(sum(1 for path in option.get("files") or [] if is_trust(str(path))))
    return float(option["effects"][criterion])


def rank(options: list[dict[str, Any]], priorities: list[dict[str, Any]], is_trust: Callable[[str], bool]) -> dict[str, Any]:
    """The recommendation among the options (each already carries its verdict). Never recommends a DENY option."""
    excluded: list[dict[str, str]] = []
    candidates: list[dict[str, Any]] = []
    for option in options:
        if option.get("verdict") == DENY:
            excluded.append({"id": option["id"], "why": "denied: it breaks a rule (DENY WITH NOTES)"})
            continue
        effects = option.get("effects")
        missing = [key for key in EFFECTS if not isinstance(effects, dict) or key not in effects]
        if missing:
            problem = option.get("effects_problem")
            excluded.append({"id": option["id"], "why": ("effects cannot be computed: " + problem) if problem
                             else "effects not computed: " + ", ".join(missing)})
            continue
        dropped_here = False
        for entry in priorities:
            if entry.get("direction") != "exclude-unless-zero":
                continue
            criterion = entry["criterion"]
            value = float(effects[criterion])
            if value != 0:
                why = (f"drops {value:g} item(s): items_dropped must be 0" if criterion == "items_dropped" else
                       f"drops {value:g} pending decision(s): {criterion} must be 0 "
                       "(an unevaluable decision stays PENDING)")
                excluded.append({"id": option["id"], "why": why})
                dropped_here = True
                break
        if dropped_here:
            continue
        candidates.append(option)
    if not candidates:
        return {"option": None, "criterion": None, "text": "Cosmos: no recommendation (no compliant option can be ranked)",
                "excluded": excluded, "order": []}
    ranked_by = [entry for entry in priorities if entry.get("direction") != "exclude-unless-zero"]

    def key(option: dict[str, Any]) -> tuple[float, ...]:
        parts = []
        for entry in ranked_by:
            value = _value(option, entry["criterion"], is_trust)
            parts.append(-value if entry["direction"] == "max" else value)
        return tuple(parts)

    ordered = sorted(candidates, key=key)  # stable: equal keys keep the caller's order, and the tie is reported below
    top = ordered[0]
    if len(ordered) == 1:
        return {"option": top["id"], "criterion": "the only compliant option", "text": f"Cosmos recommends: {top['id']}",
                "excluded": excluded, "order": [top["id"]]}
    second = ordered[1]
    if key(top) == key(second):
        return {"option": None, "criterion": None, "text": TIE_TEXT, "excluded": excluded,
                "order": [o["id"] for o in ordered]}
    for index, entry in enumerate(ranked_by):
        a, b = key(top)[index], key(second)[index]
        if a != b:
            criterion = entry["criterion"]
            values = {top["id"]: _value(top, criterion, is_trust), second["id"]: _value(second, criterion, is_trust)}
            text = (f"Cosmos recommends: {top['id']}\n"
                    f"  decided by {criterion} ({entry['direction']} is better): {top['id']} {values[top['id']]:g} against "
                    f"{second['id']} {values[second['id']]:g}")
            return {"option": top["id"], "criterion": criterion, "text": text, "excluded": excluded,
                    "order": [o["id"] for o in ordered], "values": values}
    raise AssertionError("unreachable: the keys differ, so some criterion decides")
