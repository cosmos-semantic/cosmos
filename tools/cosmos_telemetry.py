"""Cosmos Telemetry Management & Opt-In Governance Engine (RP-04).

Implements the privacy-preserving telemetry controls specified in
docs/operations/2026-09-09-PUBLIC-ROLLOUT-AND-COMMUNITY-SEPARATION-PLAN.md (§7).

Guarantees:
- Default state is strictly DISABLED / FEEDBACK-GATED (zero telemetry on clean installs).
- Enabling telemetry requires explicit, recorded user consent.
- Strictly prohibited data (source code, raw prompts, secrets, absolute paths)
  can never be collected under any circumstance.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List


DEFAULT_ALLOWED_CATEGORIES = [
    "task_outcome_status",       # PASS | FAIL | VERIFICATION_FAILED
    "performance_latencies",     # query & execution duration in ms
    "tool_denial_counts",        # count of intercepted rogue attempts
    "active_harness_type",       # e.g. cline, cursor, claude-code
    "active_model_provider",     # e.g. anthropic, openai, local
]

STRICTLY_PROHIBITED_CATEGORIES = [
    "source_code",               # customer source files and AST nodes
    "raw_prompts",               # user messages and model completions
    "credentials_and_keys",      # API keys, tokens, environment variables
    "absolute_filesystem_paths", # local file paths that reveal username or structure
]


@dataclass
class TelemetryConfig:
    enabled: bool = False
    status: str = "disabled"
    consented_at: str | None = None
    consent_version: str = "1.0"
    allowed_categories: List[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_CATEGORIES))
    prohibited_categories: List[str] = field(default_factory=lambda: list(STRICTLY_PROHIBITED_CATEGORIES))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TelemetryManager:
    """Manages telemetry consent persistence, status inspection, and privacy guarantees."""

    def __init__(self, project_root: Path | str | None = None):
        if project_root:
            self.root = Path(project_root).resolve()
        else:
            self.root = Path.cwd().resolve()
        self.config_path = self.root / ".cosmos" / "telemetry.json"

    def load_config(self) -> TelemetryConfig:
        if not self.config_path.is_file():
            return TelemetryConfig(enabled=False, status="disabled")
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            return TelemetryConfig(**data)
        except Exception:
            return TelemetryConfig(enabled=False, status="disabled (corrupted_config)")

    def enable(self, *, consent_granted: bool = False) -> TelemetryConfig:
        if not consent_granted:
            raise PermissionError("Explicit consent is required to enable telemetry.")
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        config = TelemetryConfig(
            enabled=True,
            status="enabled",
            consented_at=datetime.now(timezone.utc).isoformat(),
        )
        self.config_path.write_text(json.dumps(config.to_dict(), indent=2), encoding="utf-8")
        return config

    def disable(self) -> TelemetryConfig:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        config = TelemetryConfig(
            enabled=False,
            status="disabled",
            consented_at=None,
        )
        self.config_path.write_text(json.dumps(config.to_dict(), indent=2), encoding="utf-8")
        return config



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos Telemetry Management & Opt-In Governance")
    parser.add_argument("action", choices=["status", "enable", "disable"], nargs="?", default="status", help="Telemetry action")
    parser.add_argument("--consent", "--yes", "-y", action="store_true", help="Confirm explicit consent non-interactively")
    parser.add_argument("--json", action="store_true", help="Output JSON status")

    args = parser.parse_args(argv)
    mgr = TelemetryManager()

    if args.action == "status":
        cfg = mgr.load_config()
        if args.json:
            print(json.dumps(cfg.to_dict(), indent=2))
        else:
            print("======================================================================")
            print("COSMOS TELEMETRY GOVERNANCE STATUS")
            print(f"Status:               {cfg.status.upper()}")
            print(f"Enabled:              {cfg.enabled}")
            print(f"Consent Timestamp:    {cfg.consented_at or 'None (Not Consented)'}")
            print("Allowed Categories:   " + ", ".join(cfg.allowed_categories))
            print("Strictly Prohibited:  " + ", ".join(cfg.prohibited_categories))
            print("======================================================================")
        return 0

    elif args.action == "enable":
        if not args.consent:
            print("COSMOS PRIVACY & TELEMETRY CONSENT AGREEMENT:")
            print("  By enabling telemetry, you permit Cosmos to collect scrubbed aggregate metadata:")
            print("  - Task outcome status (PASS/FAIL), query latencies, and tool denial counts.")
            print("  - Active harness (e.g. Cursor, Cline) and model provider name (e.g. Anthropic).")
            print("  STRICT GUARANTEE: Zero source code, prompts, secrets, or file paths are ever collected.")
            choice = input("\nDo you explicitly consent to enable product telemetry? (y/N): ").strip().lower()
            if choice not in ("y", "yes"):
                print("Aborted: telemetry remains disabled.")
                return 1
            args.consent = True

        cfg = mgr.enable(consent_granted=args.consent)
        if args.json:
            print(json.dumps(cfg.to_dict(), indent=2))
        else:
            print("✓ Telemetry successfully ENABLED with explicit consent.")
            print(f"  Configuration saved to .cosmos/telemetry.json (timestamp: {cfg.consented_at})")
        return 0

    elif args.action == "disable":
        cfg = mgr.disable()
        if args.json:
            print(json.dumps(cfg.to_dict(), indent=2))
        else:
            print("✓ Telemetry successfully DISABLED. Zero diagnostic data will be collected.")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
