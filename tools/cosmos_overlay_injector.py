"""Cosmos Workbench Overlay Injector (AC-021).

Injects the verified Cosmos overlays (Modality Guard, BYOM Router, Observatory Dock,
and Subatomic Progress Sidecar) into workbench templates.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

STUDIO_DIR = Path(__file__).resolve().parent / "studio"


def get_available_overlays() -> List[str]:
    expected = [
        "modality_guard.js",
        "byom_router.js",
        "observatory_dock.js",
        "subatomic_sidecar.js"
    ]
    return [ov for ov in expected if (STUDIO_DIR / ov).exists()]


def build_overlay_manifest() -> Dict[str, Any]:
    available = get_available_overlays()
    return {
        "manifest_version": "1.0.0",
        "active_overlays": available,
        "overlay_count": len(available),
        "status": "ready" if len(available) == 4 else "partial"
    }


def main() -> int:
    manifest = build_overlay_manifest()
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
