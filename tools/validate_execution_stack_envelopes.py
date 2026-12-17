"""Validate Cosmos 1.6 Execution Stack Envelope fixtures and semantics."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "execution-stack-envelope.schema.json"
FIXTURES = ROOT / "fixtures" / "execution-stack" / "envelopes"
FORBIDDEN_FIELDS = {"credential", "credentials", "api_key", "token", "secret", "authorization_header", "private_reasoning", "chain_of_thought", "prompt", "prompt_transcript", "raw_request", "raw_response", "headers", "body"}


def canonical_digest(document: dict[str, Any]) -> str:
    unsigned = dict(document)
    unsigned.pop("envelope_digest", None)
    encoded = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _forbidden_paths(value: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key.lower() in FORBIDDEN_FIELDS:
                found.append(child_path)
            found.extend(_forbidden_paths(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_forbidden_paths(child, f"{path}[{index}]"))
    return found


def validate_document(document: dict[str, Any], predecessors: dict[str, dict[str, Any]]) -> list[str]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = ["E_SCHEMA" for _ in Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(document)]
    if canonical_digest(document) != document.get("envelope_digest"):
        errors.append("E_DIGEST_MISMATCH")
    if _forbidden_paths(document):
        errors.append("E_FORBIDDEN_FIELD")

    routing = document.get("routing", {})
    chain = routing.get("route_chain", [])
    if [route.get("sequence") for route in chain] != list(range(len(chain))):
        errors.append("E_ROUTE_SEQUENCE")
    selected = [route for route in chain if route.get("outcome") == "selected"]
    if len(selected) != 1:
        errors.append("E_ROUTE_SELECTION_COUNT")
    elif chain and selected[0] != chain[-1]:
        errors.append("E_ROUTE_SELECTION_NOT_LAST")
    if len(selected) == 1 and selected[0] != routing.get("resolved_route"):
        errors.append("E_RESOLVED_ROUTE_MISMATCH")
    if routing.get("fallback_used") != (len(chain) > 1):
        errors.append("E_FALLBACK_FLAG_MISMATCH")
    mode = routing.get("mode")
    gateway = document.get("gateway")
    if mode in {"direct", "local"} and (gateway is not None or len(chain) != 1 or routing.get("fallback_used")):
        errors.append("E_DIRECT_LOCAL_ROUTE_SHAPE")
    if mode == "gateway" and gateway is None:
        errors.append("E_GATEWAY_REQUIRED")

    requirements = routing.get("requirements", {})
    allowed_providers = set(requirements.get("allowed_provider_ids", []))
    allowed_models = set(requirements.get("allowed_model_ids", []))
    if allowed_providers and any(route.get("provider_id") not in allowed_providers for route in chain):
        errors.append("E_PROVIDER_NOT_ALLOWED")
    if allowed_models and any(route.get("model_id") not in allowed_models for route in chain):
        errors.append("E_MODEL_NOT_ALLOWED")
    capabilities = document.get("model", {}).get("capabilities", {})
    if not set(requirements.get("required_modalities", [])).issubset(set(capabilities.get("modalities", []))):
        errors.append("E_REQUIRED_MODALITY_UNSUPPORTED")
    if capabilities.get("context_capacity_tokens", 0) < requirements.get("minimum_context_tokens", 0):
        errors.append("E_CONTEXT_CAPACITY_INSUFFICIENT")
    if not set(requirements.get("required_tool_protocols", [])).issubset(set(capabilities.get("tool_protocols", []))):
        errors.append("E_TOOL_PROTOCOL_UNSUPPORTED")
    if requirements.get("structured_output_required") and not capabilities.get("structured_output_supported"):
        errors.append("E_STRUCTURED_OUTPUT_UNSUPPORTED")
    resolved = routing.get("resolved_route", {})
    model = document.get("model", {})
    if (model.get("resolved_provider_id"), model.get("resolved_model_id"), model.get("resolved_model_revision")) != (resolved.get("provider_id"), resolved.get("model_id"), resolved.get("model_revision")):
        errors.append("E_MODEL_ROUTE_MISMATCH")
    if set(routing.get("route_receipt_refs", [])) != {route.get("route_receipt_ref") for route in chain}:
        errors.append("E_ROUTE_RECEIPT_SET_MISMATCH")

    identity = document.get("identity", {})
    verifier = document.get("verifier", {})
    outcome = document.get("outcome", {})
    if outcome.get("completion_verdict") == "verified":
        if verifier.get("independence") == "none":
            errors.append("E_VERIFIER_NOT_INDEPENDENT")
        if verifier.get("principal_ref") == identity.get("principal_ref"):
            errors.append("E_VERIFIER_PRINCIPAL_NOT_INDEPENDENT")
        if not verifier.get("evidence_refs"):
            errors.append("E_VERIFIER_EVIDENCE_MISSING")
        if not set(verifier.get("evidence_refs", [])).issubset(set(document.get("evidence_refs", []))):
            errors.append("E_COMPLETION_EVIDENCE_NOT_REFERENCED")

    continuity = document.get("continuity", {})
    if continuity.get("mode") == "initial":
        if any(continuity.get(key) is not None for key in ("replaces_envelope_ref", "previous_episode_ref", "checkpoint_ref")):
            errors.append("E_INITIAL_HAS_PREDECESSOR")
    else:
        predecessor_ref = continuity.get("replaces_envelope_ref")
        if not predecessor_ref or not continuity.get("previous_episode_ref") or not continuity.get("checkpoint_ref"):
            errors.append("E_REPLACEMENT_PREDECESSOR_MISSING")
        predecessor = predecessors.get(predecessor_ref)
        if predecessor:
            previous_identity = predecessor["identity"]
            if identity.get("world_ref") != previous_identity.get("world_ref"):
                errors.append("E_CONTINUITY_WORLD_MISMATCH")
            if identity.get("task_ref") != previous_identity.get("task_ref"):
                errors.append("E_CONTINUITY_TASK_MISMATCH")
            if identity.get("actor_ref") == previous_identity.get("actor_ref") and continuity.get("mode") == "replacement":
                errors.append("E_REPLACEMENT_ACTOR_UNCHANGED")
        elif predecessor_ref:
            errors.append("E_REPLACEMENT_PREDECESSOR_UNKNOWN")
        if not set(continuity.get("evidence_refs", [])).issubset(set(document.get("evidence_refs", []))):
            errors.append("E_CONTINUITY_EVIDENCE_NOT_REFERENCED")

    return sorted(set(errors))


def load_documents(prefix: str) -> dict[str, dict[str, Any]]:
    return {path.name: json.loads(path.read_text(encoding="utf-8")) for path in sorted(FIXTURES.glob(f"{prefix}-*.json"))}


def main() -> int:
    valid = load_documents("valid")
    invalid = load_documents("invalid")
    predecessors = {doc["envelope_id"]: doc for doc in valid.values()}
    failures: list[str] = []
    for name, document in valid.items():
        errors = validate_document(document, predecessors)
        if errors:
            failures.append(f"{name}: unexpectedly rejected: {errors}")
    expected = json.loads((FIXTURES / "expected-invalid.json").read_text(encoding="utf-8"))
    for name, document in invalid.items():
        errors = validate_document(document, predecessors)
        missing = [code for code in expected[name] if code not in errors]
        if not errors or missing:
            failures.append(f"{name}: errors={errors}, missing expected={missing}")
    if failures:
        print("FAIL")
        print("\n".join(failures))
        return 1
    print(f"PASS: {len(valid)} valid fixtures accepted; {len(invalid)} invalid fixtures rejected as expected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
