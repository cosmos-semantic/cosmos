"""Cosmos Doorway Drift & Invariant Validator (OBS-1.3).

Validates all registered Cosmos doorways in a repository:
1. Verifies start and end markers match and are well-formed.
2. Asserts no raw graph dumps (@.cosmos/graph.json) are present.
3. Checks that all referenced import directives (@<path>) resolve to existing files.
4. Enforces strict size limits (< 5 KB) to preserve prompt cache hits across harnesses.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from tools.cosmos_door_helpers import _project_root
from tools.cosmos_project_adapters import ADAPTERS, ProjectAdapter

MAX_DOORWAY_BYTES = 5000
IMPORT_DIRECTIVE_RE = re.compile(r"^@([A-Za-z0-9_./\\-]+)", re.MULTILINE)

# Invariant 4 (Anti-Expediency) continuous enforcement: every markdown-style
# doorway block must carry the full tetrad of Mandatory Agent Operating
# Invariants. A doorway that drops one (e.g. after a regeneration) fails
# validation instead of silently degrading agent behavior. Non-markdown
# styles (text/json) have no invariant body by design and are not checked.
MANDATORY_INVARIANT_PHRASES = (
    "Proactive Continuation (Anti-Passivity)",
    "Definitive Recommendations (Anti-Menu)",
    "Capability Grounding & Anti-Refusal (Anti-Impotence)",
    "Durable Implementation (Anti-Expediency)",
    "100% Fidelity & Governed Override (Anti-Silent-Action)",
)


def validate_doorway(adapter: ProjectAdapter, project_root: Path) -> dict[str, Any]:
    target_path = project_root / adapter.target
    report: dict[str, Any] = {
        "adapter": adapter.name,
        "label": adapter.label,
        "target": adapter.target,
        "exists": target_path.is_file(),
        "size_bytes": 0,
        "imports": [],
        "errors": [],
        "valid": False,
    }

    if not target_path.is_file():
        report["errors"].append(f"Target file not found: {adapter.target}")
        return report

    content = target_path.read_text(encoding="utf-8")
    report["size_bytes"] = len(content.encode("utf-8"))

    if adapter.style == "json":
        try:
            parsed = json.loads(content)
            docs = parsed.get("docs", [])
            for doc in docs:
                if isinstance(doc, str) and doc.startswith("@"):
                    ref = doc[1:].strip()
                    report["imports"].append(ref)
                    if not (project_root / ref).is_file():
                        report["errors"].append(f"Referenced import file missing: {ref}")
                    if "graph.json" in ref:
                        report["errors"].append(f"Disallowed graph dump in doorway: {doc}")
        except json.JSONDecodeError as exc:
            report["errors"].append(f"Failed to parse JSON target: {exc}")
    else:
        # Check start and end markers
        start_count = content.count(adapter.start_marker)
        end_count = content.count(adapter.end_marker)

        if start_count != 1:
            report["errors"].append(
                f"Expected exactly 1 start marker {adapter.start_marker!r}, found {start_count}"
            )
        if end_count != 1:
            report["errors"].append(
                f"Expected exactly 1 end marker {adapter.end_marker!r}, found {end_count}"
            )

        if start_count == 1 and end_count == 1:
            start_idx = content.index(adapter.start_marker)
            end_idx = content.index(adapter.end_marker)
            if start_idx >= end_idx:
                report["errors"].append("Start marker occurs after end marker")
            else:
                block = content[start_idx : end_idx + len(adapter.end_marker)]
                block_size = len(block.encode("utf-8"))
                if block_size > MAX_DOORWAY_BYTES:
                    report["errors"].append(
                        f"Doorway block size ({block_size} bytes) exceeds limit ({MAX_DOORWAY_BYTES} bytes)"
                    )

                # Mandatory invariant cross-check: the doorway block must carry
                # all four agent operating invariants. A doorway that drops one
                # (e.g. Invariant 4 after a regeneration) fails closed here.
                if adapter.style == "markdown":
                    for phrase in MANDATORY_INVARIANT_PHRASES:
                        if phrase not in block:
                            report["errors"].append(
                                f"Doorway block missing mandatory invariant: {phrase}"
                            )

                # Scan for import directives (@file)
                imports = IMPORT_DIRECTIVE_RE.findall(block)
                report["imports"] = imports
                for imported in imports:
                    if "graph.json" in imported:
                        report["errors"].append(
                            f"Disallowed raw graph injection found in doorway: @{imported}"
                        )
                    target_file = project_root / imported
                    if not target_file.is_file():
                        report["errors"].append(
                            f"Referenced import file does not exist on disk: {imported}"
                        )

    report["valid"] = len(report["errors"]) == 0
    return report


def validate_all_doorways(project_root: Path | str) -> dict[str, Any]:
    root = _project_root(project_root)
    reports = [validate_doorway(adapter, root) for adapter in ADAPTERS.values()]
    all_valid = all(r["valid"] for r in reports)
    total_errors = sum(len(r["errors"]) for r in reports)
    return {
        "project_root": str(root),
        "doorways_checked": len(reports),
        "valid": all_valid,
        "total_errors": total_errors,
        "reports": reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate all Cosmos doorways for drift and invariants")
    parser.add_argument("project_root", nargs="?", default=".", type=Path, help="Project root to validate")
    args = parser.parse_args()

    result = validate_all_doorways(args.project_root)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
