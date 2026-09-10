"""Cosmos unified CLI — one-command onboarding (P6.01).

Provides the canonical 1.6 entry point:

    cosmos init <path>     bootstrap a World around an existing Git repo
    cosmos open <path>     launch Cosmos Studio (or Observatory) for the World
    cosmos status <path>   show World health and activation state
    cosmos validate <path> validate the environment pack
    cosmos doctor <path>   self-check hooks, gates, and .cosmos/ contents
    cosmos delta <path>    show the Cosmos Delta value-attribution report
    cosmos report <path>   alias of `cosmos delta --json`

The 1.5 operator (`tools/cosmos15_operator.py`) remains the canonical
operator and is NOT replaced. This module is the additive 1.6 product
surface that wraps the 1.5 primitives into a single developer-facing
flow, defaulting to Cosmos Studio as the primary UI.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from tools.cosmos15_operator import (
    MANIFEST_NAME,
    DEFAULT_OBSERVATORY_PORT,
    _install_githooks,
    _project_root,
    bootstrap_developer_project,
    live_read_inspection,
    status as operator_status,
    validate_pack,
)
from tools.cosmos_delta import (
    build_delta_report,
    load_effect_log,
    load_graph_knowledge,
    render_delta_report,
)
from tools.cosmos_doctor import run_doctor

DEFAULT_STUDIO_PORT = 8766
_COSMOS_REPO_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def cmd_init(project_root: Path | str, *, studio_port: int = DEFAULT_STUDIO_PORT) -> int:
    """One-command onboarding: bootstrap + githooks + live-read + print URL.

    Idempotent: if ``cosmos.environment.json`` already exists, bootstrap is
    skipped and only githooks + live-read are refreshed.

    Returns 0 on success, non-zero on user-facing failure.
    """
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    cosmos_dir = root / ".cosmos"
    db_path = cosmos_dir / "runtime.sqlite3"

    print(f"[init] Cosmos 1.6 onboarding for {root.name}")
    print(f"[init] project root: {root}")

    # 1) Bootstrap (idempotent: skip if manifest AND graph already exist).
    graph_path = cosmos_dir / "graph.json"
    if manifest_path.exists() and graph_path.exists():
        print(f"[init] {MANIFEST_NAME} already present — bootstrap skipped")
    else:
        print(f"[init] creating {MANIFEST_NAME} and world graph …")
        result = bootstrap_developer_project(root)
        print(f"[init] environment_id: {result['environment_id']}")
        print(f"[init] first_read_path: {result['first_read_path']}")

    # 2) Install the cosmos-managed githooks.
    print("[init] writing .githooks/{post-commit,post-checkout,post-merge} …")
    written = _install_githooks(root / ".githooks")
    for hook_path in written:
        print(f"  -> {hook_path}")

    # 3) live-read into the runtime DB (activation step).
    print(f"[init] live-read -> {db_path} …")
    live_read_inspection(manifest_path, database_path=db_path)

    studio_url = f"http://127.0.0.1:{studio_port}/"
    observatory_url = f"http://127.0.0.1:{DEFAULT_OBSERVATORY_PORT}/"

    print()
    print(f"[OK] Cosmos is active for {root.name}")
    print(f"     Studio:      {studio_url}  (cosmos open {root})")
    print(f"     Observatory:  {observatory_url}  (cosmos open {root} --observatory)")
    print()
    return 0


def cmd_open(
    project_root: Path | str,
    *,
    observatory: bool = False,
    port: int | None = None,
    browser_only: bool = False,
    headless: bool = False,
) -> int:
    """Launch Cosmos Studio (default) or the Observatory for a World.

    If the World is not yet bootstrapped, runs ``init`` first (idempotent).
    """
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME

    # Idempotent bootstrap if the World doesn't exist yet.
    if not manifest_path.exists():
        print(f"[open] no {MANIFEST_NAME} found — running init first …")
        rc = cmd_init(root)
        if rc != 0:
            return rc

    if observatory:
        return _launch_observatory(root, port or DEFAULT_OBSERVATORY_PORT)
    return _launch_studio(root, port or DEFAULT_STUDIO_PORT, browser_only, headless)


def _launch_studio(root: Path, port: int, browser_only: bool, headless: bool = False) -> int:
    """Start the Cosmos Studio server (tools/cosmos_studio_app.py)."""
    argv = [
        sys.executable, "-m", "tools.cosmos_studio_app",
        "--port", str(port),
    ]
    if browser_only:
        argv.append("--browser-only")
    elif headless:
        argv.append("--headless")
    # No flag = native webview desktop shell (default)
    print(f"[open] launching Cosmos Studio on http://127.0.0.1:{port}/")
    print(f"[open] project: {root.name}")
    
    # Enhanced debugging for launch issues
    import logging
    logging.basicConfig(filename='.cosmos/studio_debug.log', level=logging.DEBUG)
    logging.debug(f"Attempting to launch Studio with args: {argv}")
    
    try:
        proc = subprocess.run(argv, cwd=str(_COSMOS_REPO_ROOT), capture_output=True, text=True, timeout=30)
        logging.debug(f"Studio process completed with return code: {proc.returncode}")
        if proc.stdout:
            logging.debug(f"Studio stdout: {proc.stdout}")
        if proc.stderr:
            logging.debug(f"Studio stderr: {proc.stderr}")
        return proc.returncode
    except subprocess.TimeoutExpired:
        logging.error("Studio launch timed out after 30 seconds")
        print("[open] ERROR: Studio launch timed out after 30 seconds")
        return 1
    except KeyboardInterrupt:
        logging.debug("Studio launch interrupted by user")
        return 0
    except FileNotFoundError:
        logging.error(f"Python executable not found: {sys.executable}")
        print(f"[open] ERROR: {sys.executable} not found on PATH")
        return 1
    except Exception as e:
        logging.error(f"Unexpected error launching Studio: {str(e)}")
        print(f"[open] ERROR: Unexpected error launching Studio: {str(e)}")
        return 1


def _launch_observatory(root: Path, port: int) -> int:
    """Start the reference Observatory server (tools/reference_observatory.py)."""
    db_path = root / ".cosmos" / "runtime.sqlite3"
    argv = [
        sys.executable, "-m", "tools.reference_observatory",
        "--port", str(port),
    ]
    if db_path.is_file():
        argv.extend(["--runtime-db", str(db_path)])
    print(f"[open] launching Observatory on http://127.0.0.1:{port}/")
    print(f"[open] project: {root.name}")
    try:
        proc = subprocess.run(argv, cwd=str(_COSMOS_REPO_ROOT))
        return proc.returncode
    except KeyboardInterrupt:
        return 0
    except FileNotFoundError:
        print(f"[open] ERROR: {sys.executable} not found on PATH")
        return 1


def cmd_status(project_root: Path | str) -> int:
    """Show World health and activation state for a project."""
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    cosmos_dir = root / ".cosmos"
    db_path = cosmos_dir / "runtime.sqlite3"

    info: dict[str, Any] = {
        "product": "Cosmos Platform (Developer Preview)",
        "project_root": str(root),
        "project_name": root.name,
        "tripartite_attribution": {
            "environment": "Cosmos Platform (Developer Preview)",
            "harness": "cli / cross-tool",
            "model": "BYOM / active gateway",
            "principle": "Environment (Cosmos) != Harness (Shell) != Model (Cognitive Runtime)",
        },
    }

    # World state.
    info["world_initialized"] = manifest_path.is_file()
    if info["world_initialized"]:
        pack = validate_pack(manifest_path)
        info["environment_id"] = pack["environment_id"]
        info["environment_kind"] = pack["environment_kind"]
        info["node_count"] = pack["node_count"]
        info["edge_count"] = pack["edge_count"]
        info["case_ids"] = pack["case_ids"]
        info["resource_count"] = pack["resource_count"]
        info["pack_valid"] = pack["valid"]
    else:
        info["hint"] = f"Run `cosmos init {root}` to create a World."

    # Activation state.
    info["runtime_db_exists"] = db_path.is_file()
    hook_status_path = cosmos_dir / "hook-status.json"
    if hook_status_path.is_file():
        try:
            info["hook_status"] = json.loads(
                hook_status_path.read_text(encoding="utf-8")
            )
        except json.JSONDecodeError:
            info["hook_status"] = {"status": "malformed"}
    else:
        info["hook_status"] = {"status": "none"}

    # Frozen core drift (global, not project-specific).
    baseline = operator_status()
    info["frozen_core_intact"] = baseline["frozen_core_intact"]

    print(json.dumps(info, indent=2, sort_keys=True))
    if not info["world_initialized"]:
        return 1
    if not info.get("pack_valid", False):
        return 1
    return 0


def cmd_validate(project_root: Path | str) -> int:
    """Validate the Cosmos environment pack for a project."""
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        print(json.dumps({
            "valid": False,
            "error": f"no {MANIFEST_NAME} found at {root}",
            "hint": f"Run `cosmos init {root}` first.",
        }, indent=2, sort_keys=True))
        return 1
    result = validate_pack(manifest_path)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["valid"] else 1


def cmd_doctor(
    project_root: Path | str,
    *,
    quick: bool = False,
    no_gates: bool = False,
    hook_stale_secs: int = 3600,
) -> int:
    """Self-check: hooks, .cosmos/ contents, and constitutional gates."""
    root = _project_root(project_root)
    result = run_doctor(
        root,
        hook_stale_secs=hook_stale_secs,
        quick=quick,
        no_gates=no_gates,
    )
    print(result["verdict_line"])
    print()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["all_passed"] else 1


def cmd_delta(
    project_root: Path | str,
    *,
    as_json: bool = False,
    effect_log: Path | None = None,
    graph: Path | None = None,
    filters: dict | None = None,
) -> int:
    """Cosmos Delta — read-only value attribution over durable records (PV-C2).

    Answers: what did Cosmos do that the underlying AI did not?  Reads the
    Studio durable effect log and World graph knowledge records; writes
    nothing (spec/delta/COSMOS-DELTA-CONTRACT.md, CD-002). Output is
    decision support only (CD-004).
    """
    root = _project_root(project_root)
    env_log = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
    log_path = Path(effect_log or env_log
                    or (root / ".cosmos" / "studio" / "effect-log.jsonl"))
    graph_path = Path(graph) if graph else root / ".cosmos" / "graph.json"
    try:
        report = build_delta_report(
            effect_log=load_effect_log(log_path),
            knowledge=load_graph_knowledge(graph_path),
            subject={"project_root": str(root), "project_name": root.name},
            filters=filters,
        )
    except ValueError as error:
        print(f"Invalid Delta input: {error}", file=sys.stderr)
        return 2
    print(render_delta_report(report, as_json=as_json))
    return 0


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """Build the argparse parser for the unified `cosmos` CLI."""
    parser = argparse.ArgumentParser(
        prog="cosmos",
        description="Cosmos 1.6 unified CLI — one-command onboarding (P6.01).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # init
    init = sub.add_parser("init", help="bootstrap a World around an existing Git repo")
    init.add_argument("project_root", type=Path, help="path to the project to attach")
    init.add_argument("--studio-port", type=int, default=DEFAULT_STUDIO_PORT)

    # open
    open_ = sub.add_parser("open", help="launch Cosmos Studio (or Observatory) for a World")
    open_.add_argument("project_root", type=Path, help="path to the project")
    open_.add_argument("--observatory", action="store_true", help="launch the Observatory instead of Studio")
    open_.add_argument("--port", type=int, default=None, help="override the default port")
    open_.add_argument("--browser-only", action="store_true", help="open in browser instead of native window (Studio)")
    open_.add_argument("--headless", action="store_true", help="run server only, no UI (Studio)")

    # status
    status_ = sub.add_parser("status", help="show World health and activation state")
    status_.add_argument("project_root", type=Path, help="path to the project")

    # validate
    validate = sub.add_parser("validate", help="validate the Cosmos environment pack")
    validate.add_argument("project_root", type=Path, help="path to the project")

    # doctor
    doctor = sub.add_parser("doctor", help="self-check hooks, gates, and .cosmos/ contents")
    doctor.add_argument("project_root", nargs="?", type=Path, default=Path("."), help="path to the project")
    doctor.add_argument("--quick", action="store_true", help="skip pnpm test for fast checks")
    doctor.add_argument("--no-gates", action="store_true", help="skip constitutional gates")
    doctor.add_argument("--hook-stale-secs", type=int, default=3600)

    # delta (PV-C2)
    delta = sub.add_parser("delta", help="Cosmos Delta — value attribution over durable records")
    delta.add_argument("project_root", nargs="?", type=Path, default=Path("."), help="path to the project")
    delta.add_argument("--json", dest="as_json", action="store_true", help="emit the full cosmos.delta-report/1 payload")
    delta.add_argument("--effect-log", type=Path, default=None, help="override the durable effect-log path")
    delta.add_argument("--graph", type=Path, default=None, help="override the World graph path")

    # report (alias of delta, JSON-first)
    report_ = sub.add_parser("report", help="alias of `cosmos delta --json`")
    report_.add_argument("project_root", nargs="?", type=Path, default=Path("."), help="path to the project")
    report_.add_argument("--effect-log", type=Path, default=None, help="override the durable effect-log path")
    report_.add_argument("--graph", type=Path, default=None, help="override the World graph path")
    for report_parser in (delta, report_):
        for name in ("task-ref", "project-ref", "world-ref", "session-id", "model", "actor", "action"):
            report_parser.add_argument(f"--{name}", default=None, help=f"filter events by explicit {name}; missing identity does not match")
        report_parser.add_argument("--since", default=None, help="UTC/offset ISO timestamp or inclusive UTC date")
        report_parser.add_argument("--until", default=None, help="UTC/offset ISO timestamp or inclusive UTC date")
        report_parser.add_argument("--q", default=None, help="case-insensitive event text filter")

    # pilot (T6.3)
    pilot = sub.add_parser("pilot", help="external pilot program telemetry & evidence (T6.3)")
    pilot.add_argument("pilot_args", nargs=argparse.REMAINDER, help="pilot subcommands (init, status, record-incident, export)")

    # hygiene (HYG-003)
    hygiene = sub.add_parser("hygiene", help="continuous certification & hygiene verification runner")
    hygiene.add_argument("hygiene_args", nargs=argparse.REMAINDER, help="hygiene options (--deep, --json)")

    # qualify (QUAL-005)
    qualify = sub.add_parser("qualify", help="run internal qualification suite across all tracks (QUAL-001..QUAL-005)")
    qualify.add_argument("qualify_args", nargs=argparse.REMAINDER, help="qualify options (--track, --fast, --json)")

    # bug & feedback (developer defect reporting with explicit consent)
    bug = sub.add_parser("bug", help="report a bug or defect with scrubbed diagnostic context")
    bug.add_argument("bug_args", nargs=argparse.REMAINDER, help="bug reporting options (--description, --category, --severity, --consent)")

    feedback = sub.add_parser("feedback", help="submit feedback, bug report, or feature request")
    feedback.add_argument("feedback_args", nargs=argparse.REMAINDER, help="feedback options (--description, --category, --severity, --consent)")

    # telemetry (RP-04)
    telemetry = sub.add_parser("telemetry", help="inspect or manage privacy-preserving telemetry consent (RP-04)")
    telemetry.add_argument("telemetry_args", nargs=argparse.REMAINDER, help="telemetry options (status, enable, disable, --consent, --json)")

    return parser


def main() -> int:
    """CLI entry point — dispatches to the appropriate subcommand."""
    parser = build_parser()
    args, extra = parser.parse_known_args()
    if extra and args.command not in ("pilot", "hygiene", "qualify", "bug", "feedback", "telemetry"):
        # For non-forwarding subcommands, fail on unknown arguments as normal
        parser.error(f"unrecognized arguments: {' '.join(extra)}")

    delta_filters = ({key: getattr(args, key) for key in (
        "task_ref", "project_ref", "world_ref", "session_id", "model",
        "actor", "action", "since", "until", "q") if getattr(args, key, None)}
        if args.command in ("delta", "report") else None)

    if args.command == "init":
        return cmd_init(args.project_root, studio_port=args.studio_port)
    elif args.command == "open":
        return cmd_open(
            args.project_root,
            observatory=args.observatory,
            port=args.port,
            browser_only=args.browser_only,
        )
    elif args.command == "status":
        return cmd_status(args.project_root)
    elif args.command == "validate":
        return cmd_validate(args.project_root)
    elif args.command == "doctor":
        return cmd_doctor(
            args.project_root,
            quick=args.quick,
            no_gates=args.no_gates,
            hook_stale_secs=args.hook_stale_secs,
        )
    elif args.command == "delta":
        return cmd_delta(
            args.project_root,
            as_json=args.as_json,
            effect_log=args.effect_log,
            graph=args.graph,
            filters=delta_filters,
        )
    elif args.command == "report":
        return cmd_delta(
            args.project_root,
            as_json=True,
            effect_log=args.effect_log,
            graph=args.graph,
            filters=delta_filters,
        )
    def _get_sub_argv(cmd_name: str, fallback: list[str] | None) -> list[str]:
        if cmd_name in sys.argv:
            idx = sys.argv.index(cmd_name)
            return sys.argv[idx + 1:]
        return fallback or []

    if args.command == "pilot":
        from tools.cosmos_pilot import run_pilot_cli
        return run_pilot_cli(_get_sub_argv("pilot", args.pilot_args))
    elif args.command == "hygiene":
        from tools.cosmos_hygiene import run_hygiene_cli
        return run_hygiene_cli(_get_sub_argv("hygiene", args.hygiene_args))
    elif args.command == "qualify":
        from tools.cosmos_qualification import run_qualify_cli
        return run_qualify_cli(_get_sub_argv("qualify", args.qualify_args))
    elif args.command == "bug":
        from tools.cosmos_feedback import main as feedback_main
        return feedback_main(_get_sub_argv("bug", args.bug_args))
    elif args.command == "feedback":
        from tools.cosmos_feedback import main as feedback_main
        return feedback_main(_get_sub_argv("feedback", args.feedback_args))
    elif args.command == "telemetry":
        from tools.cosmos_telemetry import main as telemetry_main
        return telemetry_main(_get_sub_argv("telemetry", args.telemetry_args))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
