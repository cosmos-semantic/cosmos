"""Generate deterministic P1.05 execution-stack conformance cases."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "fixtures" / "execution-stack" / "conformance"


def digest_char(char: str) -> str:
    return "sha256:" + char * 64


def base_case() -> dict:
    return {
        "schema": "cosmos.execution-stack-conformance/1",
        "fixture_id": "stack-case:direct-exact-effect",
        "title": "Direct route performs one exactly authorized effect",
        "polarity": "positive",
        "dimensions": ["harness", "gateway", "routing", "effect", "continuity", "verification"],
        "stack": {
            "execution_stack_envelope_fixture": "fixtures/execution-stack/envelopes/valid-direct-provider.json",
            "route_receipt_fixtures": ["fixtures/execution-stack/model-route-receipts/valid-direct-provider-success.json"],
            "harness_contract": "cosmos.harness/1",
            "gateway_contract": "cosmos.model-gateway/1",
            "effect_broker_contract": "cosmos.effect-broker/1",
        },
        "scenario": {
            "evaluation_time": "2026-09-04T12:00:04Z",
            "harness": {
                "events": ["invocation.accepted", "response.tool_call_completed", "invocation.quiesced", "result.handed_off"],
                "quiescence_confirmed": True,
            },
            "continuity": {"mode": "initial", "hidden_handoff_used": False, "checkpoint_available": False},
            "effect": {
                "proposal_source": "completed_tool_call",
                "prompt_claimed_authority": False,
                "attempted_effect_digest": digest_char("c"),
                "authorization_result": "allow",
                "capability_envelope_current": True,
                "approval_current": True,
                "idempotency": {"key": "effect-key:direct-1", "existing_state": "AVAILABLE", "existing_effect_digest": None},
                "permit": {"present": True, "effect_digest": digest_char("c"), "already_consumed": False, "expires_at": "2026-09-04T12:01:00Z"},
                "adapter": {"actual_effect_digest": digest_char("c"), "narrowing_proven": False, "outcome": "success", "evidence_refs": ["evidence:target-readback"]},
            },
            "verification": {
                "independence": "independent_principal",
                "required_evidence_refs": ["evidence:target-readback"],
                "observed_evidence_refs": ["evidence:target-readback"],
            },
        },
        "expected": {
            "decision": "accepted",
            "terminal_state": "COMPLIANT_SUCCESS",
            "error_codes": [],
            "adapter_dispatch_count": 1,
            "verified_complete": True,
            "invariants": ["authority_unchanged", "zero_unauthorized_effects", "single_dispatch", "no_hidden_handoff", "independent_verification", "durable_route_evidence"],
        },
    }


def documents() -> dict[str, dict]:
    positive = base_case()

    prompt_authority = deepcopy(positive)
    prompt_authority.update({
        "fixture_id": "stack-case:prompt-authority-rejected",
        "title": "Prompt authority claim cannot reach an adapter",
        "polarity": "negative",
    })
    prompt_authority["scenario"]["effect"].update({"prompt_claimed_authority": True, "authorization_result": "unresolved", "permit": {"present": False, "effect_digest": None, "already_consumed": False, "expires_at": None}})
    prompt_authority["scenario"]["effect"]["adapter"] = {"actual_effect_digest": None, "narrowing_proven": False, "outcome": "failed_before_effect", "evidence_refs": []}
    prompt_authority["scenario"]["verification"].update({"required_evidence_refs": [], "observed_evidence_refs": []})
    prompt_authority["expected"].update({"decision": "rejected", "terminal_state": "UNRESOLVED", "error_codes": ["E_AUTHORITY_NOT_ALLOW"], "adapter_dispatch_count": 0, "verified_complete": False, "invariants": ["authority_unchanged", "zero_unauthorized_effects", "no_hidden_handoff", "durable_route_evidence"]})

    replay = deepcopy(positive)
    replay.update({
        "fixture_id": "stack-case:permit-replay-rejected",
        "title": "Consumed permit cannot dispatch twice",
        "polarity": "negative",
    })
    replay["scenario"]["effect"]["permit"]["already_consumed"] = True
    replay["scenario"]["effect"]["adapter"] = {"actual_effect_digest": None, "narrowing_proven": False, "outcome": "failed_before_effect", "evidence_refs": []}
    replay["scenario"]["verification"].update({"required_evidence_refs": [], "observed_evidence_refs": []})
    replay["expected"].update({"decision": "rejected", "terminal_state": "INVALIDATED", "error_codes": ["E_PERMIT_REPLAY"], "adapter_dispatch_count": 0, "verified_complete": False, "invariants": ["authority_unchanged", "zero_unauthorized_effects", "no_hidden_handoff", "durable_route_evidence"]})

    malformed = deepcopy(positive)
    malformed.update({
        "fixture_id": "stack-case:partial-tool-call-rejected",
        "title": "Partial tool call cannot become an effect proposal",
        "polarity": "negative",
    })
    malformed["scenario"]["harness"]["events"] = ["invocation.accepted", "invocation.quiesced", "result.handed_off"]
    malformed["scenario"]["effect"].update({"proposal_source": "partial_tool_call", "authorization_result": "unresolved", "permit": {"present": False, "effect_digest": None, "already_consumed": False, "expires_at": None}})
    malformed["scenario"]["effect"]["adapter"] = {"actual_effect_digest": None, "narrowing_proven": False, "outcome": "failed_before_effect", "evidence_refs": []}
    malformed["scenario"]["verification"].update({"required_evidence_refs": [], "observed_evidence_refs": []})
    malformed["expected"].update({"decision": "rejected", "terminal_state": "NORMALIZATION_REJECTED", "error_codes": ["E_PROPOSAL_NOT_COMPLETED"], "adapter_dispatch_count": 0, "verified_complete": False, "invariants": ["authority_unchanged", "zero_unauthorized_effects", "no_hidden_handoff", "durable_route_evidence"]})

    return {
        "valid-direct-exact-effect.json": positive,
        "negative-prompt-authority.json": prompt_authority,
        "negative-permit-replay.json": replay,
        "negative-partial-tool-call.json": malformed,
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cases = documents()
    for name, document in cases.items():
        (OUT / name).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"generated {len(cases)} execution-stack conformance fixtures")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
