"""The gate runs the gate's own code from origin/main, never from a working folder (X-008, owner directive 2026-10-12).

A PR's own gate code must not judge that PR, and the logon service must not depend on whichever branch an agent last
checked out. So the service and ``cosmos gate once`` run only from a runtime copy: a clone of origin's main under
``~/.cosmos/gate/runtime/code`` (or the folder named by COSMOS_GATE_RUNTIME, which the demo uses). The copy is refreshed
to origin/main before each round, and the service restarts itself from the refreshed copy when main's gate code changed.

A checkout that is not the runtime copy never runs the gate: with the GitHub forge, or with COSMOS_GATE_RUNTIME set, the
gate re-runs itself from the runtime copy. The local test forge without that variable runs the checkout (the tests need it).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

from tools import cosmos_proc as subprocess

ENV = "COSMOS_GATE_RUNTIME"


def runtime_root() -> Path:
    raw = os.environ.get(ENV)
    if raw:
        return Path(raw)
    from tools import cosmos_gate  # lazy: the gate imports this module
    return cosmos_gate.gate_home() / "runtime" / "code"


def code_root() -> Path:
    """The folder this code was loaded from (the parent of the tools package)."""
    return Path(__file__).resolve().parents[1]


def is_runtime() -> bool:
    """True when this process runs from the runtime copy (or the runtime copy does not exist yet, so nothing else runs)."""
    return code_root().resolve() == runtime_root().resolve()


def child_stdio() -> dict:
    """Where a re-run gate's output goes: this process's own stdout and stderr, passed explicitly (the launcher's hidden
    start does not pass stdio on by itself). A process with no stdout (pythonw, the logon service) writes to the serve log."""
    try:
        sys.stdout.fileno()
        sys.stderr.fileno()
        return {"stdout": sys.stdout, "stderr": sys.stderr}
    except (AttributeError, OSError, ValueError):
        from tools import cosmos_gate  # lazy: the gate imports this module
        log_path = cosmos_gate.gate_home() / "serve.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(log_path, "a", encoding="utf-8")
        return {"stdout": log, "stderr": log}


def source_for_repo(repo: str) -> str:
    return f"https://github.com/{repo}.git"


def _git(folder: Path, args: list[str]) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=900)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed in the gate runtime copy: {done.stderr.strip()[:200]}")
    return done.stdout.strip()


def head_of(folder: Path) -> Optional[str]:
    if not (folder / ".git").exists():
        return None
    return _git(folder, ["rev-parse", "HEAD"])


class RefreshFailure(RuntimeError):
    """The refresh phase that failed; only ``fetch`` precedes all working-tree mutations."""

    def __init__(self, phase: str, error: Exception):
        self.phase = phase
        super().__init__(f"{phase}: {type(error).__name__}: {error}")


def _checkout_clean(root: Path) -> str:
    """Reset ``root`` to its local clean ``origin/main`` commit without touching the network."""
    for phase, args in (("checkout", ["checkout", "-q", "-f", "--detach", "origin/main"]),
                        ("clean", ["clean", "-fdq"]),
                        ("head", ["rev-parse", "HEAD"])):
        try:
            out = _git(root, args)
            if phase == "head":
                if not out:
                    raise RuntimeError("the refreshed runtime has no HEAD")
                return out
        except Exception as exc:
            raise RefreshFailure(phase, exc) from exc
    raise AssertionError("unreachable")  # pragma: no cover


def ensure_runtime(source: str, *, allow_offline: bool = False) -> Path:
    """The runtime copy, cloned from ``source`` when it does not exist, and refreshed to origin/main."""
    root = runtime_root()
    if not (root / ".git").exists():
        if os.environ.get(ENV):
            raise RuntimeError(f"{ENV} names {root}, which is not a clone: the gate will not run from it")
        root.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(["git", "clone", "-q", source, str(root)], capture_output=True, text=True, timeout=900)
        if done.returncode != 0:
            raise RuntimeError(f"could not clone the gate's runtime copy from {source}: {done.stderr.strip()[:200]}")
    try:
        refresh(root)
    except RefreshFailure as exc:
        if allow_offline and exc.phase == "fetch":
            _checkout_clean(root)
            return root
        raise
    return root


def refresh(root: Path) -> str:
    """Move the runtime copy to origin's main (the gate's own code). Returns the new HEAD."""
    try:
        _git(root, ["fetch", "-q", "origin", "main"])
    except Exception as exc:
        raise RefreshFailure("fetch", exc) from exc
    return _checkout_clean(root)
