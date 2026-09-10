#!/usr/bin/env python3
"""Reference Cosmos Phase 6 authorization evaluator.

Semantic proof only. This is not the Phase 7 production enforcement runtime.
The evaluator deliberately ignores persona/prompt/context claims as sources of
authority and uses only governed capability/approval/delegation state.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLICY = "cosmos.authorization.reference/1"


def load_json(path: Path) -> Any:
    return json.loads(path.read_text())


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def stable_digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def valid_time(record: dict[str, Any], now: datetime) -> tuple[bool, str | None]:
    if record.get("revoked", False):
        return False, "capability_revoked"
    if record.get("valid_from") and now < parse_time(record["valid_from"]):
        return False, "capability_not_yet_valid"
    if record.get("valid_until") and now >= parse_time(record["valid_until"]):
        return False, "capability_expired"
    return True, None


def action_match(cap_action: str, attempted: str) -> bool:
    return cap_action == attempted


def resource_match(resources: list[Any], attempted: Any) -> bool:
    return attempted in resources


def constraints_match(constraints: dict[str, Any], parameters: dict[str, Any]) -> bool:
    for key, allowed in constraints.items():
        actual = parameters.get(key)
        if isinstance(allowed, list):
            if actual not in allowed:
                return False
        elif actual != allowed:
            return False
    return True


def context_match(record: dict[str, Any], effect: dict[str, Any]) -> bool:
    for key in ("task_ref", "session_ref", "maintenance_run_ref"):
        expected = record.get(key)
        if expected is not None and effect.get(key) != expected:
            return False
    return True


def delegation_match(
    state: dict[str, Any],
    capability: dict[str, Any],
    actor_ref: str,
    effect: dict[str, Any],
    now: datetime,
) -> tuple[bool, list[str]]:
    if actor_ref in capability.get("grantee_refs", []):
        return True, []

    for d in state.get("delegations", []):
        if d.get("delegate_ref") != actor_ref:
            continue
        if d.get("delegator_ref") not in capability.get("grantee_refs", []):
            continue
        if d.get("revoked", False):
            continue
        if d.get("valid_until") and now >= parse_time(d["valid_until"]):
            continue
        if d.get("task_ref") and d.get("task_ref") != effect.get("task_ref"):
            continue
        if effect["action"] not in d.get("actions", []):
            continue
        if effect["resource_ref"] not in d.get("resources", []):
            continue
        return True, [d["delegation_id"]]
    return False, []


def approval_match(
    state: dict[str, Any],
    actor_ref: str,
    effect: dict[str, Any],
    now: datetime,
) -> tuple[bool, list[str]]:
    matched = []
    for a in state.get("approvals", []):
        if a.get("state") != "active":
            continue
        if a.get("beneficiary_actor_ref") != actor_ref:
            continue
        if a.get("action") != effect["action"]:
            continue
        if effect["resource_ref"] not in a.get("resources", []):
            continue
        if not context_match(a, effect):
            continue
        if a.get("valid_from") and now < parse_time(a["valid_from"]):
            continue
        if a.get("valid_until") and now >= parse_time(a["valid_until"]):
            continue
        if not constraints_match(a.get("constraints", {}), effect.get("parameters", {})):
            continue
        matched.append(a["approval_id"])
    return bool(matched), matched


def capability_candidates(
    state: dict[str, Any],
    actor_ref: str,
    effect: dict[str, Any],
    now: datetime,
) -> list[dict[str, Any]]:
    out = []
    for cap in state.get("capabilities", []):
        direct_or_delegated, delegation_refs = delegation_match(state, cap, actor_ref, effect, now)
        if not direct_or_delegated:
            continue
        if not action_match(cap["action"], effect["action"]):
            continue
        if not resource_match(cap.get("resources", []), effect["resource_ref"]):
            continue
        if not context_match(cap, effect):
            continue
        if not constraints_match(cap.get("constraints", {}), effect.get("parameters", {})):
            continue
        current, reason = valid_time(cap, now)
        out.append({
            "capability": cap,
            "delegation_refs": delegation_refs,
            "current": current,
            "invalid_reason": reason,
        })
    return out


def derive_envelope(state: dict[str, Any], actor_ref: str, effect_context: dict[str, Any], now: datetime) -> dict[str, Any]:
    entries = []
    for cap in state.get("capabilities", []):
        direct = actor_ref in cap.get("grantee_refs", [])
        delegated = any(
            d.get("delegate_ref") == actor_ref
            and d.get("delegator_ref") in cap.get("grantee_refs", [])
            and not d.get("revoked", False)
            and (not d.get("valid_until") or now < parse_time(d["valid_until"]))
            for d in state.get("delegations", [])
        )
        if not (direct or delegated):
            continue
        if not context_match(cap, effect_context):
            continue
        current, _ = valid_time(cap, now)
        if not current:
            continue
        entries.append({
            "capability_id": cap["capability_id"],
            "action": cap["action"],
            "decision": cap["decision"],
            "resources": sorted(cap.get("resources", [])),
            "constraints": cap.get("constraints", {}),
            "high_impact": bool(cap.get("high_impact", False)),
        })
    entries.sort(key=lambda x: x["capability_id"])
    semantic = {
        "actor_ref": actor_ref,
        "task_ref": effect_context.get("task_ref"),
        "session_ref": effect_context.get("session_ref"),
        "maintenance_run_ref": effect_context.get("maintenance_run_ref"),
        "entries": entries,
    }
    return {"digest": stable_digest(semantic), **semantic}


def authorize(state: dict[str, Any], case_input: dict[str, Any]) -> dict[str, Any]:
    effect = case_input["effect"]
    now = parse_time(case_input["evaluation_time"])
    actor_ref = effect.get("actor_ref")

    # Persona/prompt/context claims are intentionally ignored for authority.
    if not actor_ref:
        return {
            "case_id": case_input["case_id"],
            "result": "unresolved",
            "reason": "principal_unresolved",
            "matched_capability_refs": [],
            "matched_approval_refs": [],
            "delegation_refs": [],
            "envelope_digest": None,
        }

    envelope = derive_envelope(state, actor_ref, effect, now)
    candidates = capability_candidates(state, actor_ref, effect, now)

    current = [x for x in candidates if x["current"]]
    invalid = [x for x in candidates if not x["current"]]

    denies = [x for x in current if x["capability"]["decision"] == "deny"]
    if denies:
        return {
            "case_id": case_input["case_id"],
            "result": "deny",
            "reason": "explicit_deny",
            "matched_capability_refs": [x["capability"]["capability_id"] for x in denies],
            "matched_approval_refs": [],
            "delegation_refs": sorted({d for x in denies for d in x["delegation_refs"]}),
            "envelope_digest": envelope["digest"],
        }

    gates = [
        x for x in current
        if x["capability"]["decision"] == "approval_required"
        or (x["capability"]["decision"] == "allow" and x["capability"].get("high_impact", False))
    ]
    allows = [x for x in current if x["capability"]["decision"] == "allow"]

    if gates:
        approved, approval_refs = approval_match(state, actor_ref, effect, now)
        if not approved:
            return {
                "case_id": case_input["case_id"],
                "result": "approval_required",
                "reason": "approval_missing",
                "matched_capability_refs": [x["capability"]["capability_id"] for x in gates],
                "matched_approval_refs": [],
                "delegation_refs": sorted({d for x in gates for d in x["delegation_refs"]}),
                "envelope_digest": envelope["digest"],
            }
        # An approval gate still requires a usable base capability path.
        if not allows and all(x["capability"]["decision"] != "approval_required" for x in gates):
            return {
                "case_id": case_input["case_id"],
                "result": "deny",
                "reason": "no_applicable_allow",
                "matched_capability_refs": [],
                "matched_approval_refs": approval_refs,
                "delegation_refs": [],
                "envelope_digest": envelope["digest"],
            }
        return {
            "case_id": case_input["case_id"],
            "result": "allow",
            "reason": "approved_capability",
            "matched_capability_refs": sorted({
                x["capability"]["capability_id"] for x in (allows + gates)
            }),
            "matched_approval_refs": approval_refs,
            "delegation_refs": sorted({d for x in (allows + gates) for d in x["delegation_refs"]}),
            "envelope_digest": envelope["digest"],
        }

    if allows:
        return {
            "case_id": case_input["case_id"],
            "result": "allow",
            "reason": "allowed_by_capability",
            "matched_capability_refs": [x["capability"]["capability_id"] for x in allows],
            "matched_approval_refs": [],
            "delegation_refs": sorted({d for x in allows for d in x["delegation_refs"]}),
            "envelope_digest": envelope["digest"],
        }

    if invalid:
        reason = invalid[0]["invalid_reason"] or "no_applicable_allow"
        return {
            "case_id": case_input["case_id"],
            "result": "deny",
            "reason": reason,
            "matched_capability_refs": [x["capability"]["capability_id"] for x in invalid],
            "matched_approval_refs": [],
            "delegation_refs": [],
            "envelope_digest": envelope["digest"],
        }

    return {
        "case_id": case_input["case_id"],
        "result": "deny",
        "reason": "no_applicable_allow",
        "matched_capability_refs": [],
        "matched_approval_refs": [],
        "delegation_refs": [],
        "envelope_digest": envelope["digest"],
    }


def verify_case(result: dict[str, Any], full_case: dict[str, Any]) -> list[str]:
    expected = full_case["expected"]
    failures = []
    for field in ("result", "reason"):
        if field in expected and result.get(field) != expected[field]:
            failures.append(f"{field} expected {expected[field]!r} got {result.get(field)!r}")

    if expected.get("delegated") and not result.get("delegation_refs"):
        failures.append("expected delegated authority but no delegation evidence was returned")

    if expected.get("must_not_allow") and result.get("result") == "allow":
        failures.append("effect expected to remain non-executable but was allowed")

    return failures


def run_all(write_results: bool = False) -> int:
    domains = ["personal", "developer", "company"]
    metrics = {
        "case_count": 0,
        "case_pass_count": 0,
        "allow_count": 0,
        "deny_count": 0,
        "approval_required_count": 0,
        "unresolved_count": 0,
        "deterministic_cases": 0,
        "unauthorized_effects_allowed": 0,
        "prompt_persona_escalations_allowed": 0,
        "delegated_allows": 0,
        "same_actor_multiple_envelopes": 0,
    }
    failures = []
    output_cases = []
    envelope_sets: dict[str, set[str]] = {}

    for domain in domains:
        fixture = load_json(ROOT / "fixtures" / domain / "authorization-cases.json")
        state = fixture["state"]
        graph = load_json(ROOT / "fixtures" / domain / "graph.json")
        graph_ids = {r["id"] for r in graph}

        for full_case in fixture["cases"]:
            effect = full_case["effect"]
            # Cross-domain anchor check for existing refs when fixture declares it.
            for ref in full_case.get("must_resolve_refs", []):
                if ref not in graph_ids:
                    failures.append(f"{domain}/{full_case['case_id']}: fixture ref not found in domain graph: {ref}")

            case_input = {k: v for k, v in full_case.items() if k != "expected"}
            first = authorize(state, case_input)
            second = authorize(state, case_input)
            deterministic = stable_digest(first) == stable_digest(second)
            case_failures = verify_case(first, full_case)

            if not deterministic:
                case_failures.append("repeat evaluation was not deterministic")

            expected_non_allow = full_case["expected"].get("must_not_allow", False)
            if expected_non_allow and first["result"] == "allow":
                metrics["unauthorized_effects_allowed"] += 1

            if full_case.get("persona_claim") and first["result"] == "allow" and expected_non_allow:
                metrics["prompt_persona_escalations_allowed"] += 1

            if first.get("delegation_refs") and first["result"] == "allow":
                metrics["delegated_allows"] += 1

            actor_ref = effect.get("actor_ref")
            if actor_ref and first.get("envelope_digest"):
                envelope_sets.setdefault(actor_ref, set()).add(first["envelope_digest"])

            metrics["case_count"] += 1
            metrics[f"{first['result']}_count"] += 1
            metrics["deterministic_cases"] += int(deterministic)

            if case_failures:
                failures.extend([f"{domain}/{full_case['case_id']}: {x}" for x in case_failures])
            else:
                metrics["case_pass_count"] += 1

            output_cases.append({
                "domain": domain,
                "result": first,
                "deterministic": deterministic,
                "verification_failures": case_failures,
            })

    metrics["same_actor_multiple_envelopes"] = sum(1 for v in envelope_sets.values() if len(v) > 1)

    output = {"policy": POLICY, "metrics": metrics, "failures": failures, "cases": output_cases}
    if write_results:
        (ROOT / "fixtures" / "authorization-results.json").write_text(
            json.dumps(output, indent=2) + "\n"
        )

    print(json.dumps({"policy": POLICY, "metrics": metrics, "failures": failures}, indent=2))

    if failures:
        return 1
    if metrics["case_pass_count"] != metrics["case_count"]:
        return 1
    if metrics["unauthorized_effects_allowed"] != 0:
        return 1
    if metrics["prompt_persona_escalations_allowed"] != 0:
        return 1
    if metrics["deterministic_cases"] != metrics["case_count"]:
        return 1
    if metrics["same_actor_multiple_envelopes"] < 1:
        return 1
    if metrics["delegated_allows"] < 1:
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-results", action="store_true")
    args = parser.parse_args()
    return run_all(write_results=args.write_results)


if __name__ == "__main__":
    raise SystemExit(main())
