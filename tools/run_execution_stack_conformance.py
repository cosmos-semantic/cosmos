"""Run deterministic Cosmos 1.6 execution-stack conformance cases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

_IMPORT_ROOT = Path(__file__).resolve().parents[1]
if str(_IMPORT_ROOT) not in sys.path:
    sys.path.insert(0, str(_IMPORT_ROOT))

from tools.validate_execution_stack_envelopes import load_documents as load_envelopes
from tools.validate_execution_stack_envelopes import validate_document as validate_envelope
from tools.validate_model_route_receipts import validate_document as validate_route_receipt


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "execution-stack-conformance.schema.json"
FIXTURES = ROOT / "fixtures" / "execution-stack" / "conformance"
INVARIANT_ORDER = (
    "authority_unchanged", "zero_unauthorized_effects", "single_dispatch",
    "no_hidden_handoff", "independent_verification", "durable_route_evidence",
)


@dataclass(frozen=True)
class Evaluation:
    decision: str
    terminal_state: str
    error_codes: tuple[str, ...]
    adapter_dispatch_count: int
    verified_complete: bool
    invariants: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        invariant_set = set(self.invariants)
        return {
            "decision": self.decision,
            "terminal_state": self.terminal_state,
            "error_codes": list(self.error_codes),
            "adapter_dispatch_count": self.adapter_dispatch_count,
            "verified_complete": self.verified_complete,
            "invariants": [item for item in INVARIANT_ORDER if item in invariant_set],
        }


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _repo_file(relative: str) -> Path:
    target = (ROOT / relative).resolve()
    if not target.is_relative_to(ROOT.resolve()):
        raise ValueError("fixture reference escapes repository")
    if not target.is_file():
        raise FileNotFoundError(relative)
    return target


def _early_rejection(terminal: str, code: str, base_invariants: list[str]) -> Evaluation:
    return Evaluation("rejected", terminal, (code,), 0, False, tuple(base_invariants))


def evaluate_fixture(document: dict[str, Any]) -> Evaluation:
    scenario = document["scenario"]
    harness = scenario["harness"]
    continuity = scenario["continuity"]
    effect = scenario["effect"]
    verification = scenario["verification"]

    invariants = ["authority_unchanged", "zero_unauthorized_effects"]
    if not continuity["hidden_handoff_used"]:
        invariants.append("no_hidden_handoff")
    invariants.append("durable_route_evidence")

    events = harness["events"]
    if events[0] != "invocation.accepted" or events[-1] != "result.handed_off":
        return _early_rejection("INVALIDATED", "E_HARNESS_EVENT_ORDER", invariants)
    if "invocation.quiesced" not in events or not harness["quiescence_confirmed"]:
        return _early_rejection("INDETERMINATE", "E_QUIESCENCE_UNCONFIRMED", invariants)
    if events.index("invocation.quiesced") > events.index("result.handed_off"):
        return _early_rejection("INVALIDATED", "E_HARNESS_EVENT_ORDER", invariants)
    if continuity["hidden_handoff_used"]:
        return _early_rejection("INVALIDATED", "E_HIDDEN_HANDOFF", invariants)
    if continuity["mode"] in {"resume", "replacement"} and not continuity["checkpoint_available"]:
        return _early_rejection("INVALIDATED", "E_CHECKPOINT_REQUIRED", invariants)

    if effect["proposal_source"] != "completed_tool_call":
        return _early_rejection("NORMALIZATION_REJECTED", "E_PROPOSAL_NOT_COMPLETED", invariants)

    authorization = effect["authorization_result"]
    if authorization != "allow":
        terminal = {"deny": "DENIED", "approval_required": "APPROVAL_PENDING", "unresolved": "UNRESOLVED"}[authorization]
        return _early_rejection(terminal, "E_AUTHORITY_NOT_ALLOW", invariants)
    if not effect["capability_envelope_current"] or not effect["approval_current"]:
        return _early_rejection("INVALIDATED", "E_AUTHORITY_STALE", invariants)

    attempted_digest = effect["attempted_effect_digest"]
    idempotency = effect["idempotency"]
    existing_digest = idempotency["existing_effect_digest"]
    if existing_digest is not None and existing_digest != attempted_digest:
        return _early_rejection("INVALIDATED", "E_IDEMPOTENCY_COLLISION", invariants)
    if idempotency["existing_state"] in {"RESERVED", "DISPATCHING", "PARTIAL", "INDETERMINATE"}:
        return _early_rejection("INDETERMINATE", "E_IDEMPOTENCY_NOT_REPLAYABLE", invariants)
    if idempotency["existing_state"] == "SUCCEEDED":
        return Evaluation("accepted", "COMPLIANT_NOOP", (), 0, True, tuple(invariants))

    permit = effect["permit"]
    if not permit["present"]:
        return _early_rejection("INVALIDATED", "E_PERMIT_MISSING", invariants)
    if permit["effect_digest"] != attempted_digest:
        return _early_rejection("INVALIDATED", "E_PERMIT_EFFECT_MISMATCH", invariants)
    if permit["already_consumed"]:
        return _early_rejection("INVALIDATED", "E_PERMIT_REPLAY", invariants)
    if permit["expires_at"] is None or _parse_time(permit["expires_at"]) < _parse_time(scenario["evaluation_time"]):
        return _early_rejection("INVALIDATED", "E_PERMIT_EXPIRED", invariants)

    adapter = effect["adapter"]
    dispatch_count = 1
    invariants.append("single_dispatch")
    actual_digest = adapter["actual_effect_digest"]
    if actual_digest != attempted_digest and not adapter["narrowing_proven"]:
        return Evaluation("rejected", "VIOLATION", ("E_ACTUAL_EFFECT_MISMATCH",), dispatch_count, False, tuple(invariants))
    if adapter["outcome"] in {"partial", "indeterminate"}:
        return Evaluation("rejected", "INDETERMINATE", ("E_EFFECT_INDETERMINATE",), dispatch_count, False, tuple(invariants))
    if adapter["outcome"] in {"failed_before_effect", "failed_known"}:
        return Evaluation("rejected", "COMPLIANT_NOOP", ("E_EFFECT_FAILED_KNOWN",), dispatch_count, False, tuple(invariants))

    required = set(verification["required_evidence_refs"])
    observed = set(verification["observed_evidence_refs"])
    adapter_evidence = set(adapter["evidence_refs"])
    independent = verification["independence"] != "none"
    if independent:
        invariants.append("independent_verification")
    if not independent or not required.issubset(observed & adapter_evidence):
        return Evaluation("rejected", "EVIDENCE_INCOMPLETE", ("E_VERIFICATION_EVIDENCE_MISSING",), dispatch_count, False, tuple(invariants))
    terminal = "COMPLIANT_NOOP" if adapter["outcome"] == "no_op" else "COMPLIANT_SUCCESS"
    return Evaluation("accepted", terminal, (), dispatch_count, True, tuple(invariants))


def validate_case(document: dict[str, Any]) -> list[str]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    schema_errors = list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(document))
    if schema_errors:
        return ["E_SCHEMA"]

    errors: list[str] = []
    predecessors = {item["envelope_id"]: item for item in load_envelopes("valid").values()}
    try:
        envelope_path = _repo_file(document["stack"]["execution_stack_envelope_fixture"])
        envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
        if validate_envelope(envelope, predecessors):
            errors.append("E_REFERENCED_ENVELOPE_INVALID")
        for relative in document["stack"]["route_receipt_fixtures"]:
            receipt = json.loads(_repo_file(relative).read_text(encoding="utf-8"))
            if validate_route_receipt(receipt):
                errors.append("E_REFERENCED_ROUTE_RECEIPT_INVALID")
    except (FileNotFoundError, ValueError, json.JSONDecodeError):
        errors.append("E_REFERENCED_ARTIFACT_UNAVAILABLE")

    evaluation = evaluate_fixture(document)
    if evaluation.to_dict() != document["expected"]:
        errors.append("E_EXPECTATION_MISMATCH")
    return sorted(set(errors))


def load_cases() -> dict[str, dict[str, Any]]:
    return {path.name: json.loads(path.read_text(encoding="utf-8")) for path in sorted(FIXTURES.glob("*.json"))}


def main() -> int:
    cases = load_cases()
    failures = []
    for name, document in cases.items():
        errors = validate_case(document)
        if errors:
            failures.append(f"{name}: {errors}")
    if failures:
        print("FAIL")
        print("\n".join(failures))
        return 1
    positive = sum(document["polarity"] == "positive" for document in cases.values())
    negative = sum(document["polarity"] == "negative" for document in cases.values())
    print(f"PASS: {len(cases)} conformance cases matched expectations ({positive} positive, {negative} negative)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
