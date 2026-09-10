from __future__ import annotations

import json
import subprocess
from pathlib import Path

FREEZE_COMMIT = "96891ce6644534c9235328bf4adeb63a5730870e"
FROZEN_PATHS = (
    "docs/VISION.md",
    "docs/ARCHITECTURE.md",
    "docs/PRINCIPLES.md",
    "docs/SYSTEM-BOUNDARY.md",
    "docs/TERMINOLOGY.md",
    "docs/FAILURE-MODES.md",
    "spec",
    "schemas/cosmos-record.schema.json",
    "schemas/relation-type.schema.json",
    "runtime/cosmos_runtime",
    "tools/reference_context_binder.py",
    "tools/reference_knowledge_lifecycle.py",
    "tools/reference_maintenance.py",
    "tools/reference_authorization.py",
)


def repository_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _ensure_freeze_commit(root: Path) -> None:
    probe = subprocess.run(
        ["git", "-C", str(root), "cat-file", "-e", FREEZE_COMMIT + "^{commit}"],
        capture_output=True,
        text=True,
    )
    if probe.returncode == 0:
        return
    subprocess.run(
        ["git", "-C", str(root), "fetch", "origin", FREEZE_COMMIT, "--depth=1"],
        check=True,
        capture_output=True,
        text=True,
    )
    _git(root, "cat-file", "-e", FREEZE_COMMIT + "^{commit}")


def verify(root: Path | None = None) -> dict[str, object]:
    root = (root or repository_root()).resolve()
    try:
        _ensure_freeze_commit(root)
        changed = _git(
            root,
            "diff",
            "--name-only",
            FREEZE_COMMIT,
            "--",
            *FROZEN_PATHS,
        ).splitlines()
        changed = sorted(path for path in changed if path)
        intact = not changed
    except Exception:
        changed = []
        intact = False

    result = {
        "product": "Cosmos 1.5",
        "freeze_commit": FREEZE_COMMIT,
        "frozen_path_roots": list(FROZEN_PATHS),
        "changed_frozen_paths": changed,
        "frozen_core_intact": intact,
    }
    return result


def main() -> int:
    result = verify()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["frozen_core_intact"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
