"""F-014: Cosmos repairs its own install (wave 2A, feature 5).

At session start (and on `cosmos self-repair`) Cosmos checks its own parts and restores what is missing or stale:

1. configs and hooks: the global registrations (MCP entries, the Claude Code hooks, the OpenCode plugin) are rewritten by
   cosmos setup when they differ from what setup would write. The rewrite is idempotent and backs up each file first.
2. the merge gate service: if it is installed but not running, it is started (no window: tools/cosmos_proc).
3. the progress watchdog: its daemon is made sure of (the same `ensure` the SessionStart hook runs).
4. stray files: untracked files that an agent left in the wrong place (a stray `.orig`, `.rej`, `.bak`, `.tmp`, `~` backup or a
   file named `nul`) are moved into .cosmos/quarantine/<time>/ inside the repository, never deleted. Tracked files are never
   touched.

Headless: every process starts through tools/cosmos_proc (no console, no focus). It never blocks a session: any failure is
recorded in the report and the run exits 0. The report says what it fixed.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import cosmos_proc as proc  # every process start goes through the launcher

STRAY_PATTERNS = ["*.orig", "*.rej", "*.bak", "*.tmp", "*~", "nul", "NUL"]
QUARANTINE_DIR = Path(".cosmos") / "quarantine"


def _step(name: str, status: str, detail: str = "") -> dict[str, Any]:
    return {"step": name, "status": status, "detail": detail}


def restore_configs(home: Path, python: str) -> dict[str, Any]:
    """Rewrites the global registrations and hooks cosmos setup would write, when they differ. Idempotent."""
    from tools import cosmos_setup
    before = cosmos_setup.plan(home, python)
    stale = sorted(tool for tool, item in before.items() if item.get("changed") and not item.get("error"))
    refused = sorted(tool for tool, item in before.items() if item.get("error"))
    if not stale:
        if refused:
            return _step("configs", "failed", f"refused (a file cosmos cannot edit safely, left alone): {', '.join(refused)}")
        return _step("configs", "ok", "every registration and hook matches what cosmos setup writes")
    applied = cosmos_setup.apply(home, python)
    restored = sorted(tool for tool in stale if applied.get(tool, {}).get("status") == "written")
    detail = f"restored: {', '.join(restored) or 'none'}"
    if refused:
        detail += f"; refused (a file cosmos cannot edit safely, left alone): {', '.join(refused)}"
    return _step("configs", "repaired" if restored else "failed", detail)


def check_gate_service(python: str, serve_args: Optional[list[str]] = None, code_root: Optional[Path] = None) -> dict[str, Any]:
    """The gate service is alive, or it is started. ``serve_args`` and ``code_root`` exist for the demo and the tests, which
    start a stand-in workload in a temporary gate home; the product leaves them None and runs the real service."""
    from tools import cosmos_gate_service as service
    state = service.status()
    if not state.get("installed"):
        return _step("gate-service", "not installed", "cosmos setup installs it")
    if state.get("running"):
        beat = state.get("heartbeat") or {}
        detail = f"running, pid {state.get('pid')}"
        judging = bool(beat.get("judging"))
        if judging:
            detail += (f"; judgement of PR {', '.join(str(p) for p in beat.get('pr') or []) or '?'} in progress "
                       f"(started {beat.get('started') or 'unknown'})")
        # X-120: an expired heartbeat means the round stopped progressing past its deadline, whatever its last phase was.
        # The heartbeat advances only on real progress (round start / per check result / round end); no background
        # ticker can mask a hang. A fresh heartbeat — including one mid-judgement — is never interrupted. The deadline
        # is round budget seconds plus a 120 s grace; 31 checks have timeout_s: 2400 and demo:g_gate_run ran 995.77 s
        # on PR #522, so a constant 900 s threshold would wrongly restart long, progressing rounds.
        if beat.get("expired"):
            service.stop_running()
            started = service.ensure_running(python, serve_args=serve_args, code_root=code_root)
            return _step("gate-service", "repaired", f"was alive but its heartbeat was expired "
                         f"(deadline {beat.get('deadline') or 'none'}, grace passed); restarted "
                         f"(pid {started.get('pid')})")
        detail += "; judgement in progress, heartbeat not expired" if judging else "; heartbeat not expired"
        return _step("gate-service", "ok", detail)
    started = service.ensure_running(python, serve_args=serve_args, code_root=code_root)
    return _step("gate-service", "repaired", f"was not running; started (pid {started.get('pid')})")


def check_watchdog(python: str, port: int) -> dict[str, Any]:
    done = proc.run([python, "-m", "tools.cosmos_watchdog", "ensure", "--port", str(port)], cwd=str(ROOT),
                    capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        return _step("watchdog", "failed", (done.stderr or done.stdout).strip()[-160:])
    last = (done.stdout.strip() or "ensured").splitlines()[-1]
    try:
        answer = json.loads(last)
    except ValueError:
        answer = {}
    if answer.get("status") == "started":  # it was not answering: ensure started it again
        return _step("watchdog", "repaired", f"was not running; started on port {answer.get('port')}")
    if answer.get("status") == "failed":
        return _step("watchdog", "failed", str(answer.get("error") or last)[:160])
    return _step("watchdog", "ok", last[:160])


def is_stray(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in STRAY_PATTERNS)


def quarantine_strays(repo: Path, now: Optional[float] = None) -> dict[str, Any]:
    """Moves untracked stray files into .cosmos/quarantine/<time>/, keeping their relative paths. Never deletes."""
    done = proc.run(["git", "-C", str(repo), "ls-files", "--others", "--exclude-standard"], capture_output=True, text=True,
                    timeout=20)
    if done.returncode != 0:
        return _step("strays", "skipped", "not a git repository")
    found = [line for line in done.stdout.splitlines() if line and not line.startswith(".cosmos/")
             and is_stray(Path(line).name)]  # quarantined files stay where they were put
    if not found:
        return _step("strays", "ok", "no stray files")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now or time.time()))
    target_root = repo / QUARANTINE_DIR / stamp
    moved = []
    for relative in found:
        source = repo / relative
        destination = target_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))
        moved.append(relative)
    return _step("strays", "quarantined", f"moved {len(moved)} to {target_root.relative_to(repo).as_posix()}: "
                                          + ", ".join(moved[:8]))


def git_hooks_step(repo: Path) -> dict[str, Any]:
    """core.hooksPath that disables the repository's hooks (F-020) is unset, so the commit and push guard can run."""
    from tools import cosmos_git_hooks as hooks
    report = hooks.ensure(repo)
    return _step("git-hooks", report["status"], report["detail"])


def run(home: Path, repo: Path, python: str, port: int, services: bool = True, git_hooks: bool = False,
        gate_serve_args: Optional[list[str]] = None, gate_code_root: Optional[Path] = None) -> dict[str, Any]:
    """The whole self-repair. Every step runs even if an earlier one failed; the report says each result. services=False
    leaves the gate service and the watchdog alone (the demos and tests run in a temporary home, never on the owner's services)."""
    steps = []
    actions = [("configs", lambda: restore_configs(home, python))]
    if services:
        actions += [("gate-service", lambda: check_gate_service(python, gate_serve_args, gate_code_root)), ("watchdog", lambda: check_watchdog(python, port))]
    actions.append(("strays", lambda: quarantine_strays(repo)))
    if git_hooks:
        actions.insert(0, ("git-hooks", lambda: git_hooks_step(repo)))
    for name, action in actions:
        try:
            steps.append(action())
        except Exception as exc:  # a broken part is reported; the session still starts
            steps.append(_step(name, "failed", f"{type(exc).__name__}: {str(exc)[:160]}"))
    repaired = [s for s in steps if s["status"] in ("repaired", "quarantined")]
    failed = [s for s in steps if s["status"] == "failed"]
    if failed:
        summary = "Cosmos needs attention: " + "; ".join(
            f"{s['step']} failed ({s['detail']})" if s.get("detail") else f"{s['step']} failed"
            for s in failed
        )
    elif repaired:
        summary = "Cosmos repaired its install: " + "; ".join(s["step"] + " " + s["status"] for s in repaired)
    else:
        summary = "Cosmos install healthy"
    return {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "repaired": len(repaired),
            "failed": len(failed), "steps": steps, "summary": summary}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos self-repair",
                                     description="Restore Cosmos's configs, hooks, services and stray files (F-014).")
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--repo", type=Path, default=Path(os.getcwd()))
    parser.add_argument("--session-start", action="store_true", help="the SessionStart hook: quiet unless something was repaired")
    parser.add_argument("--no-services", action="store_true", help="leave the gate service and the watchdog alone (demos, tests)")
    parser.add_argument("--no-git-config", action="store_true", help="leave git's core.hooksPath alone (demos, tests)")
    args = parser.parse_args(argv)
    from tools import cosmos_watchdog
    report = run(args.home, args.repo, sys.executable, cosmos_watchdog.default_port(), services=not args.no_services,
                 git_hooks=not args.no_git_config)
    if args.session_start and not report["repaired"] and not report["failed"]:
        return 0
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
