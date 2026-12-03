"""Feature-first, enforced by the merge gate (docs/PRINCIPLES.md G-05; AGENTS.md "Feature-first rule").

Every labelled PR declares ``Backlog: <F-|X-|P- id>``, ``Now possible: <sentence>`` and ``Proof: <command>``. The gate
refuses a PR that lacks one ("no capability claimed"), that names an item which is not open (on the PR head AND on
main), that is a peripheral item while feature or failure items are open (unless the owner approves an exception), or
whose Proof is not a required check the gate ran and passed for this SHA. Only the gate marks an item done: a PR that
changes an item to done is refused, and after a successful merge the gate marks the item done and records the PR, the
SHA and the date. All functions here are pure; the gate (tools/cosmos_gate.py) supplies the file contents.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

BACKLOG_PATH = "docs/backlog.json"
ITEM_ID = re.compile(r"^(F|X|P)-\d+$")
BLOCKING_KINDS = ("feature", "failure")  # while any of these is open, a peripheral item waits
MAX_ITEMS = 5  # owner directive 2026-10-13: a PR delivers several features (2-5), each proven; the gate allows up to five
_CLAIM_LINE = re.compile(r"^[ \t]*(Backlog|Completes|Now possible|Proof):[ \t]*(\S.*?)[ \t]*$")
_CLAIM_KEYS = {"Completes": "completes", "Now possible": "now_possible", "Proof": "proof"}


def normal(text: Optional[str]) -> str:
    """Line endings as the gate reads them: \\n only. A PR body written on Windows arrives with \\r\\n (X-009), and a
    \\r left at the end of a claim would fail the item id check."""
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def claims(body: Optional[str]) -> list[dict[str, Optional[str]]]:
    """The claim blocks a PR body declares, one per item (owner directive 2026-10-13: several items per PR). A block is a
    Backlog line (the item it advances) and the Now possible, Proof and Completes lines after it, up to the next Backlog
    line. Lines before the first Backlog belong to the first block, so a body may list them in any order."""
    blocks: list[dict[str, Optional[str]]] = []
    current: Optional[dict[str, Optional[str]]] = None
    before_first: dict[str, Optional[str]] = {}
    for line in normal(body).split("\n"):
        match = _CLAIM_LINE.match(line)
        if not match:
            continue
        label, value = match.group(1), match.group(2)
        if label == "Backlog":
            current = {"backlog": value, "completes": None, "now_possible": None, "proof": None}
            blocks.append(current)
            for key, found in before_first.items():  # the first block takes the lines that came before it
                if current[key] is None:
                    current[key] = found
            before_first = {}
            continue
        key = _CLAIM_KEYS[label]
        target = current if current is not None else before_first
        if target.get(key) is None:
            target[key] = value
    return blocks


def declared(body: Optional[str]) -> dict[str, Optional[str]]:
    """The first claim block of a PR body (the one-item form), with the keys backlog, completes, now_possible and proof
    (None where missing). The gate checks every block through claims()."""
    blocks = claims(body)
    if blocks:
        return blocks[0]
    return {"backlog": None, "completes": None, "now_possible": None, "proof": None}


def claim_refusals(body: Optional[str]) -> list[str]:
    """Missing or malformed declarations, for every item the body declares. Each reason starts with 'no capability
    claimed' and names the item it is about, so a refused PR says which item failed."""
    blocks = claims(body)
    if not blocks:
        return ["no capability claimed: the PR body needs a 'Backlog:' line naming an open F-, X- or P- item from "
                "docs/backlog.json, a 'Now possible:' line and a 'Proof:' line naming the demo or test that shows it"]
    reasons: list[str] = []
    if len(blocks) > MAX_ITEMS:
        reasons.append(f"too many items: the PR declares {len(blocks)}; a PR delivers at most {MAX_ITEMS}")
    seen: set[str] = set()
    for number, block in enumerate(blocks, 1):
        item = block["backlog"]
        if not item or not ITEM_ID.match(item):
            reasons.append(f"no capability claimed: item {number} needs a 'Backlog:' line naming an open F-, X- or P- item "
                           "from docs/backlog.json")
            label = f"item {number}"
        else:
            label = item
            if item in seen:
                reasons.append(f"no capability claimed: {item} is declared twice in the PR body")
            seen.add(item)
        if block["completes"] and block["completes"] != item:
            # X-030: AGENTS.md says Completes names the block's own Backlog id. A block that completes another item
            # would close an item whose own claim (what is now possible, and its proof) was never declared
            reasons.append(f"no capability claimed: {label} has 'Completes: {block['completes']}', which is not the block's "
                           f"own Backlog id; Completes must name {item or 'the block' + chr(39) + 's Backlog id'}")
        if not block["now_possible"]:
            reasons.append(f"no capability claimed: {label} needs a 'Now possible:' line (what a user can do now that they "
                           "could not before, or a user-visible failure removed)")
        if not block["proof"]:
            reasons.append(f"no capability claimed: {label} needs a 'Proof:' line naming the demo or test command that "
                           "shows it")
    return reasons


def parse_backlog(text: Optional[str]) -> dict[str, dict[str, Any]]:
    """Items by id. A missing file is an empty backlog; an unreadable file is an error (never silently empty)."""
    if not text:
        return {}
    data = json.loads(normal(text))
    items = data.get("items", []) if isinstance(data, dict) else []
    return {str(item["id"]): item for item in items if isinstance(item, dict) and "id" in item}


def done_refusals(base_text: Optional[str], head_text: Optional[str], adoption_approved: bool = False) -> list[str]:
    """A PR that makes an item done is refused: only the gate marks items done. A PR that brings the backlog in (absent at
    the merge base) is an adoption: its items may arrive in any status only with the owner's per-SHA approval (X-006)."""
    if base_text is None and head_text is not None:
        if adoption_approved:
            return []
        arriving = [item_id for item_id, item in parse_backlog(head_text).items() if item.get("status") != "open"]
        if arriving:
            return [f"the backlog is adopted by this PR: items may arrive open only, unless the owner approves the adoption "
                    f"(cosmos gate approve): {', '.join(arriving[:6])} arrive as done"]
        return []
    base = parse_backlog(base_text)
    head = parse_backlog(head_text)
    reasons = []
    for item_id, item in head.items():
        if item.get("status") == "done" and base.get(item_id, {}).get("status") != "done":
            reasons.append(f"the PR marks {item_id} done: only the gate marks a backlog item done, after a merge")
    return reasons


def item_checks(head_text: Optional[str], base_text: Optional[str], item_id: Optional[str], approved: bool,
                proof: Optional[str], proof_step: Optional[str], ran_pass: dict[str, bool]) -> list[dict[str, Any]]:
    """The backlog's required checks for one PR. Each is a result dict like the other required checks.

    ``proof_step`` is the name of the required check the Proof line matches (None when it matches none), and
    ``ran_pass`` maps required check names to whether they ran and passed for this SHA."""
    head = parse_backlog(head_text)
    base = parse_backlog(base_text)
    results: list[dict[str, Any]] = []

    def result(name: str, ok: bool, tail: str) -> None:
        # the item id leads every tail: with several items per PR, a refused check names the item it is about
        results.append({"name": name, "kind": "required", "class": "backlog", "status": "pass" if ok else "fail",
                        "seconds": 0.0, "tail": f"{item_id}: {tail}"})

    item = head.get(item_id or "")
    if item is None:
        result("backlog:item", False, f"no capability claimed: {item_id} is not in {BACKLOG_PATH} at this head")
        return results
    if item.get("status") != "open" or base.get(item_id, {}).get("status") == "done":
        result("backlog:item", False, f"no capability claimed: {item_id} is not open (it is done)")
        return results
    result("backlog:item", True, f"{item_id} ({item.get('kind')}) is open: {item.get('title', '')}")

    if item.get("kind") == "peripheral":
        blockers = [key for key, other in head.items()
                    if other.get("kind") in BLOCKING_KINDS and other.get("status") == "open"]
        if blockers and not approved:
            result("backlog:peripheral", False,
                   f"peripheral {item_id} waits while feature or failure items are open: {', '.join(blockers[:6])} "
                   "(the owner can approve an exception: cosmos gate approve)")
        else:
            result("backlog:peripheral", True, "no feature or failure item blocks this peripheral item"
                   if not blockers else "owner-approved exception to the peripheral rule")

    if proof_step is None:
        result("backlog:proof", False, "no capability claimed: the Proof line must name a demo or test the gate runs "
                                       f"as a required check (got: {proof or 'nothing'})")
    elif not ran_pass.get(proof_step, False):
        result("backlog:proof", False, f"the Proof check {proof_step} did not run and pass for this SHA")
    else:
        result("backlog:proof", True, f"the Proof check {proof_step} ran and passed for this SHA")
    return results


def backlog_order(text: Optional[str]) -> Any:
    """The top-level `order` of a backlog text, as written (None when absent). Any change to it is a change to the backlog."""
    if not text:
        return None
    data = json.loads(normal(text))
    return data.get("order") if isinstance(data, dict) else None


def proof_change_result(base_text: Optional[str], head_text: Optional[str], approved: bool) -> dict[str, Any]:
    """X-007: an item that is on main keeps its proof unless the owner approves that change for this SHA. The proof is what
    the gate measures the item by, so changing it changes what counts as done, and a PR may not weaken it on its own.
    F-009: the owner's parking (`parked` on any item) and the top-level `order` are approved the same way."""
    base = parse_backlog(base_text)
    head = parse_backlog(head_text)
    changed = sorted(item_id for item_id, item in base.items()
                     if item_id in head and head[item_id].get("proof") != item.get("proof"))
    parked = sorted(item_id for item_id in set(base) | set(head)
                    if base.get(item_id, {}).get("parked") != head.get(item_id, {}).get("parked"))
    order_changed = backlog_order(base_text) != backlog_order(head_text)
    if not changed and not parked and not order_changed:
        tail = "no proof on main was changed"
        status = "pass"
    elif not parked and not order_changed:
        if approved:
            tail = f"the owner approved the proof change of {', '.join(changed)} for this SHA"
            status = "pass"
        else:
            tail = (f"changing the proof of an item on main needs the owner's per-SHA approval (cosmos gate approve): "
                    f"{', '.join(changed)}")
            status = "fail"
    else:
        what = []
        if changed:
            what.append(f"the proof of {', '.join(changed)}")
        if parked:
            what.append(f"the parked mark of {', '.join(parked)}")
        if order_changed:
            what.append("the top-level order")
        if approved:
            tail = f"the owner approved these backlog changes for this SHA: {'; '.join(what)}"
            status = "pass"
        else:
            tail = f"changing {'; '.join(what)} needs the owner's per-SHA approval (cosmos gate approve)"
            status = "fail"
    return {"name": "backlog:proof-change", "kind": "required", "class": "backlog", "status": status, "seconds": 0.0,
            "tail": tail}


def proof_keys(argv: list[str]) -> list[str]:
    """What in a Proof line identifies a required check: its script or test-module path (argv after the interpreter)."""
    return [part for part in argv[1:] if ("/" in part or "." in part) and not part.startswith("-")]


def proof_match(proof: Optional[str], steps: list[dict[str, Any]]) -> Optional[str]:
    """The name of the required check the Proof line names, or None. Only required steps count; the gate never runs
    shell text taken from a PR body.

    A key must match as a whole token of the proof line (whitespace-delimited), never as a bare prefix that runs
    into another token: ``runtime.tests.test_cosmos_gate`` must not steal a proof that names
    ``runtime.tests.test_cosmos_gate_multi``. When several keys match, the longest (most specific) key wins; ties
    resolve to the first matching step in profile order (X-027).
    """
    if not proof:
        return None
    tokens = set(proof.split())
    best_key_len = 0
    best_name: Optional[str] = None
    for step in steps:
        if step.get("kind") != "required" or step.get("class") in ("guard", "compile"):
            continue
        for key in proof_keys(step.get("argv") or []):
            if key and key in tokens and (best_name is None or len(key) > best_key_len):
                best_key_len = len(key)
                best_name = step["name"]
    return best_name


def completes_result(head_text: Optional[str], base_text: Optional[str], item_id: str,
                     steps: list[dict[str, Any]], ran_pass: dict[str, bool]) -> dict[str, Any]:
    """``Completes: X`` asks the gate to close X. Only X's OWN proof field decides: it must name a required check that ran
    and passed for this SHA. An item whose proof is not a gate check (for example "to be defined") cannot be auto-closed."""
    head = parse_backlog(head_text)
    base = parse_backlog(base_text)
    item = head.get(item_id)
    if item is None:
        return {"name": "backlog:completes", "kind": "required", "class": "backlog", "status": "fail",
                "seconds": 0.0, "tail": f"no capability claimed: {item_id} is not in {BACKLOG_PATH} at this head"}
    if item.get("status") != "open" or base.get(item_id, {}).get("status") == "done":
        return {"name": "backlog:completes", "kind": "required", "class": "backlog", "status": "fail",
                "seconds": 0.0, "tail": f"no capability claimed: {item_id} is not open, so it cannot be closed"}
    step = proof_match(item.get("proof"), steps)
    if step is None:
        tail = (f"{item_id} cannot be auto-closed: its proof ({item.get('proof') or 'none'}) is not a gate check; "
                "close it by hand or define a required check for it")
        ok = False
    elif not ran_pass.get(step, False):
        tail = f"{item_id} cannot be closed: its proof check {step} did not run and pass for this SHA"
        ok = False
    else:
        tail = f"{item_id} is closed by its own proof check {step}, which passed for this SHA"
        ok = True
    return {"name": "backlog:completes", "kind": "required", "class": "backlog", "status": "pass" if ok else "fail",
            "seconds": 0.0, "tail": tail}


def mark_done_text(text: str, item_ids: str | list[str], number: int, sha: str, when: str) -> str:
    """The backlog with each named item marked done by the gate, recording the PR, the SHA and the date (one bookkeeping
    PR closes every Completes item of the merged PR)."""
    wanted = [item_ids] if isinstance(item_ids, str) else list(item_ids)
    data = json.loads(text)
    found = {item.get("id") for item in data.get("items", [])}
    missing = [item_id for item_id in wanted if item_id not in found]
    if missing:
        raise KeyError(f"{', '.join(missing)} not in the backlog")
    for item in data.get("items", []):
        if item.get("id") in wanted:
            item["status"] = "done"
            item["done_by"] = f"cosmos gate: PR #{number} at {sha[:12]} on {when}"
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
