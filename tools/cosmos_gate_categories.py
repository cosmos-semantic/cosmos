"""Code categories and handover claims, enforced by the merge gate (owner directive 2026-10-13, wave 1).

A PR body declares every changed file in one of three categories:

- ``Code-features: <files>``: the files that deliver the items the PR claims;
- ``Code-handover: <files>``: the files that carry a handed-over duty's replacement;
- ``Code-other: <file> (reason: <why>)``, one entry per file, each with its reason.

The gate refuses a PR with a changed file that no category names, a file in two categories, or a Code-other entry without
a reason. A handover claim, ``Hands over: H-xx (replacement: <required check>)``, is verified by the gate: the duty must
be held on the PR head, and the named required check must have run and passed for this SHA. Only the gate then hands the
duty over, through the bookkeeping PR that follows the merge (the agent never sets handed_over). All functions are pure.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from tools import cosmos_gate_backlog as backlog

HANDOVER_PATH = "docs/handover.json"
BUILTIN_REQUIRED = ("holdout", "real-projects")
DUTY_ID = re.compile(r"^H-\d+$")
_CATEGORY_LINE = re.compile(r"^[ \t]*(Code-features|Code-handover|Code-other):[ \t]*(\S.*?)[ \t]*$", re.MULTILINE)
_REASONED = re.compile(r"([^,()]+?)[ \t]*\([ \t]*reason:[ \t]*([^)]*?)[ \t]*\)")
_HANDOVER_CLAIM = re.compile(r"^[ \t]*Hands over:[ \t]*(H-\d+)[ \t]*\(replacement:[ \t]*([^)]+?)[ \t]*\)[ \t]*$", re.MULTILINE)


def _files(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def declared_categories(body: Optional[str]) -> dict[str, dict[str, Any]]:
    """Each declared file, with its category and (for Code-other) its reason. A file named twice keeps both entries, so the
    caller can refuse the duplicate."""
    found: dict[str, list[dict[str, Any]]] = {}
    for match in _CATEGORY_LINE.finditer(backlog.normal(body)):
        label, value = match.group(1), match.group(2)
        if label == "Code-other":
            for match_ in _REASONED.finditer(value):  # "file (reason: why)": each with its reason
                name = match_.group(1).strip().lstrip(",").strip()
                found.setdefault(name, []).append({"category": "other", "reason": match_.group(2).strip()})
            for name in _files(_REASONED.sub(",", value)):  # a file with no "(reason: ...)" is refused by the gate
                found.setdefault(name, []).append({"category": "other", "reason": ""})
        else:
            category = "features" if label == "Code-features" else "handover"
            for name in _files(value):
                found.setdefault(name, []).append({"category": category, "reason": ""})
    return {name: entries[0] if len(entries) == 1 else {"category": "duplicate", "reason": ""}
            for name, entries in found.items()}


def category_refusals(body: Optional[str], changed: list[str]) -> list[str]:
    """Every changed file must be declared in exactly one category, and every Code-other file must give its reason."""
    declared = declared_categories(body)
    reasons: list[str] = []
    uncategorised = sorted(name for name in set(changed) if name not in declared)
    if uncategorised:
        reasons.append("uncategorised files: " + ", ".join(uncategorised[:10]) + " (declare each in Code-features, "
                       "Code-handover, or Code-other with a reason)")
    for name, entry in sorted(declared.items()):
        if entry["category"] == "duplicate":
            reasons.append(f"{name} is declared in two categories; declare it once")
        elif entry["category"] == "other" and not entry["reason"]:
            reasons.append(f"Code-other entry for {name} has no reason: write '{name} (reason: <why>)'")
    return reasons


def handover_claims(body: Optional[str]) -> list[dict[str, str]]:
    """The duties the PR says it hands over, each with the required check that replaces it."""
    return [{"duty": m.group(1), "replacement": m.group(2).strip()} for m in _HANDOVER_CLAIM.finditer(backlog.normal(body))]


def _duties(text: Optional[str]) -> dict[str, dict[str, Any]]:
    if not text:
        return {}
    data = json.loads(backlog.normal(text))
    rows = data.get("duties", []) if isinstance(data, dict) else []
    return {str(row["id"]): row for row in rows if isinstance(row, dict) and "id" in row}


def ledger_counts(text: Optional[str]) -> tuple[int, int]:
    """(agent-held duties, all duties): a duty is agent-held until it is handed over."""
    duties = _duties(text)
    held = sum(1 for row in duties.values() if row.get("status") != "handed_over" and not row.get("authority"))
    return held, len(duties)


def handover_refusals(claims: list[dict[str, str]], head_text: Optional[str], steps: list[dict[str, Any]],
                      ran_pass: dict[str, bool]) -> list[str]:
    """A claim is refused unless its duty is held on the head and its replacement is a required check that passed for this
    SHA. A replacement that names no required check is refused: the gate verifies a check, never a sentence."""
    duties = _duties(head_text)
    required = {step["name"] for step in steps if step.get("kind") == "required" and step.get("class") not in ("guard",)}
    # the holdout and the real-project check are built into the gate (not profile steps); each is a required check whenever
    # the gate ran it for this SHA, so it can carry a duty (H-05 is the real-project check's)
    required |= {name for name in BUILTIN_REQUIRED if name in ran_pass}
    reasons: list[str] = []
    for claim in claims:
        duty = duties.get(claim["duty"])
        if duty is None:
            reasons.append(f"{claim['duty']} is not in {HANDOVER_PATH} at this head")
            continue
        if duty.get("status") == "handed_over":
            reasons.append(f"{claim['duty']} is already handed over")
            continue
        replacement = claim["replacement"]
        if replacement not in required:
            reasons.append(f"{claim['duty']}: replacement {replacement!r} is not a required check of the approved profile")
        elif not ran_pass.get(replacement, False):
            reasons.append(f"{claim['duty']}: replacement {replacement} did not run and pass for this SHA")
    return reasons


def changed_lines(numstat: str, categories: dict[str, dict[str, Any]]) -> dict[str, int]:
    """The changed lines (added plus deleted) per category, from `git diff --numstat` output."""
    totals = {"features": 0, "handover": 0, "other": 0, "undeclared": 0}
    for row in (numstat or "").splitlines():
        parts = row.split("\t")
        if len(parts) != 3:
            continue
        added, deleted, name = parts
        if not (added.isdigit() and deleted.isdigit()):
            continue
        category = categories.get(name, {}).get("category", "undeclared")
        totals[category if category in totals else "undeclared"] += int(added) + int(deleted)
    return totals


def flip_duties_text(text: str, duty_ids: list[str]) -> str:
    """The handover ledger with each named duty set handed over. Only the gate's bookkeeping PR writes this."""
    data = json.loads(backlog.normal(text))
    rows = data.get("duties", [])
    found = {row.get("id") for row in rows}
    missing = [duty for duty in duty_ids if duty not in found]
    if missing:
        raise KeyError(f"{', '.join(missing)} not in {HANDOVER_PATH}")
    for row in rows:
        if row.get("id") in duty_ids:
            row["status"] = "handed_over"
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def category_result(body: Optional[str], changed: list[str]) -> dict[str, Any]:
    """gate:categories: every changed file is declared once; every Code-other file gives its reason."""
    reasons = category_refusals(body, changed)
    return {"name": "gate:categories", "kind": "required", "class": "governance", "status": "fail" if reasons else "pass",
            "seconds": 0.0, "tail": "; ".join(reasons) if reasons else "every changed file is declared in a category"}


def handover_result(claims: list[dict[str, str]], head_text: Optional[str], steps: list[dict[str, Any]],
                    ran_pass: dict[str, bool], mapped_reasons: Optional[list[str]] = None) -> dict[str, Any]:
    """gate:handover: every duty the PR hands over is held, its replacement is a required check that passed, and (X-029) it is
    the check the owner mapped to that duty (``mapped_reasons`` are the refusals from tools/cosmos_gate_replacements)."""
    reasons = handover_refusals(claims, head_text, steps, ran_pass) + list(mapped_reasons or [])
    names = ", ".join(claim["duty"] for claim in claims)
    return {"name": "gate:handover", "kind": "required", "class": "governance", "status": "fail" if reasons else "pass",
            "seconds": 0.0, "tail": "; ".join(reasons) if reasons else f"handed over by verified replacements: {names}"}
