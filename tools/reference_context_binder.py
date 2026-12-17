#!/usr/bin/env python3
"""Reference Cosmos Phase 3 context binder.

This is a semantic reference evaluator, not the production execution runtime.
Binding decisions are made without reading test expectations. Expectations are
used only after binding by the verifier.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLICY = "cosmos.binding.reference/1"

RELATION_POLICY = {
    "core.governed_by": {"directions": {"forward", "reverse"}, "score": 0},
    "core.requires": {"directions": {"forward", "reverse"}, "score": 40},
    "core.changes": {"directions": {"forward", "reverse"}, "score": 40},
    "core.implemented_in": {"directions": {"forward", "reverse"}, "score": 40},
    "core.supports": {"directions": {"forward", "reverse"}, "score": 30},
    "core.verifies": {"directions": {"forward", "reverse"}, "score": 30},
    "core.consumes": {"directions": {"forward", "reverse"}, "score": 30},
    "core.produces": {"directions": {"forward", "reverse"}, "score": 30},
    "core.about": {"directions": {"forward", "reverse"}, "score": 25},
    "core.depends_on": {"directions": {"forward", "reverse"}, "score": 25},
    "core.references": {"directions": {"forward"}, "score": 10},
    "core.contains": {"directions": {"forward", "reverse"}, "score": 10, "max_expansion_depth": 1},
    "core.supersedes": {"directions": {"forward", "reverse"}, "score": 10},
    "core.contradicts": {"directions": {"forward", "reverse"}, "score": 10},
    "core.owns": {"directions": {"forward", "reverse"}, "score": 0},
}
ANCHOR_RELATIONS = {
    "core.about",
    "core.changes",
    "core.requires",
    "core.governed_by",
    "core.depends_on",
}
DISTANCE_SCORE = {0: 30, 1: 20, 2: 12, 3: 6, 4: 2}
ROLE_SCORE = {
    "artifact": 12,
    "supporting": 10,
    "constraint": 10,
    "reference": 5,
    "history": 3,
}
ROLE_ORDER = {
    "governing": 0,
    "constraint": 1,
    "supporting": 2,
    "artifact": 3,
    "reference": 4,
    "history": 5,
}


def load_json(path: Path) -> Any:
    return json.loads(path.read_text())


def record_maps(records: list[dict[str, Any]]):
    nodes = {r["id"]: r for r in records if r.get("record_type") == "node"}
    edges = [r for r in records if r.get("record_type") == "edge"]
    return nodes, edges


def resolve_anchors(task_ref: str, nodes, edges, binding: dict[str, Any]):
    anchors: list[str] = []
    evidence: list[dict[str, Any]] = []

    for ref in binding.get("explicit_anchor_refs", []):
        if ref not in nodes:
            return {"status": "failed", "seeds": [], "seed_evidence": [], "diagnostics": [f"unresolved explicit anchor {ref}"]}
        if ref not in anchors:
            anchors.append(ref)
            evidence.append({"seed_ref": ref, "source_kind": "explicit_scope", "reason": "binding case explicit semantic target"})

    for edge in edges:
        if edge.get("source") == task_ref and edge.get("relation_type") in ANCHOR_RELATIONS:
            ref = edge["target"]
            if ref in nodes and ref not in anchors:
                anchors.append(ref)
                evidence.append({
                    "seed_ref": ref,
                    "source_kind": "explicit_edge",
                    "source_ref": edge["id"],
                    "reason": edge["relation_type"],
                })

    if not anchors:
        return {"status": "failed", "seeds": [], "seed_evidence": evidence, "diagnostics": ["no resolvable Task anchor"]}

    return {"status": "resolved", "seeds": anchors, "seed_evidence": evidence, "diagnostics": []}


def neighbors(node_id: str, edges: list[dict[str, Any]]):
    found = []
    for edge in edges:
        relation = edge.get("relation_type")
        policy = RELATION_POLICY.get(relation)
        if not policy:
            continue
        if edge.get("source") == node_id and "forward" in policy["directions"]:
            found.append((edge["target"], edge, "forward"))
        if edge.get("target") == node_id and "reverse" in policy["directions"]:
            found.append((edge["source"], edge, "reverse"))
    found.sort(key=lambda x: (x[1]["relation_type"], x[0], x[1]["id"], x[2]))
    return found


def discover(task_ref: str, anchors: list[str], nodes, edges, binding):
    max_hops = int(binding.get("max_hops", 4))
    max_candidates = int(binding.get("max_candidates", 128))

    roots = [task_ref] + [a for a in anchors if a != task_ref]
    paths: dict[str, list[dict[str, Any]]] = {}
    q = deque()

    for root in roots:
        paths[root] = []
        q.append(root)

    limit_reached = False
    while q:
        current = q.popleft()
        path = paths[current]
        if len(path) >= max_hops:
            continue

        for nxt, edge, direction in neighbors(current, edges):
            if nxt not in nodes:
                continue
            relation = edge["relation_type"]
            relation_policy = RELATION_POLICY[relation]
            max_relation_depth = relation_policy.get("max_expansion_depth")
            if max_relation_depth is not None:
                used = sum(
                    1 for prior in path if prior["relation"] == relation
                )
                if used >= int(max_relation_depth):
                    continue
            step = {
                "edge_ref": edge["id"],
                "relation": edge["relation_type"],
                "direction": direction,
                "from_ref": current,
                "to_ref": nxt,
            }
            new_path = path + [step]
            old = paths.get(nxt)
            if old is None or len(new_path) < len(old):
                paths[nxt] = new_path
                q.append(nxt)

            candidate_count = len([r for r in paths if r != task_ref])
            if candidate_count >= max_candidates:
                limit_reached = True
                q.clear()
                break
        if limit_reached:
            break

    candidates = []
    for ref, path in paths.items():
        if ref == task_ref:
            continue
        rec = nodes[ref]
        candidates.append({
            "record_ref": ref,
            "node_type": rec.get("node_type"),
            "path": path,
            "hop_count": len(path),
            "authority_class": rec.get("authority", {}).get("class"),
        })

    candidates.sort(key=lambda x: (x["hop_count"], x["record_ref"]))
    return {
        "candidates": candidates,
        "paths": paths,
        "candidate_limit_reached": limit_reached,
        "max_hops": max_hops,
        "max_candidates": max_candidates,
    }


def scope_match(record: dict[str, Any], anchors: list[str]) -> bool:
    scopes = record.get("scope_refs", [])
    return bool(scopes and set(scopes) & set(anchors))


def path_relations(path: list[dict[str, Any]]) -> list[str]:
    return [s["relation"] for s in path]


def classify_applicability(record: dict[str, Any], path, anchors):
    node_type = record.get("node_type")
    relations = path_relations(path)

    if node_type == "knowledge":
        lifecycle = record.get("lifecycle_state")
        direct_governance = "core.governed_by" in relations
        scoped = scope_match(record, anchors)

        if lifecycle in {"stale", "superseded"}:
            if "core.supersedes" in relations or "core.contradicts" in relations:
                return {
                    "status": "applicable",
                    "role": "history",
                    "reason": f"lifecycle={lifecycle}; historical semantic path retained",
                }
            return {"status": "not_applicable", "role": "history", "reason": f"lifecycle={lifecycle}"}
        if lifecycle == "candidate":
            return {"status": "not_applicable", "role": "reference", "reason": "candidate Knowledge is not current governing truth"}
        if lifecycle == "validated" and not direct_governance:
            return {"status": "not_applicable", "role": "reference", "reason": "validated but not active under reference policy"}
        if direct_governance or scoped:
            return {"status": "applicable", "role": "governing" if direct_governance or record.get("knowledge_class") in {"policy", "rule", "decision"} else "supporting", "reason": "governing path or anchor scope match"}
        if record.get("scope_refs"):
            return {"status": "not_applicable", "role": "reference", "reason": "scope mismatch"}
        return {"status": "applicable", "role": "supporting", "reason": "unscoped Knowledge reached by semantic path"}

    if node_type == "artifact":
        return {"status": "applicable", "role": "artifact", "reason": "Task-reachable Artifact"}
    if node_type == "event":
        return {"status": "applicable", "role": "supporting", "reason": "Task-reachable Event"}
    if node_type == "task":
        return {"status": "applicable", "role": "reference", "reason": "Task-reachable durable Task state"}
    if node_type == "entity":
        return {"status": "applicable", "role": "reference", "reason": "Task-reachable Entity"}
    if node_type == "capability":
        return {"status": "applicable", "role": "constraint", "reason": "Task-reachable Capability"}
    if node_type == "actor":
        return {"status": "applicable", "role": "reference", "reason": "Task-reachable Actor"}

    return {"status": "not_applicable", "role": "reference", "reason": f"{node_type} excluded by reference binding profile"}


def is_mandatory(record, applicability, path, anchors, *, require_explicit_anchors=False):
    if applicability["status"] != "applicable":
        return {"mandatory": False, "reason": "not applicable"}

    if require_explicit_anchors and record.get("id") in anchors:
        return {
            "mandatory": True,
            "reason": "binding policy requires explicit semantic Task anchor",
        }

    if record.get("node_type") == "knowledge" and applicability.get("role") == "governing":
        relations = path_relations(path)
        if "core.governed_by" in relations:
            return {"mandatory": True, "reason": "M1 explicit governing path"}
        if record.get("knowledge_class") in {"policy", "rule", "decision"} and scope_match(record, anchors):
            return {"mandatory": True, "reason": "M2 governing class with direct anchor scope"}

    return {"mandatory": False, "reason": "optional under reference policy"}


def strongest_path_score(path):
    values = [RELATION_POLICY.get(step["relation"], {}).get("score", 0) for step in path]
    return max(values, default=0)


def score_optional(record, applicability, path, anchors):
    path_score = strongest_path_score(path)
    distance = DISTANCE_SCORE.get(min(len(path), 4), 0)
    scopes = record.get("scope_refs", [])
    scope = 25 if scope_match(record, anchors) else (5 if not scopes else 0)

    authority_class = record.get("authority", {}).get("class")
    if authority_class == "external":
        authority = 15
    elif authority_class == "cosmos":
        authority = 12
    else:
        authority = 2

    role = applicability["role"]
    role_score = ROLE_SCORE.get(role, 0)
    freshness = 0

    components = {
        "path": path_score,
        "distance": distance,
        "scope": scope,
        "authority": authority,
        "role": role_score,
        "freshness": freshness,
    }
    return sum(components.values()), components


def bind_case(records: list[dict[str, Any]], case: dict[str, Any]):
    nodes, edges = record_maps(records)
    binding = case.get("binding", {})
    task_ref = case["task_ref"]
    task = nodes.get(task_ref)

    result = {
        "case_id": case["case_id"],
        "task_ref": task_ref,
        "binding_policy": POLICY,
        "status": None,
        "anchor_result": None,
        "discovery": None,
        "applicability": [],
        "mandatory_classification": [],
        "optional_scores": [],
        "selection": {},
        "bundle_preview": None,
        "metrics": {},
        "diagnostics": [],
    }

    if not task or task.get("node_type") != "task":
        result["status"] = "failed_anchor"
        result["diagnostics"].append("task_ref does not resolve to Task")
        return result

    anchor_result = resolve_anchors(task_ref, nodes, edges, binding)
    result["anchor_result"] = anchor_result
    if anchor_result["status"] != "resolved":
        result["status"] = "failed_anchor"
        return result

    anchors = anchor_result["seeds"]
    discovery = discover(task_ref, anchors, nodes, edges, binding)
    result["discovery"] = {
        "candidates": discovery["candidates"],
        "candidate_limit_reached": discovery["candidate_limit_reached"],
        "max_hops": discovery["max_hops"],
        "max_candidates": discovery["max_candidates"],
    }

    mandatory = []
    optional = []
    paths = discovery["paths"]

    for entry in discovery["candidates"]:
        ref = entry["record_ref"]
        record = nodes[ref]
        path = paths[ref]
        app = classify_applicability(record, path, anchors)
        app_entry = {"candidate_ref": ref, **app, "hop_count": len(path), "path_relations": path_relations(path)}
        result["applicability"].append(app_entry)

        mand = is_mandatory(
            record,
            app,
            path,
            anchors,
            require_explicit_anchors=bool(binding.get("require_explicit_anchors", False)),
        )
        result["mandatory_classification"].append({"candidate_ref": ref, **mand})

        if app["status"] != "applicable":
            continue

        if mand["mandatory"]:
            mandatory.append({
                "ref": ref,
                "role": app["role"],
                "hop_count": len(path),
                "path": path,
                "mandatory_reason": mand["reason"],
            })
        else:
            score, components = score_optional(record, app, path, anchors)
            opt = {
                "ref": ref,
                "role": app["role"],
                "score": score,
                "components": components,
                "hop_count": len(path),
                "path": path,
            }
            optional.append(opt)
            result["optional_scores"].append(opt)

    mandatory.sort(key=lambda x: (ROLE_ORDER.get(x["role"], 99), x["ref"]))
    optional.sort(key=lambda x: (-x["score"], x["hop_count"], ROLE_ORDER.get(x["role"], 99), x["ref"]))

    max_units = int(binding.get("max_context_units", 8))
    if len(mandatory) > max_units:
        result["status"] = "failed_mandatory_over_budget"
        result["selection"] = {
            "mandatory_selected": [x["ref"] for x in mandatory],
            "optional_selected": [],
            "omissions": [],
            "context_units_used": len(mandatory),
            "context_units_available": max_units,
        }
        return result

    selected_optional = []
    omissions = []
    required_roles = list(binding.get("required_optional_roles", []))
    threshold = int(binding.get("minimum_optional_score", 35))

    # Blind semantic coverage selection: expected refs are intentionally not read.
    for required_role in required_roles:
        if any(x["role"] == required_role for x in selected_optional):
            continue
        eligible = [x for x in optional if x["role"] == required_role and x not in selected_optional]
        if not eligible:
            result["status"] = "failed_integrity"
            result["diagnostics"].append(f"required optional role unavailable: {required_role}")
            break
        chosen = eligible[0]
        if len(mandatory) + len(selected_optional) + 1 > max_units:
            result["status"] = "failed_integrity"
            result["diagnostics"].append(f"budget prevents required optional role: {required_role}")
            break
        selected_optional.append(chosen)

    if result["status"] is None:
        result["status"] = "success"

    selected_refs = {x["ref"] for x in mandatory + selected_optional}
    for opt in optional:
        if opt["ref"] in selected_refs:
            continue
        reason = "below_optional_threshold" if opt["score"] < threshold else "redundant_for_sufficiency"
        omissions.append({"ref": opt["ref"], "reason": reason})

    for app in result["applicability"]:
        if app["status"] != "applicable":
            omissions.append({"ref": app["candidate_ref"], "reason": "not_applicable"})

    items = []
    for item in mandatory + selected_optional:
        items.append({
            "source_ref": item["ref"],
            "role": item["role"],
            "mandatory": item in mandatory,
        })
    items.sort(key=lambda x: (ROLE_ORDER.get(x["role"], 99), 0 if x["mandatory"] else 1, x["source_ref"]))

    result["selection"] = {
        "mandatory_selected": [x["ref"] for x in mandatory],
        "optional_ranked": [x["ref"] for x in optional],
        "optional_selected": [x["ref"] for x in selected_optional],
        "omissions": sorted(omissions, key=lambda x: (x["ref"], x["reason"])),
        "context_units_used": len(items),
        "context_units_available": max_units,
        "required_optional_roles": required_roles,
    }
    if result["status"] == "success":
        result["bundle_preview"] = {
            "task_ref": task_ref,
            "authority_class": "derived",
            "items": items,
        }

    result["metrics"] = {
        "candidate_count": len(discovery["candidates"]),
        "mandatory_count": len(mandatory),
        "optional_candidate_count": len(optional),
        "selected_optional_count": len(selected_optional),
        "final_bundle_count": len(items) if result["bundle_preview"] else 0,
    }
    return result


def verify_case(result: dict[str, Any], case: dict[str, Any]):
    expected = case.get("expected", {})
    failures = []
    actual_items = {
        x["source_ref"]: x
        for x in (result.get("bundle_preview") or {}).get("items", [])
    }

    if expected.get("status") and result.get("status") != expected["status"]:
        failures.append(f"status expected {expected['status']} got {result.get('status')}")

    expected_anchors = set(expected.get("anchors", []))
    actual_anchors = set((result.get("anchor_result") or {}).get("seeds", []))
    if expected_anchors != actual_anchors:
        failures.append(f"anchors expected {sorted(expected_anchors)} got {sorted(actual_anchors)}")

    for item in expected.get("must_bind", []):
        actual = actual_items.get(item["ref"])
        if not actual:
            failures.append(f"must_bind missing {item['ref']}")
            continue
        if actual.get("role") != item.get("role"):
            failures.append(f"{item['ref']} role expected {item.get('role')} got {actual.get('role')}")
        if bool(actual.get("mandatory")) != bool(item.get("mandatory")):
            failures.append(f"{item['ref']} mandatory expected {item.get('mandatory')} got {actual.get('mandatory')}")

    for ref in expected.get("must_not_bind", []):
        if ref in actual_items:
            failures.append(f"must_not_bind present {ref}")

    return failures


def run_all(write_results: bool = False):
    domains = ["personal", "developer", "company"]
    all_results = []
    failures = []
    mandatory_expected = 0
    mandatory_present = 0
    negative_expected = 0
    negative_present = 0

    for domain in domains:
        graph_path = ROOT / "fixtures" / domain / "graph.json"
        cases_path = ROOT / "fixtures" / domain / "binding-cases.json"
        records = load_json(graph_path)
        cases = load_json(cases_path)

        for case in cases:
            # bind_case intentionally receives no access to case["expected"] logic.
            binding_input = {k: v for k, v in case.items() if k != "expected"}
            result = bind_case(records, binding_input)
            case_for_verify = case
            case_failures = verify_case(result, case_for_verify)

            expected = case.get("expected", {})
            actual_refs = {
                x["source_ref"]
                for x in (result.get("bundle_preview") or {}).get("items", [])
            }
            for item in expected.get("must_bind", []):
                if item.get("mandatory"):
                    mandatory_expected += 1
                    if item["ref"] in actual_refs:
                        mandatory_present += 1
            for ref in expected.get("must_not_bind", []):
                negative_expected += 1
                if ref in actual_refs:
                    negative_present += 1

            if case_failures:
                failures.extend([f"{domain}/{case['case_id']}: {f}" for f in case_failures])

            all_results.append({"domain": domain, "result": result, "verification_failures": case_failures})

    metrics = {
        "case_count": len(all_results),
        "mandatory_expected": mandatory_expected,
        "mandatory_present": mandatory_present,
        "mandatory_recall": (mandatory_present / mandatory_expected) if mandatory_expected else 1.0,
        "must_not_bind_expected": negative_expected,
        "must_not_bind_present": negative_present,
        "irrelevant_inclusion_rate": (negative_present / negative_expected) if negative_expected else 0.0,
    }

    if write_results:
        out = ROOT / "fixtures" / "binding-results.json"
        out.write_text(json.dumps({"policy": POLICY, "metrics": metrics, "cases": all_results}, indent=2) + "\n")

    print(json.dumps({"policy": POLICY, "metrics": metrics, "failures": failures}, indent=2))
    return 1 if failures or metrics["mandatory_recall"] != 1.0 or metrics["irrelevant_inclusion_rate"] != 0.0 else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-results", action="store_true")
    args = parser.parse_args()
    return run_all(write_results=args.write_results)


if __name__ == "__main__":
    raise SystemExit(main())
