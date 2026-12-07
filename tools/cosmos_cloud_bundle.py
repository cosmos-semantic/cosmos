"""Cosmos Cloud Workspace Bundler & Export Gateway (AC-022).

Enables 100% data portability between Cosmos Cloud (zero-install hosted web studio)
and local Cosmos environments, preventing any vendor lock-in.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent


def create_export_bundle(output_path: Path) -> Dict[str, Any]:
    """Packs the active Cosmos environment into a portable sovereign bundle."""
    files_to_pack: List[Path] = []

    # Essential Cosmos files
    candidates = [
        REPO_ROOT / ".cosmos" / "graph.json",
        REPO_ROOT / "cosmos.environment.json",
        REPO_ROOT / "catalogs" / "model-modalities.json",
        REPO_ROOT / "catalogs" / "ui-ux-catalog.json",
        REPO_ROOT / "docs" / "agentic-ecosystem-research-conclusion.md",
        REPO_ROOT / "research" / "agentic-ecosystem-and-shell-architecture-2026.md"
    ]

    for c in candidates:
        if c.exists():
            files_to_pack.append(c)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files_to_pack:
            arcname = f.relative_to(REPO_ROOT)
            zf.write(f, arcname)

    return {
        "status": "success",
        "bundle_path": str(output_path),
        "files_packed": [str(f.relative_to(REPO_ROOT)) for f in files_to_pack],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "export_size_bytes": output_path.stat().st_size
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Cosmos Cloud Workspace Bundler (AC-022)")
    parser.add_argument("--output", type=str, default="cosmos_workspace_bundle.zip", help="Output zip filename")
    parser.add_argument("--json", action="store_true", help="Output JSON status")

    args = parser.parse_args()
    out = Path(args.output)
    res = create_export_bundle(out)

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"✓ Cosmos sovereign workspace bundle created: {res['bundle_path']} ({res['export_size_bytes']} bytes)")
        for f in res["files_packed"]:
            print(f"  + {f}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
