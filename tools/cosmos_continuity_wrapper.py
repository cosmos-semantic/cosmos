#!/usr/bin/env python3
"""Cosmos continuity hook wrapper (UserPromptSubmit, unblockable).

Claude Code runs the ``UserPromptSubmit`` hook on every prompt submission. If the
hook exits non-zero or times out at the runner level, Claude Code blocks the user
from submitting their message.

This wrapper executes the target continuity hook command as a subprocess,
enforces an internal timeout strictly below Claude Code's hook timeout, captures
all errors, and GUARANTEES an exit code of 0 so the owner is never blocked:

* Missing command / missing script: exits 0 with a one-line note;
* Older Cosmos copy lacking the continuity command: exits 0 with a one-line note;
* Script crash (ImportError, SyntaxError, exception): exits 0 with a one-line note;
* Timeout (hung command): kills child, exits 0 with a one-line note;
* Normal execution: passes through hookSpecificOutput JSON and exits 0.

On any failure, the output is formatted as:
{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "<one-line note>"}}
with strictly no newlines in additionalContext.

CLI::

    python tools/cosmos_continuity_wrapper.py [--timeout <sec>] <command...>
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
from typing import Any, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import cosmos_proc as subprocess  # noqa: E402

DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_STDIN_TIMEOUT_SECONDS = 0.5
HOOK_EVENT_NAME = "UserPromptSubmit"


def emit_failure(reason: str) -> None:
    """Emit a single-line failure note formatted for UserPromptSubmit."""
    clean = " ".join(str(reason).split()).strip()
    note = f"Cosmos continuity unavailable: {clean}" if clean else "Cosmos continuity unavailable"
    payload = {
        "hookSpecificOutput": {
            "hookEventName": HOOK_EVENT_NAME,
            "additionalContext": note,
        }
    }
    sys.stdout.write(json.dumps(payload) + "\n")
    try:
        sys.stdout.flush()
    except Exception:
        pass


def emit_success(stdout_text: str) -> None:
    """Emit successful hook output, ensuring it adheres to hookSpecificOutput."""
    text = stdout_text.strip()
    if text:
        try:
            data = json.loads(text)
            if isinstance(data, dict) and "hookSpecificOutput" in data:
                sys.stdout.write(stdout_text)
                if not stdout_text.endswith("\n"):
                    sys.stdout.write("\n")
                try:
                    sys.stdout.flush()
                except Exception:
                    pass
                return
        except Exception:
            pass
        # If exit was 0 but stdout is not hookSpecificOutput JSON, wrap first line
        first_line = " ".join(text.splitlines()[0].split()).strip()[:200]
        payload = {
            "hookSpecificOutput": {
                "hookEventName": HOOK_EVENT_NAME,
                "additionalContext": f"Cosmos continuity: {first_line}",
            }
        }
        sys.stdout.write(json.dumps(payload) + "\n")
        try:
            sys.stdout.flush()
        except Exception:
            pass
    else:
        # Empty stdout on exit 0 is permitted by Claude Code
        pass


def parse_args(argv: Sequence[str]) -> tuple[float, list[str]]:
    """Parse wrapper options and extract the target command."""
    args = list(argv)
    timeout = DEFAULT_TIMEOUT_SECONDS
    i = 0
    while i < len(args):
        if args[i] == "--timeout" and i + 1 < len(args):
            try:
                timeout = float(args[i + 1])
            except ValueError:
                pass
            i += 2
        elif args[i] == "--":
            i += 1
            break
        else:
            break
    cmd = args[i:]
    return timeout, cmd


def read_stdin_bounded(timeout: float = DEFAULT_STDIN_TIMEOUT_SECONDS) -> str:
    """Read stdin without blocking indefinitely if stdin was left open."""
    if sys.stdin is None or sys.stdin.isatty():
        return ""
    result = [""]

    def _reader() -> None:
        try:
            result[0] = sys.stdin.read()
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    t.join(timeout)
    return result[0]


def run_hook(cmd: list[str], timeout: float, stdin_data: str) -> int:
    """Run target command as a subprocess. Never raises; always returns 0."""
    if not cmd:
        emit_failure("no command specified")
        return 0

    target = list(cmd)
    first = target[0]
    if first.endswith(".py") and Path(first).is_file():
        target = [sys.executable] + target

    try:
        proc = subprocess.run(
            target,
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        emit_failure(f"command timed out after {timeout:.1f}s")
        return 0
    except FileNotFoundError as exc:
        emit_failure(f"command not found: {exc}")
        return 0
    except OSError as exc:
        emit_failure(f"execution failed ({type(exc).__name__}: {exc})")
        return 0
    except Exception as exc:
        emit_failure(f"wrapper error ({type(exc).__name__}: {exc})")
        return 0

    if proc.returncode != 0:
        emit_failure(f"command exited with code {proc.returncode}")
        return 0

    emit_success(proc.stdout)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Wrapper entry point. Always returns 0 under all conditions."""
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        timeout, cmd = parse_args(args)
        stdin_data = read_stdin_bounded() if cmd else ""
        run_hook(cmd, timeout, stdin_data)
    except BaseException as exc:
        try:
            emit_failure(f"wrapper failure ({type(exc).__name__}: {exc})")
        except BaseException:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
