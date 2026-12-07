"""Generate deterministic P1.03 Model Route Receipt fixtures."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "fixtures" / "execution-stack" / "model-route-receipts"


def digest_char(char: str) -> str:
    return "sha256:" + char * 64


def finalize(document: dict) -> dict:
    unsigned = deepcopy(document)
    unsigned.pop("receipt_digest", None)
    encoded = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    document["receipt_digest"] = "sha256:" + hashlib.sha256(encoded).hexdigest()
    return document


def base_receipt() -> dict:
    return {
        "schema": "cosmos.model-route-receipt/1",
        "receipt_id": "route-receipt:direct-0",
        "identity": {
            "tenant_ref": "tenant:design-partner-a",
            "world_ref": "world:alpha",
            "task_ref": "task:route-contract",
            "session_ref": "session:primary",
            "episode_ref": "episode:direct",
            "execution_stack_envelope_ref": "envelope:direct",
            "execution_stack_envelope_digest": digest_char("1"),
            "routing_request_id": "routing-request:direct",
            "routing_request_digest": digest_char("2"),
            "routing_decision_id": "routing-decision:direct",
            "routing_policy_digest": digest_char("3"),
            "route_attempt_id": "route-attempt:direct-0",
            "attempt_ordinal": 0,
            "parent_attempt_ref": None,
            "fallback_reason_code": None,
        },
        "requested_route": {
            "selection": "explicit",
            "allowed_gateway_ids": [],
            "allowed_provider_ids": ["provider:alpha"],
            "allowed_model_ids": ["model:reasoner"],
            "required_modalities": ["text"],
            "required_context_tokens": 32768,
            "required_tool_protocols": ["json_schema"],
            "structured_output_required": True,
            "allowed_regions": ["ca-central"],
            "data_classification": "confidential",
            "maximum_retention_class": "transient",
            "training_use_allowed": False,
            "maximum_cost": 1.0,
            "currency": "USD",
            "deadline": "2026-09-04T12:05:00Z",
            "fallback_allowed": False,
        },
        "actual_route": {
            "adapter_id": "adapter:direct-alpha",
            "adapter_version": "1.0.0",
            "gateway_id": None,
            "gateway_version": None,
            "gateway_configuration_digest": None,
            "endpoint_class": "direct",
            "provider_id": "provider:alpha",
            "model_id": "model:reasoner",
            "model_revision": "2026-09",
            "region": "ca-central",
            "provider_request_id": "provider-request:direct-0",
            "provider_response_id": "provider-response:direct-0",
            "protocol_version": "messages/1",
            "tool_protocol": "json_schema",
            "capability_descriptor_ref": "model-capability:alpha-reasoner",
            "capability_descriptor_digest": digest_char("4"),
            "source_authority": "provider_claim",
        },
        "data_handling": {
            "data_classification": "confidential",
            "data_policy_profile_ref": "data-policy:confidential-ca",
            "data_policy_profile_digest": digest_char("5"),
            "observed_region": "ca-central",
            "observed_retention_class": "transient",
            "observed_training_use": False,
            "credential_profile_ref": "credential-profile:alpha-prod",
            "excluded_content": ["credential_values", "unrestricted_prompt_transcripts", "private_reasoning"],
        },
        "timing": {
            "queued_at": "2026-09-04T12:00:00Z",
            "dispatched_at": "2026-09-04T12:00:01Z",
            "accepted_at": "2026-09-04T12:00:02Z",
            "first_token_at": "2026-09-04T12:00:03Z",
            "completed_at": "2026-09-04T12:00:05Z",
            "cancellation_requested_at": None,
        },
        "outcome": {
            "status": "completed",
            "finish_reason": "stop",
            "dispatch_acceptance": "accepted",
            "error_category": None,
            "fallback_eligible": False,
        },
        "usage": {
            "input_tokens": 900,
            "output_tokens": 120,
            "cached_tokens": 100,
            "reasoning_tokens": None,
            "tool_tokens": 30,
            "measurement_source": "provider_claim",
            "cost": 0.04,
            "currency": "USD",
        },
        "evidence": {
            "request_payload_digest": digest_char("6"),
            "response_digest": digest_char("7"),
            "completed_tool_call_digests": [digest_char("8")],
            "evidence_refs": ["artifact:provider-log-direct-0"],
            "previous_receipt_digest": None,
            "signer_ref": "signer:cosmos-runtime",
        },
    }


def documents() -> tuple[dict[str, dict], dict[str, list[str]]]:
    direct = finalize(base_receipt())

    fallback = deepcopy(base_receipt())
    fallback["receipt_id"] = "route-receipt:gateway-1"
    fallback["identity"].update({
        "episode_ref": "episode:gateway",
        "execution_stack_envelope_ref": "envelope:gateway",
        "routing_request_id": "routing-request:gateway",
        "routing_decision_id": "routing-decision:gateway",
        "route_attempt_id": "route-attempt:gateway-1",
        "attempt_ordinal": 1,
        "parent_attempt_ref": "route-attempt:gateway-0",
        "fallback_reason_code": "provider_unavailable",
    })
    fallback["requested_route"].update({
        "selection": "policy_derived",
        "allowed_gateway_ids": ["gateway:router"],
        "allowed_provider_ids": ["provider:alpha", "provider:beta"],
        "allowed_model_ids": ["model:reasoner", "model:backup"],
        "fallback_allowed": True,
    })
    fallback["actual_route"].update({
        "adapter_id": "adapter:gateway-router",
        "gateway_id": "gateway:router",
        "gateway_version": "2026.9",
        "gateway_configuration_digest": digest_char("9"),
        "endpoint_class": "hosted_gateway",
        "provider_id": "provider:beta",
        "model_id": "model:backup",
        "model_revision": "2026-08",
        "provider_request_id": "provider-request:gateway-1",
        "provider_response_id": "provider-response:gateway-1",
        "source_authority": "gateway_claim",
    })
    fallback["evidence"]["previous_receipt_digest"] = digest_char("a")
    fallback = finalize(fallback)

    enterprise_failure = deepcopy(base_receipt())
    enterprise_failure["receipt_id"] = "route-receipt:enterprise-0"
    enterprise_failure["identity"].update({
        "episode_ref": "episode:enterprise",
        "execution_stack_envelope_ref": "envelope:enterprise",
        "routing_request_id": "routing-request:enterprise",
        "routing_decision_id": "routing-decision:enterprise",
        "route_attempt_id": "route-attempt:enterprise-0",
    })
    enterprise_failure["requested_route"].update({
        "selection": "policy_derived",
        "allowed_gateway_ids": ["gateway:enterprise"],
        "fallback_allowed": True,
    })
    enterprise_failure["actual_route"].update({
        "adapter_id": "adapter:enterprise-gateway",
        "gateway_id": "gateway:enterprise",
        "gateway_version": "3.2.1",
        "gateway_configuration_digest": digest_char("b"),
        "endpoint_class": "enterprise_gateway",
        "provider_request_id": None,
        "provider_response_id": None,
        "source_authority": "adapter_derived",
    })
    enterprise_failure["timing"].update({"accepted_at": None, "first_token_at": None, "completed_at": "2026-09-04T12:00:02Z"})
    enterprise_failure["outcome"].update({
        "status": "failed",
        "finish_reason": None,
        "dispatch_acceptance": "not_accepted",
        "error_category": "provider_unavailable",
        "fallback_eligible": True,
    })
    enterprise_failure["usage"].update({"input_tokens": None, "output_tokens": None, "cached_tokens": None, "tool_tokens": None, "cost": 0.0})
    enterprise_failure["evidence"].update({"response_digest": None, "completed_tool_call_digests": [], "evidence_refs": ["artifact:enterprise-error-0"]})
    enterprise_failure = finalize(enterprise_failure)

    local = deepcopy(base_receipt())
    local["receipt_id"] = "route-receipt:local-0"
    local["identity"].update({
        "tenant_ref": None,
        "episode_ref": "episode:local",
        "execution_stack_envelope_ref": "envelope:local",
        "routing_request_id": "routing-request:local",
        "routing_decision_id": "routing-decision:local",
        "route_attempt_id": "route-attempt:local-0",
    })
    local["requested_route"].update({
        "allowed_provider_ids": ["provider:local"],
        "allowed_model_ids": ["model:local-instruct"],
        "allowed_regions": [],
        "data_classification": "internal",
        "maximum_retention_class": "none",
        "maximum_cost": None,
        "currency": None,
    })
    local["actual_route"].update({
        "adapter_id": "adapter:local-runtime",
        "gateway_id": None,
        "gateway_version": None,
        "gateway_configuration_digest": None,
        "endpoint_class": "local",
        "provider_id": "provider:local",
        "model_id": "model:local-instruct",
        "model_revision": None,
        "region": None,
        "provider_request_id": "local-request:0",
        "provider_response_id": "local-response:0",
        "protocol_version": "local-chat/1",
        "source_authority": "adapter_derived",
    })
    local["data_handling"].update({
        "data_classification": "internal",
        "data_policy_profile_ref": "data-policy:local-only",
        "observed_region": None,
        "observed_retention_class": "none",
        "credential_profile_ref": None,
    })
    local["usage"].update({"input_tokens": None, "output_tokens": None, "cached_tokens": None, "tool_tokens": None, "measurement_source": "estimate", "cost": None, "currency": None})
    local = finalize(local)

    valid = {
        "valid-direct-provider-success.json": direct,
        "valid-hosted-gateway-fallback.json": fallback,
        "valid-enterprise-gateway-failure.json": enterprise_failure,
        "valid-local-model-success.json": local,
    }

    invalid_substitution = deepcopy(direct)
    invalid_substitution["actual_route"]["model_id"] = "model:silent-substitute"
    finalize(invalid_substitution)
    invalid_region = deepcopy(fallback)
    invalid_region["actual_route"]["region"] = "us-east"
    invalid_region["data_handling"]["observed_region"] = "us-east"
    finalize(invalid_region)
    invalid_retention = deepcopy(direct)
    invalid_retention["data_handling"]["observed_retention_class"] = "provider_default"
    finalize(invalid_retention)
    invalid_secret = deepcopy(direct)
    invalid_secret["data_handling"]["api_key"] = "sentinel-not-a-real-key"
    finalize(invalid_secret)
    invalid_digest = deepcopy(direct)
    invalid_digest["identity"]["task_ref"] += ":mutated"
    invalid_lineage = deepcopy(fallback)
    invalid_lineage["identity"]["parent_attempt_ref"] = None
    finalize(invalid_lineage)
    invalid_completed_error = deepcopy(direct)
    invalid_completed_error["outcome"]["error_category"] = "provider_unavailable"
    finalize(invalid_completed_error)
    invalid_refusal_fallback = deepcopy(enterprise_failure)
    invalid_refusal_fallback["outcome"]["error_category"] = "provider_refusal"
    finalize(invalid_refusal_fallback)
    invalid_time = deepcopy(direct)
    invalid_time["timing"]["first_token_at"] = "2026-09-04T11:59:59Z"
    finalize(invalid_time)

    invalid = {
        "invalid-explicit-substitution.json": invalid_substitution,
        "invalid-region-downgrade.json": invalid_region,
        "invalid-retention-downgrade.json": invalid_retention,
        "invalid-secret-field.json": invalid_secret,
        "invalid-digest-tamper.json": invalid_digest,
        "invalid-fallback-lineage.json": invalid_lineage,
        "invalid-completed-with-error.json": invalid_completed_error,
        "invalid-provider-refusal-fallback.json": invalid_refusal_fallback,
        "invalid-timestamp-order.json": invalid_time,
    }
    expected = {
        "invalid-explicit-substitution.json": ["E_MODEL_NOT_ALLOWED", "E_EXPLICIT_ROUTE_SUBSTITUTED"],
        "invalid-region-downgrade.json": ["E_REGION_NOT_ALLOWED"],
        "invalid-retention-downgrade.json": ["E_RETENTION_POLICY_DOWNGRADE"],
        "invalid-secret-field.json": ["E_SCHEMA", "E_FORBIDDEN_FIELD"],
        "invalid-digest-tamper.json": ["E_DIGEST_MISMATCH"],
        "invalid-fallback-lineage.json": ["E_FALLBACK_LINEAGE"],
        "invalid-completed-with-error.json": ["E_COMPLETED_HAS_ERROR"],
        "invalid-provider-refusal-fallback.json": ["E_FALLBACK_NOT_RETRYABLE"],
        "invalid-timestamp-order.json": ["E_TIMESTAMP_ORDER"],
    }
    return {**valid, **invalid}, expected


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    documents_by_name, expected = documents()
    for name, document in documents_by_name.items():
        (OUT / name).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    (OUT / "expected-invalid.json").write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"generated {len(documents_by_name)} route-receipt fixtures and expected-invalid.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
