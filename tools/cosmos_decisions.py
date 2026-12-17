#!/usr/bin/env python3
"""Cosmos decision autonomy — the system decides who decides (EXECUTION-PROTOCOL §18, DEC-2026-0917-01).

An agent facing a choice submits a decision envelope. The system — not the
agent — computes the verdict from ``governance/policy/decision-autonomy.json``:

* validates the envelope: at least three distinct options, each with pros and
  cons, a strength judgement (strengthens / neutral / weakens), an alignment
  score, citations of existing project documents, a change class and risk
  factors;
* ranks options by strength, then alignment score, then lower risk;
* rejects the envelope when the agent's recommendation contradicts its own
  scoring, and specifically when it recommends a weakening option while a
  non-weakening option exists;
* computes the risk of the chosen option as the highest level among its risk
  factors and change class;
* verdict ``PROCEED`` for LOW and MEDIUM risk (the agent executes the chosen
  option and the decision is recorded); ``OPERATOR_REQUIRED`` for HIGH and
  CRITICAL risk or when the top options are inseparable — ``PARK`` (continue
  other work, raise it when the operator is present) unless the envelope says
  the decision blocks all remaining work (``STOP``).

Every evaluation is appended to ``governance/decisions/autonomy-log.jsonl``
(append-only, hash-chained). Operator resolutions of parked decisions are
recorded only from an interactive terminal. Honest limit: the log is unkeyed
(tamper-evident) and the agent supplies the scores; the citations are checked
and the scoring is recorded so it can be reviewed.

CLI::

    python tools/cosmos_decisions.py decide envelope.json [--session-id S] [--root .]
    python tools/cosmos_decisions.py pending [--root .]
    python tools/cosmos_decisions.py resolve <decision_id> <option_id>   # interactive terminal only
    python tools/cosmos_decisions.py verify [--root .]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

POLICY_RELATIVE = Path("governance") / "policy" / "decision-autonomy.json"
LOG_RELATIVE = Path("governance") / "decisions" / "autonomy-log.jsonl"
ENVELOPE_SCHEMA = "cosmos.decision-envelope/1"
EVENT_SCHEMA = "cosmos.decision-autonomy-event/1"

PROCEED = "PROCEED"
OPERATOR_REQUIRED = "OPERATOR_REQUIRED"
REJECTED = "REJECTED"


class DecisionError(Exception):
    """Configuration or integrity failure (fail closed)."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _digest(payload: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def load_policy(root: Path) -> dict[str, Any]:
    try:
        policy = json.loads((root / POLICY_RELATIVE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DecisionError(f"decision-autonomy policy unavailable: {exc}") from exc
    if policy.get("schema") != "cosmos.decision-autonomy-policy/1":
        raise DecisionError("decision-autonomy policy has an unexpected schema")
    levels = policy.get("risk_levels") or {}
    for name in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        if name not in levels:
            raise DecisionError(f"policy is missing risk level {name}")
    for factor, level in (policy.get("risk_factors") or {}).items():
        if level not in levels:
            raise DecisionError(f"risk factor {factor} maps to unknown level {level}")
    if set(policy.get("autonomous_levels") or []) - {"LOW", "MEDIUM"}:
        raise DecisionError("policy may only make LOW and MEDIUM decisions autonomous")
    return policy


# --------------------------------------------------------------------------- evaluation


def _citation_path(citation: str) -> str:
    return re.split(r"[#§]|:\d|\s", citation.strip(), maxsplit=1)[0]


def validate(envelope: dict[str, Any], policy: dict[str, Any], root: Path) -> list[str]:
    errors = []
    if envelope.get("schema") != ENVELOPE_SCHEMA:
        errors.append(f"schema must be {ENVELOPE_SCHEMA}")
    for field in ("question", "context", "recommendation"):
        if not str(envelope.get(field) or "").strip():
            errors.append(f"'{field}' is required")
    if not isinstance(envelope.get("blocks_all_work"), bool):
        errors.append("'blocks_all_work' must be true or false")
    options = envelope.get("options")
    if not isinstance(options, list) or len(options) < int(policy["minimum_options"]):
        errors.append(f"at least {policy['minimum_options']} options are required")
        return errors
    low, high = policy["alignment_score_range"]
    seen_ids, seen_summaries = set(), set()
    for index, option in enumerate(options):
        label = f"option {index + 1}"
        if not isinstance(option, dict):
            errors.append(f"{label} must be an object")
            continue
        oid = str(option.get("id") or "").strip()
        summary = re.sub(r"\s+", " ", str(option.get("summary") or "")).strip().lower()
        if not oid:
            errors.append(f"{label}: 'id' is required")
        elif oid in seen_ids:
            errors.append(f"{label}: duplicate id {oid}")
        seen_ids.add(oid)
        if not summary:
            errors.append(f"{label}: 'summary' is required")
        elif summary in seen_summaries:
            errors.append(f"{label}: options must be distinct")
        seen_summaries.add(summary)
        for field in ("pros", "cons"):
            if not isinstance(option.get(field), list) or not [x for x in option.get(field) if str(x).strip()]:
                errors.append(f"{label}: at least one entry in '{field}' is required")
        if option.get("strength") not in policy["strength_values"]:
            errors.append(f"{label}: 'strength' must be one of {sorted(policy['strength_values'])}")
        score = option.get("alignment_score")
        if not isinstance(score, (int, float)) or isinstance(score, bool) or not low <= score <= high:
            errors.append(f"{label}: 'alignment_score' must be a number from {low} to {high}")
        if option.get("change_class") not in policy["change_class_risk"]:
            errors.append(f"{label}: 'change_class' must be one of {sorted(policy['change_class_risk'])}")
        factors = option.get("risk_factors")
        if not isinstance(factors, list) or not factors:
            errors.append(f"{label}: at least one risk factor is required")
        else:
            unknown = [f for f in factors if f not in policy["risk_factors"]]
            if unknown:
                errors.append(f"{label}: unknown risk factors {unknown}")
        citations = option.get("citations")
        if not isinstance(citations, list) or not citations:
            errors.append(f"{label}: at least one citation of project documentation is required")
        else:
            for citation in citations:
                path = _citation_path(str(citation))
                resolved = (root / path).resolve()
                if not path or Path(path).is_absolute() or Path(path).anchor or root.resolve() not in resolved.parents \
                        or not resolved.is_file():
                    errors.append(f"{label}: citation '{citation}' does not name an existing project file")
    if envelope.get("recommendation") and envelope.get("recommendation") not in seen_ids:
        errors.append("'recommendation' must be the id of one of the options")
    return errors


def option_risk(option: dict[str, Any], policy: dict[str, Any]) -> str:
    levels = policy["risk_levels"]
    candidates = [policy["risk_factors"][f] for f in option["risk_factors"]] + [policy["change_class_risk"][option["change_class"]]]
    return max(candidates, key=lambda level: levels[level]["rank"])


def evaluate(envelope: dict[str, Any], policy: dict[str, Any], root: Path) -> dict[str, Any]:
    errors = validate(envelope, policy, root)
    if errors:
        return {"verdict": REJECTED, "reasons": errors}
    levels, strengths = policy["risk_levels"], policy["strength_values"]
    scored = []
    for option in envelope["options"]:
        risk = option_risk(option, policy)
        scored.append({"id": option["id"], "strength": option["strength"], "alignment_score": option["alignment_score"],
                       "risk": risk, "key": (-strengths[option["strength"]], -option["alignment_score"], levels[risk]["rank"])})
    scored.sort(key=lambda item: item["key"])
    top, runner_up = scored[0], scored[1]
    recommended = next(item for item in scored if item["id"] == envelope["recommendation"])
    ranking = [{k: v for k, v in item.items() if k != "key"} for item in scored]

    if recommended["id"] != top["id"]:
        non_weakening_exists = any(item["strength"] != "weakens" for item in scored)
        if recommended["strength"] == "weakens" and non_weakening_exists:
            reason = (f"recommended option {recommended['id']} weakens Cosmos while a non-weakening option exists "
                      f"(§18, Class D); the strongest aligned option is {top['id']}")
        else:
            reason = (f"recommendation {recommended['id']} contradicts the envelope's own scoring, which ranks {top['id']} first; "
                      "recommend the top-ranked option or correct the scoring with evidence")
        return {"verdict": REJECTED, "reasons": [reason], "ranking": ranking}

    inseparable = (top["strength"] == runner_up["strength"] and top["risk"] == runner_up["risk"]
                   and abs(top["alignment_score"] - runner_up["alignment_score"]) < float(policy["inseparable_margin"]))
    handling = "STOP" if envelope["blocks_all_work"] else "PARK"
    if top["risk"] not in policy["autonomous_levels"]:
        return {"verdict": OPERATOR_REQUIRED, "chosen": top["id"], "risk": top["risk"], "handling": handling, "ranking": ranking,
                "reasons": [f"chosen option {top['id']} is {top['risk']} risk: the operator decides (§18)"]}
    if inseparable:
        return {"verdict": OPERATOR_REQUIRED, "chosen": top["id"], "risk": top["risk"], "handling": handling, "ranking": ranking,
                "reasons": [f"options {top['id']} and {runner_up['id']} are inseparable after scoring (same strength, risk and "
                            f"alignment within {policy['inseparable_margin']}): present the analysis with {top['id']} recommended"]}
    return {"verdict": PROCEED, "chosen": top["id"], "risk": top["risk"], "handling": "EXECUTE", "ranking": ranking,
            "reasons": [f"{top['risk']} risk and {top['id']} ranks first: decide, record and continue (§18)"]}


# --------------------------------------------------------------------------- log


def log_path(root: Path) -> Path:
    return root / LOG_RELATIVE


def read_events(root: Path) -> list[dict[str, Any]]:
    path = log_path(root)
    if not path.is_file():
        return []
    events = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise DecisionError(f"autonomy log line {number} is malformed (fail closed)") from exc
    return events


def verify_log(root: Path) -> dict[str, Any]:
    errors, previous = [], "GENESIS"
    try:
        events = read_events(root)
    except DecisionError as exc:
        return {"events": 0, "chain_valid": False, "errors": [str(exc)]}
    for number, event in enumerate(events, start=1):
        if event.get("prev_digest") != previous:
            errors.append(f"event {number}: broken chain")
        if event.get("event_digest") != _digest({k: v for k, v in event.items() if k != "event_digest"}):
            errors.append(f"event {number}: content does not match its digest (tampered)")
        previous = event.get("event_digest")
    return {"events": len(events), "chain_valid": not errors, "errors": errors}


def _append(root: Path, event: dict[str, Any]) -> dict[str, Any]:
    integrity = verify_log(root)
    if not integrity["chain_valid"]:
        raise DecisionError("autonomy log integrity check failed; refusing to append: " + "; ".join(integrity["errors"][:3]))
    events = read_events(root)
    event = {"schema": EVENT_SCHEMA, **event, "prev_digest": events[-1]["event_digest"] if events else "GENESIS"}
    event["event_digest"] = _digest(event)
    path = log_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, sort_keys=True, ensure_ascii=False) + "\n")
    return event


def decide(root: Path, envelope: dict[str, Any], session_id: str | None = None) -> dict[str, Any]:
    policy = load_policy(root)
    result = evaluate(envelope, policy, root)
    decision_id = f"dec-{uuid.uuid4().hex[:12]}"
    _append(root, {"event": "EVALUATED", "at": _utc_now(), "decision_id": decision_id, "session_id": session_id,
                   "question": str(envelope.get("question") or "")[:500], "envelope_digest": _digest(envelope),
                   "envelope": envelope, "policy_digest": _digest(policy), **result})
    return {"decision_id": decision_id, **result}


def pending(root: Path) -> list[dict[str, Any]]:
    events = read_events(root)
    resolved = {e.get("decision_id") for e in events if e.get("event") == "OPERATOR_RESOLVED"}
    return [{k: e.get(k) for k in ("decision_id", "at", "session_id", "question", "chosen", "risk", "handling", "reasons")}
            for e in events if e.get("event") == "EVALUATED" and e.get("verdict") == OPERATOR_REQUIRED
            and e.get("decision_id") not in resolved]


def operator_question_allowed(root: Path, session_id: str | None, now: datetime | None = None) -> dict[str, Any]:
    """Whether asking the operator is justified: an unresolved OPERATOR_REQUIRED decision recorded recently."""
    try:
        window = int(load_policy(root).get("ask_window_minutes", 30))
        items = pending(root)
    except DecisionError as exc:
        return {"allowed": True, "reason": f"decision-autonomy unavailable ({exc}); not blocking"}
    now = now or datetime.now(timezone.utc)
    for item in reversed(items):
        at = datetime.strptime(item["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if now - at <= timedelta(minutes=window) and (not session_id or not item.get("session_id") or item["session_id"] == session_id):
            return {"allowed": True, "reason": f"decision {item['decision_id']} requires the operator ({item['risk']})", "decision_id": item["decision_id"]}
    return {"allowed": False, "reason": (
        "No recorded decision requires the operator. Under EXECUTION-PROTOCOL §18 you decide LOW and MEDIUM risk choices "
        "yourself: choose the option that makes Cosmos stronger and aligns closest to its documentation, record it with "
        "`python tools/cosmos_decisions.py decide <envelope.json>`, and continue. Ask only when that command returns "
        "OPERATOR_REQUIRED.")}


def resolve(root: Path, decision_id: str, option_id: str, *, interactive: bool) -> dict[str, Any]:
    if not interactive:
        raise DecisionError("operator resolutions are recorded only from an interactive terminal")
    item = next((p for p in pending(root) if p["decision_id"] == decision_id), None)
    if item is None:
        raise DecisionError(f"no pending operator decision {decision_id}")
    envelope = next(e["envelope"] for e in read_events(root) if e.get("decision_id") == decision_id and e.get("event") == "EVALUATED")
    if option_id not in {o["id"] for o in envelope["options"]}:
        raise DecisionError(f"{option_id} is not an option of {decision_id}")
    return _append(root, {"event": "OPERATOR_RESOLVED", "at": _utc_now(), "decision_id": decision_id, "option": option_id,
                          "channel": "operator-console", "authenticated": False})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos decision autonomy (EXECUTION-PROTOCOL §18)")
    parser.add_argument("--root", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    p_decide = sub.add_parser("decide")
    p_decide.add_argument("envelope")
    p_decide.add_argument("--session-id")
    sub.add_parser("pending")
    p_resolve = sub.add_parser("resolve")
    p_resolve.add_argument("decision_id")
    p_resolve.add_argument("option_id")
    sub.add_parser("verify")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.command == "decide":
            envelope = json.loads(Path(args.envelope).read_text(encoding="utf-8"))
            result = decide(root, envelope, args.session_id)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return {PROCEED: 0, OPERATOR_REQUIRED: 3, REJECTED: 4}[result["verdict"]]
        if args.command == "pending":
            print(json.dumps(pending(root), indent=2, ensure_ascii=False))
            return 0
        if args.command == "resolve":
            interactive = bool(sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty())
            if interactive and input(f"Type the decision id ({args.decision_id}) to confirm: ").strip() != args.decision_id:
                raise DecisionError("confirmation did not match; nothing recorded")
            print(json.dumps(resolve(root, args.decision_id, args.option_id, interactive=interactive), indent=2))
            return 0
        result = verify_log(root)
        print(json.dumps(result, indent=2))
        return 0 if result["chain_valid"] else 1
    except (DecisionError, OSError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
