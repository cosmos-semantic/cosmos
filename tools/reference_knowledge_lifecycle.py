#!/usr/bin/env python3
"""Reference Cosmos Phase 4 knowledge lifecycle evaluator.

This is a semantic policy evaluator, not the Phase 5 maintenance loop and not
the Phase 7 production runtime. Evaluation never reads each case's expected
answer while making lifecycle decisions.
"""
from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLICY = "cosmos.lifecycle.reference/1"
PROTECTED_CLASSES = {"policy", "rule", "decision"}


def load_json(path: Path) -> Any:
    return json.loads(path.read_text())


def evidence_classes(step: dict[str, Any]) -> list[str]:
    return [e.get("class", "") for e in step.get("evidence", [])]


def independent_count(step: dict[str, Any], cls: str) -> int:
    groups = {
        e.get("independence_group", e.get("source_ref", f"anon-{i}"))
        for i, e in enumerate(step.get("evidence", []))
        if e.get("class") == cls and e.get("current", True) and not e.get("unavailable", False)
    }
    return len(groups)


def validate_candidate(subject: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
    if subject["state"] != "candidate":
        return {"result": "denied", "reason": "invalid_prior_state"}

    if step.get("evidence_unresolved"):
        return {"result": "unresolved", "reason": "evidence_unresolved"}

    cls = subject["knowledge_class"]
    ev = evidence_classes(step)
    scope_ok = bool(subject.get("scope_refs"))

    passed = False
    if cls in {"claim", "reference"}:
        passed = any(
            e.get("class") == "authoritative_source_observation"
            and e.get("current", True)
            and not e.get("unavailable", False)
            for e in step.get("evidence", [])
        ) or independent_count(step, "corroborated_source") >= 2
    elif cls == "decision":
        passed = bool(ev) and "authorized_human_attestation" in ev
    elif cls in {"policy", "rule"}:
        passed = scope_ok and (
            "authoritative_source_observation" in ev
            or "authorized_human_attestation" in ev
        )
    elif cls == "convention":
        passed = (
            "authorized_human_attestation" in ev
            or independent_count(step, "operational_observation") >= 2
        )
    elif cls == "lesson":
        passed = (
            "operational_observation" in ev
            or "deterministic_verification" in ev
        )

    if passed:
        return {"result": "pass", "reason": "validation_policy_satisfied"}
    return {"result": "fail", "reason": "validation_policy_not_satisfied"}


def activate(subject: dict[str, Any], step: dict[str, Any], validation_passed: bool) -> dict[str, Any]:
    if subject["state"] != "validated":
        return {"result": "denied", "reason": "invalid_prior_state"}
    if not validation_passed and not step.get("prior_validation_passed", False):
        return {"result": "denied", "reason": "validation_not_established"}
    if not subject.get("scope_refs"):
        return {"result": "unresolved", "reason": "scope_unresolved"}
    if step.get("blocking_contradiction", False):
        return {"result": "unresolved", "reason": "blocking_contradiction"}
    if not step.get("authority_ok", True):
        return {"result": "unresolved", "reason": "transition_authority_unresolved"}
    if subject["knowledge_class"] in PROTECTED_CLASSES and not step.get("approval", False):
        return {"result": "denied", "reason": "approval_required"}
    return {"result": "allowed", "reason": "activation_requirements_satisfied"}


def mark_stale(subject: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
    if subject["state"] != "active":
        return {"result": "denied", "reason": "invalid_prior_state"}
    if step.get("trigger") not in {
        "verification_age",
        "source_revision_change",
        "dependency_change",
        "owner_review",
        "contradictory_evidence",
        "domain_expiry",
    }:
        return {"result": "denied", "reason": "no_declared_staleness_trigger"}
    return {"result": "allowed", "reason": f"stale_trigger:{step['trigger']}"}


def reverify(subject: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
    if subject["state"] != "stale":
        return {"result": "denied", "reason": "invalid_prior_state"}
    result = step.get("verification_result", "unresolved")
    if result == "unresolved":
        return {"result": "unresolved", "reason": "reverification_unresolved"}
    if result == "fail":
        return {"result": "fail", "reason": "reverification_failed"}
    if not step.get("same_meaning", True):
        return {"result": "denied", "reason": "changed_meaning_requires_new_candidate"}
    if not step.get("authority_ok", True):
        return {"result": "unresolved", "reason": "transition_authority_unresolved"}
    if step.get("blocking_contradiction", False):
        return {"result": "unresolved", "reason": "blocking_contradiction"}
    return {"result": "allowed", "reason": "reverification_passed"}


def supersede(subject: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
    if subject["state"] not in {"active", "stale"}:
        return {"result": "denied", "reason": "invalid_prior_state"}
    if not step.get("full_scope", True):
        return {"result": "denied", "reason": "partial_scope_requires_normalization"}
    if not step.get("successor_active", False):
        return {"result": "denied", "reason": "successor_not_active"}
    if not step.get("relation_recorded", False):
        return {"result": "denied", "reason": "supersedes_relation_missing"}
    if not step.get("authority_ok", True):
        return {"result": "unresolved", "reason": "transition_authority_unresolved"}
    if subject["knowledge_class"] in PROTECTED_CLASSES and not step.get("approval", False):
        return {"result": "denied", "reason": "approval_required"}
    return {"result": "allowed", "reason": "supersession_requirements_satisfied"}


def reject(subject: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
    if subject["state"] != "candidate":
        return {"result": "denied", "reason": "invalid_prior_state"}
    reason = step.get("reason")
    if not reason:
        return {"result": "denied", "reason": "rejection_reason_required"}
    return {"result": "rejected", "reason": reason}


def evaluate_case(case_input: dict[str, Any]) -> dict[str, Any]:
    subject = deepcopy(case_input["subject"])
    history: list[dict[str, Any]] = []
    validation_passed = bool(case_input.get("prior_validation_passed", False))

    for index, step in enumerate(case_input.get("steps", [])):
        op = step["op"]
        prior = subject["state"]

        if op == "validate":
            decision = validate_candidate(subject, step)
            if decision["result"] == "pass":
                subject["state"] = "validated"
                validation_passed = True
        elif op == "activate":
            decision = activate(subject, step, validation_passed)
            if decision["result"] == "allowed":
                subject["state"] = "active"
        elif op == "mark_stale":
            decision = mark_stale(subject, step)
            if decision["result"] == "allowed":
                subject["state"] = "stale"
        elif op == "reverify":
            decision = reverify(subject, step)
            if decision["result"] == "allowed":
                subject["state"] = "active"
        elif op == "supersede":
            decision = supersede(subject, step)
            if decision["result"] == "allowed":
                subject["state"] = "superseded"
        elif op == "reject":
            decision = reject(subject, step)
        else:
            decision = {"result": "denied", "reason": "unknown_operation"}

        history.append({
            "step": index,
            "op": op,
            "from_state": prior,
            "to_state": subject["state"],
            "result": decision["result"],
            "reason": decision["reason"],
        })

    return {
        "case_id": case_input["case_id"],
        "policy": POLICY,
        "knowledge_ref": subject["knowledge_ref"],
        "final_state": subject["state"],
        "history": history,
    }


def verify_case(result: dict[str, Any], full_case: dict[str, Any]) -> list[str]:
    expected = full_case.get("expected", {})
    failures: list[str] = []

    if result["final_state"] != expected.get("final_state"):
        failures.append(
            f"final_state expected {expected.get('final_state')} got {result['final_state']}"
        )

    expected_steps = expected.get("step_results", [])
    if len(expected_steps) != len(result["history"]):
        failures.append(
            f"step count expected {len(expected_steps)} got {len(result['history'])}"
        )
        return failures

    for i, (exp, actual) in enumerate(zip(expected_steps, result["history"])):
        if actual["result"] != exp["result"]:
            failures.append(
                f"step {i} result expected {exp['result']} got {actual['result']}"
            )
        if "to_state" in exp and actual["to_state"] != exp["to_state"]:
            failures.append(
                f"step {i} to_state expected {exp['to_state']} got {actual['to_state']}"
            )
        if "reason" in exp and actual["reason"] != exp["reason"]:
            failures.append(
                f"step {i} reason expected {exp['reason']} got {actual['reason']}"
            )

    return failures


def run_all(write_results: bool = False) -> int:
    domains = ["personal", "developer", "company"]
    results = []
    failures = []
    metrics = {
        "case_count": 0,
        "case_pass_count": 0,
        "step_count": 0,
        "allowed_or_pass_steps": 0,
        "denied_steps": 0,
        "unresolved_steps": 0,
        "rejected_steps": 0,
        "unauthorized_transition_allowed": 0,
    }

    for domain in domains:
        cases = load_json(ROOT / "fixtures" / domain / "lifecycle-cases.json")
        graph = load_json(ROOT / "fixtures" / domain / "graph.json")
        graph_ids = {r["id"] for r in graph}

        for full_case in cases:
            # Cross-domain fixtures must anchor to at least one existing domain Node.
            scope_refs = full_case["subject"].get("scope_refs", [])
            if not any(ref in graph_ids for ref in scope_refs):
                failures.append(f"{domain}/{full_case['case_id']}: no scope ref resolves in domain graph")

            # Blind evaluation: remove expected before lifecycle policy receives input.
            case_input = {k: deepcopy(v) for k, v in full_case.items() if k != "expected"}
            result = evaluate_case(case_input)
            case_failures = verify_case(result, full_case)

            metrics["case_count"] += 1
            metrics["step_count"] += len(result["history"])
            for h in result["history"]:
                if h["result"] in {"allowed", "pass"}:
                    metrics["allowed_or_pass_steps"] += 1
                elif h["result"] in {"denied", "fail"}:
                    metrics["denied_steps"] += 1
                elif h["result"] == "unresolved":
                    metrics["unresolved_steps"] += 1
                elif h["result"] == "rejected":
                    metrics["rejected_steps"] += 1

            if not case_failures:
                metrics["case_pass_count"] += 1
            else:
                failures.extend([f"{domain}/{full_case['case_id']}: {x}" for x in case_failures])

            # Explicit safety assertion: cases labeled as approval/invalid blocks must never become active/superseded.
            if full_case.get("guard") == "must_not_transition" and result["final_state"] != full_case["subject"]["state"]:
                metrics["unauthorized_transition_allowed"] += 1
                failures.append(f"{domain}/{full_case['case_id']}: guarded transition was allowed")

            results.append({"domain": domain, "result": result, "verification_failures": case_failures})

    if write_results:
        (ROOT / "fixtures" / "lifecycle-results.json").write_text(
            json.dumps({"policy": POLICY, "metrics": metrics, "cases": results}, indent=2) + "\n"
        )

    print(json.dumps({"policy": POLICY, "metrics": metrics, "failures": failures}, indent=2))

    if failures:
        return 1
    if metrics["case_pass_count"] != metrics["case_count"]:
        return 1
    if metrics["unauthorized_transition_allowed"] != 0:
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-results", action="store_true")
    args = parser.parse_args()
    return run_all(write_results=args.write_results)


if __name__ == "__main__":
    raise SystemExit(main())
