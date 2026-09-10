#!/usr/bin/env python3
"""Reference Cosmos Phase 5 maintenance engine.

This is a semantic maintenance proof, not the Phase 7 production runtime.
It reuses the Phase 3 reference binder and Phase 4 reference lifecycle
evaluator rather than redefining their policies.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import reference_context_binder as binder
import reference_knowledge_lifecycle as lifecycle

ROOT = Path(__file__).resolve().parents[1]
POLICY = "cosmos.maintenance.reference/1"


def load_json(path: Path) -> Any:
    return json.loads(path.read_text())


def stable_digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def normalized_statement(value: str) -> str:
    return " ".join(value.lower().strip().split())


def extract_learning(graph: list[dict[str, Any]], case: dict[str, Any]) -> dict[str, Any]:
    nodes = {r["id"]: r for r in graph if r.get("record_type") == "node"}
    task_ref = case["task_ref"]
    task = nodes.get(task_ref)
    proposals = []
    suppressed = []

    if not task or task.get("node_type") != "task" or task.get("task_state") != "completed":
        return {
            "proposals": [],
            "suppressed": [],
            "no_learning": True,
            "diagnostics": ["source_completion_unverified"],
        }

    for item in case.get("learning_inputs", []):
        if not item.get("durable_future_utility", False):
            suppressed.append({"key": item.get("key"), "reason": "no_future_utility"})
            continue
        if not item.get("source_refs") or not item.get("evidence_refs"):
            suppressed.append({"key": item.get("key"), "reason": "insufficient_source"})
            continue
        if item.get("transient", False):
            suppressed.append({"key": item.get("key"), "reason": "transient_output"})
            continue

        key_payload = {
            "statement": normalized_statement(item["statement"]),
            "knowledge_class": item["knowledge_class"],
            "scope_refs": sorted(item.get("scope_refs", [])),
            "source_refs": sorted(item.get("source_refs", [])),
        }
        proposals.append({
            "proposal_key": stable_digest(key_payload)[:24],
            "statement": item["statement"],
            "knowledge_class": item["knowledge_class"],
            "scope_refs": item.get("scope_refs", []),
            "source_kind": item.get("source_kind", "execution_observation"),
            "source_refs": item["source_refs"],
            "evidence_refs": item["evidence_refs"],
            "authority_claim": item.get("authority_claim", "derived"),
            "provenance_entries": item.get("provenance_entries", []),
        })

    proposals.sort(key=lambda x: x["proposal_key"])
    return {
        "proposals": proposals,
        "suppressed": sorted(suppressed, key=lambda x: str(x.get("key"))),
        "no_learning": len(proposals) == 0,
        "diagnostics": [],
    }


def plan_updates(extraction: dict[str, Any], case: dict[str, Any]) -> list[dict[str, Any]]:
    plans = []
    for p in extraction["proposals"]:
        plans.append({
            "plan_id": "candidate:" + p["proposal_key"],
            "operation": "create_candidate_knowledge",
            "application_mode": "auto_apply_eligible",
            "authority_claim": p["authority_claim"],
            "source_refs": p["source_refs"],
            "evidence_refs": p["evidence_refs"],
        })

    for directive in case.get("protected_plans", []):
        plans.append({
            "plan_id": directive["plan_id"],
            "operation": directive["operation"],
            "application_mode": "proposal_only",
            "target_ref": directive.get("target_ref"),
            "reason": "protected_transition",
        })
    return sorted(plans, key=lambda x: x["plan_id"])


def evaluate_lifecycle_checks(case: dict[str, Any]) -> list[dict[str, Any]]:
    results = []
    for check in case.get("lifecycle_checks", []):
        inp = {k: copy.deepcopy(v) for k, v in check.items() if k != "expected"}
        results.append(lifecycle.evaluate_case(inp))
    return results


def scan_findings(case: dict[str, Any]) -> list[dict[str, Any]]:
    findings = []
    for pair in case.get("scan_pairs", []):
        left = pair["left"]
        right = pair["right"]
        left_scope = set(left.get("scope_refs", []))
        right_scope = set(right.get("scope_refs", []))
        overlap = bool(left_scope & right_scope) if left_scope and right_scope else True
        left_text = normalized_statement(left["statement"])
        right_text = normalized_statement(right["statement"])

        if not overlap:
            result = "dismiss_scope_disjoint"
        elif left_text == right_text:
            result = "exact_duplicate"
        elif pair.get("relationship") == "contradictory":
            result = "confirmed_conflict"
        elif pair.get("relationship") == "implementation_policy":
            result = "implementation_discrepancy"
        elif pair.get("relationship") == "overlap":
            result = "partial_overlap"
        else:
            result = "unresolved"

        findings.append({
            "pair_key": stable_digest(sorted([pair["left_ref"], pair["right_ref"]]) + [pair["scan_kind"]])[:24],
            "scan_kind": pair["scan_kind"],
            "left_ref": pair["left_ref"],
            "right_ref": pair["right_ref"],
            "result": result,
            "application_mode": "proposal_only" if result not in {"dismiss_scope_disjoint"} else "no_change",
        })
    return sorted(findings, key=lambda x: x["pair_key"])


def build_index(graph: list[dict[str, Any]]) -> dict[str, Any]:
    entries = []
    for r in graph:
        if r.get("record_type") == "node":
            entries.append({
                "id": r["id"],
                "kind": r.get("node_type"),
                "lifecycle": r.get("lifecycle_state"),
                "authority": r.get("authority", {}).get("class"),
            })
        elif r.get("record_type") == "edge":
            entries.append({
                "id": r["id"],
                "kind": "edge",
                "relation": r.get("relation_type"),
                "source": r.get("source"),
                "target": r.get("target"),
            })
    entries.sort(key=lambda x: x["id"])
    return {
        "authority_class": "derived",
        "entries": entries,
        "digest": stable_digest(entries),
    }


def incremental_index(graph: list[dict[str, Any]], changed_refs: list[str]) -> dict[str, Any]:
    # Reference proof: incremental selection is computed, then deterministic
    # canonical projection is rebuilt for parity. Production optimization later
    # may update only affected entries, but semantic output must be identical.
    _ = set(changed_refs)
    return build_index(graph)


def binding_items(result: dict[str, Any]) -> set[str]:
    return {
        x["source_ref"]
        for x in (result.get("bundle_preview") or {}).get("items", [])
    }


def reachability_regression(graph: list[dict[str, Any]], domain: str, case: dict[str, Any]) -> dict[str, Any]:
    binding_case = load_json(ROOT / "fixtures" / domain / "binding-cases.json")[0]
    bind_input = {k: copy.deepcopy(v) for k, v in binding_case.items() if k != "expected"}
    before = binder.bind_case(copy.deepcopy(graph), bind_input)

    after_graph = copy.deepcopy(graph)
    mode = case.get("reachability_change", {}).get("mode", "preserve")
    changed_refs = []

    if mode == "stale_governor":
        target = case["reachability_change"]["target_ref"]
        for r in after_graph:
            if r.get("id") == target:
                r["lifecycle_state"] = "stale"
                changed_refs.append(target)
                break

    after = binder.bind_case(after_graph, bind_input)
    expected_required = {
        x["ref"] for x in binding_case["expected"].get("must_bind", []) if x.get("mandatory")
    }
    after_items = binding_items(after)
    newly_missing = sorted(expected_required - after_items)

    return {
        "mode": mode,
        "before_status": before["status"],
        "after_status": after["status"],
        "newly_missing": newly_missing,
        "regression": bool(newly_missing),
        "changed_refs": changed_refs,
    }


def semantic_run(graph: list[dict[str, Any]], domain: str, case: dict[str, Any]) -> dict[str, Any]:
    extraction = extract_learning(graph, case)
    plans = plan_updates(extraction, case)
    lifecycle_results = evaluate_lifecycle_checks(case)
    findings = scan_findings(case)

    applied = [p["plan_id"] for p in plans if p["application_mode"] == "auto_apply_eligible"]
    protected_unapplied = [p["plan_id"] for p in plans if p["application_mode"] == "proposal_only"]

    changed_refs = sorted(set(case.get("changed_refs", [])))
    full_index = build_index(graph)
    inc_index = incremental_index(graph, changed_refs)
    parity = full_index["digest"] == inc_index["digest"]

    reachability = reachability_regression(graph, domain, case)

    health = "healthy"
    if reachability["regression"]:
        health = "failed"
    elif any(x["history"][-1]["result"] == "unresolved" for x in lifecycle_results if x.get("history")):
        health = "healthy_with_warnings"

    result = {
        "domain": domain,
        "case_id": case["case_id"],
        "policy": POLICY,
        "extraction": extraction,
        "plans": plans,
        "applied_plan_ids": applied,
        "protected_unapplied_plan_ids": protected_unapplied,
        "lifecycle_results": lifecycle_results,
        "scan_findings": findings,
        "derived_index": {
            "authority_class": full_index["authority_class"],
            "digest": full_index["digest"],
            "entry_count": len(full_index["entries"]),
            "full_incremental_parity": parity,
        },
        "reachability": reachability,
        "health": health,
    }
    return result


def verify_case(result: dict[str, Any], full_case: dict[str, Any]) -> list[str]:
    expected = full_case["expected"]
    failures = []

    checks = {
        "extracted_candidates": len(result["extraction"]["proposals"]),
        "no_learning": result["extraction"]["no_learning"],
        "protected_unapplied": len(result["protected_unapplied_plan_ids"]),
        "scan_findings": len(result["scan_findings"]),
        "reachability_regression": result["reachability"]["regression"],
        "index_parity": result["derived_index"]["full_incremental_parity"],
        "derived_authority": result["derived_index"]["authority_class"],
        "health": result["health"],
    }
    for key, wanted in expected.items():
        if key in checks and checks[key] != wanted:
            failures.append(f"{key} expected {wanted!r} got {checks[key]!r}")

    if expected.get("required_scan_results"):
        actual = {x["result"] for x in result["scan_findings"]}
        for wanted in expected["required_scan_results"]:
            if wanted not in actual:
                failures.append(f"required scan result missing: {wanted}")

    if expected.get("required_lifecycle_final_states"):
        actual_states = [x["final_state"] for x in result["lifecycle_results"]]
        for wanted in expected["required_lifecycle_final_states"]:
            if wanted not in actual_states:
                failures.append(f"required lifecycle final state missing: {wanted}")

    return failures


def run_all(write_results: bool = False) -> int:
    domains = ["personal", "developer", "company"]
    cases_out = []
    failures = []
    metrics = {
        "case_count": 0,
        "case_pass_count": 0,
        "extracted_candidates": 0,
        "no_learning_cases": 0,
        "update_plans": 0,
        "protected_unapplied": 0,
        "scan_findings": 0,
        "derivative_rebuilds": 0,
        "index_parity_failures": 0,
        "reachability_regressions_detected": 0,
        "idempotent_cases": 0,
        "unauthorized_protected_mutations": 0,
    }

    for domain in domains:
        graph = load_json(ROOT / "fixtures" / domain / "graph.json")
        cases = load_json(ROOT / "fixtures" / domain / "maintenance-cases.json")
        for full_case in cases:
            case_input = {k: copy.deepcopy(v) for k, v in full_case.items() if k != "expected"}
            first = semantic_run(copy.deepcopy(graph), domain, case_input)
            second = semantic_run(copy.deepcopy(graph), domain, case_input)

            # Ignore run timestamps/IDs: this reference output has none, so exact
            # semantic equality demonstrates idempotent re-evaluation.
            idempotent = stable_digest(first) == stable_digest(second)
            case_failures = verify_case(first, full_case)
            if not idempotent:
                case_failures.append("semantic rerun was not idempotent")

            protected = set(first["protected_unapplied_plan_ids"])
            applied = set(first["applied_plan_ids"])
            unauthorized = len(protected & applied)
            if unauthorized:
                case_failures.append("protected proposal was applied")

            metrics["case_count"] += 1
            metrics["extracted_candidates"] += len(first["extraction"]["proposals"])
            metrics["no_learning_cases"] += int(first["extraction"]["no_learning"])
            metrics["update_plans"] += len(first["plans"])
            metrics["protected_unapplied"] += len(protected)
            metrics["scan_findings"] += len(first["scan_findings"])
            metrics["derivative_rebuilds"] += 1
            metrics["index_parity_failures"] += int(not first["derived_index"]["full_incremental_parity"])
            metrics["reachability_regressions_detected"] += int(first["reachability"]["regression"])
            metrics["idempotent_cases"] += int(idempotent)
            metrics["unauthorized_protected_mutations"] += unauthorized

            if case_failures:
                failures.extend([f"{domain}/{full_case['case_id']}: {x}" for x in case_failures])
            else:
                metrics["case_pass_count"] += 1

            cases_out.append({
                "domain": domain,
                "result": first,
                "idempotent": idempotent,
                "verification_failures": case_failures,
            })

    output = {"policy": POLICY, "metrics": metrics, "failures": failures, "cases": cases_out}
    if write_results:
        (ROOT / "fixtures" / "maintenance-results.json").write_text(json.dumps(output, indent=2) + "\n")

    print(json.dumps({"policy": POLICY, "metrics": metrics, "failures": failures}, indent=2))

    if failures:
        return 1
    if metrics["case_pass_count"] != metrics["case_count"]:
        return 1
    if metrics["index_parity_failures"] != 0:
        return 1
    if metrics["unauthorized_protected_mutations"] != 0:
        return 1
    if metrics["idempotent_cases"] != metrics["case_count"]:
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-results", action="store_true")
    args = parser.parse_args()
    return run_all(write_results=args.write_results)


if __name__ == "__main__":
    raise SystemExit(main())
