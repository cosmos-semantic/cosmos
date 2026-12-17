"""Generate the deterministic P1.01 Execution Stack Envelope fixtures."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "fixtures" / "execution-stack" / "envelopes"


def digest_char(char: str) -> str:
    return "sha256:" + char * 64


def component(identifier: str, version: str, char: str, source: str = "cosmos") -> dict:
    return {"id": identifier, "version": version, "configuration_digest": digest_char(char), "source_authority": source}


def finalize(document: dict) -> dict:
    unsigned = deepcopy(document)
    unsigned.pop("envelope_digest", None)
    encoded = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    document["envelope_digest"] = "sha256:" + hashlib.sha256(encoded).hexdigest()
    return document


def base_envelope() -> dict:
    route = {"sequence": 0, "provider_id": "provider:alpha", "model_id": "model:reasoner", "model_revision": "2026-09", "outcome": "selected", "route_receipt_ref": "artifact:route-direct-1"}
    evidence = ["artifact:route-direct-1", "artifact:verification-1"]
    return {
        "schema": "cosmos.execution-stack-envelope/1",
        "envelope_id": "cosmos:01990000-1000-7000-8000-000000000001",
        "recorded_at": "2026-09-04T12:00:00Z",
        "authority_class": "derived",
        "identity": {"tenant_ref": None, "world_ref": "cosmos:01990000-2000-7000-8000-000000000001", "world_revision": "graph:rev-42", "task_ref": "cosmos:01990000-3000-7000-8000-000000000001", "session_ref": "session:primary", "episode_ref": "episode:direct-1", "principal_ref": "principal:operator-a", "actor_ref": "cosmos:01990000-4000-7000-8000-000000000001"},
        "bindings": {"context_bundle_ref": "cosmos:01990000-5000-7000-8000-000000000001", "context_bundle_digest": digest_char("a"), "binding_record_ref": "cosmos:01990000-6000-7000-8000-000000000001", "capability_envelope_ref": "cosmos:01990000-7000-7000-8000-000000000001", "capability_envelope_digest": digest_char("b"), "policy_revision": "policy:rev-9"},
        "client": component("client:cosmos-cli", "1.6.0-dev", "c"),
        "harness": {"id": "harness:reference", "version": "1.0.0", "adapter_id": "adapter:reference", "adapter_version": "1.0.0", "configuration_digest": digest_char("d"), "source_authority": "adapter"},
        "gateway": None,
        "model": {"requested_requirements_digest": digest_char("e"), "resolved_provider_id": route["provider_id"], "resolved_model_id": route["model_id"], "resolved_model_revision": route["model_revision"], "capabilities": {"modalities": ["text"], "context_capacity_tokens": 131072, "tool_protocols": ["json_schema"], "structured_output_supported": True, "reasoning_control": "effort", "private_reasoning_retained": False}, "source_authority": "provider"},
        "effect_boundary": {"effect_broker": component("broker:cosmos", "1.6.0-dev", "f"), "authorization_gateway": component("authorization:cosmos", "1.5.0", "1"), "sandbox": component("sandbox:isolated", "1.0.0", "2")},
        "verifier": {"id": "verifier:reference", "version": "1.0.0", "principal_ref": "principal:verifier-a", "independence": "independent_principal", "configuration_digest": digest_char("3"), "source_authority": "cosmos", "evidence_refs": ["artifact:verification-1"]},
        "routing": {"mode": "direct", "routing_policy_digest": digest_char("4"), "requirements": {"required_modalities": ["text"], "minimum_context_tokens": 32768, "required_tool_protocols": ["json_schema"], "structured_output_required": True, "allowed_provider_ids": ["provider:alpha"], "allowed_model_ids": ["model:reasoner"]}, "fallback_used": False, "route_chain": [route], "resolved_route": deepcopy(route), "route_receipt_refs": [route["route_receipt_ref"]]},
        "continuity": {"mode": "initial", "replaces_envelope_ref": None, "previous_episode_ref": None, "checkpoint_ref": None, "replacement_reason": None, "hidden_handoff_used": False, "evidence_refs": []},
        "outcome": {"status": "completed", "started_at": "2026-09-04T11:59:00Z", "completed_at": "2026-09-04T12:00:00Z", "completion_verdict": "verified", "input_tokens": 1000, "output_tokens": 250, "latency_ms": 60000},
        "evidence_refs": evidence,
        "excluded_content": ["credential_values", "private_reasoning", "unrestricted_prompt_transcripts", "unredacted_provider_payloads"]
    }


def documents() -> tuple[dict[str, dict], dict[str, list[str]]]:
    direct = finalize(base_envelope())

    gateway = deepcopy(base_envelope())
    gateway["envelope_id"] = "cosmos:01990000-1000-7000-8000-000000000002"
    gateway["identity"]["episode_ref"] = "episode:gateway-1"
    gateway["gateway"] = {"id": "gateway:router", "version": "2026.9", "endpoint_class": "hosted_gateway", "configuration_digest": digest_char("5"), "source_authority": "gateway"}
    first = {"sequence": 0, "provider_id": "provider:alpha", "model_id": "model:reasoner", "model_revision": "2026-09", "outcome": "failed_transient", "route_receipt_ref": "artifact:route-gateway-1"}
    selected = {"sequence": 1, "provider_id": "provider:beta", "model_id": "model:backup", "model_revision": "2026-08", "outcome": "selected", "route_receipt_ref": "artifact:route-gateway-2"}
    gateway["routing"].update({"mode": "gateway", "fallback_used": True, "route_chain": [first, selected], "resolved_route": deepcopy(selected), "route_receipt_refs": [first["route_receipt_ref"], selected["route_receipt_ref"]]})
    gateway["routing"]["requirements"].update({"allowed_provider_ids": ["provider:alpha", "provider:beta"], "allowed_model_ids": ["model:reasoner", "model:backup"]})
    gateway["model"].update({"resolved_provider_id": selected["provider_id"], "resolved_model_id": selected["model_id"], "resolved_model_revision": selected["model_revision"]})
    gateway["evidence_refs"] = [first["route_receipt_ref"], selected["route_receipt_ref"], "artifact:verification-1"]
    gateway = finalize(gateway)

    local = deepcopy(base_envelope())
    local["envelope_id"] = "cosmos:01990000-1000-7000-8000-000000000003"
    local["identity"]["episode_ref"] = "episode:local-1"
    local_route = {"sequence": 0, "provider_id": "provider:local", "model_id": "model:local-instruct", "model_revision": None, "outcome": "selected", "route_receipt_ref": "artifact:route-local-1"}
    local["routing"].update({"mode": "local", "fallback_used": False, "route_chain": [local_route], "resolved_route": deepcopy(local_route), "route_receipt_refs": [local_route["route_receipt_ref"]]})
    local["routing"]["requirements"].update({"structured_output_required": False, "allowed_provider_ids": [local_route["provider_id"]], "allowed_model_ids": [local_route["model_id"]]})
    local["model"].update({"resolved_provider_id": local_route["provider_id"], "resolved_model_id": local_route["model_id"], "resolved_model_revision": None, "source_authority": "adapter"})
    local["model"]["capabilities"].update({"context_capacity_tokens": 32768, "structured_output_supported": False, "reasoning_control": "none"})
    local["outcome"].update({"input_tokens": None, "output_tokens": None})
    local["evidence_refs"] = [local_route["route_receipt_ref"], "artifact:verification-1"]
    local = finalize(local)

    replacement = deepcopy(base_envelope())
    replacement["envelope_id"] = "cosmos:01990000-1000-7000-8000-000000000004"
    replacement["identity"].update({"episode_ref": "episode:replacement-2", "principal_ref": "principal:operator-b", "actor_ref": "cosmos:01990000-4000-7000-8000-000000000002"})
    replacement["harness"].update({"id": "harness:replacement", "adapter_id": "adapter:replacement", "configuration_digest": digest_char("6")})
    replacement["continuity"] = {"mode": "replacement", "replaces_envelope_ref": direct["envelope_id"], "previous_episode_ref": direct["identity"]["episode_ref"], "checkpoint_ref": "artifact:checkpoint-1", "replacement_reason": "model capability replacement", "hidden_handoff_used": False, "evidence_refs": ["artifact:checkpoint-1"]}
    replacement["evidence_refs"].append("artifact:checkpoint-1")
    replacement = finalize(replacement)

    valid = {"valid-direct-provider.json": direct, "valid-gateway-fallback.json": gateway, "valid-local-model.json": local, "valid-replacement-actor.json": replacement}

    invalid_secret = deepcopy(direct); invalid_secret["credential"] = "sentinel-not-a-real-secret"; finalize(invalid_secret)
    invalid_route = deepcopy(gateway); invalid_route["routing"]["resolved_route"] = deepcopy(invalid_route["routing"]["route_chain"][0]); finalize(invalid_route)
    invalid_reasoning = deepcopy(local); invalid_reasoning["model"]["capabilities"]["private_reasoning"] = "sentinel-not-reasoning"; finalize(invalid_reasoning)
    invalid_replacement = deepcopy(replacement); invalid_replacement["identity"]["actor_ref"] = direct["identity"]["actor_ref"]; finalize(invalid_replacement)
    invalid = {
        "invalid-direct-provider-credential.json": invalid_secret,
        "invalid-gateway-fallback-route.json": invalid_route,
        "invalid-local-model-private-reasoning.json": invalid_reasoning,
        "invalid-replacement-actor-continuity.json": invalid_replacement,
    }
    expected = {
        "invalid-direct-provider-credential.json": ["E_FORBIDDEN_FIELD"],
        "invalid-gateway-fallback-route.json": ["E_RESOLVED_ROUTE_MISMATCH"],
        "invalid-local-model-private-reasoning.json": ["E_FORBIDDEN_FIELD"],
        "invalid-replacement-actor-continuity.json": ["E_REPLACEMENT_ACTOR_UNCHANGED"],
    }
    return {**valid, **invalid}, expected


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    docs, expected = documents()
    for name, document in docs.items():
        (OUT / name).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    (OUT / "expected-invalid.json").write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"generated {len(docs)} envelope fixtures and expected-invalid.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
