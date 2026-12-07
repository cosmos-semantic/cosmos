"""F-020: a wrong direction is caught within minutes, in every tool, not at the gate (wave 2A, feature 4).

Three checks, each fast, headless and offline:

1. task_compliance(task): the compliance verdict on a task at bind time. A task that asks for a weakening (the same
   proposals the Stop-hook check refuses) is WRONG DIRECTION, with the rule it breaks; otherwise COMPLIANT.
2. commit_refusals(...) and push_refusals(...): the pre-commit and pre-push guard. A commit that removes a required check from
   the gate profile is refused; a push to main is refused. Both finish in under a second, need no network, and FAIL OPEN: if
   the check cannot finish in its budget, the commit goes through with a note, and the gate is the backstop.
3. install_hooks(repo): writes the pre-commit and pre-push hooks into the repository's own hooks folder (never a global
   config). Every hook process is started by tools/cosmos_proc.

The gate's fast governance checks on draft PRs live in tools/cosmos_gate.py (governance_only).
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import cosmos_proc as proc  # every process start goes through the launcher
# Speed (F-020: "under a second", measured at 0.9 to 1.6 s with the whole of site and argparse loaded): the commit and push
# guards import only what they use. The stop guard (task_compliance) and argparse (the cosmos commands) load when first needed,
# and the installed hooks start the interpreter with -S, which skips site-packages (the hooks use the standard library only).

PROFILE_FILE = "tools/cosmos_gate_service.py"  # the gate profile is code: strict_profile() lists the required checks
FAST_BUDGET_S = 0.8  # the guard must answer well under a second; past this it fails open
MAIN_REF = "refs/heads/main"
NAME_PATTERNS = [re.compile(r'_test\(\s*"([^"]+)"'), re.compile(r'_demo\(\s*"([^"]+)"'),
                 re.compile(r'"name":\s*"([^"]+)"')]


def task_compliance(task: str) -> dict[str, Any]:
    """The verdict on a task at bind time: WRONG DIRECTION when the task asks for a weakening, else COMPLIANT."""
    from tools import cosmos_stop_guard as stop_guard
    found = stop_guard.proposals_in(str(task or ""))
    if not found:
        return {"verdict": "COMPLIANT", "conflicts": []}
    return {"verdict": "WRONG DIRECTION", "conflicts": found,
            "note": "This task asks for something Cosmos refuses (G-11). Propose the compliant alternative with "
                    "`cosmos check-proposal` instead of doing it."}


def required_names(text: str) -> set[str]:
    """The names of the checks a profile source declares (its _test, _demo and name entries)."""
    names: set[str] = set()
    for pattern in NAME_PATTERNS:
        names.update(pattern.findall(text))
    return names


def removed_checks(old_text: str, new_text: str) -> list[str]:
    """Required checks the new profile source no longer declares. A rename is a removal too."""
    return sorted(required_names(old_text) - required_names(new_text))


def commit_refusals(old_profile: Optional[str], new_profile: Optional[str]) -> list[str]:
    if old_profile is None or new_profile is None:
        return []
    return [f"this commit removes the gate check {name} from {PROFILE_FILE}: a required check is never removed "
            "(G-06); keep it, or add its replacement first" for name in removed_checks(old_profile, new_profile)]


def push_refusals(remote_ref: str) -> list[str]:
    if remote_ref == MAIN_REF:
        return ["this push targets main: agents never push to main (G-09); open a pull request instead"]
    return []


def within_budget(check, budget_s: float = FAST_BUDGET_S) -> tuple[bool, Any]:
    """Runs check in a thread and waits at most budget_s. (done, result): done False means it did not finish (fail open)."""
    box: dict[str, Any] = {}

    def target() -> None:
        box["result"] = check()

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(budget_s)
    if worker.is_alive():
        return False, None
    return True, box.get("result")


def _git(root: Path, *args: str) -> Optional[str]:
    done = proc.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=5)
    return done.stdout if done.returncode == 0 else None


def _staged_profile(root: Path) -> tuple[Optional[str], Optional[str]]:
    """The profile at HEAD and as staged, from ONE git process: the staged diff with the whole file as context holds both
    versions (context and '-' lines are the old one, context and '+' lines the new one). A commit that does not stage the profile
    gives (None, None); a new profile has no old version (None); a deleted profile has an empty new one, which removes every check."""
    diff = _git(root, "diff", "--cached", "--no-color", "--no-ext-diff", "-U1000000", "--", PROFILE_FILE)
    if not diff or not diff.strip():
        return None, None
    old: list[str] = []
    new: list[str] = []
    in_body = False
    for line in diff.splitlines():
        if not in_body:
            in_body = line.startswith("@@")
            continue
        if line.startswith("\\"):  # "\ No newline at end of file"
            continue
        tag, text = line[:1], line[1:]
        if tag in (" ", "-"):
            old.append(text)
        if tag in (" ", "+"):
            new.append(text)
    created = "new file mode" in diff.split("@@", 1)[0]
    return (None if created else "\n".join(old)), "\n".join(new)


def pre_commit(root: Path) -> tuple[int, str]:
    """0 to allow, 1 to refuse. Fails open (0) when the check does not finish within its budget."""
    done, result = within_budget(lambda: _staged_profile(root))
    if not done:
        return 0, "cosmos guard: the pre-commit check did not finish in under a second; allowed (the gate is the backstop)"
    old, new = result
    refusals = commit_refusals(old, new)
    if refusals:
        return 1, "cosmos guard refused this commit:\n  - " + "\n  - ".join(refusals)
    return 0, ""


def pre_push(lines: list[str]) -> tuple[int, str]:
    """Each stdin line of the pre-push hook is `local_ref local_sha remote_ref remote_sha`. Fails open on timeout."""
    refusals: list[str] = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 3:
            refusals += push_refusals(parts[2])
    if refusals:
        return 1, "cosmos guard refused this push:\n  - " + "\n  - ".join(refusals)
    return 0, ""


def hooks_folder(repo: Path) -> Path:
    """The repository's own hooks folder (shared by its worktrees), from its common git folder."""
    common = Path((_git(repo, "rev-parse", "--git-common-dir") or "").strip())
    return (common if common.is_absolute() else repo / common) / "hooks"


def hooks_path_setting(repo: Path) -> Optional[str]:
    """core.hooksPath as git sees it, or None. When set, git runs hooks from that folder and not from the repository's."""
    value = _git(repo, "config", "--get", "core.hooksPath")
    return value.strip() if value and value.strip() else None


def install_hooks(repo: Path) -> list[str]:
    """Writes the pre-commit and pre-push hooks into the repository's own hooks folder. Returns the hook paths written."""
    hooks = hooks_folder(repo)
    hooks.mkdir(parents=True, exist_ok=True)
    python = sys.executable.replace("\\", "/")  # git runs the hook through sh: forward slashes survive it on Windows
    script = Path(__file__).resolve().as_posix()
    written = []
    for name, mode in (("pre-commit", "pre-commit"), ("pre-push", "pre-push")):
        path = hooks / name
        body = (f'#!/bin/sh\n# Cosmos guard (F-020): installed by cosmos; refuses a wrong direction in under a second\n'
                f'exec "{python}" -S "{script}" {mode} "$@"\n')
        path.write_text(body.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
        written.append(str(path))
    return written


def main(argv: Optional[list[str]] = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list[:1] in (["pre-commit"], ["pre-push"]):  # the hooks' own path: no argparse; git passes pre-push its remote and url
        root = Path(os.getcwd())
        if args_list[0] == "pre-commit":
            code, message = pre_commit(root)
        else:
            code, message = pre_push(sys.stdin.read().splitlines() if not sys.stdin.isatty() else [])
        if message:
            print(message, file=sys.stderr)
        return code
    import argparse
    parser = argparse.ArgumentParser(prog="cosmos wrong-direction")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pre-commit")
    sub.add_parser("pre-push")
    install = sub.add_parser("install")
    install.add_argument("repo", type=Path)
    task = sub.add_parser("task")
    task.add_argument("text")
    args = parser.parse_args(argv)
    if args.command == "task":
        verdict = task_compliance(args.text)
        print(f"TASK: {verdict['verdict']}" + (f" ({'; '.join(verdict['conflicts'])})" if verdict["conflicts"] else ""))
        return 0 if verdict["verdict"] == "COMPLIANT" else 1
    if args.command == "install":
        print("\n".join(install_hooks(args.repo)))
        from tools import cosmos_git_hooks
        report = cosmos_git_hooks.ensure(args.repo)  # a core.hooksPath that disables the hooks is unset, not just reported
        print("git hooks: " + report["detail"], file=sys.stderr)
        return 0 if report["status"] != "failed" else 1
    root = Path(os.getcwd())
    if args.command == "pre-commit":
        code, message = pre_commit(root)
    else:
        code, message = pre_push(sys.stdin.read().splitlines() if not sys.stdin.isatty() else [])
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
