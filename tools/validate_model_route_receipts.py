"""Validate Cosmos 1.6 Model Route Receipt fixtures and semantics."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "model-route-receipt.schema.json"
FIXTURES = ROOT / "fixtures" / "execution-stack" / "model-route-receipts"
FORBIDDEN_FIELDS = {
    "credential", "credentials", "api_key", "token", "secret", "authorization_header",
    "prompt", "prompt_transcript", "raw_request", "raw_response", "headers", "body",
    "private_reasoning", "chain_of_thought",
}
NON_RETRYABLE = {
    "capability_mismatch", "policy_denied", "authentication_failed", "provider_refusal",
    "malformed_response", "budget_exhausted", "cancelled",
}
RETENTION_ORDER = {"none": 0, "transient": 1, "bounded": 2, "provider_default": 3, "unknown": 4}


def canonical_digest(document: dict[str, Any]) -> str:
    unsigned = dict(document)
    unsigned.pop("receipt_digest", None)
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


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def validate_document(document: dict[str, Any]) -> list[str]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = ["E_SCHEMA" for _ in Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(document)]
    if canonical_digest(document) != document.get("receipt_digest"):
        errors.append("E_DIGEST_MISMATCH")
    if _forbidden_paths(document):
        errors.append("E_FORBIDDEN_FIELD")

    identity = document.get("identity", {})
    requested = document.get("requested_route", {})
    actual = document.get("actual_route", {})
    handling = document.get("data_handling", {})
    timing = document.get("timing", {})
    outcome = document.get("outcome", {})
    usage = document.get("usage", {})
    evidence = document.get("evidence", {})

    ordinal = identity.get("attempt_ordinal")
    parent = identity.get("parent_attempt_ref")
    fallback_reason = identity.get("fallback_reason_code")
    previous_digest = evidence.get("previous_receipt_digest")
    if ordinal == 0 and any(value is not None for value in (parent, fallback_reason, previous_digest)):
        errors.append("E_INITIAL_ATTEMPT_HAS_LINEAGE")
    if isinstance(ordinal, int) and ordinal > 0 and any(value is None for value in (parent, fallback_reason, previous_digest)):
        errors.append("E_FALLBACK_LINEAGE")
    if isinstance(ordinal, int) and ordinal > 0 and not requested.get("fallback_allowed"):
        errors.append("E_FALLBACK_NOT_ALLOWED")

    allowed_providers = set(requested.get("allowed_provider_ids", []))
    allowed_models = set(requested.get("allowed_model_ids", []))
    allowed_gateways = set(requested.get("allowed_gateway_ids", []))
    allowed_regions = set(requested.get("allowed_regions", []))
    if actual.get("provider_id") not in allowed_providers:
        errors.append("E_PROVIDER_NOT_ALLOWED")
    if actual.get("model_id") not in allowed_models:
        errors.append("E_MODEL_NOT_ALLOWED")
    if requested.get("selection") == "explicit" and (
        actual.get("provider_id") not in allowed_providers or actual.get("model_id") not in allowed_models
    ):
        errors.append("E_EXPLICIT_ROUTE_SUBSTITUTED")
    endpoint_class = actual.get("endpoint_class")
    gateway_values = (actual.get("gateway_id"), actual.get("gateway_version"), actual.get("gateway_configuration_digest"))
    if endpoint_class in {"direct", "local"} and any(value is not None for value in gateway_values):
        errors.append("E_DIRECT_LOCAL_GATEWAY_PRESENT")
    if endpoint_class in {"hosted_gateway", "enterprise_gateway"}:
        if any(value is None for value in gateway_values):
            errors.append("E_GATEWAY_IDENTITY_MISSING")
        elif actual.get("gateway_id") not in allowed_gateways:
            errors.append("E_GATEWAY_NOT_ALLOWED")
    region = actual.get("region")
    observed_region = handling.get("observed_region")
    if allowed_regions and (region not in allowed_regions or observed_region not in allowed_regions):
        errors.append("E_REGION_NOT_ALLOWED")
    if region != observed_region:
        errors.append("E_REGION_OBSERVATION_MISMATCH")

    if handling.get("data_classification") != requested.get("data_classification"):
        errors.append("E_DATA_CLASSIFICATION_MISMATCH")
    maximum_retention = requested.get("maximum_retention_class")
    observed_retention = handling.get("observed_retention_class")
    if maximum_retention in RETENTION_ORDER and observed_retention in RETENTION_ORDER:
        if RETENTION_ORDER[observed_retention] > RETENTION_ORDER[maximum_retention]:
            errors.append("E_RETENTION_POLICY_DOWNGRADE")
    if not requested.get("training_use_allowed") and handling.get("observed_training_use") is not False:
        errors.append("E_TRAINING_POLICY_DOWNGRADE")

    if outcome.get("status") == "completed":
        if outcome.get("error_category") is not None:
            errors.append("E_COMPLETED_HAS_ERROR")
        if timing.get("completed_at") is None or evidence.get("response_digest") is None:
            errors.append("E_COMPLETED_EVIDENCE_MISSING")
    elif outcome.get("status") in {"failed", "indeterminate"} and outcome.get("error_category") is None:
        errors.append("E_FAILURE_ERROR_MISSING")
    if outcome.get("fallback_eligible"):
        if not requested.get("fallback_allowed") or outcome.get("error_category") in NON_RETRYABLE:
            errors.append("E_FALLBACK_NOT_RETRYABLE")

    ordered_time_fields = ("queued_at", "dispatched_at", "accepted_at", "first_token_at", "completed_at")
    observed_times = [_parse_time(timing.get(field)) for field in ordered_time_fields]
    observed_times = [value for value in observed_times if value is not None]
    if any(later < earlier for earlier, later in zip(observed_times, observed_times[1:])):
        errors.append("E_TIMESTAMP_ORDER")
    deadline = _parse_time(requested.get("deadline"))
    dispatched = _parse_time(timing.get("dispatched_at"))
    if deadline and dispatched and dispatched > deadline:
        errors.append("E_DISPATCH_AFTER_DEADLINE")

    max_cost = requested.get("maximum_cost")
    cost = usage.get("cost")
    if max_cost is not None and cost is not None and cost > max_cost:
        errors.append("E_BUDGET_EXCEEDED")
    if cost is not None and usage.get("currency") != requested.get("currency"):
        errors.append("E_CURRENCY_MISMATCH")

    return sorted(set(errors))


def load_documents(prefix: str) -> dict[str, dict[str, Any]]:
    return {path.name: json.loads(path.read_text(encoding="utf-8")) for path in sorted(FIXTURES.glob(f"{prefix}-*.json"))}


def main() -> int:
    valid = load_documents("valid")
    invalid = load_documents("invalid")
    failures: list[str] = []
    for name, document in valid.items():
        errors = validate_document(document)
        if errors:
            failures.append(f"{name}: unexpectedly rejected: {errors}")
    expected = json.loads((FIXTURES / "expected-invalid.json").read_text(encoding="utf-8"))
    for name, document in invalid.items():
        errors = validate_document(document)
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
