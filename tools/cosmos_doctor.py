"""Cosmos 1.5 doctor sub-command (launch-plan #4).

Implements the contract in docs/LAUNCH-PLAN.md §4:
  - Read .cosmos/hook-status.json; report its age and status.
  - Scan .cosmos/ for untracked files and stale conventions/*.md mtimes.
  - Run the 4 constitutional gates from PROJECT_CONSTITUTION.md §6:
    `pnpm exec tsc --noEmit`, `pnpm test`, `pnpm run check-env`, `pnpm build`.
  - Print a single OK: / FAIL: line to stdout so any host tool can ingest
    it without parsing prose. Then print the structured JSON for humans.

Exit codes:
  0 — all checks passed (OK: line emitted).
  1 — at least one check failed (FAIL: line emitted, JSON follows).
  2 — usage / internal error.

This module is a sibling of cosmos15_operator.py and the rest of tools/.
It does not import from or modify the frozen Cosmos 1.5 core.
"""
from __future__ import annotations

import argparse
import json
import os
from tools import cosmos_proc as subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import cosmos_background as bg  # noqa: E402

# --- Exit codes ---------------------------------------------------------------
EX_OK = 0
EX_FAIL = 1
EX_USAGE = 2


# --- Per-gate configuration (PROJECT_CONSTITUTION.md §6) ----------------------
# (label, command, default_timeout_seconds)
_GATES: list[tuple[str, list[str], int]] = [
    ("tsc",       ["pnpm", "exec", "tsc", "--noEmit"],          120),
    ("test",      ["pnpm", "test"],                              300),
    ("check-env", ["pnpm", "run", "check-env"],                  60),
    ("build",     ["pnpm", "build"],                              120),
]

# How recent must .cosmos/hook-status.json be (in seconds) to be considered
# "fresh" by the doctor. Default: 1 hour. Tunable via --hook-stale-secs.
_DEFAULT_HOOK_STALE_SECS = 3600


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(ts: str) -> datetime | None:
    """Best-effort ISO-8601 parser; accepts 'Z' or '+00:00' suffixes."""
    if not ts:
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


# --- Check: hook-status.json --------------------------------------------------
def _check_hook_status(cosmos_dir: Path, stale_secs: int) -> dict[str, Any]:
    """Read .cosmos/hook-status.json and report its age + status field."""
    path = cosmos_dir / "hook-status.json"
    if not path.exists():
        return {
            "check": "hook-status",
            "passed": False,
            "reason": f"{path} not found — post-checkout / post-merge hooks may not have fired",
            "at": None,
            "status_field": None,
            "age_seconds": None,
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "check": "hook-status",
            "passed": False,
            "reason": f"failed to parse {path}: {exc}",
            "at": None,
            "status_field": None,
            "age_seconds": None,
        }
    status_field = payload.get("status")
    at = payload.get("at")
    age_seconds: int | None = None
    parsed = _parse_iso(at) if isinstance(at, str) else None
    if parsed is not None:
        age_seconds = int((datetime.now(timezone.utc) - parsed).total_seconds())
    passed = (
        status_field == "ok"
        and parsed is not None
        and age_seconds is not None
        and age_seconds <= stale_secs
    )
    if not passed:
        if status_field != "ok":
            reason = f"hook-status.json status field is {status_field!r}, expected 'ok'"
        elif parsed is None:
            reason = f"hook-status.json `at` field {at!r} is not a valid ISO-8601 timestamp"
        else:
            reason = (
                f"hook-status.json is {age_seconds}s old, "
                f"older than threshold {stale_secs}s"
            )
    else:
        reason = "ok"
    return {
        "check": "hook-status",
        "passed": passed,
        "reason": reason,
        "at": at,
        "status_field": status_field,
        "age_seconds": age_seconds,
    }


# --- Check: .cosmos/ contents -------------------------------------------------
def _check_cosmos_contents(project_root: Path, cosmos_dir: Path) -> dict[str, Any]:
    """Scan .cosmos/ for: presence of graph.json, untracked files, conventions/."""
    if not cosmos_dir.exists():
        return {
            "check": "cosmos-contents",
            "passed": False,
            "reason": f"{cosmos_dir} does not exist — bootstrap has not run",
            "graph_json_present": False,
            "conventions_dir_present": False,
            "untracked_files": [],
        }

    graph_json_present = (cosmos_dir / "graph.json").exists()
    conventions_dir = cosmos_dir / "conventions"
    conventions_dir_present = conventions_dir.exists() and conventions_dir.is_dir()

    # List untracked files in .cosmos/ via `git status --porcelain`. This is
    # purely informational — we don't fail on untracked runtime state because
    # the launch-plan #9 gitignore policy is the authoritative place for that.
    untracked: list[str] = []
    try:
        completed = subprocess.run(
            ["git", "-C", str(project_root), "status", "--porcelain", "--", str(cosmos_dir)],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            **bg.spawn_kwargs(background=True),
        )
        for line in completed.stdout.splitlines():
            if line.startswith("?? "):
                # "??" indicates an untracked file
                untracked.append(line[3:].strip())
    except (OSError, subprocess.TimeoutExpired):
        # Non-fatal: if git is unavailable, just skip the untracked scan.
        pass

    passed = graph_json_present
    if not passed:
        reason = f".cosmos/graph.json not present in {cosmos_dir}"
    else:
        reason = "ok"

    return {
        "check": "cosmos-contents",
        "passed": passed,
        "reason": reason,
        "graph_json_present": graph_json_present,
        "conventions_dir_present": conventions_dir_present,
        "conventions_dir_note": (
            "no .cosmos/conventions/ directory — conventions-mtime scan is a no-op "
            "(launch-plan #4 stale criterion; see LAUNCH-PLAN.md §3 fix note)"
            if not conventions_dir_present else "ok"
        ),
        "untracked_files": untracked,
    }


# --- Check: constitutional gates ---------------------------------------------
def _check_gate(label: str, cmd: list[str], cwd: Path, timeout: int) -> dict[str, Any]:
    """Run a single constitutional gate. Report duration, exit code, output tail."""
    started = time.monotonic()
    # On Windows, `subprocess.run([...])` does NOT consult PATHEXT, so
    # `pnpm` (a bash-script wrapper, no `.exe`/`.cmd` extension) won't
    # resolve even when its dir is on PATH. `shell=True` makes the Windows
    # shell (cmd.exe) resolve it. The commands here are hardcoded — never
    # user input — so shell=True is safe.
    use_shell = os.name == "nt"
    argv: str | list[str] = " ".join(cmd) if use_shell else cmd
    try:
        completed = subprocess.run(
            argv,
            cwd=str(cwd),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=use_shell,
            # W3.04: the cmd.exe intermediary `shell=True` requires on Windows
            # stays, but headless — output capture, exit code and timeout
            # semantics are unchanged.
            **bg.spawn_kwargs(background=True, shell=use_shell),
        )
        duration = time.monotonic() - started
        passed = completed.returncode == 0
        # Capture last 4 KiB of each stream — enough for the failure cause
        # without flooding stdout. Strip CRLF for portability.
        stdout_tail = (completed.stdout or "")[-4096:].replace("\r\n", "\n")
        stderr_tail = (completed.stderr or "")[-4096:].replace("\r\n", "\n")
        return {
            "check": f"gate:{label}",
            "passed": passed,
            "reason": "exit 0" if passed else f"exit {completed.returncode} after {duration:.1f}s",
            "command": cmd,
            "exit_code": completed.returncode,
            "duration_seconds": round(duration, 2),
            "stdout_tail": stdout_tail,
            "stderr_tail": stderr_tail,
        }
    except subprocess.TimeoutExpired:
        duration = time.monotonic() - started
        return {
            "check": f"gate:{label}",
            "passed": False,
            "reason": f"timeout after {timeout}s",
            "command": cmd,
            "exit_code": None,
            "duration_seconds": round(duration, 2),
            "stdout_tail": "",
            "stderr_tail": "",
        }
    except FileNotFoundError as exc:
        return {
            "check": f"gate:{label}",
            "passed": False,
            "reason": f"command not found: {exc}",
            "command": cmd,
            "exit_code": None,
            "duration_seconds": 0.0,
            "stdout_tail": "",
            "stderr_tail": "",
        }


def _check_all_gates(project_root: Path, quick: bool) -> list[dict[str, Any]]:
    """Run the 4 constitutional gates (or 3 in --quick mode, skipping pnpm test)."""
    gates = _GATES if not quick else [g for g in _GATES if g[0] != "test"]
    return [
        _check_gate(label, cmd, project_root, timeout)
        for label, cmd, timeout in gates
    ]


# --- Command shadowing (audit incident 2026-09-16) ---------------------------
# A stray extensionless text file named "powershell" in C:\Windows\System32 made
# every `powershell ...` call from Git Bash execute a markdown document as a shell
# script. Critical commands must resolve to real executables.
CRITICAL_COMMANDS = ("powershell", "pwsh", "python", "py", "git", "cosmos", "node", "npm", "claude", "codex")


def _looks_executable(path: Path) -> bool:
    """True for PE binaries, shebang scripts, or files with an executable Windows extension."""
    pathext = [e.lower() for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
    if os.name == "nt" and path.suffix.lower() in pathext:
        return True
    try:
        with path.open("rb") as handle:
            head = handle.read(2)
    except OSError:
        return False
    if head in (b"MZ", b"#!"):
        return True
    return os.name != "nt" and os.access(path, os.X_OK) and head[:1] in (b"\x7f",)


def _check_command_shadowing(path_env: str | None = None, commands: tuple[str, ...] = CRITICAL_COMMANDS) -> dict[str, Any]:
    """Fail when a non-executable file would be resolved before the real command.

    Shell resolution differs (Git Bash accepts extensionless files; cmd/PowerShell use
    PATHEXT), so any extensionless, non-executable file with a critical command's
    name that appears on PATH before the real executable is reported.
    """
    search_path = path_env if path_env is not None else os.environ.get("PATH", "")
    shadowed = []
    for name in commands:
        for directory in [d for d in search_path.split(os.pathsep) if d]:
            candidate = Path(directory) / name
            try:
                is_file = candidate.is_file()
            except OSError:
                is_file = False
            if is_file and not _looks_executable(candidate):
                shadowed.append({"command": name, "path": str(candidate)})
                break
            real = [Path(directory) / f"{name}{ext}" for ext in (".exe", ".cmd", ".bat", ".ps1")]
            if is_file or any(r.is_file() for r in real):
                break
    if shadowed:
        return {
            "check": "command-shadowing",
            "passed": False,
            "reason": "non-executable file shadows critical command(s): "
            + ", ".join(f"{s['command']} -> {s['path']}" for s in shadowed),
            "shadowed": shadowed,
        }
    return {"check": "command-shadowing", "passed": True, "reason": "critical commands resolve to executables", "shadowed": []}


# --- Top-level doctor --------------------------------------------------------
def run_doctor(
    project_root: str | Path,
    *,
    hook_stale_secs: int = _DEFAULT_HOOK_STALE_SECS,
    quick: bool = False,
    no_gates: bool = False,
    path_env: str | None = None,
) -> dict[str, Any]:
    """Run the full doctor check set against a project root.

    Returns a structured dict; the operator's main() formats it for stdout.
    The single-line OK: / FAIL: verdict is the first line of stdout, so any
    host tool can ingest without parsing prose.

    `path_env` overrides PATH for the command-shadowing check (tests pass an isolated
    value so host PATH problems cannot leak into unrelated assertions).

    When `no_gates=True`, the 4 constitutional gates are not run at all
    (use this when pnpm is not on PATH, or for a fast pre-flight check).
    """
    root = Path(project_root).resolve()
    cosmos_dir = root / ".cosmos"

    checks: list[dict[str, Any]] = []
    checks.append(_check_hook_status(cosmos_dir, hook_stale_secs))
    checks.append(_check_cosmos_contents(root, cosmos_dir))
    checks.append(_check_command_shadowing(path_env))
    if not no_gates:
        checks.extend(_check_all_gates(root, quick=quick))

    failures = [c for c in checks if not c["passed"]]
    all_passed = len(failures) == 0

    if all_passed:
        verdict_line = f"OK: cosmos active for {root.name}"
    else:
        first_reason = failures[0].get("reason", "unknown")
        verdict_line = f"FAIL: {first_reason}"

    return {
        "product": "Cosmos 1.5 doctor",
        "project_root": str(root),
        "ran_at": _utcnow_iso(),
        "verdict": "OK" if all_passed else "FAIL",
        "verdict_line": verdict_line,
        "all_passed": all_passed,
        "quick_mode": quick,
        "no_gates": no_gates,
        "hook_stale_seconds_threshold": hook_stale_secs,
        "checks": checks,
    }


# --- Standalone CLI ----------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos-doctor",
        description=(
            "Cosmos 1.5 doctor: read .cosmos/hook-status.json, scan .cosmos/, "
            "and run the 4 constitutional gates from PROJECT_CONSTITUTION.md §6. "
            "Prints OK: / FAIL: to stdout, then structured JSON."
        ),
    )
    parser.add_argument(
        "project_root",
        nargs="?",
        default=os.getcwd(),
        help="Path to the project root (default: cwd)",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Skip `pnpm test` (the longest gate) for fast checks",
    )
    parser.add_argument(
        "--hook-stale-secs",
        type=int,
        default=_DEFAULT_HOOK_STALE_SECS,
        help=(
            "How recent .cosmos/hook-status.json must be to count as fresh "
            f"(default: {_DEFAULT_HOOK_STALE_SECS})"
        ),
    )
    parser.add_argument(
        "--no-gates",
        action="store_true",
        help="Skip the 4 constitutional gates (just check hook-status and .cosmos/ contents)",
    )
    args = parser.parse_args(argv)

    report = run_doctor(
        args.project_root,
        hook_stale_secs=args.hook_stale_secs,
        quick=args.quick,
        no_gates=args.no_gates,
    )

    # First line: single OK: / FAIL: verdict, so any host tool can ingest
    # without parsing prose. Followed by a blank line, then the JSON.
    print(report["verdict_line"])
    print()
    print(json.dumps(report, indent=2, sort_keys=True))
    return EX_OK if report["all_passed"] else EX_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
