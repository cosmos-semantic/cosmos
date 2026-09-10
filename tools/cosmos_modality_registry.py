"""Cosmos Model Modality Registry & Profiler (AC-024).

Provides runtime profiling of model capabilities (Text, Vision, Voice)
to prevent API 400 errors and token waste before dispatching requests.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CATALOG_PATH = Path(__file__).resolve().parent.parent / "catalogs" / "model-modalities.json"
if not CATALOG_PATH.exists():
    CATALOG_PATH = Path(__file__).resolve().parent / "catalogs" / "model-modalities.json"


def load_modality_catalog() -> Dict[str, Any]:
    if not CATALOG_PATH.exists():
        return {"profiles": {}}
    with open(CATALOG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def get_model_profile(model_id: str) -> Optional[Dict[str, Any]]:
    catalog = load_modality_catalog()
    return catalog.get("profiles", {}).get(model_id)


def list_models() -> List[Dict[str, Any]]:
    catalog = load_modality_catalog()
    return list(catalog.get("profiles", {}).values())


def supports_modality(model_id: str, modality: str) -> bool:
    profile = get_model_profile(model_id)
    if not profile:
        # Default assumption: text-only if unprofiled
        return modality == "text"
    return modality in profile.get("modalities", [])


def validate_input_payload(
    model_id: str, payload_modalities: List[str]
) -> Tuple[bool, Optional[str]]:
    """Validates whether all requested payload modalities are supported by the model."""
    profile = get_model_profile(model_id)
    if not profile:
        # Fallback profile for unknown models
        supported = ["text"]
        display_name = model_id
    else:
        supported = profile.get("modalities", ["text"])
        display_name = profile.get("display_name", model_id)

    unsupported = [m for m in payload_modalities if m not in supported]
    if unsupported:
        return (
            False,
            f"Model '{display_name}' does not support modality: {', '.join(unsupported)}. "
            f"Allowed modalities: {', '.join(supported)}. "
            f"Payload rejected client-side to prevent 400 API context corruption.",
        )
    return True, None


def main() -> int:
    parser = argparse.ArgumentParser(description="Cosmos Model Modality Registry (AC-024)")
    parser.add_argument("--list", action="store_true", help="List all registered model profiles")
    parser.add_argument("--check-model", type=str, help="Check modality profile of a model ID")
    parser.add_argument("--validate", nargs="+", help="Validate modalities for model: <model_id> <modality1> ...")
    parser.add_argument("--json", action="store_true", help="Output in JSON format")

    args = parser.parse_args()

    if args.list:
        models = list_models()
        if args.json:
            print(json.dumps(models, indent=2))
        else:
            print(f"Cosmos Model Modality Registry ({len(models)} models registered):")
            for m in models:
                mods = ", ".join(m.get("modalities", []))
                print(f"  - [{m['model_id']}] {m['display_name']} -> Modalities: {mods}")
        return 0

    if args.check_model:
        p = get_model_profile(args.check_model)
        if not p:
            print(f"Model '{args.check_model}' not found in registry.", file=sys.stderr)
            return 1
        print(json.dumps(p, indent=2))
        return 0

    if args.validate:
        model_id = args.validate[0]
        mods = args.validate[1:]
        ok, err = validate_input_payload(model_id, mods)
        if ok:
            print(f"VALID: {model_id} accepts payload modalities: {mods}")
            return 0
        else:
            print(f"INVALID: {err}", file=sys.stderr)
            return 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
