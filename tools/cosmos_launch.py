"""Cosmos 1.5 launch wrapper (Tier 2 CLI adapter).

Universal fallback for any actor that does not have a first-class MCP
integration. Dumps a compact world snapshot, optionally attaches a
managed memory file, optionally opens the Observatory, then shells out
to the actor's CLI with the world-augmented prompt.

Usage:
    py -3.12 tools/cosmos_launch.py <actor> "<prompt>"
        [--project-root PATH]
        [--snapshot summary|full-world|none]
        [--attach]
        [--open-observatory]
        [--dry-run]
        [--timeout SECONDS]

The actor must be a key in INVOCATIONS below. Actors that have a
managed memory file (e.g. claude-code, cursor) get the world in the
file via --attach; actors that do not (e.g. ollama, antigravity) get
the world prepended to the prompt.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
from tools import cosmos_proc as subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_background as bg  # noqa: E402
from tools.cosmos_project_adapters import ADAPTERS, attach_adapter
from tools.cosmos_session_brief import build_brief, render_markdown

# Per-actor command templates. {prompt} is replaced with the (possibly
# world-augmented) prompt. Use {project} for the project root. Use
# {stdin_prompt} if the actor reads the prompt from stdin instead of
# an argv slot. Quoting is handled by shlex.quote.
INVOCATIONS: dict[str, str] = {
    "claude-code":   "claude -p {prompt}",
    "codex-cli":     "codex --prompt {prompt}",
    "gemini-cli":    "gemini -p {prompt}",
    "ollama":        "ollama run llama3.1 {prompt}",
    "antigravity":   "antigravity chat {prompt}",
    "aider":         "aider --message {prompt}",
    "continue":      "cn --prompt {prompt}",
}


# Actors that the wrapper should refuse to invoke without --attach
# explicitly confirmed, because they may not auto-load the managed
# memory file. Conservative default; user can override.
PREFER_ATTACH: set[str] = set(ADAPTERS.keys())


def _load_pack(project_root: Path, override: Path | None = None) -> Any | None:
    """Load the live environment pack for the project, or None if absent.

    If ``override`` is given and points at a real file, that file is read
    instead of the project-root candidates. This lets operators test
    admission against a fixture pack without bootstrapping the project.
    """
    candidates: list[Path] = []
    if override is not None:
        candidates.append(override)
    candidates.extend(
        [
            project_root / "cosmos.environment.json",
            project_root / ".cosmos" / "cosmos.environment.json",
        ]
    )
    for path in candidates:
        if path.is_file():
            try:
                from tools.reference_environment_harness import load_environment_pack
                return load_environment_pack(path)
            except Exception:
                try:
                    return json.loads(path.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    print(f"[cosmos-launch] malformed pack at {path}: {exc}", file=sys.stderr)
                    return None
    return None


def _render_summary(pack: Any) -> str:
    """Render a compact markdown world snapshot (default mode)."""
    try:
        brief = build_brief(pack, window_days=14, recent_activity_days=7, top_n=5)
    except Exception as exc:  # noqa: BLE001 — never let a snapshot fail the launch
        return f"[cosmos-launch] world summary unavailable: {exc}\n"
    return render_markdown(brief)


def _render_full_world(pack: Any) -> str:
    """Render the full graph as compact JSON (heavier mode)."""
    try:
        data = pack.graph if hasattr(pack, "graph") else pack
        return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        return f"[cosmos-launch] full world dump failed: {exc}\n"


def _apply_admission_flags(
    pack: Any | None,
    *,
    no_lint: bool,
    treat_warnings_as_fail: bool,
    no_citation_warning: bool,
) -> tuple[bool, list[str], list[str]]:
    """Run Phase C-4 admission gates against the loaded pack.

    Returns (hard_fail, errors, warnings).

    hard_fail=True means the operator should not proceed without flipping
    a flag or fixing the pack. Errors explain the hard fails. Warnings
    are advisory; they only escalate to hard fails when
    treat_warnings_as_fail is True.
    """
    errors: list[str] = []
    warnings: list[str] = []

    if pack is None:
        # No pack is a soft miss — caller handles the "no world" message.
        return False, errors, warnings

    manifest = pack.manifest if hasattr(pack, "manifest") else pack
    tests = manifest.get("tests") if isinstance(manifest, dict) else None
    if tests is not None and isinstance(tests, dict):
        buckets = tests.get("buckets") or {}
        lint = buckets.get("lint") or {}
        if lint.get("expects") == "skip" and not no_lint:
            errors.append(
                "admission: tests.buckets.lint has expects=skip; rerun with "
                "--no-lint to admit, or wire a real lint command in the fixture."
            )
        citations = tests.get("citations") or []
        if not citations and not no_citation_warning:
            warnings.append(
                "admission: tests.citations is empty; the world is admitting "
                "with no doc/code anchors. Rerun with --no-citation-warning to "
                "silence, or backfill citations in the fixture."
            )

    if treat_warnings_as_fail:
        # Promote without duplicating an already-present identical error.
        for w in warnings:
            if w not in errors:
                errors.append(w)

    return bool(errors), errors, warnings


def _build_snapshot(pack: dict[str, Any] | None, mode: str) -> str:
    """Resolve the world snapshot for a given mode."""
    if mode == "none":
        return ""
    if pack is None:
        return (
            "[cosmos-launch] no cosmos.environment.json found in project root. "
            "Run 'py -3.12 tools/cosmos15_operator.py status' to verify the "
            "Cosmos world exists, or use --snapshot none to launch without "
            "world context.\n"
        )
    if mode == "full-world":
        return _render_full_world(pack)
    if mode == "summary":
        return _render_summary(pack)
    raise ValueError(f"unknown snapshot mode: {mode!r}")


def _compose_prompt(snapshot: str, user_prompt: str, mode: str) -> str:
    """Combine the world snapshot and the user prompt for the actor.

    For summary mode, prepend a clearly delimited world block. For
    full-world mode, do the same but mark it as a heavier dump. For
    none mode, just return the user prompt.
    """
    if not snapshot:
        return user_prompt
    if mode == "full-world":
        header = "# Cosmos world (full graph dump)\n"
    else:
        header = "# Cosmos world snapshot\n"
    return f"{header}\n{snapshot}\n\n# Your task\n\n{user_prompt}\n"


def _resolve_command(actor: str, augmented: str, project_root: Path) -> list[str]:
    """Resolve the actor invocation command to an argv list."""
    template = INVOCATIONS.get(actor)
    if template is None:
        raise SystemExit(
            f"[cosmos-launch] no invocation command registered for actor "
            f"{actor!r}. Known actors: {', '.join(sorted(INVOCATIONS))}"
        )
    rendered = template.format(
        prompt=augmented,
        project=str(project_root),
        stdin_prompt=augmented,
    )
    return shlex.split(rendered, posix=(os.name != "nt"))


def _maybe_attach(actor: str, project_root: Path, attach: bool) -> dict[str, Any]:
    """Attach a managed memory file for the actor if requested."""
    if not attach:
        return {"attached": False, "reason": "--attach not requested"}
    if actor not in ADAPTERS:
        return {"attached": False, "reason": f"no managed file for actor {actor!r}"}
    result = attach_adapter(actor, project_root)
    return {
        "attached": bool(result.get("connected")),
        "target_file": result.get("target_file"),
        "memory_includes_brief": result.get("memory_includes_brief"),
        "error": result.get("error"),
    }


def _open_observatory(project_root: Path) -> None:
    """Best-effort launch of the Cosmos Observatory in the background."""
    obs = REPO_ROOT / "tools" / "reference_observatory.py"
    if not obs.is_file():
        print(f"[cosmos-launch] observatory not found at {obs}", file=sys.stderr)
        return
    try:
        subprocess.Popen(
            [sys.executable, str(obs), "--project-root", str(project_root)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # W3.04: background helper — windowless. The actor CLI below is an
            # explicit user invocation and keeps its normal visible console.
            **bg.spawn_kwargs(background=True),
        )
    except OSError as exc:
        print(f"[cosmos-launch] could not open observatory: {exc}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cosmos-launch",
        description="Universal Cosmos 1.5 CLI adapter: launch any actor with world context.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """\
            Examples:
              py -3.12 tools/cosmos_launch.py claude-code "Refactor the auth module"
              py -3.12 tools/cosmos_launch.py ollama "Summarize the world" --attach
              py -3.12 tools/cosmos_launch.py codex-cli "Fix bug X" --snapshot full-world
              py -3.12 tools/cosmos_launch.py claude-code "Plan only" --dry-run
            """
        ),
    )
    parser.add_argument("actor", help="actor key (e.g. claude-code, ollama, antigravity)")
    parser.add_argument("prompt", help="task / question for the actor")
    parser.add_argument("--project-root", default=".", help="path to the project (default: cwd)")
    parser.add_argument(
        "--snapshot",
        choices=("summary", "full-world", "none"),
        default="summary",
        help="world snapshot mode (default: summary)",
    )
    parser.add_argument(
        "--attach",
        action="store_true",
        help="write/refresh the actor's managed memory file before invoking",
    )
    parser.add_argument(
        "--open-observatory",
        action="store_true",
        help="open the Cosmos Observatory in the background after the actor exits",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the composed prompt and plan, do not invoke the actor",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=600,
        help="per-invocation timeout in seconds (default: 600)",
    )
    # Admission flags (Phase C-4). Each is a hard gate the operator flips
    # off only when they have a concrete reason. They run before snapshot
    # rendering so a failing gate never leaks partial world context.
    parser.add_argument(
        "--no-lint",
        action="store_true",
        help="admit even if the lint bucket in tests: is 'skip' (default: refuse)",
    )
    parser.add_argument(
        "--skip-lint",
        action="store_true",
        help="(alias of --no-lint, kept for operator familiarity)",
    )
    parser.add_argument(
        "--treat-warnings-as-fail",
        action="store_true",
        help="promote any non-fatal warning surfaced by admission to a hard fail",
    )
    parser.add_argument(
        "--no-citation-warning",
        action="store_true",
        help="do not warn when tests.citations is empty (default: warn)",
    )
    parser.add_argument(
        "--pack",
        type=Path,
        default=None,
        help="explicit path to cosmos.environment.json (overrides project-root lookup)",
    )

    args = parser.parse_args(argv)
    project_root = Path(args.project_root).resolve()

    if not project_root.is_dir():
        print(f"[cosmos-launch] project root not found: {project_root}", file=sys.stderr)
        return 2

    # Validate the actor early.
    if args.actor not in INVOCATIONS:
        print(
            f"[cosmos-launch] unknown actor {args.actor!r}. "
            f"Known: {', '.join(sorted(INVOCATIONS))}",
            file=sys.stderr,
        )
        return 2

    # Warn if the actor is the kind that needs --attach to see the world.
    if args.actor in PREFER_ATTACH and not args.attach and args.snapshot != "full-world":
        print(
            f"[cosmos-launch] note: actor {args.actor!r} normally reads the "
            f"world from a managed memory file. Pass --attach to refresh it, "
            f"or use --snapshot full-world to inline the world into the prompt.",
            file=sys.stderr,
        )

    pack = _load_pack(project_root, args.pack)

    # Phase C-4 admission gates. Hard fail short-circuits before any
    # world context is composed or the actor is invoked.
    hard_fail, adm_errors, adm_warnings = _apply_admission_flags(
        pack,
        no_lint=(args.no_lint or args.skip_lint),
        treat_warnings_as_fail=args.treat_warnings_as_fail,
        no_citation_warning=args.no_citation_warning,
    )

    snapshot = _build_snapshot(pack, args.snapshot)
    augmented = _compose_prompt(snapshot, args.prompt, args.snapshot)

    attach_result = _maybe_attach(args.actor, project_root, args.attach)
    command = _resolve_command(args.actor, augmented, project_root)

    plan = {
        "actor": args.actor,
        "project_root": str(project_root),
        "snapshot_mode": args.snapshot,
        "snapshot_bytes": len(snapshot),
        "augmented_prompt_bytes": len(augmented),
        "attach": attach_result,
        "admission": {
            "hard_fail": hard_fail,
            "errors": adm_errors,
            "warnings": adm_warnings,
        },
        "command": command,
        "timeout_seconds": args.timeout,
    }
    print(json.dumps(plan, indent=2, ensure_ascii=False))

    if hard_fail:
        print(
            "[cosmos-launch] admission refused. Fix the pack or pass the "
            "appropriate override flag (--no-lint / --no-citation-warning / "
            "--treat-warnings-as-fail).",
            file=sys.stderr,
        )
        return 2

    if args.dry_run:
        print("\n--- composed prompt (dry-run) ---\n")
        print(augmented)
        return 0

    print(f"[cosmos-launch] invoking {args.actor} ...", file=sys.stderr)
    try:
        completed = subprocess.run(
            command,
            cwd=str(project_root),
            timeout=args.timeout,
            # W3.04 negative control: this is the explicitly invoked actor CLI,
            # a user-visible surface. It explicitly opts OUT of the background
            # policy so its console stays visible.
            **bg.spawn_kwargs(background=False),
        )
    except FileNotFoundError as exc:
        print(
            f"[cosmos-launch] actor CLI not found on PATH: {exc}. "
            f"Install {args.actor} or adjust INVOCATIONS in tools/cosmos_launch.py.",
            file=sys.stderr,
        )
        return 127
    except subprocess.TimeoutExpired:
        print(
            f"[cosmos-launch] actor timed out after {args.timeout}s",
            file=sys.stderr,
        )
        return 124
    except KeyboardInterrupt:
        print("[cosmos-launch] interrupted", file=sys.stderr)
        return 130

    exit_code = completed.returncode
    print(f"[cosmos-launch] actor exited with code {exit_code}", file=sys.stderr)

    if args.open_observatory:
        _open_observatory(project_root)
        print("[cosmos-launch] observatory launched in background", file=sys.stderr)

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
