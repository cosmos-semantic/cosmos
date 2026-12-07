"""The owner's red alert for a conflicting approval (F-018; G-11). Trust-path code: changing it needs the owner's approval.

An approval that overrides a rule conflict is not a plain approval. `cosmos gate approve` on a head whose latest gate verdict
refused it for a reason other than the approval itself (a failing required check, a rule the head breaks, a weakened profile)
raises a red alert in the override ledger (tools/cosmos_override_gate.py), shows the numbered conflicts and the compliant
alternatives, and records the approval as PENDING. The approval counts only once the owner confirms PROCEED at an interactive
operator console (`python tools/cosmos_override_gate.py resolve <id> proceed`). While an override is pending or confirmed,
the gate's evidence carries a red CAUTION banner, so nothing merges on an override that nobody can see.

Pure functions over the ledger; nothing here merges or approves by itself.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from tools import cosmos_override_gate as override

APPROVAL_REASON_MARKS = ("needs owner approval", "gate profile not approved", "per-SHA approval", "adopted by this PR")
ACTIVE = {override.STATUS_PENDING, override.STATUS_CONFIRMED_PROCEED}


def ledger_root(home: Path) -> Path:
    return home / "overrides"


def conflicting_reasons(reasons: list[str]) -> list[str]:
    """The refusal reasons that are rule conflicts: every reason except the ones only the owner's approval can lift."""
    return [reason for reason in reasons if not any(mark in str(reason) for mark in APPROVAL_REASON_MARKS)]


def raise_red_alert(home: Path, repo: str, number: int, sha: str, conflicts: list[str]) -> dict[str, Any]:
    """Write the red alert to the ledger. Returns the envelope the owner reads (proposal id and the red-flag text)."""
    return override.raise_proposal(
        ledger_root(home),
        action=f"approve {repo} PR #{number} at {sha[:12]} although the gate refused it",
        citations=[f"{i}. {reason}" for i, reason in enumerate(conflicts, start=1)] or ["cosmos gate refusal (no reason recorded)"],
        alternatives=["fix the failing check or the rule conflict, push a new head, and approve that head",
                      "decline: leave the PR unmerged"],
        recommendation="fix the conflict; approve a conflicting head only if the owner accepts the rule change",
        consequence="the approval counts only once the owner confirms PROCEED at the operator console; every required check "
                    "must still pass before a merge",
        actor="cosmos gate approve",
    )


def status_of(home: Path, proposal_id: str) -> str:
    """PENDING, CONFIRMED_PROCEED, CONFIRMED_ALTERNATIVE, DECLINED, or UNVERIFIED when the ledger chain does not hold (fail
    closed: an override the ledger cannot vouch for is not in effect)."""
    root = ledger_root(home)
    if not override.verify_ledger(root)["chain_valid"]:
        return "UNVERIFIED"
    records = override._read_records(root)
    status, _decision = override._proposal_status(records, proposal_id)
    return status


def for_pr(home: Path, approval: Optional[dict[str, Any]]) -> Optional[dict[str, str]]:
    """The override an approval record carries, with its live status (None when the approval has no override)."""
    if not approval or not approval.get("override"):
        return None
    pid = str(approval["override"])
    return {"id": pid, "status": status_of(home, pid)}


def in_effect(home: Path, approval: Optional[dict[str, Any]]) -> bool:
    """True when an approval may count: it has no override, or its override is confirmed PROCEED at the console."""
    if not approval or not approval.get("override"):
        return True
    return status_of(home, str(approval["override"])) == override.STATUS_CONFIRMED_PROCEED


def banner(state: dict[str, str]) -> list[str]:
    """The red banner for the evidence comment (GitHub renders a CAUTION block) while an override is pending or confirmed."""
    if state.get("status") not in ACTIVE:
        return []
    effect = "in effect" if state["status"] == override.STATUS_CONFIRMED_PROCEED else "PENDING: not yet in effect"
    return ["> [!CAUTION]",
            f"> **RED ALERT: an owner override is {effect}** (proposal {state['id']}, status {state['status']}). This head was "
            "refused by the gate and approved over that refusal. Nothing merges on the override alone: every required check "
            "must still pass.",
            ""]
