"""Hermetic git fixture corpora for the retrieval tests (W1b).

Every repository is created inside a ``tempfile.TemporaryDirectory``; git runs
with an empty hooks directory and an inline identity so neither the
operator's hooks nor their git configuration are touched.
"""
from __future__ import annotations

from tools import cosmos_proc as subprocess
from pathlib import Path

GOLDEN_CORPUS: dict[str, str] = {
    "tools/receipts.py": (
        '"""Check runner receipts."""\n'
        "import hashlib\n\n\n"
        "def verify_receipt(receipt, policy):\n"
        '    """Verify a check runner receipt against the required checks policy."""\n'
        "    digest = hashlib.sha256(receipt.payload).hexdigest()\n"
        "    if digest != receipt.digest:\n"
        '        raise ValueError("receipt digest mismatch")\n'
        "    return all(check in receipt.passed for check in policy.required_checks)\n"
    ),
    "docs/obligations.md": (
        "# Obligation registry\n\n"
        "Commitments recur until certified.\n\n"
        "## Ledger\n\n"
        "The obligation ledger is append-only. Each record stores the digest of the\n"
        "previous record, forming a hash chain; tampering breaks the chain.\n"
    ),
    "hooks/session_start.py": (
        '"""SessionStart hook: inject the current task at session start."""\n\n\n'
        "def on_session_start(event):\n"
        "    return {'additionalContext': render_brief(event)}\n\n\n"
        "def render_brief(event):\n"
        "    return 'current task and obligations'\n"
    ),
    "docs/distractor.md": (
        "# Release notes\n\n"
        "This release improves the dashboard colours and the installer.\n"
        "Nothing here concerns hooks, ledgers or receipts in any depth.\n"
    ),
    "src/scorer.py": (
        "def compute_score(value):\n"
        '    """Compute a normalized score."""\n'
        "    return value / 100.0\n\n\n"
        "class Scorer:\n"
        "    def __init__(self, name):\n"
        "        self.name = name\n"
    ),
}

GOLDEN_QUERIES: tuple[tuple[str, str], ...] = (
    ("check runner receipt verification", "tools/receipts.py"),
    ("obligation ledger hash chain", "docs/obligations.md"),
    ("session start hook", "hooks/session_start.py"),
)


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    hooks = root.parent / (root.name + "-nohooks")
    hooks.mkdir(exist_ok=True)
    return subprocess.run(
        [
            "git",
            "-c", "user.name=Cosmos Retrieval Test",
            "-c", "user.email=retrieval-test@example.invalid",
            "-c", "commit.gpgsign=false",
            "-c", f"core.hooksPath={hooks}",
            "-c", "core.autocrlf=false",
            "-C", str(root),
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )


def write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="\n")


def make_repo(parent: str | Path, files: dict[str, str | bytes] | None = None, name: str = "repo") -> Path:
    root = Path(parent) / name
    root.mkdir(parents=True)
    write_files(root, GOLDEN_CORPUS if files is None else files)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "fixture")
    return root


def commit_all(root: Path, message: str = "change") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
