"""Cosmos 1.5 doctor sub-command (launch-plan #4).

Implements the contract in docs/LAUNCH-PLAN.md §4:
  - Inspect the active Claude Code and OpenCode hooks installed by cosmos setup.
  - Scan .cosmos/ for untracked files and stale conventions/*.md mtimes.
  - Run the project verification gates declared in cosmos.environment.json
    (tests.buckets / tests.test_runner, with their configured cwd and timeouts).
    Repositories with a root package.json keep the legacy PROJECT_CONSTITUTION.md
    §6 pnpm gates. With neither, project gates are reported as not configured
    instead of failing on pnpm.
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
import shlex
from tools import cosmos_proc as subprocess
import sys
import time
from dataclasses import dataclass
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

# --- Project gates: manifest-declared, else legacy pnpm, else not configured -------
_MANIFEST_DEFAULT_TIMEOUT = 300


@dataclass(frozen=True)
class _GateSpec:
    label: str
    command: str
    cwd: Path
    timeout: int
    source: str  # "manifest" | "legacy"
    expects: str = "pass"


def _command_string(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return " ".join(str(part) for part in value if str(part).strip())
    return ""


def _timeout_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value > 0 else None


def _manifest_gate_specs(root: Path) -> list[_GateSpec]:
    """Gates declared in cosmos.environment.json `tests` (buckets and/or test_runner).

    A bucket whose command duplicates the test_runner inherits the runner's
    timeout_seconds (and cwd when the bucket declares none) instead of running the
    same command twice; a distinct runner command is appended as the `test` gate.
    Buckets carrying cwd/timeout_seconds use them; otherwise cwd is the project
    root and the timeout defaults to _MANIFEST_DEFAULT_TIMEOUT.
    """
    try:
        pack = json.loads((root / "cosmos.environment.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    tests = pack.get("tests") if isinstance(pack, dict) else None
    if not isinstance(tests, dict):
        return []
    runner = tests.get("test_runner") if isinstance(tests.get("test_runner"), dict) else {}
    runner_command = _command_string(runner.get("command"))
    runner_cwd = (root / str(runner.get("cwd") or ".")).resolve()
    runner_timeout = _timeout_or_none(runner.get("timeout_seconds")) or _MANIFEST_DEFAULT_TIMEOUT
    buckets = tests.get("buckets") if isinstance(tests.get("buckets"), dict) else {}
    specs: list[_GateSpec] = []
    for label, bucket in buckets.items():
        if not isinstance(bucket, dict):
            continue
        command = _command_string(bucket.get("command"))
        if not command:
            continue
        timeout = _timeout_or_none(bucket.get("timeout_seconds"))
        cwd = (root / str(bucket.get("cwd") or ".")).resolve()
        if command == runner_command:
            if timeout is None:
                timeout = runner_timeout
            if not bucket.get("cwd") and runner.get("cwd"):
                cwd = runner_cwd
        specs.append(_GateSpec(
            label=str(label), command=command, cwd=cwd,
            timeout=timeout or _MANIFEST_DEFAULT_TIMEOUT, source="manifest",
            expects=str(bucket.get("expects") or "pass"),
        ))
    if runner_command and runner_command not in {s.command for s in specs}:
        specs.append(_GateSpec("test", runner_command, runner_cwd, runner_timeout, "manifest"))
    return specs


def _project_gate_specs(root: Path) -> list[_GateSpec] | None:
    """Ordered project gates for doctor: manifest-declared first, then the legacy
    root-pnpm gates for repositories with a root package.json, else None (no gates
    configured; doctor reports them skipped instead of failing on pnpm)."""
    specs = _manifest_gate_specs(root)
    if specs:
        return specs
    if (root / "package.json").is_file():
        return [
            _GateSpec(label, " ".join(cmd), root, timeout, "legacy")
            for label, cmd, timeout in _GATES
        ]
    return None


# Legacy API/CLI value retained for compatibility. Active agent hooks are
# registrations, not freshness receipts, so doctor no longer applies this threshold.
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


# --- Check: active coding-agent hooks ----------------------------------------
def _check_agent_hooks(home: Path) -> dict[str, Any]:
    """Inspect the Claude Code and OpenCode hooks installed by ``cosmos setup``.

    The retired repository-local Git hooks are not part of zero-step attach, so
    their old ``hook-status.json`` receipt is not evidence of agent-hook health.
    """
    from tools import cosmos_setup

    settings = home / ".claude" / "settings.json"
    if settings.is_file():
        try:
            cosmos_setup._load_json_object(settings)
        except (OSError, ValueError) as exc:
            return {
                "check": "agent-hooks",
                "passed": False,
                "reason": f"failed to parse {settings}: {exc}",
                "claude_code_hooks": False,
                "opencode_plugin": False,
            }
    try:
        watchdog = cosmos_setup.parts_status(home)["watchdog"]
    except (OSError, ValueError) as exc:
        return {
            "check": "agent-hooks",
            "passed": False,
            "reason": f"failed to inspect active agent hooks: {exc}",
            "claude_code_hooks": False,
            "opencode_plugin": False,
        }
    passed = bool(watchdog["installed"])
    return {
        "check": "agent-hooks",
        "passed": passed,
        "reason": watchdog["summary"] if passed else "no active Cosmos agent hooks found; run `cosmos setup`",
        "claude_code_hooks": watchdog["claude_code_hooks"],
        "opencode_plugin": watchdog["opencode_plugin"],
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


# --- Check: project gates ------------------------------------------------------
def _split_command(command: str) -> list[str]:
    try:
        parts = shlex.split(command)
    except ValueError:
        return [command]
    return parts or [command]


def _check_gate(spec: _GateSpec) -> dict[str, Any]:
    """Run a single project gate. Report duration, exit code, output tail."""
    cmd = _split_command(spec.command)
    started = time.monotonic()
    # On Windows, `subprocess.run([...])` does NOT consult PATHEXT, so
    # `pnpm` (a bash-script wrapper, no `.exe`/`.cmd` extension) won't
    # resolve even when its dir is on PATH. `shell=True` makes the Windows
    # shell (cmd.exe) resolve it and run the command exactly as declared
    # in cosmos.environment.json (or the legacy pnpm gates above).
    use_shell = os.name == "nt"
    argv: str | list[str] = spec.command if use_shell else cmd
    base = {
        "check": f"gate:{spec.label}",
        "command": cmd,
        "cwd": str(spec.cwd),
        "timeout_seconds": spec.timeout,
        "source": spec.source,
    }
    try:
        completed = subprocess.run(
            argv,
            cwd=str(spec.cwd),
            check=False,
            capture_output=True,
            text=True,
            timeout=spec.timeout,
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
            **base,
            "passed": passed,
            "reason": "exit 0" if passed else f"exit {completed.returncode} after {duration:.1f}s",
            "exit_code": completed.returncode,
            "duration_seconds": round(duration, 2),
            "stdout_tail": stdout_tail,
            "stderr_tail": stderr_tail,
        }
    except subprocess.TimeoutExpired:
        duration = time.monotonic() - started
        return {
            **base,
            "passed": False,
            "reason": f"timeout after {spec.timeout}s",
            "exit_code": None,
            "duration_seconds": round(duration, 2),
            "stdout_tail": "",
            "stderr_tail": "",
        }
    except FileNotFoundError as exc:
        return {
            **base,
            "passed": False,
            "reason": f"command not found: {exc}",
            "exit_code": None,
            "duration_seconds": 0.0,
            "stdout_tail": "",
            "stderr_tail": "",
        }


def _check_all_gates(
    project_root: Path, quick: bool, specs: list[_GateSpec] | None
) -> list[dict[str, Any]]:
    """Run the resolved project gates (see _project_gate_specs).

    --quick skips the test gate (legacy `test` / manifest `test` or `tests`).
    When no gates are configured, report that cleanly instead of failing on
    hardcoded pnpm commands.
    """
    if specs is None:
        return [{
            "check": "project-gates",
            "passed": True,
            "reason": "project gates not configured: no tests block in "
                      "cosmos.environment.json and no root package.json; "
                      "legacy pnpm gates are not run",
            "configured": False,
            "source": "not-configured",
        }]
    checks: list[dict[str, Any]] = []
    for spec in specs:
        if quick and spec.label in ("test", "tests"):
            continue
        base = {
            "check": f"gate:{spec.label}",
            "command": _split_command(spec.command),
            "cwd": str(spec.cwd),
            "timeout_seconds": spec.timeout,
            "source": spec.source,
        }
        if spec.expects == "skip":
            checks.append({
                **base, "passed": True,
                "reason": "skipped by cosmos.environment.json (expects: skip)",
                "exit_code": None, "duration_seconds": 0.0,
                "stdout_tail": "", "stderr_tail": "",
            })
        elif not spec.cwd.is_dir():
            checks.append({
                **base, "passed": False,
                "reason": f"configured cwd does not exist: {spec.cwd}",
                "exit_code": None, "duration_seconds": 0.0,
                "stdout_tail": "", "stderr_tail": "",
            })
        else:
            result = _check_gate(spec)
            if spec.expects == "fail":
                observed_failure = not result["passed"]
                result["passed"] = observed_failure
                result["reason"] = (
                    f"expected failure observed ({result['reason']})" if observed_failure
                    else "expected failure did not occur (exit 0)"
                )
            checks.append(result)
    return checks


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

    When `no_gates=True`, the project gates are not run at all
    (use this when pnpm is not on PATH, or for a fast pre-flight check).
    """
    root = Path(project_root).resolve()
    cosmos_dir = root / ".cosmos"

    checks: list[dict[str, Any]] = []
    checks.append(_check_agent_hooks(Path.home()))
    checks.append(_check_cosmos_contents(root, cosmos_dir))
    checks.append(_check_command_shadowing(path_env))
    gate_specs = None if no_gates else _project_gate_specs(root)
    if not no_gates:
        checks.extend(_check_all_gates(root, quick=quick, specs=gate_specs))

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
        "project_gates_source": "skipped" if no_gates else (
            gate_specs[0].source if gate_specs else "not-configured"),
        "hook_stale_seconds_threshold": hook_stale_secs,
        "checks": checks,
    }


# --- Standalone CLI ----------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos-doctor",
        description=(
            "Cosmos 1.5 doctor: inspect active agent hooks, scan .cosmos/, "
            "and run the project verification gates declared in "
            "cosmos.environment.json (legacy root-pnpm gates when a root "
            "package.json exists). Prints OK: / FAIL: to stdout, then JSON."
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
        help="Skip the test gate (legacy `pnpm test` or the manifest test bucket) for fast checks",
    )
    parser.add_argument(
        "--hook-stale-secs",
        type=int,
        default=_DEFAULT_HOOK_STALE_SECS,
        help="Deprecated compatibility option; active agent hooks do not use a freshness receipt",
    )
    parser.add_argument(
        "--no-gates",
        action="store_true",
        help="Skip project gates (manifest-declared or legacy pnpm; just check agent hooks and .cosmos/ contents)",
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
