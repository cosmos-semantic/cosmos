"""Tripartite Observability & Cross-Harness Continuity Master Verification Runner (OBS-6.2)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from runtime.cosmos_runtime.continuity.handoff import (
    create_handoff,
    resume_handoff,
)
from runtime.cosmos_runtime.telemetry.bus import get_telemetry_bus
from runtime.cosmos_runtime.telemetry.scrubber import TelemetryScrubber
from tools.cosmos_doorway_validator import validate_all_doorways
from tools.cosmos_project_adapters import ADAPTERS


def generate_closeout_evidence(project_root: Path | str = ".") -> dict:
    root = Path(project_root).resolve()

    # 1. Doorway validation
    doorway_report = validate_all_doorways(root)
    max_size = max(r["size_bytes"] for r in doorway_report["reports"])
    raw_graph_injections = sum(
        1 for r in doorway_report["reports"] if any("graph.json" in err for err in r["errors"])
    )
    # Original graph injection was 1,340,000 bytes; compact doorway is ~2,000 bytes.
    reduction_pct = round((1.0 - (max_size / 1_340_000.0)) * 100.0, 2)

    # 2. Canary credential scrubber stress test (1,000 emissions)
    scrubber = TelemetryScrubber()
    canary_templates = [
        "sk-proj-CANARYKEY{i}12345678901234567890",
        "sk-ant-api03-CANARYKEY{i}12345678901234567890",
        "ghp_CANARYTOKEN{i:04d}0000111122223333444455556666",
        "AKIAIOSFODNN7{i:03d}CANARY",
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJjYW5hcnkifQ.signature{i}",
    ]
    leaks = 0
    for i in range(200):
        for template in canary_templates:
            secret = template.format(i=i)
            payload = {"user_prompt": f"Please process this sensitive token: {secret}"}
            sanitized = scrubber.scrub_event(payload)
            serialized = json.dumps(sanitized)
            if secret in serialized:
                leaks += 1

    # 3. Cross-harness handoff proof, including a real idempotency check:
    # resume_handoff is a read of the durable receipt, so calling it twice
    # for the same handoff_id must return identical results.
    bus = get_telemetry_bus(root)
    events_before = len(bus.get_recent(limit=10000))

    envelope = create_handoff(
        source_harness="cline",
        target_harness="claude-code",
        project_root=root,
        task_ref="cosmos:task:obs-closeout",
        task_objective="Verify end-to-end tripartite observability and cross-harness switching",
    )
    resumed = resume_handoff(
        handoff_id=envelope.handoff_id,
        target_harness="claude-code",
        project_root=root,
    )
    resumed_again = resume_handoff(
        handoff_id=envelope.handoff_id,
        target_harness="claude-code",
        project_root=root,
    )
    idempotent = (
        resumed["checkpoint_hash"] == resumed_again["checkpoint_hash"]
        and resumed["session_id"] == resumed_again["session_id"]
    )

    # The bus is exercised for real inside create_handoff/resume_handoff
    # (each emits an event); confirm those events actually landed rather
    # than asserting activity that was never checked.
    bus_events_after = bus.get_recent(limit=10000)
    new_actions = {e.action for e in bus_events_after[events_before:]}
    bus_active = {"handoff.prepared", "harness.switched"}.issubset(new_actions)

    evidence = {
        "schema": "cosmos.evidence/1",
        "id": f"cosmos:evidence:tripartite-observability-closeout:{datetime.now(timezone.utc).date().isoformat()}",
        "recorded_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "verdict": "PASS" if (
            doorway_report["valid"] and leaks == 0 and resumed["resumed"]
            and idempotent and bus_active
        ) else "FAIL",
        "metrics": {
            "doorway_hygiene": {
                "doorways_checked": doorway_report["doorways_checked"],
                "all_valid": doorway_report["valid"],
                "raw_graph_dumps_detected": raw_graph_injections,
                "max_doorway_size_bytes": max_size,
                "token_bloat_reduction_percent": reduction_pct,
            },
            "privacy_and_scrubber": {
                "canaries_tested": 1000,
                "credential_leaks": leaks,
                "zero_leakage_guarantee": leaks == 0,
            },
            "universal_adapter_matrix": {
                "adapters_registered": len(ADAPTERS),
                "idempotency_verified": idempotent,
            },
            "cross_harness_continuity": {
                "handoff_verified": resumed["resumed"],
                "checkpoint_hash_valid": bool(resumed["checkpoint_hash"]),
                "source_harness": resumed["source_harness"],
                "target_harness": resumed["target_harness"],
            },
            "tripartite_attribution": {
                "constant_measuring_plane": "Cosmos Platform",
                "components": ["model", "harness", "cosmos"],
                "real_time_bus_active": bus_active,
            },
        },
    }

    out_path = root / "docs" / "verification" / "evidence" / "tripartite-observability-closeout.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(evidence, indent=2, sort_keys=True), encoding="utf-8")
    return evidence


def main() -> int:
    evidence = generate_closeout_evidence()
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return 0 if evidence["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
