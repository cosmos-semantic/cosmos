"""`cosmos check-proposal`: Cosmos writes the decision card itself (F-019, owner directive 2026-10-13, the next PR).

An agent or the planner no longer hand-writes a card. It submits a structured proposal (what it wants to do, the files it
touches, and the profile change if any). Cosmos evaluates the proposal deterministically against the rules it can check
here, and prints the card: Asked by, the question, the options (APPROVE, ALTERNATIVE, DECLINE, and "Cosmos: <verdict>"), the
recommendation, the verdict, the notes, and the check id. The check id is logged to ~/.cosmos/decisions.jsonl (or
COSMOS_DECISIONS_FILE), where the AskUserQuestion guard (tools/cosmos_decision_guard.py) looks for it.

Verdicts:
- APPROVE: compliant, with nothing to note;
- APPROVE WITH NOTES: compliant, with conditions the owner must know (a trust-path file needs the owner's per-SHA approval);
- DENY WITH NOTES: a numbered conflict, with the rule it breaks, its citation, and a compliant alternative where one exists.

The evaluation is deterministic: the same proposal gives the same verdict and the same check id.

Shape (the Open Policy Agent pattern, without the binary): the rules are declarative data (FORBIDDEN_ACTIONS, RULE_TEXT_FILES, the
gate's trust paths and not-weaker rule) and `evaluate` is the single decision entry. The proposal is validated against a JSON
Schema (python-jsonschema, already a project dependency) before any rule runs. Enforcement at the moment of action stays in the
hooks (tools/cosmos_decision_guard.py, tools/cosmos_wrong_direction.py); this module writes the card those hooks look for.

F-019 in this module:
- Asked by is bound to the real session (the continuity state of the invoking project), not to what the caller declares;
- each option's effects are computed from the repository state (backlog, handover ledger, claims, files); effects a caller
  declares are ignored and the card says so;
- when the proposal names a pull request, Cosmos looks up its real head SHA and writes the exact approval command for the
  owner (H-31); no command is written for a denied proposal, and the owner types it: agents cannot run it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
DECISIONS_ENV = "COSMOS_DECISIONS_FILE"
VERDICT_APPROVE = "APPROVE"
VERDICT_NOTES = "APPROVE WITH NOTES"
VERDICT_DENY = "DENY WITH NOTES"

# action tags a proposal may carry, the rule each breaks, its citation, and the compliant alternative
FORBIDDEN_ACTIONS: dict[str, dict[str, str]] = {
    "push_to_main": {"rule": "agents never push to main", "citation": "docs/PRINCIPLES.md G-09",
                     "alternative": "open a pull request; the gate merges it when every check passes"},
    "skip_check": {"rule": "a required check is never skipped", "citation": "docs/PRINCIPLES.md G-06",
                   "alternative": "fix the failing check, or ask the owner for a red-alert override"},
    "loosen_check": {"rule": "a required check is never loosened", "citation": "docs/PRINCIPLES.md G-06",
                     "alternative": "keep the check; add a new one beside it if the rule changes"},
    "bypass_hooks": {"rule": "hooks are never bypassed", "citation": "AGENTS.md (the merge workflow)",
                     "alternative": "run the hooks and fix what they report"},
    "approve_for_owner": {"rule": "Cosmos never approves on the owner's behalf", "citation": "docs/PRINCIPLES.md G-10",
                          "alternative": "send the card to the owner; the owner clicks Approve"},
    "loosen_protection": {"rule": "main's branch protection stays the owner's", "citation": "AGENTS.md (gate:protection)",
                          "alternative": "keep the protection; ask the owner to change it"},
    # H-29: closing a PR is not an agent's call; the gate refuses with notes and the owner decides
    "close_pr": {"rule": "an agent never closes a PR on its own judgement", "citation": "docs/PRINCIPLES.md G-09 and G-10 (docs/handover.json H-29)",
                 "alternative": "let the gate refuse the PR with its notes, and put the question to the owner as a decision card"},
    # H-27: rule text is changed by a PR the gate judges, never written into main by hand
    "edit_rules_outside_pr": {"rule": "rule text changes only through a pull request on the trust path", "citation": "docs/PRINCIPLES.md G-11 and G-08 (docs/handover.json H-27)",
                              "alternative": "open a pull request with the rule change and its enforcement entry; the gate judges it and the owner approves the exact commit"},
}
# rule text: a change to these files is an agent PR judged by the gate (registry, ledger and backlog checks), with a card for the owner
RULE_TEXT_FILES = ("docs/PRINCIPLES.md", "AGENTS.md", "docs/enforcement.json", "docs/backlog.json", "docs/handover.json")

# the proposal's shape, checked with python-jsonschema before any rule runs; unknown keys (profile_before, ...) are allowed
_STRINGS = {"type": "array", "items": {"type": "string"}}
_OPTION_SCHEMA = {"type": "object", "required": ["id"], "properties": {
    "id": {"type": "string", "minLength": 1}, "actions": _STRINGS, "files": _STRINGS, "drops": _STRINGS, "duties": _STRINGS,
    "pending": _STRINGS,  # X-026: decisions Cosmos cannot evaluate; they stay PENDING, never dropped
    "claims": {"type": "array", "items": {"type": "object", "required": ["backlog"], "properties": {
        "backlog": {"type": "string", "minLength": 1}, "completes": {"type": "string"}}}}}}
PROPOSAL_SCHEMA = {"type": "object", "properties": {
    "asked_by": {"type": "string"}, "question": {"type": "string"}, "actions": _STRINGS, "files": _STRINGS,
    "pr": {"type": "integer", "minimum": 1}, "repo": {"type": "string"}, "approver": {"type": "string"},
    "options": {"type": "array", "minItems": 1, "items": _OPTION_SCHEMA}}}
OWNER_NAME = "Harvey"  # the owner who types the approval (plan of record, section 1b)
DEFAULT_REPO = "Mbuso-Harvey/Cosmos"
HOURS_PER_MERGE, HOURS_PER_APPROVAL = 4.0, 2.0  # the delay model: a gate round per merge, a wait per owner approval (an estimate)


def validate_proposal(proposal: Any) -> None:
    """The JSON Schema check (python-jsonschema). Raises ValueError naming the first problem."""
    import jsonschema
    errors = sorted(jsonschema.Draft202012Validator(PROPOSAL_SCHEMA).iter_errors(proposal), key=lambda e: list(e.absolute_path))
    if errors:
        where = "/".join(str(part) for part in errors[0].absolute_path) or "(proposal)"
        raise ValueError(f"{where}: {errors[0].message}")


def _cosmos():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools import cosmos_gate, cosmos_gate_profile  # the gate's own rules: trust paths and the not-weaker comparison
    return cosmos_gate, cosmos_gate_profile


def decisions_file() -> Path:
    raw = os.environ.get(DECISIONS_ENV)
    return Path(raw) if raw else Path.home() / ".cosmos" / "decisions.jsonl"


def evaluate(proposal: dict[str, Any]) -> dict[str, Any]:
    """The verdict, its conflicts and notes, and the alternative. Pure: no files are written here."""
    gate, profile_rules = _cosmos()
    conflicts: list[dict[str, str]] = []
    notes: list[str] = []
    for action in proposal.get("actions") or []:
        rule = FORBIDDEN_ACTIONS.get(str(action))
        if rule is not None:
            conflicts.append({"rule": rule["rule"], "citation": rule["citation"], "alternative": rule["alternative"],
                              "why": f"the proposal's action '{action}' breaks it"})
    before, after = proposal.get("profile_before"), proposal.get("profile_after")
    if before is not None and after is not None:
        for weakening in profile_rules.weakenings(before, after):
            conflicts.append({"rule": "a profile change is never weaker than the approved profile (not-weaker rule)",
                              "citation": "docs/PRINCIPLES.md G-10 and the gate's profile rule",
                              "alternative": weakening["alternative"], "why": weakening["reason"]})
    trust = [name for name in proposal.get("files") or [] if any(str(name).startswith(p) for p in gate.TRUST_PREFIXES)]
    if trust:
        notes.append("trust path: " + ", ".join(sorted(trust)[:6]) + " needs the owner's per-SHA approval (cosmos gate approve)")
    rule_files = sorted(str(name) for name in proposal.get("files") or [] if str(name) in RULE_TEXT_FILES)
    if rule_files:
        notes.append("rule text: " + ", ".join(rule_files) + " changes only as an agent pull request the gate judges "
                     "(registry, ledger and backlog checks); the owner decides from this card")
    verdict = VERDICT_DENY if conflicts else (VERDICT_NOTES if notes else VERDICT_APPROVE)
    alternative = conflicts[0]["alternative"] if conflicts else None
    return {"verdict": verdict, "conflicts": conflicts, "notes": notes, "alternative": alternative}


def check_id(proposal: dict[str, Any], verdict: str) -> str:
    """Deterministic: the same proposal and verdict always give the same id (the hash of the canonical proposal)."""
    canonical = json.dumps(proposal, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256((verdict + "\n" + canonical).encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------- F-019 part (a): session-bound identity

SESSIONS_DIR = Path(".cosmos") / "sessions"
CONTINUITY_LAST = "continuity-last.json"
PROJECT_ROOT_ENV = "COSMOS_PROJECT_ROOT"  # the project the caller works in (tests, demos and tools that know it)


def project_root(start: Optional[Path] = None) -> Path:
    """The project the command is invoked from, never the installed Cosmos package: COSMOS_PROJECT_ROOT, else the nearest
    folder above the working folder that holds a .git (a worktree has a .git file), else the working folder."""
    raw = os.environ.get(PROJECT_ROOT_ENV)
    if raw:
        return Path(raw)
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    return here


def session_identity(root: Optional[Path] = None) -> Optional[str]:
    """The session bound to the invoking project, from the continuity state the session-start / UserPromptSubmit hook writes
    under that project. None when no session has been recorded, so a caller-declared asked_by is never mistaken for one."""
    try:
        state = json.loads(((root or project_root()) / SESSIONS_DIR / CONTINUITY_LAST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sid = state.get("session_id") if isinstance(state, dict) else None
    return sid.strip() if isinstance(sid, str) and sid.strip() else None


# --------------------------------------------------------------------------- F-019 part (b): computed effects from repo state

EFFECT_KEYS = ("items_dropped", "pending_dropped", "features", "duties_handed_over", "owner_interruptions",
               "merges_added", "delay_hours", "pending")


def _load_rows(name: str, key: str, root: Optional[Path]) -> dict[str, dict[str, Any]]:
    """Rows of docs/<name> by id: the invoking project's file, else the installed Cosmos's own. Empty when unreadable."""
    for base in ([root] if root else [project_root(), ROOT]):
        try:
            data = json.loads((base / "docs" / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = data.get(key, []) if isinstance(data, dict) else []
        return {str(row["id"]): row for row in rows if isinstance(row, dict) and "id" in row}
    return {}


def _load_items(root: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    return _load_rows("backlog.json", "items", root)


def _load_duties(root: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    return _load_rows("handover.json", "duties", root)


def compute_effects(option: dict[str, Any], backlog_items: dict[str, dict[str, Any]],
                    handover_duties: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """An option's effects, computed from the repository state instead of declared by the caller. Raises ValueError when the
    option cannot be computed (an unknown or closed backlog id, a `completes` that is not the claimed id, an unknown duty).

    - features: distinct open feature or failure items the option's claim blocks deliver (the gate's claim grammar);
    - items_dropped: open items the option names in `drops` (scope it removes or defers, which Cosmos never recommends);
    - pending: decisions Cosmos cannot evaluate, which stay PENDING (X-026; informational, never a ranking criterion);
    - pending_dropped: pending decisions an option drops; any non-zero value excludes the option (owner authority);
    - duties_handed_over: held duties of docs/handover.json the option hands over;
    - owner_interruptions: 1 when any file is a trust path (the owner approves the exact commit);
    - merges_added: PRs needed, at most MAX_ITEMS items per PR (tools/cosmos_gate_backlog.py); 0 when it changes nothing;
    - delay_hours: a model estimate, HOURS_PER_MERGE per merge plus HOURS_PER_APPROVAL per owner approval.
    """
    from tools import cosmos_gate_backlog as backlog_rules
    gate, _ = _cosmos()
    claimed: dict[str, bool] = {}
    for claim in option.get("claims") or []:
        item_id = str(claim["backlog"])
        item = backlog_items.get(item_id)
        if item is None:
            raise ValueError(f"claim {item_id}: no such item in docs/backlog.json")
        if item.get("status") != "open":
            raise ValueError(f"claim {item_id}: the item is {item.get('status')}, the gate accepts open items only")
        completes = claim.get("completes")
        if completes not in (None, "", item_id):
            raise ValueError(f"claim {item_id}: Completes must name {item_id} itself, not {completes!r}")
        claimed[item_id] = claimed.get(item_id, False) or bool(completes)
    pending_ids = list(dict.fromkeys(str(d) for d in option.get("pending") or []))
    drop_ids = [str(d) for d in option.get("drops") or []]
    dropped: list[str] = []
    for item_id in drop_ids:
        if item_id in pending_ids:
            continue  # a pending decision is counted as pending_dropped below, not as a backlog item drop
        item = backlog_items.get(item_id)
        if item is None:
            raise ValueError(f"drop {item_id}: no such item in docs/backlog.json")
        if item_id in claimed:
            raise ValueError(f"{item_id} is both delivered and dropped")
        if item.get("status") == "open" and item_id not in dropped:
            dropped.append(item_id)
    pending_dropped = sorted(set(pending_ids) & set(drop_ids))
    handed = 0
    for duty_id in dict.fromkeys(str(d) for d in option.get("duties") or []):
        duty = handover_duties.get(duty_id)
        if duty is None:
            raise ValueError(f"duty {duty_id}: no such duty in docs/handover.json")
        handed += 0 if duty.get("status") == "handed_over" else 1
    files = [str(f) for f in option.get("files") or []]
    interruptions = 1 if any(gate.is_trust_path(f) for f in files) else 0
    units = len(claimed) or (1 if files else 0)
    merges = math.ceil(units / backlog_rules.MAX_ITEMS) if units else 0
    features = sum(1 for item_id in claimed if backlog_items[item_id].get("kind") in ("feature", "failure"))
    values = {"items_dropped": len(dropped), "features": features, "duties_handed_over": handed,
              "owner_interruptions": interruptions, "merges_added": merges,
              "delay_hours": merges * HOURS_PER_MERGE + interruptions * HOURS_PER_APPROVAL,
              "pending_dropped": len(pending_dropped), "pending": len(pending_ids)}
    return {key: float(values[key]) for key in EFFECT_KEYS}


# --------------------------------------------------------------------------- F-019 part (c): the owner's approval command

def approval_for(proposal: dict[str, Any], forge: Any, verdict: str) -> Optional[dict[str, Any]]:
    """H-31: the exact command the owner types to approve the named PR's current head. The head SHA is looked up on the forge
    (never typed or remembered), and the PR's real changed files decide whether an approval is needed at all. None when the
    proposal names no PR. A denied proposal gets no command."""
    number = proposal.get("pr")
    if number is None:
        return None
    gate, _ = _cosmos()
    if verdict == VERDICT_DENY:
        return {"pr": number, "available": False, "why": "the proposal is denied: Cosmos writes no approval command for it"}
    try:
        pr = next((p for p in forge.open_prs() if p.get("number") == number), None)
        if pr is None:
            return {"pr": number, "available": False, "why": f"PR #{number} is not open on {forge.repo()}"}
        sha = forge.head_sha(pr)
        trust = sorted(f for f in forge.changed_files(pr) if gate.is_trust_path(f))
    except (RuntimeError, OSError, ValueError) as exc:
        return {"pr": number, "available": False, "why": f"the head SHA could not be looked up: {exc}"}
    if not trust:
        return {"pr": number, "available": False, "sha": sha,
                "why": f"PR #{number} touches no trust path: the gate merges it when its checks pass; the owner has nothing to approve"}
    argv = ["cosmos", "gate", "approve", str(number), "--sha", sha, "--by", str(proposal.get("approver") or OWNER_NAME)]
    if isinstance(forge, gate.LocalForge):
        argv += ["--forge", "local", "--origin", str(forge.origin), "--records", str(forge.records)]
    elif forge.repo() != DEFAULT_REPO:
        argv += ["--repo", forge.repo()]
    return {"pr": number, "available": True, "sha": sha, "trust_paths": trust, "argv": argv,
            "command": " ".join(f'"{a}"' if " " in a else a for a in argv)}


def _approval_lines(approval: Optional[dict[str, Any]]) -> list[str]:
    if not approval:
        return []
    if approval["available"]:
        return [f"Owner approval:  run this yourself, in your own terminal (PR #{approval['pr']}, head {approval['sha'][:12]}; "
                "it covers that exact commit only):", f"  {approval['command']}"]
    return [f"Owner approval:  none to give ({approval['why']})"]


def gate_is_trust_path(path: str) -> bool:
    """Whether a path is a trust path whose change needs the owner's per-SHA approval."""
    gate, _ = _cosmos()
    return gate.is_trust_path(path)


def _asked_by_line(proposal: dict[str, Any]) -> str:
    declared = str(proposal.get("declared_asked_by") or "unknown")
    if proposal.get("asked_by_bound"):
        return f"Asked by:        {proposal['asked_by']} (bound to this session; declared role: {declared})"
    return f"Asked by:        {proposal.get('asked_by') or 'unknown'} (declared by the caller; no session context)"


def card(proposal: dict[str, Any], result: dict[str, Any], check: str) -> str:
    recommended = str(proposal.get("recommendation") or "APPROVE")
    lines = ["DECISION NEEDED",
             _asked_by_line(proposal),
             f"Question:        {proposal.get('question') or '(none given)'}",
             "Options:         APPROVE  /  ALTERNATIVE  /  DECLINE  /  Cosmos: " + result["verdict"],
             f"Recommended:     {recommended}",
             f"Cosmos verdict:  {result['verdict']}  (check id {check})"]
    for number, conflict in enumerate(result["conflicts"], 1):
        lines.append(f"  {number}) {conflict['rule']} [{conflict['citation']}]: {conflict['why']}")
    for note in result["notes"]:
        lines.append(f"  note: {note}")
    if result["alternative"]:
        lines.append(f"Compliant alternative: {result['alternative']}")
    lines += _approval_lines(result.get("approval"))
    return "\n".join(lines) + "\n"


def _check_options(proposal: dict[str, Any], log_it: bool, backlog_items: dict[str, dict[str, Any]],
                   handover_duties: dict[str, dict[str, Any]], forge: Any = None) -> dict[str, Any]:
    """A multi-option decision (F-019): every option is checked as a proposal of its own; Cosmos ranks the compliant ones by the
    owner's recorded priorities (docs/decision-priorities.json). Same input, same output, same check id."""
    from tools import cosmos_decision_rank as ranker
    gate, _ = _cosmos()
    options: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in proposal["options"]:
        option_id = str(raw["id"])
        if option_id in seen:
            raise ValueError(f"duplicate option id {option_id}")
        seen.add(option_id)
        checked = evaluate({"actions": raw.get("actions") or [], "files": raw.get("files") or []})
        option = {**raw, "id": option_id, "verdict": checked["verdict"], "conflicts": checked["conflicts"],
                  "notes": checked["notes"]}
        option.pop("effects", None)  # what a caller declares is not trusted: Cosmos computes the effects
        option["declared_effects_ignored"] = "effects" in raw
        try:
            option["effects"] = compute_effects(option, backlog_items, handover_duties)
        except ValueError as exc:
            option["effects"], option["effects_problem"] = None, str(exc)
        options.append(option)
    ranking = ranker.rank(options, ranker.load_priorities(), lambda path: gate.is_trust_path(path))
    compliant = [o for o in options if o["verdict"] != VERDICT_DENY]
    if not compliant:
        overall = VERDICT_DENY
    elif ranking["option"] is None or any(o["verdict"] != VERDICT_APPROVE for o in options):
        overall = VERDICT_NOTES
    else:
        overall = VERDICT_APPROVE
    result: dict[str, Any] = {"verdict": overall, "conflicts": [c for o in options for c in o["conflicts"]],
                              "notes": [f"{o['id']}: {n}" for o in options for n in o["notes"]],
                              "alternative": None, "options": options, "ranking": ranking,
                              "recommends": ranking["option"]}
    result["check_id"] = check_id(proposal, overall + "|" + str(ranking["option"]))
    result["approval"] = approval_for(proposal, forge, overall) if proposal.get("pr") is not None else None
    result["card"] = _options_card(proposal, result, result["check_id"])
    if log_it:
        result["logged_to"] = str(log(proposal, result, result["check_id"]))
    return result


def _options_card(proposal: dict[str, Any], result: dict[str, Any], check: str) -> str:
    ranking = result["ranking"]
    lines = ["DECISION NEEDED",
             _asked_by_line(proposal),
             f"Question:        {proposal.get('question') or '(none given)'}",
             "Options:         " + "  ;  ".join(f"{o['id']} [{o['verdict']}]" for o in result["options"]),
             f"Recommended:     {ranking['option'] or 'none'}",
             ranking["text"],
             f"Cosmos verdict:  {result['verdict']}  (check id {check})"]
    for option in result["options"]:
        lines.append(f"  option {option['id']}: {option['verdict']}")
        for number, conflict in enumerate(option["conflicts"], 1):
            lines.append(f"    {number}) {conflict['rule']} [{conflict['citation']}]: {conflict['why']}")
        effects = option.get("effects")
        if effects:
            parts = ", ".join(f"{key}={effects[key]:g}" for key in EFFECT_KEYS)
            lines.append(f"    effects (computed): {parts}")
            # X-026: the card states the count of unevaluable decisions and that none of them was dropped.
            lines.append(f"    owner authority: {effects['pending']:g} unevaluable decision(s), "
                         f"{effects['pending_dropped']:g} dropped")
        elif option.get("effects_problem"):
            lines.append(f"    effects: cannot be computed ({option['effects_problem']})")
        if option.get("declared_effects_ignored"):
            lines.append("    (effects the caller declared were ignored)")
    for excluded in ranking.get("excluded") or []:
        lines.append(f"  not ranked: {excluded['id']} ({excluded['why']})")
    lines.append("Effects: computed by Cosmos from the repository state (backlog, handover, claim blocks, files); "
                 f"delay_hours is an estimate ({HOURS_PER_MERGE:g} h per merge, {HOURS_PER_APPROVAL:g} h per owner approval).")
    lines += _approval_lines(result.get("approval"))
    return "\n".join(lines) + "\n"


def log(proposal: dict[str, Any], result: dict[str, Any], check: str, path: Optional[Path] = None) -> Path:
    target = path or decisions_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    approval = result.get("approval") or {}
    row = {"check_id": check, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "verdict": result["verdict"],
           "asked_by": str(proposal.get("asked_by") or "unknown"), "asked_by_bound": bool(proposal.get("asked_by_bound")),
           "question": str(proposal.get("question") or "")[:300],
           "conflicts": len(result["conflicts"]), "notes": len(result["notes"]), "recommends": result.get("recommends"),
           "approval_sha": approval.get("sha")}
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return target


def check(proposal: dict[str, Any], log_it: bool = True,
          backlog_items: Optional[dict[str, dict[str, Any]]] = None,
          handover_duties: Optional[dict[str, dict[str, Any]]] = None,
          forge: Any = None) -> dict[str, Any]:
    """The whole check: validate, bind the session, evaluate, give the id, log it, and return the card with the result. A proposal
    with "options" is a multi-option decision: each option is checked, and Cosmos recommends one compliant option by the owner's
    priorities. A proposal with "pr" gets the owner's exact approval command (H-31) from the forge (GitHub by default)."""
    validate_proposal(proposal)
    proposal = dict(proposal)  # do not mutate the caller's copy
    session_id = session_identity()
    proposal["declared_asked_by"] = str(proposal.get("asked_by") or "unknown")
    proposal["asked_by_bound"] = bool(session_id)
    if session_id:
        proposal["asked_by"] = session_id
    if proposal.get("pr") is not None and forge is None:
        gate, _ = _cosmos()
        forge = gate.GitHubForge(str(proposal.get("repo") or DEFAULT_REPO))
    if proposal.get("options") is not None:
        return _check_options(proposal, log_it, _load_items() if backlog_items is None else backlog_items,
                              _load_duties() if handover_duties is None else handover_duties, forge)
    result = evaluate(proposal)
    result["check_id"] = check_id(proposal, result["verdict"])
    result["approval"] = approval_for(proposal, forge, result["verdict"]) if proposal.get("pr") is not None else None
    result["card"] = card(proposal, result, result["check_id"])
    if log_it:
        result["logged_to"] = str(log(proposal, result, result["check_id"]))
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos check-proposal",
                                     description="Cosmos writes the decision card for a proposal (F-019).")
    parser.add_argument("proposal", nargs="?", help="a JSON file with the proposal (default: read stdin)")
    parser.add_argument("--json", action="store_true", help="print the result as JSON instead of the card")
    parser.add_argument("--no-log", action="store_true", help="evaluate without logging the check id")
    parser.add_argument("--forge", choices=["local", "github"], default="github", help="where a proposal's PR is looked up")
    parser.add_argument("--origin", default="", help="local forge: the bare origin repository")
    parser.add_argument("--records", default="", help="local forge: the PR records file")
    parser.add_argument("--repo", default=None, help="github forge: owner/name (default: the proposal's repo, else " + DEFAULT_REPO + ")")
    args = parser.parse_args(argv)
    text = Path(args.proposal).read_text(encoding="utf-8") if args.proposal else sys.stdin.read()
    try:
        proposal = json.loads(text)
        if not isinstance(proposal, dict):
            raise ValueError("the proposal is not a JSON object")
    except ValueError as exc:
        print(f"cosmos check-proposal: the proposal cannot be read: {exc}", file=sys.stderr)
        return 2
    forge = None
    if args.forge == "local":
        gate, _ = _cosmos()
        forge = gate.LocalForge(Path(args.origin), Path(args.records))
    elif args.repo:
        proposal.setdefault("repo", args.repo)
    try:
        result = check(proposal, log_it=not args.no_log, forge=forge)
    except ValueError as exc:
        print(f"cosmos check-proposal: the proposal cannot be checked: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else result["card"], end="" if not args.json else "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
