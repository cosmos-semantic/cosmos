#!/usr/bin/env python3
"""Cosmos Operator Override Gate — 100% Fidelity & Confirm-Then-Execute.

Implements docs/governance/OPERATOR-OVERRIDE-AND-FIDELITY.md:

* The operator has 100% fidelity: the system never issues a flat "No".
  A refusal must always present at least one alternative + a decision
  question ("What do you decide?").
* The operator may override ANYTHING, including critical rules — but
  never silently. Overriding an action that conflicts with documented
  policy raises a Red-Flag envelope (action, numbered citations,
  consequences, recommendation, decision question) and requires an
  explicit second confirmation (PROCEED / ALTERNATIVE / DECLINE).
* Traceability: every proposal, decision, and outcome is appended to a
  durable, hash-chained, tamper-evident ledger under
  `.cosmos/evidence/overrides/`. Nothing fails silently.

The ledger is append-only JSONL. Each record carries `prev_digest`
(chaining) and `record_digest` (self). `verify_ledger()` recomputes the
chain and reports integrity. The proposal's decision and the eventual
execution token are bound to the same proposal_id so a cold agent can
reconstruct the full attribution trail.

CLI:
    python tools/cosmos_override_gate.py propose --action "..."
        --citation "docs/TRUST-AND-ASSURANCE-MANDATE.md|silent scope change"
        [--citation ...] --alternative "..." --recommendation "..."
    python tools/cosmos_override_gate.py resolve <proposal_id> proceed|alternative|decline
        [--decider human] [--note "..."]

Authority (W1a.08, audit finding C2): a PROCEED decision mints an execution
token, so it may only be recorded through the operator console — this CLI
attached to an interactive terminal, with the proposal id typed back as
confirmation. Agent-reachable channels (MCP, library calls, non-interactive
CLI) may record DECLINE or ALTERNATIVE, which grant nothing. Every decision
records its channel; a caller-supplied ``decider`` is kept only as an
unverified claim. This is tamper-evident, not authenticated: an agent that
fakes a terminal or writes the ledger directly is not stopped here. The
authenticated authority root (TOTP W0.5.12, passkey W2) replaces it.
    python tools/cosmos_override_gate.py verify
    python tools/cosmos_override_gate.py query [proposal_id]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = "cosmos.override-gate/1"
LEDGER_RELATIVE = Path(".cosmos") / "evidence" / "overrides" / "override-ledger.jsonl"

DECISION_PROCEED = "proceed"
DECISION_ALTERNATIVE = "alternative"
DECISION_DECLINE = "decline"
VALID_DECISIONS = {DECISION_PROCEED, DECISION_ALTERNATIVE, DECISION_DECLINE}

OUTCOME_EXECUTED = "executed"
OUTCOME_ALTERNATIVE_EXECUTED = "alternative_executed"
OUTCOME_NOT_EXECUTED = "not_executed"

STATUS_PENDING = "PENDING"
STATUS_CONFIRMED_PROCEED = "CONFIRMED_PROCEED"
STATUS_CONFIRMED_ALTERNATIVE = "CONFIRMED_ALTERNATIVE"
STATUS_DECLINED = "DECLINED"

# Decision channels. Only the operator console may record PROCEED (W1a.08).
CHANNEL_OPERATOR_CONSOLE = "operator-console"
CHANNEL_CLI = "cli-noninteractive"
CHANNEL_MCP = "mcp"
CHANNEL_LIBRARY = "library"
VALID_CHANNELS = {CHANNEL_OPERATOR_CONSOLE, CHANNEL_CLI, CHANNEL_MCP, CHANNEL_LIBRARY}
AUTHORITY_LABEL = "operator-console (interactive terminal; unauthenticated, tamper-evident until W0.5.12/W2)"


class OperatorAuthorityRequired(PermissionError):
    """PROCEED was requested through a channel an agent can reach."""


def console_command(proposal_id: str) -> str:
    return f"python tools/cosmos_override_gate.py resolve {proposal_id} proceed"


# ---------------------------------------------------------------------------
# Ledger primitives
# ---------------------------------------------------------------------------


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _ledger_path(root: Path | str) -> Path:
    return Path(root) / LEDGER_RELATIVE


def _read_records(root: Path | str) -> list[dict[str, Any]]:
    path = _ledger_path(root)
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            records.append({"malformed": True, "raw": line[:200]})
    return records


def _append_record(root: Path | str, record: dict[str, Any]) -> dict[str, Any]:
    path = _ledger_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    records = _read_records(root)
    prev_digest = records[-1].get("record_digest") if records else "GENESIS"
    record["prev_digest"] = prev_digest
    record["record_digest"] = _sha256({k: v for k, v in record.items() if k != "record_digest"})
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def _proposal_status(records: list[dict[str, Any]], proposal_id: str) -> tuple[str, Optional[dict[str, Any]]]:
    """Return (status, latest decision record) for a proposal from raw records."""
    decision = None
    for rec in records:
        if rec.get("proposal_id") != proposal_id:
            continue
        if rec.get("record_type") == "proposal":
            continue
        if rec.get("record_type") == "decision":
            decision = rec
    if decision is None:
        return STATUS_PENDING, None
    return decision["status"], decision


# ---------------------------------------------------------------------------
# Proposal & resolution
# ---------------------------------------------------------------------------


@dataclass
class OverrideProposal:
    """A red-flag proposal raised against a policy-conflicting action."""

    action: str
    citations: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)
    recommendation: str = ""
    consequence: str = ""
    actor: str = "agent:cosmos"
    proposal_id: str = field(default_factory=lambda: f"ovr-{uuid.uuid4().hex[:12]}")
    ts: str = field(default_factory=_utc_now)
    status: str = STATUS_PENDING

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _build_envelope(proposal: OverrideProposal) -> dict[str, Any]:
    """The red-flag envelope presented to the operator before execution."""
    cited = "\n".join(
        f"    {i}. {c}" for i, c in enumerate(proposal.citations, start=1)
    ) or "    (none cited)"
    alts = "\n".join(
        f"    {i}. {a}" for i, a in enumerate(proposal.alternatives, start=1)
    ) or "    (none provided)"
    envelope_lines = [
        "== RED-FLAG: CONFIRM-THEN-EXECUTE (100% Fidelity Doctrine) ==",
        f"Proposal: {proposal.proposal_id}",
        f"Action you have authorized: {proposal.action}",
        "This action conflicts with documented policy:",
        cited,
    ]
    if proposal.consequence:
        envelope_lines.append(f"Consequence: {proposal.consequence}")
    if proposal.recommendation:
        envelope_lines.append(f"Recommendation: {proposal.recommendation}")
    envelope_lines.extend(
        [
            "Alternatives:",
            alts,
            "Decision required — what is your final decision?",
            f"  1. {DECISION_PROCEED.upper()}  — Yes, I understand. Proceed (override logged).",
            f"  2. {DECISION_ALTERNATIVE.upper()} — Let's find/execute an alternative.",
            f"  3. {DECISION_DECLINE.upper()}  — Do not proceed.",
        ]
    )
    return {"proposal_id": proposal.proposal_id, "status": STATUS_PENDING, "envelope": "\n".join(envelope_lines)}


def raise_proposal(
    root: Path | str,
    *,
    action: str,
    citations: list[str],
    alternatives: list[str],
    recommendation: str = "",
    consequence: str = "",
    actor: str = "agent:cosmos",
) -> dict[str, Any]:
    """Raise a red-flag proposal and write it to the ledger.

    Fails closed on missing required fields: an action without a citation
    list or an alternative cannot be routed (a flat refusal would be a
    defect, but so would an unsubstantiated proposal).
    """
    if not action or not action.strip():
        raise ValueError("'action' is required")
    if not citations:
        raise ValueError("At least one citation is required to raise a red-flag proposal")
    if not alternatives:
        raise ValueError("At least one alternative is required (refusal is never flat)")
    proposal = OverrideProposal(
        action=action.strip(),
        citations=[str(c) for c in citations],
        alternatives=[str(a) for a in alternatives],
        recommendation=str(recommendation or ""),
        consequence=str(consequence or ""),
        actor=str(actor or "agent:cosmos"),
    )
    record = {
        "record_type": "proposal",
        "schema": SCHEMA,
        "ts": proposal.ts,
        "proposal_id": proposal.proposal_id,
        "actor": proposal.actor,
        "action": proposal.action,
        "citations": proposal.citations,
        "alternatives": proposal.alternatives,
        "recommendation": proposal.recommendation,
        "consequence": proposal.consequence,
        "status": STATUS_PENDING,
    }
    _append_record(root, record)
    return _build_envelope(proposal)

# ---------------------------------------------------------------------------
# Resolution, ledger verification & query
# ---------------------------------------------------------------------------


def resolve(
    root: Path | str,
    proposal_id: str,
    *,
    decision: str,
    decider: str = "operator",
    note: str = "",
    channel: str = CHANNEL_LIBRARY,
) -> dict[str, Any]:
    """Record the operator's final decision on a proposal.

    PROCEED is refused (``OperatorAuthorityRequired``) unless ``channel`` is
    the operator console; only ``main()`` sets that channel, after checking
    for an interactive terminal and a typed confirmation.

    Returns a binding execution token for PROCEED (the action may execute
    only while the token is valid and unrevoked) or the alternative/decline
    status. Writing the decision is the consent gate: no action proceeds
    until this record exists in the ledger.
    """
    decision = str(decision or "").strip().lower()
    if decision not in VALID_DECISIONS:
        raise ValueError(f"decision must be one of: {sorted(VALID_DECISIONS)}")
    if channel not in VALID_CHANNELS:
        raise ValueError(f"channel must be one of: {sorted(VALID_CHANNELS)}")
    if decision == DECISION_PROCEED and channel != CHANNEL_OPERATOR_CONSOLE:
        raise OperatorAuthorityRequired(
            f"PROCEED mints an execution token and can only be recorded by the operator at an "
            f"interactive terminal: {console_command(proposal_id)} (channel {channel!r} is agent-reachable). "
            "Alternatives: record ALTERNATIVE or DECLINE, or continue with other work while the "
            "operator decides. What do you decide?"
        )
    records = _read_records(root)
    proposal = next((r for r in records if r.get("proposal_id") == proposal_id and r.get("record_type") == "proposal"), None)
    if proposal is None:
        raise KeyError(f"unknown proposal: {proposal_id}")
    status, _prev = _proposal_status(records, proposal_id)
    if status != STATUS_PENDING:
        raise ValueError(f"proposal {proposal_id} already resolved ({status})")

    if decision == DECISION_PROCEED:
        status = STATUS_CONFIRMED_PROCEED
        token = f"tok-{uuid.uuid4().hex[:16]}"
        outcome = OUTCOME_EXECUTED
    elif decision == DECISION_ALTERNATIVE:
        status = STATUS_CONFIRMED_ALTERNATIVE
        token = None
        outcome = OUTCOME_ALTERNATIVE_EXECUTED
    else:
        status = STATUS_DECLINED
        token = None
        outcome = OUTCOME_NOT_EXECUTED

    record = {
        "record_type": "decision",
        "schema": SCHEMA,
        "ts": _utc_now(),
        "proposal_id": proposal_id,
        "action": proposal.get("action"),
        "decision": decision,
        "status": status,
        "decider": "operator" if channel == CHANNEL_OPERATOR_CONSOLE else "unverified",
        "decider_claim": str(decider or ""),
        "channel": channel,
        "authenticated": False,
        "authority": AUTHORITY_LABEL if channel == CHANNEL_OPERATOR_CONSOLE else None,
        "note": str(note or ""),
        "execution_token": token,
        "outcome": outcome,
    }
    _append_record(root, record)
    result = {
        "proposal_id": proposal_id,
        "status": status,
        "decision": decision,
        "decider": record["decider"],
        "channel": channel,
        "outcome": outcome,
    }
    if token:
        result["execution_token"] = token
    return result


def verify_execution_token(
    root: Path | str,
    execution_token: str,
    *,
    expected_action: Optional[str] = None,
) -> dict[str, Any]:
    """Validate an execution token minted by an operator PROCEED decision.

    The token is only valid when:
      * the ledger chain verifies (tamper-evidence),
      * a CONFIRMED_PROCEED decision record carries this exact token,
      * (optionally) the record's action matches ``expected_action`` —
        fail closed on mismatch so a token for one action cannot be
        replayed against a different action.

    Returns a verdict dict. ``valid: True`` authorizes execution of the
    bound action; the caller must record the outcome afterward.
    """
    token = str(execution_token or "").strip()
    if not token:
        return {"valid": False, "reason": "no execution token provided", "token": token}
    integrity = verify_ledger(root)
    if not integrity["chain_valid"]:
        return {
            "valid": False,
            "reason": "override ledger integrity check failed — refusing to honor token",
            "token": token,
        }
    records = _read_records(root)
    decision = None
    for rec in records:
        if rec.get("record_type") == "decision" and rec.get("execution_token") == token:
            decision = rec
            break
    if decision is None:
        return {
            "valid": False,
            "reason": "execution token not found in override ledger",
            "token": token,
        }
    if decision.get("status") != STATUS_CONFIRMED_PROCEED:
        return {
            "valid": False,
            "reason": f"decision status is {decision.get('status')}, not CONFIRMED_PROCEED",
            "token": token,
        }
    if decision.get("channel") != CHANNEL_OPERATOR_CONSOLE:
        return {
            "valid": False,
            "reason": (
                "decision was not recorded through the operator console "
                f"(channel: {decision.get('channel') or 'none recorded (pre-W1a.08)'}); "
                "raise a new proposal and have the operator confirm it at an interactive terminal"
            ),
            "token": token,
        }
    if expected_action is not None and decision.get("action") != str(expected_action):
        return {
            "valid": False,
            "reason": "token bound to a different action — replay rejected",
            "token": token,
            "token_action": decision.get("action"),
            "expected_action": str(expected_action),
        }
    return {
        "valid": True,
        "token": token,
        "proposal_id": decision.get("proposal_id"),
        "action": decision.get("action"),
        "decider": decision.get("decider"),
        "channel": decision.get("channel"),
        "authenticated": False,
        "decision_ts": decision.get("ts"),
    }


def verify_ledger(root: Path | str) -> dict[str, Any]:
    """Recompute the hash chain and report integrity.

    Detects reordering, tampering, and malformed/missing records. This is
    the tamper-evidence guarantee behind 'nothing fails silently'.
    """
    records = _read_records(root)
    errors: list[str] = []
    prev = "GENESIS"
    count = 0
    for idx, rec in enumerate(records, start=1):
        if rec.get("malformed"):
            errors.append(f"line {idx}: malformed record")
            continue
        if rec.get("prev_digest") != prev:
            errors.append(f"line {idx}: broken chain (prev_digest mismatch)")
        expected = _sha256({k: v for k, v in rec.items() if k != "record_digest"})
        if rec.get("record_digest") != expected:
            errors.append(f"line {idx}: tampered record_digest")
        prev = rec.get("record_digest")
        count += 1
    return {
        "schema": SCHEMA,
        "records": count,
        "chain_valid": len(errors) == 0,
        "errors": errors,
    }


def query(root: Path | str, proposal_id: Optional[str] = None) -> dict[str, Any]:
    """Return ledger records, optionally filtered to one proposal."""
    records = _read_records(root)
    if proposal_id:
        records = [r for r in records if r.get("proposal_id") == proposal_id and not r.get("malformed")]
    integrity = verify_ledger(root)
    return {
        "schema": SCHEMA,
        "proposal_id": proposal_id,
        "records": records,
        "integrity": integrity,
    }



# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _interactive_console() -> bool:
    try:
        return bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Cosmos Operator Override Gate (100% Fidelity)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_propose = sub.add_parser("propose", help="Raise a red-flag proposal")
    p_propose.add_argument("--root", default=".", help="Project root (default: cwd)")
    p_propose.add_argument("--action", required=True, help="The action the operator authorized")
    p_propose.add_argument("--citation", action="append", required=True, dest="citations", help="Policy citation; repeatable")
    p_propose.add_argument("--alternative", action="append", required=True, dest="alternatives", help="Alternative; repeatable")
    p_propose.add_argument("--recommendation", default="", help="Cosmos recommendation")
    p_propose.add_argument("--consequence", default="", help="Consequence of proceeding")
    p_propose.add_argument("--actor", default="agent:cosmos", help="Actor raising the proposal")

    p_resolve = sub.add_parser("resolve", help="Record the operator's final decision")
    p_resolve.add_argument("--root", default=".", help="Project root (default: cwd)")
    p_resolve.add_argument("proposal_id", help="Proposal ID (ovr-...)")
    p_resolve.add_argument("decision", choices=sorted(VALID_DECISIONS), help="proceed | alternative | decline")
    p_resolve.add_argument("--decider", default="operator", help="Who decided (default: operator)")
    p_resolve.add_argument("--note", default="", help="Decision note")

    p_verify = sub.add_parser("verify", help="Verify the override ledger chain")
    p_verify.add_argument("--root", default=".", help="Project root (default: cwd)")

    p_query = sub.add_parser("query", help="Query the override ledger")
    p_query.add_argument("--root", default=".", help="Project root (default: cwd)")
    p_query.add_argument("proposal_id", nargs="?", default=None, help="Optional proposal filter")

    args = parser.parse_args()
    try:
        if args.command == "propose":
            result = raise_proposal(
                args.root,
                action=args.action,
                citations=args.citations,
                alternatives=args.alternatives,
                recommendation=args.recommendation,
                consequence=args.consequence,
                actor=args.actor,
            )
        elif args.command == "resolve":
            channel = CHANNEL_CLI
            if args.decision == DECISION_PROCEED:
                if not _interactive_console():
                    print(
                        "Error: PROCEED must be confirmed by the operator at an interactive terminal "
                        "(stdin/stdout are not a TTY). Alternatives: resolve as 'alternative' or "
                        "'decline'. What do you decide?",
                        file=sys.stderr,
                    )
                    return 3
                typed = input(f"Type the proposal id ({args.proposal_id}) to confirm PROCEED: ").strip()
                if typed != args.proposal_id:
                    print("Error: confirmation did not match; nothing recorded.", file=sys.stderr)
                    return 3
                channel = CHANNEL_OPERATOR_CONSOLE
            result = resolve(
                args.root,
                args.proposal_id,
                decision=args.decision,
                decider=args.decider,
                note=args.note,
                channel=channel,
            )
        elif args.command == "verify":
            result = verify_ledger(args.root)
        else:
            result = query(args.root, args.proposal_id)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except OperatorAuthorityRequired as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 3
    except (ValueError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

