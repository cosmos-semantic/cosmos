"""G-08 (no rule without a gate) and G-09 (Cosmos governs itself), enforced by the merge gate.

* gate:enforcement-registry (G-08): a PR that adds or edits a rule (a ``### X-NN`` heading in docs/PRINCIPLES.md, or a
  bold rule in AGENTS.md) needs an entry in docs/enforcement.json. An enforced, partial or planned entry must name checks
  that exist in the gate's code; an advisory entry must give a reason.
* gate:handover-ledger (G-09): the count of agent-held duties in docs/handover.json (entries not handed_over) may only go
  down. A new duty must name a taken-over-by mechanism and an open backlog item. Only the gate's bookkeeping PR may set a
  duty to handed_over.
* gate:bookkeeping (G-09): the gate's own bookkeeping PR (branch cosmos/bookkeeping/<id>) may change only the status and
  done_by fields of its one backlog item, and the status and taken_over_by fields of handover duties. Anything else is
  refused.

Pure functions over file contents; the gate (tools/cosmos_gate.py) supplies the text at the base and the head.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from tools import cosmos_gate_closure as closure

PRINCIPLES_PATH = "docs/PRINCIPLES.md"
AGENTS_PATH = "AGENTS.md"
ENFORCEMENT_PATH = "docs/enforcement.json"
HANDOVER_PATH = "docs/handover.json"
BOOKKEEPING_PREFIX = "cosmos/bookkeeping/"
MEMORY_PATH = "cosmos-memory.jsonl"
GOVERNANCE_FILES = (PRINCIPLES_PATH, AGENTS_PATH, ENFORCEMENT_PATH, HANDOVER_PATH)

# The gate checks that exist in the gate's code. An enforcement entry may only name these (or a check in the profile).
KNOWN_CHECKS = frozenset({
    "gate:feature-first", "gate:profile-approved", "gate:holdout", "gate:trust-path", "gate:enforcement-registry",
    "gate:handover-ledger", "gate:bookkeeping", "gate:popup-check", "gate:repo-write-guard", "gate:capability-claim",
    "gate:protection",
})


def result(name: str, problems: list[str], ok_text: str) -> dict[str, Any]:
    return {"name": name, "kind": "required", "class": "governance", "status": "fail" if problems else "pass",
            "seconds": 0.0, "tail": "; ".join(problems) if problems else ok_text}


# --- G-08: the rule registry ---------------------------------------------------------------------------------------

def principle_sections(text: Optional[str]) -> dict[str, str]:
    """Each ``### X-NN`` rule of docs/PRINCIPLES.md, keyed by its id, with its text up to the next rule or section."""
    sections: dict[str, str] = {}
    current: Optional[str] = None
    lines: list[str] = []
    for line in (text or "").splitlines():
        heading = re.match(r"^### ([A-Z]{1,2}-\d+)\b", line)
        if heading or line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(lines).rstrip()
            current = heading.group(1) if heading else None
            lines = [line] if heading else []
        elif current is not None:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines).rstrip()
    return sections


def agents_rules(text: Optional[str]) -> dict[str, str]:
    """Each bold rule of AGENTS.md (a line that starts with **Title**), keyed by its title."""
    rules: dict[str, str] = {}
    for line in (text or "").splitlines():
        match = re.match(r"^\*\*([^*]+)\*\*", line)
        if match:
            title = match.group(1).strip().rstrip(":.").strip()
            rules[title] = line
    return rules


def _changed(base: dict[str, str], head: dict[str, str]) -> list[str]:
    return [key for key in head if head[key] != base.get(key)]


def registry_result(base_principles: Optional[str], head_principles: Optional[str], base_agents: Optional[str],
                    head_agents: Optional[str], head_enforcement: Optional[str]) -> dict[str, Any]:
    changed_ids = _changed(principle_sections(base_principles), principle_sections(head_principles))
    changed_titles = _changed(agents_rules(base_agents), agents_rules(head_agents))
    if not changed_ids and not changed_titles:
        return result("gate:enforcement-registry", [], "no rule was added or edited")
    try:
        entries = json.loads(head_enforcement).get("rules", []) if head_enforcement else []
    except (ValueError, AttributeError):
        return result("gate:enforcement-registry", [f"{ENFORCEMENT_PATH} is not valid JSON"], "")
    problems: list[str] = []
    for rule_id in changed_ids:
        matches = [e for e in entries if str(e.get("rule", "")).split()[:1] == [rule_id]]
        problems += _entry_problems(rule_id, matches)
    for title in changed_titles:
        matches = [e for e in entries if title.lower() in str(e.get("rule", "")).lower()]
        problems += _entry_problems(title, matches)
    names = ", ".join(changed_ids + changed_titles)
    return result("gate:enforcement-registry", problems, f"every changed rule ({names}) has an enforcement entry")


def _entry_problems(rule: str, matches: list[dict[str, Any]]) -> list[str]:
    if not matches:
        return [f"{rule} has no entry in {ENFORCEMENT_PATH}: a rule needs a gate (or an advisory entry with a reason)"]
    entry = matches[0]
    status = entry.get("status")
    if status == "advisory":
        return [] if str(entry.get("reason", "")).strip() else [f"{rule} is advisory without a reason"]
    if status in ("enforced", "partial", "planned"):
        checks = entry.get("checks") or []
        names = [re.match(r"(gate:[\w-]+)", str(check)).group(1) for check in checks
                 if re.match(r"(gate:[\w-]+)", str(check))]
        unknown = [name for name in names if name not in KNOWN_CHECKS]
        if not names:
            return [f"{rule} names no gate check"]
        if unknown:
            return [f"{rule} names checks the gate does not have: {', '.join(unknown)}"]
        return []
    return [f"{rule} has no valid status (enforced, partial, planned or advisory)"]


# --- G-09: the handover ledger -----------------------------------------------------------------------------------

def _duties(text: Optional[str]) -> dict[str, dict[str, Any]]:
    if not text:
        return {}
    return {str(d["id"]): d for d in json.loads(text).get("duties", []) if isinstance(d, dict) and "id" in d}


def agent_held_count(text: Optional[str]) -> tuple[int, int]:
    """(agent-held duties, all duties): the duties not handed over, and every duty listed."""
    duties = _duties(text)
    # an owner AUTHORITY duty (G-09/G-10: it stays with the owner by design) is listed but not agent-held
    return sum(1 for d in duties.values() if d.get("status") != "handed_over" and not d.get("authority")), len(duties)


def ledger_result(base_handover: Optional[str], head_handover: Optional[str], head_backlog: dict[str, Any],
                  bookkeeping: bool, adoption_approved: bool = False) -> dict[str, Any]:
    """The handover ledger, judged by duty id against main (G-09). Hiding duties is never the cheaper path:

    * a duty on main can never be removed, renamed (its id is its identity) or have its status changed except by the
      gate's bookkeeping PR, which may flip a held duty to handed_over and nothing else;
    * a handed_over duty on main can never become anything else;
    * an existing held duty keeps its taken_over_by (not blanked) and its backlog id (which must still exist);
    * a new duty may be disclosed: a held one needs taken_over_by and an open backlog item, and a duty may only
      be created as handed_over by the bookkeeping PR.
    The count of agent-held duties is reported, not ratcheted: disclosing a duty is allowed, hiding one is not.
    """
    if base_handover is None and head_handover is not None:
        # One-time adoption: the ledger is absent at the merge base, so this PR brings it in. Its entries may arrive in
        # any status, and only with the owner's per-SHA approval (the same approval a trust-path PR needs). Once the ledger
        # exists on main, adoption never applies again: deleting the file is a removal, refused below.
        if not adoption_approved:
            return result("gate:handover-ledger", [
                "the handover ledger is adopted by this PR: adoption needs the owner's per-SHA approval (cosmos gate approve)"],
                "")
        held, total = agent_held_count(head_handover)
        return result("gate:handover-ledger", [], f"ledger adopted with the owner's approval: agent-held duties: {held} of {total}")
    base = _duties(base_handover)
    head = _duties(head_handover)
    problems: list[str] = []
    for duty_id, before in base.items():
        after = head.get(duty_id)
        if after is None:
            problems.append(f"{duty_id} is on main and may not be removed (only the bookkeeping PR flips it to handed_over)")
            continue
        if before.get("status") == "handed_over":
            if after.get("status") != "handed_over":
                problems.append(f"{duty_id} is handed_over on main and may not become {after.get('status')}")
            continue
        if after.get("status") == "handed_over" and not bookkeeping:
            problems.append(f"{duty_id} is set handed_over by a PR: only the gate's bookkeeping PR may do that")
        if str(before.get("taken_over_by", "")).strip() and not str(after.get("taken_over_by", "")).strip():
            problems.append(f"{duty_id} lost its taken_over_by (a duty may not be hidden by blanking its mechanism)")
        backlog_id = str(before.get("backlog", ""))
        if backlog_id and backlog_id not in head_backlog:
            problems.append(f"{duty_id} names backlog item {backlog_id}, which is no longer in the backlog")
    for duty_id, duty in head.items():
        if duty_id in base:
            continue
        if duty.get("status") == "handed_over":
            if not bookkeeping:
                problems.append(f"new duty {duty_id} is created handed_over: only the gate's bookkeeping PR may do that")
            continue
        if not str(duty.get("taken_over_by", "")).strip():
            problems.append(f"new duty {duty_id} is held by an agent without taken_over_by")
        backlog_id = str(duty.get("backlog", ""))
        if backlog_id not in head_backlog or head_backlog[backlog_id].get("status") != "open":
            problems.append(f"new duty {duty_id} names no open backlog item ({backlog_id or 'none'})")
    held, total = agent_held_count(head_handover)
    return result("gate:handover-ledger", problems, f"agent-held duties: {held} of {total}")


# --- the bookkeeping PR: only status and done_by (backlog), status and taken_over_by (handover) ----------------------

BACKLOG_BOOKKEEPING_KEYS = {"status", "done_by"}
HANDOVER_BOOKKEEPING_KEYS = {"status", "taken_over_by"}


def bookkeeping_result(item_ids: str | list[str], base_backlog: Optional[str], head_backlog: Optional[str],
                       base_handover: Optional[str], head_handover: Optional[str],
                       changed_files: list[str], base_tiers: Optional[str] = None,
                       head_tiers: Optional[str] = None) -> dict[str, Any]:
    """A bookkeeping PR may change only the status and done_by of the item, or the items, it closes (one PR closes every
    Completes item of a merged PR), and docs/TIERS.md exactly as derived from the backlog (X-050)."""
    wanted = [item_ids] if isinstance(item_ids, str) else list(item_ids)
    item_id = ", ".join(wanted)
    problems: list[str] = []
    allowed_files = {"docs/backlog.json", HANDOVER_PATH, closure.TIERS_PATH}
    if not set(changed_files) <= allowed_files or not changed_files:
        problems.append(f"a bookkeeping PR may change only docs/backlog.json, {HANDOVER_PATH} and {closure.TIERS_PATH} "
                        f"(it changes {', '.join(changed_files) or 'nothing'})")
    base_items = _items(base_backlog)
    head_items = _items(head_backlog)
    if set(base_items) != set(head_items):
        problems.append("a bookkeeping PR may not add or remove backlog items")
    changed_ids = [key for key in head_items if head_items[key] != base_items.get(key)]
    if set(changed_ids) - set(wanted):
        problems.append(f"a bookkeeping PR may change only {item_id}, not "
                        f"{', '.join(sorted(set(changed_ids) - set(wanted)))}")
    for key in changed_ids:
        extra = _changed_keys(base_items.get(key, {}), head_items[key]) - BACKLOG_BOOKKEEPING_KEYS
        if extra:
            problems.append(f"a bookkeeping PR may change only status and done_by; {key} also changes {', '.join(sorted(extra))}")
        if base_items.get(key, {}).get("status") == "done" and head_items[key].get("status") != "done":
            problems.append(f"{key} cannot be reopened by a bookkeeping PR")
    base_duties = _duties(base_handover)
    head_duties = _duties(head_handover)
    if set(base_duties) != set(head_duties):
        problems.append("a bookkeeping PR may not add or remove handover duties")
    changed_duties = [key for key in head_duties if head_duties[key] != base_duties.get(key)]
    if set(changed_duties) - set(wanted):
        problems.append(f"a bookkeeping PR may hand over only the duties it names, not "
                        f"{', '.join(sorted(set(changed_duties) - set(wanted)))}")
    for key in head_duties:
        extra = _changed_keys(base_duties.get(key, {}), head_duties[key]) - HANDOVER_BOOKKEEPING_KEYS
        if extra:
            problems.append(f"a bookkeeping PR may change only status and taken_over_by in the handover ledger; {key} also changes {', '.join(sorted(extra))}")
    if base_tiers is not None:
        derived = closure.tiers_result(base_tiers, head_tiers, head_backlog)
        if derived["status"] != "pass":
            problems.append(derived["tail"])
    return result("gate:bookkeeping", problems, f"only the bookkeeping fields of {item_id} changed")


def _items(text: Optional[str]) -> dict[str, dict[str, Any]]:
    if not text:
        return {}
    return {str(item["id"]): item for item in json.loads(text).get("items", []) if isinstance(item, dict) and "id" in item}


def _changed_keys(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    return {key for key in set(before) | set(after) if before.get(key) != after.get(key)}


# --- the gate's lessons PR: ownership by content, not by branch name (X-005) -----------------------------------------

def lesson_rows_result(base_memory: Optional[str], head_memory: Optional[str], changed: list[str]) -> dict[str, Any]:
    """A lessons PR may ONLY append lines to cosmos-memory.jsonl, each a gate lesson (kind "lesson", provenance harness
    "cosmos-gate"). Anything else on the lessons branch is an ordinary PR, which needs a claim, or is refused."""
    problems: list[str] = []
    if list(changed) != [MEMORY_PATH]:
        problems.append(f"a lessons PR may change only {MEMORY_PATH} (it changes {', '.join(changed) or 'nothing'})")
    base = base_memory or ""
    head = head_memory or ""
    if not head.startswith(base):
        problems.append("a lessons PR may only append lines (no edit, no deletion)")
    else:
        added = [line for line in head[len(base):].splitlines() if line.strip()]
        if not added:
            problems.append("a lessons PR must append at least one lesson")
        for line in added:
            try:
                row = json.loads(line)
            except ValueError:
                problems.append("a lessons PR appends a line that is not JSON")
                continue
            provenance = row.get("provenance") if isinstance(row, dict) else None
            if not isinstance(row, dict) or row.get("kind") != "lesson" or not isinstance(provenance, dict)                     or provenance.get("harness") != "cosmos-gate":
                problems.append("a lessons PR may append only gate lessons (kind lesson, harness cosmos-gate)")
                break
    return result("gate:lessons-only", problems, f"only gate lessons were appended to {MEMORY_PATH}")

