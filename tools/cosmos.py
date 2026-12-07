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
import socket
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The import path is enabled BEFORE the import it enables: the CI workflow and the hooks start this file by its path
# (python tools/cosmos.py health --gate), and then the tools folder, not the repository root, is on sys.path.
from tools import cosmos_proc as subprocess  # noqa: E402

from tools.cosmos15_operator import (
    MANIFEST_NAME,
    DEFAULT_OBSERVATORY_PORT,
    _project_root,
    bootstrap_developer_project,
    status as operator_status,
    validate_pack,
)
from tools.cosmos_claude_door import connect_claude_code, shadow_warning, user_scope_cosmos_server
from tools.cosmos_githooks import cosmos_hooks_installed, retire_cosmos_hooks
from tools.cosmos_harness_doors import connect_harnesses
from tools.cosmos_delta import (
    build_delta_report,
    load_effect_log,
    load_graph_knowledge,
    render_delta_report,
)
from tools.cosmos_doctor import run_doctor
from tools import cosmos_receipts
from tools import cosmos_policy

DEFAULT_STUDIO_PORT = 8766
# When --port is not supplied, walk this many loopback ports from the default
# before giving up. Ten concurrent Worlds fit comfortably; a stale process on
# 8766 never blocks opening a second repository.
STUDIO_PORT_SCAN_LIMIT = 50
_COSMOS_REPO_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def git_hooks_state(project_root: Path | str) -> dict[str, Any]:
    """What is installed for git hooks in this project, read at call time.

    Cosmos installs no git hooks (binding does not need them). This reports any cosmos-managed
    hook files left by earlier versions, and the project's local core.hooksPath, so nothing is
    reported as "ok" from a stale status file.
    """
    root = Path(project_root)
    installed = cosmos_hooks_installed(root)
    completed = subprocess.run(
        ["git", "-C", str(root), "config", "--show-origin", "--get", "core.hooksPath"],
        capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
    )
    value: str | None = None
    origin: str | None = None
    if completed.returncode == 0 and completed.stdout.strip():
        origin, _, value = completed.stdout.strip().partition("	")
    if installed:
        message = (
            f"git hooks: {len(installed)} cosmos-managed hook(s) from an earlier version are present "
            f"({', '.join(installed)}); cosmos init removes them. Commits may be blocked by them until then."
        )
    else:
        message = "git hooks: none installed by Cosmos (binding does not need them)"
    return {"cosmos_hooks_installed": installed, "core_hooksPath": value, "origin": origin, "message": message}


def _init_retrieval_index(root: Path) -> str:
    """Build the retrieval index with the lexical embedder. Never fatal: a failure is reported with
    the command that fixes it. A dense (ONNX) index already present is kept, because rebuilding it
    lexically would discard its vectors."""
    from tools.cosmos_retrieval import build_index, status

    try:
        current = status(root)
        if current.get("exists") and (current.get("embedder") or {}).get("kind") == "dense":
            return ("retrieval index kept (dense ONNX, already built); "
                    "refresh it with: python -m tools.cosmos retrieval build --embedder onnx --root <project>")
        report = build_index(root, embedder_preference="lexical")
    except Exception as exc:  # noqa: BLE001 - reported; init continues
        return (f"retrieval index not built ({type(exc).__name__}: {exc}); "
                f"fix: python -m tools.cosmos retrieval build --root {root}")
    return (f"retrieval index ready (lexical) in {report['duration_seconds']}s: "
            f"{report['indexed_files']} file(s), {report['chunks']} chunk(s)")


def cmd_init(project_root: Path | str, *, pin: bool = False, merge_policy: str | None = None) -> int:
    """One-command onboarding: bootstrap, retire old hooks, index, harness connections, Claude Code.

    Idempotent: if ``cosmos.environment.json`` already exists, bootstrap is skipped and the rest is
    refreshed. The scripted 1.5 live-read is not part of init (``cosmos15_operator live-read`` runs it).
    Optional steps (index, Codex CLI / OpenCode) are reported in one line and never fail init.

    ``merge_policy`` (X-162) writes the repository's merge protocol. When omitted, an existing
    ``.cosmos/policy.json`` is preserved and a repository without one starts at ``manual`` so a plain
    ``cosmos init`` never locks down an external project unexpectedly.

    Returns 0 on success, non-zero on user-facing failure.
    """
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    cosmos_dir = root / ".cosmos"

    print(f"[init] Cosmos 1.6 onboarding for {root.name}")
    print(f"[init] project root: {root}")

    # 0) Per-repository merge policy (X-162). This is deliberately decoupled from Cosmos's own
    #    2-PR docs/backlog.json bookkeeping: every repository gets the same one-file policy.
    policy_path = root / cosmos_policy.POLICY_RELATIVE
    if merge_policy is not None:
        active_policy = cosmos_policy.write_repo_policy(root, merge_policy)
        print(f"[init] merge policy set: {active_policy['merge_policy']} ({policy_path})")
    elif policy_path.is_file():
        active_policy = cosmos_policy.read_repo_policy(root)
        print(f"[init] merge policy preserved: {active_policy['merge_policy']} ({policy_path})")
    else:
        active_policy = cosmos_policy.write_repo_policy(root, cosmos_policy.DEFAULT_MERGE_POLICY)
        print(f"[init] merge policy defaulted: {active_policy['merge_policy']} ({policy_path})")

    # 1) Bootstrap (idempotent: skip if manifest AND graph already exist).
    graph_path = cosmos_dir / "graph.json"
    if manifest_path.exists() and graph_path.exists():
        print(f"[init] {MANIFEST_NAME} already present — bootstrap skipped")
    else:
        print(f"[init] creating {MANIFEST_NAME} and world graph …")
        result = bootstrap_developer_project(root)
        print(f"[init] environment_id: {result['environment_id']}")
        print(f"[init] first_read_path: {result['first_read_path']}")

    # The world's own files stay out of git (cosmos-memory.jsonl is deliberately not excluded).
    from tools import cosmos_attach
    cosmos_attach._exclude(root)

    # 2) Retire git hooks from earlier Cosmos versions. Cosmos installs none now. Files the project
    #    commits are deleted in the working tree only; the owner commits the deletion.
    retired = retire_cosmos_hooks(root)
    if retired["removed"]:
        print(f"[init] removed cosmos-managed hooks from an earlier version: {', '.join(retired['removed'])}")
    if retired["deleted_committed"]:
        print(f"[init] these deleted hooks were committed by this project: {', '.join(retired['deleted_committed'])}. "
              "The deletion is in your working tree only; commit it when you are ready (cosmos does not commit for you).")
    if retired["hooks_path_unset"]:
        print("[init] unset core.hooksPath (Cosmos had set it to .githooks; no Cosmos hooks remain)")
    if retired["kept_user_files"]:
        print(f"[init] left your files in .githooks alone: {', '.join(retired['kept_user_files'])}")
    hooks = git_hooks_state(root)
    print(f"[init] {hooks['message']}")

    # 3) The retrieval index (content matching). Optional: a failure is one line and init continues.
    print("[init] building the retrieval index (lexical, fast) …")
    print(f"[init] {_init_retrieval_index(root)}")

    # 4) Per-project tool configs are written only with --pin. The global registration (`cosmos setup`) serves
    #    every project through the client's roots, so a plain init writes nothing into the tools' folders.
    if not pin:
        print("[init] per-project tool configs not written (zero-step attach: `cosmos setup` once serves every "
              "project; use `cosmos init --pin` for pinned configs)")
    else:
        try:
            harnesses = connect_harnesses(root)
        except Exception as exc:  # noqa: BLE001 - optional step: one line, init continues
            print(f"[init] Codex CLI and OpenCode connections skipped ({type(exc).__name__}: {exc})")
        else:
            for harness in harnesses:
                where = f" ({harness['path']})" if harness["path"] else ""
                print(f"[init] {harness['harness']}: {harness['status']}{where}: {harness['detail']}")
        print("[init] connecting Claude Code (CLAUDE.local.md, .cosmos/CURRENT.md, navigator, .mcp.json) …")
        try:
            connected = connect_claude_code(root)
        except (ValueError, FileNotFoundError) as exc:
            print(f"[error] could not connect Claude Code: {exc}", file=sys.stderr)
            return 1
        print(f"  -> {connected['claude_memory']}")
        print(f"  -> {connected['current_world']}")
        print(f"  -> {connected['navigator']}")
        print(f"  -> {connected['project_mcp_config']}")
        if connected["user_scope_cosmos_server_shadows_project"]:
            print(f"[warn] {shadow_warning()}")

    print()
    print(f"[OK] Cosmos is active for {root.name}")
    print("     Next: open the project in your coding tool. The Guard and Watchdog hooks are registered.")
    print()
    return 0


def cmd_setup(*, print_only: bool = False, remove: bool = False, home: Path | None = None,
              with_push: bool = False) -> int:
    """Register (or remove) the one global Cosmos MCP server in each installed tool's user config, and the progress
    watchdog (installed by default). The context push is opt-in (--with-push)."""
    from tools import cosmos_setup
    resolved = cosmos_setup.user_home(home)
    if print_only:
        print(json.dumps(cosmos_setup.printable(resolved, sys.executable, with_push), indent=2))
        return 0
    report = cosmos_setup.apply(resolved, sys.executable, remove=remove, with_push=with_push)
    if home is None and not remove:  # the owner's machine only: a core.hooksPath that disables the guard is unset (F-020)
        from tools import cosmos_git_hooks
        print("[setup] git hooks: " + cosmos_git_hooks.ensure(None)["detail"], file=sys.stderr)
    parts = cosmos_setup.parts_status(resolved)
    print(json.dumps({"home": str(resolved), "tools": report, "parts": parts}, indent=2))
    print("[setup] " + parts["watchdog"]["summary"], file=sys.stderr)
    print("[setup] " + parts["push"]["summary"], file=sys.stderr)
    if home is None:  # the owner's own home only: a --home (a demo, a test) never installs the service on this machine
        from tools import cosmos_gate_service
        gate_report = cosmos_gate_service.install(sys.executable, remove=remove)
        print("[setup] merge gate service: " + gate_report["status"] + ", " + gate_report["service"]
              + (f" (pid {gate_report['pid']})" if gate_report.get("pid") else "") + " - " + gate_report.get("path", ""),
              file=sys.stderr)
    else:
        print("[setup] merge gate service: not touched (a custom --home never installs it on this machine)",
              file=sys.stderr)
    if any(item["status"] == "refused" for item in report.values()):
        print("[setup] some configs were not changed (see detail above); fix them by hand, then run setup again",
              file=sys.stderr)
        return 1
    return 0


STUDIO_RECORD_NAME = "studio.json"
STUDIO_READY_TIMEOUT = 10.0
# A killed POSIX Studio can leave a closed listener that still refuses the bind for a few milliseconds (X-166).
# The probe retries the bind this long; a live listener never frees the port and is reported busy at the deadline.
STUDIO_PORT_RELEASE_GRACE = 0.5
STUDIO_PORT_RELEASE_POLL = 0.02
# A launched Studio outlives this command by design. Keeping the Popen handles
# here stops their finalizers from reporting a healthy background server as a
# leaked child when this short-lived process exits.
_STUDIO_DAEMONS: list[Any] = []


def _studio_record_path(root: Path) -> Path:
    return root / ".cosmos" / STUDIO_RECORD_NAME


def _read_studio_record(root: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(_studio_record_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _studio_url(port: int) -> str:
    return f"http://127.0.0.1:{port}/"


def _bind_studio_port(port: int) -> bool:
    """One exclusive bind attempt on loopback: True only when this process gets it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            # POSIX keeps a killed Studio's accepted connections in TIME_WAIT; the server binds with
            # allow_reuse_address, so the probe must use the same rule or a legitimate restart looks busy.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", int(port)))
        except OSError:
            return False
    return True


def _port_release_grace() -> float:
    """Seconds to wait for a just-released port; zero on Windows, where a closed socket frees at once."""
    return 0.0 if os.name == "nt" else STUDIO_PORT_RELEASE_GRACE


def _port_is_free(port: int) -> bool:
    """True only when this process can take an exclusive bind on loopback.

    Windows uses SO_EXCLUSIVEADDRUSE so a check never succeeds against a
    socket that is already listening. POSIX binds with SO_REUSEADDR because
    the Studio server does; a killed server can leave a closed listener that
    still refuses the bind for a few milliseconds (X-166), so the bind is
    retried briefly. A live listener never frees the port and is reported
    busy when the grace expires.
    """
    grace = _port_release_grace()
    deadline = time.monotonic() + grace
    while True:
        if _bind_studio_port(port):
            return True
        if grace <= 0.0 or time.monotonic() >= deadline:
            return False
        time.sleep(STUDIO_PORT_RELEASE_POLL)


def _first_free_studio_port(
    start: int = DEFAULT_STUDIO_PORT, limit: int = STUDIO_PORT_SCAN_LIMIT
) -> int | None:
    """First port this process can bind, scanning ``start`` upward (X-157)."""
    for candidate in range(int(start), int(start) + int(limit)):
        if _port_is_free(candidate):
            return candidate
    return None


def _studio_get(url: str, timeout: float = 1.0) -> tuple[int | None, bytes]:
    """GET a local Studio URL without a system proxy in the way."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status, response.read(65536)
    except Exception:
        return None, b""


def _studio_pid_alive(pid: Any) -> bool:
    try:
        return subprocess.is_alive(int(pid))
    except (TypeError, ValueError):
        return False


def _studio_ready(url: str, root: Path) -> bool:
    """True when the URL serves the real Studio UI for exactly this World."""
    status, body = _studio_get(url)
    if status != 200 or b"<title>Cosmos Studio</title>" not in body:
        return False
    status, raw = _studio_get(url.rstrip("/") + "/api/cosmos/world-identity")
    if status != 200:
        return False
    try:
        identity = json.loads(raw.decode("utf-8"))
        served = Path(str(identity["project_root"])).expanduser().resolve()
    except (KeyError, TypeError, ValueError, OSError):
        return False
    return served == root


def _reusable_studio_url(root: Path) -> str | None:
    """Reuse the live Studio recorded for this exact World, never a stale one."""
    record = _read_studio_record(root)
    if not record:
        return None
    try:
        recorded_root = Path(str(record["project_root"])).expanduser().resolve()
        port = int(record["port"])
        pid = int(record["pid"])
    except (KeyError, TypeError, ValueError, OSError):
        return None
    if recorded_root != root or not _studio_pid_alive(pid):
        return None
    url = _studio_url(port)
    return url if _studio_ready(url, root) else None


def _write_studio_record(root: Path, pid: int, port: int) -> None:
    payload = {
        "schema": "cosmos.studio/1",
        "pid": pid,
        "port": port,
        "project_root": str(root),
        "url": _studio_url(port),
    }
    path = _studio_record_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _drop_studio_record(root: Path) -> None:
    try:
        _studio_record_path(root).unlink()
    except OSError:
        pass


def _read_log_tail(path: Path, limit: int = 2000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:].rstrip()
    except OSError:
        return ""


def _studio_env() -> dict[str, str]:
    """Run the server from the project, but import the package that ships it.

    An installed wheel already has ``tools`` on site-packages; a source
    checkout does not when cwd is the project, so its root goes on PYTHONPATH.
    """
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(_COSMOS_REPO_ROOT) + (os.pathsep + existing if existing else "")
    return env


def _studio_app_argv(root: Path, port: int, *, headless: bool = False) -> list[str]:
    """Launch Studio by file path, never by module name.

    ``python -m tools.cosmos_studio_app`` puts the working directory first on
    ``sys.path``, so opening a repository that has its own ``tools/`` package
    imported that repository's code instead of the installed Studio. Running
    the resolved file makes the script's own directory the only implicit
    ``sys.path`` entry; ``cosmos_studio_app`` adds the package root itself.
    """
    app = Path(__file__).resolve().parent / "cosmos_studio_app.py"
    argv = [sys.executable, str(app), "--port", str(port), "--project-root", str(root)]
    if headless:
        argv.append("--headless")
    return argv


def cmd_open(
    project_root: Path | str,
    *,
    observatory: bool = False,
    port: int | None = None,
    browser_only: bool = False,
    headless: bool = False,
    desktop: bool = False,
    no_browser: bool = False,
) -> int:
    """Launch Cosmos Studio (default) or the Observatory for a World.

    Studio runs as a background service: the command returns as soon as the
    server answers, records ``{pid, port, project_root}`` in
    ``.cosmos/studio.json``, and opens the browser only after readiness.
    ``--desktop`` keeps the blocking native-window mode.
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
    studio_port = port or DEFAULT_STUDIO_PORT
    if desktop:
        return _launch_studio_desktop(root, studio_port, explicit_port=port is not None)
    return _launch_studio(root, studio_port, explicit_port=port is not None,
                          browser_only=browser_only,
                          headless=headless or no_browser)


def _launch_studio(root: Path, port: int, *, explicit_port: bool = False,
                   browser_only: bool = False, headless: bool = False) -> int:
    """Start Studio in the background and return once it serves this World.

    Reopening a World reuses its recorded Studio on whatever port it already
    holds. Otherwise an explicit ``--port`` that is busy fails immediately,
    and an implicit port walks up from the default so several repositories
    can be open at once (X-157).
    """
    url = _reusable_studio_url(root)
    if url:
        print(f"[open] reusing the live Cosmos Studio at {url}")
        print(f"[open] project: {root}")
        if not headless:
            webbrowser.open(url)
        return 0

    if explicit_port:
        if not _port_is_free(port):
            print(f"[open] ERROR: Port {port} is already in use", file=sys.stderr)
            return 1
        selected_port = port
    else:
        selected_port = _first_free_studio_port(port)
        if selected_port is None:
            last = int(port) + STUDIO_PORT_SCAN_LIMIT - 1
            print(f"[open] ERROR: no free Studio port between {port} and {last}", file=sys.stderr)
            return 1

    _drop_studio_record(root)
    url = _studio_url(selected_port)
    cosmos_dir = root / ".cosmos"
    cosmos_dir.mkdir(parents=True, exist_ok=True)
    log_path = cosmos_dir / "studio.log"

    argv = _studio_app_argv(root, selected_port, headless=True)
    proc = subprocess.start_daemon(argv, cwd=str(root), env=_studio_env(), log=str(log_path))
    _STUDIO_DAEMONS.append(proc)

    deadline = time.monotonic() + STUDIO_READY_TIMEOUT
    while time.monotonic() < deadline:
        if _studio_ready(url, root):
            _write_studio_record(root, proc.pid, selected_port)
            print(f"[open] Cosmos Studio ready at {url}")
            print(f"[open] project: {root}")
            if not headless:
                webbrowser.open(url)
            return 0
        if not _studio_pid_alive(proc.pid):
            exit_code = proc.poll()
            subprocess.kill_tree(proc.pid)
            _drop_studio_record(root)
            label = "unknown" if exit_code is None else exit_code
            print(f"[open] ERROR: Studio server exited unexpectedly (exit code {label})",
                  file=sys.stderr)
            tail = _read_log_tail(log_path)
            if tail:
                print(tail)
            return 1
        time.sleep(0.2)

    subprocess.kill_tree(proc.pid)
    _drop_studio_record(root)
    print(f"[open] ERROR: Studio did not become ready at {url} within {int(STUDIO_READY_TIMEOUT)} seconds")
    tail = _read_log_tail(log_path)
    if tail:
        print(tail)
    return 1


def _launch_studio_desktop(root: Path, port: int, *, explicit_port: bool = False) -> int:
    """Blocking native-window mode, kept behind the explicit ``--desktop`` flag."""
    if explicit_port and not _port_is_free(port):
        print(f"[open] ERROR: Port {port} is already in use", file=sys.stderr)
        return 1
    if not explicit_port:
        selected = _first_free_studio_port(port)
        if selected is None:
            last = int(port) + STUDIO_PORT_SCAN_LIMIT - 1
            print(f"[open] ERROR: no free Studio port between {port} and {last}", file=sys.stderr)
            return 1
        port = selected
    argv = _studio_app_argv(root, port)
    print(f"[open] launching the Cosmos Studio desktop window for {root}")
    try:
        proc = subprocess.run(argv, cwd=str(root), env=_studio_env())
        return proc.returncode
    except KeyboardInterrupt:
        return 0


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

    # Per-repository merge policy (X-162): humans and agents inspect the protocol in one place.
    repo_policy = cosmos_policy.read_repo_policy(root)
    info["merge_policy"] = repo_policy["merge_policy"]
    info["protected_branches"] = repo_policy["protected_branches"]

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
    # Live git state first: a status file written by a hook says nothing about hooks
    # that never ran.
    info["git_hooks"] = git_hooks_state(root)
    # Zero-step attach (Z6): which tools have the global registration, and which world a tool gets here.
    from tools import cosmos_setup
    info["zero_step"] = cosmos_setup.doctor(cosmos_setup.user_home(None), root)
    # Progress watchdog (W3): the owner notification and the recent sessions of this project.
    from tools import cosmos_watchdog
    try:
        info["watchdog"] = cosmos_watchdog.project_status(root)
    except Exception as exc:  # status must still print when the watchdog store is unreadable
        info["watchdog"] = {"error": f"{type(exc).__name__}: {exc}"}
    # Merge gate service (F3): installed at logon and running, and what its last round did.
    from tools import cosmos_gate_service
    info["gate_service"] = cosmos_gate_service.status()
    shadow = user_scope_cosmos_server()
    info["claude_code"] = {
        "project_mcp_config": (root / ".mcp.json").is_file(),
        "user_scope_cosmos_server_shadows_project": shadow is not None,
        "warning": shadow_warning() if shadow is not None else None,
    }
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
    if isinstance(info["hook_status"], dict):
        info["hook_status"]["note"] = "last recorded by a hook run; see git_hooks for the live state"

    # Frozen core drift (global, not project-specific).
    baseline = operator_status()
    info["frozen_core_intact"] = baseline["frozen_core_intact"]

    # Continuous hygiene & certification status (HYG-001, HYG-003).
    cert_dir = cosmos_dir / "certifications"
    ledger_path = cert_dir / "ledger.jsonl"
    try:
        from tools.cosmos_certification import CertificationLedger
        ledger = CertificationLedger(ledger_path=ledger_path, repo_root=root)
        active_certs = ledger.get_active_certificates()
        valid_cnt = sum(1 for c in active_certs.values() if c.state == "VALID")
        stale_cnt = sum(1 for c in active_certs.values() if c.state == "STALE")
        revoked_cnt = sum(1 for c in active_certs.values() if c.state == "REVOKED")
        ledger_verify = ledger.verify_ledger_integrity() if ledger_path.is_file() else {"valid": True, "count": 0}

        info["hygiene_status"] = {
            "status": "ACTIVE" if (valid_cnt > 0 or stale_cnt > 0 or revoked_cnt > 0) else "UNINITIALIZED",
            "certificates_valid": valid_cnt,
            "certificates_stale": stale_cnt,
            "certificates_revoked": revoked_cnt,
            "ledger_intact": ledger_verify["valid"],
            "total_certified_components": len(active_certs),
        }
    except Exception as exc:
        info["hygiene_status"] = {
            "status": "ERROR",
            "error": str(exc),
        }

    print(json.dumps(info, indent=2, sort_keys=True))
    if not info["world_initialized"]:
        return 1
    if not info.get("pack_valid", False):
        return 1
    return 0


def cmd_remember(statement: str, *, kind: str, about: list[str], supersedes: str | None, project: Path) -> int:
    """`cosmos remember`: the same write path as the cosmos_remember MCP tool, for humans."""
    from tools.cosmos_memory import remember
    root = _project_root(project)
    result = remember(root, statement, kind=kind, about=about, supersedes=supersedes,
                      provenance={"harness": "cli", "session": None})
    print(json.dumps(result, indent=2, sort_keys=True))
    if result.get("status") == "rejected":
        return 1
    if result.get("conflicts"):
        print(f"[warn] {result['warning']}", file=sys.stderr)
    return 0


def cmd_memory(args: argparse.Namespace) -> int:
    """`cosmos memory check | retract` (F-012)."""
    root = _project_root(args.project)
    if args.memory_command == "check":
        from tools import cosmos_memory_check
        report = cosmos_memory_check.check(root)
        print(json.dumps(report, indent=2, sort_keys=True) if args.as_json else cosmos_memory_check.render_text(report))
        return 0
    from tools import cosmos_memory
    result = cosmos_memory.retract(root, args.ref, reason=args.reason, provenance={"harness": "cli", "session": None})
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if result.get("status") in ("rejected", "missing") else 0


def cmd_observe(project_root: Path | str, *, as_json: bool = False, write: bool = True) -> int:
    """`cosmos observe`: what Cosmos knows about this project, and what it last gave the agent. Read-only; writes one
    static page under .cosmos/ and prints its path. It starts no server and opens no window."""
    from tools import cosmos_observe
    root = _project_root(project_root)
    text, page = cosmos_observe.run(root, as_json=as_json, write=write)
    print(text)
    if write and page is None and not as_json:
        print("[observe] this project is not attached yet, so no page was written. Open it in your AI tool once.",
              file=sys.stderr)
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


def cmd_report(
    project_root: Path | str,
    *,
    since: str | None = None,
    harness: str | None = None,
    model: str | None = None,
    markdown: bool = False,
    as_json: bool = False,
    limit: int = 10,
) -> int:
    """Render the unified receipt report (X-159).

    ``cosmos report`` keeps its historical Delta behavior when any
    Delta-specific flag is present; the dispatcher routes here only for the
    receipt report.
    """
    root = _project_root(project_root)
    try:
        report = cosmos_receipts.build_report(root, since=since, harness=harness, model=model, limit=limit)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    elif markdown:
        sys.stdout.write(cosmos_receipts.format_report_markdown(report))
    else:
        sys.stdout.write(cosmos_receipts.format_report_text(report))
    return 0


def cmd_receipts(
    project_root: Path | str,
    *,
    kind: str | None = None,
    since: str | None = None,
    harness: str | None = None,
    model: str | None = None,
    limit: int = 25,
    as_json: bool = False,
) -> int:
    """List raw receipts from the unified ledger (X-159), newest first."""
    root = _project_root(project_root)
    try:
        loaded = cosmos_receipts.load_receipts(root, since=since, kind=kind, harness=harness, model=model)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    receipts = list(reversed(loaded["receipts"]))
    if limit and limit > 0:
        receipts = receipts[:limit]
    if as_json:
        print(json.dumps({"schema": cosmos_receipts.RECEIPTS_SCHEMA, "receipts": receipts,
                          "skipped": loaded["skipped"], "sources": loaded["sources"]},
                         indent=2, sort_keys=True))
    else:
        sys.stdout.write(cosmos_receipts.format_receipts_text(receipts, skipped=loaded["skipped"]))
    return 0


def cmd_continuity_demo(directory: Path | str | None = None) -> int:
    """Run the cross-harness continuity flagship demo (PV-C4).

    Sandbox-only: the demo builds its own graph and effect log and never
    touches canonical World state. Exit 0 only when the demo verdict is
    PASS (World identity preserved, Task preserved, evidence chain valid).
    """
    from tools import cosmos_continuity_demo

    report = cosmos_continuity_demo.run_continuity_demo(directory)
    print(cosmos_continuity_demo.render_demo_report(report))
    return 0 if report.get("verdict") == "PASS" else 1


def cmd_admit(
    pack_path: Path,
    case_id: str,
    submission_path: Path,
    *,
    test_command: str | None = None,
    workspace: Path | None = None,
    baseline: Path | None = None,
    as_json: bool = False,
) -> int:
    """Run the candidate learning admission gate against one submission.

    Invokes ``runtime.candidate.admission_gate.run_gate`` — the five-check
    plan-fidelity gate — and renders its verdict (markdown, or raw JSON
    with ``--json``). Exit codes: 0 = all checks passed, 1 = gate refused
    admission, 2 = unreadable/malformed input.

    Fail-closed by design: without a test runner (``--test-command`` or a
    ``tests.test_runner.command`` declared in the pack) the ``running_code``
    check fails and the gate refuses admission; ``workspace`` and
    ``baseline`` must also be provided for that check to be verifiable.
    The ``scope`` check runs without a scope->path mapping and is recorded
    as deferred to operator review (the gate's documented behavior).
    """
    from runtime.candidate import admission_gate

    # The verdict markdown carries glyphs (check marks) the Windows console
    # code page cannot encode; never let rendering crash the gate CLI.
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except (ValueError, OSError):  # pragma: no cover - closed/redirected stream
            pass

    try:
        pack = json.loads(Path(pack_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"admit: cannot read pack at {pack_path}: {error}", file=sys.stderr)
        return 2
    if not isinstance(pack, dict) or not isinstance(pack.get("cases"), (dict, list)):
        print(f"admit: {pack_path} is not an admission pack (missing top-level "
              f"'cases')", file=sys.stderr)
        return 2
    try:
        payload = json.loads(Path(submission_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"admit: cannot read submission at {submission_path}: {error}",
              file=sys.stderr)
        return 2
    if not isinstance(payload, dict):
        print(f"admit: {submission_path} must contain a JSON object",
              file=sys.stderr)
        return 2

    fields = ("referenced_case_ids", "touched_files", "effects", "diff_summary",
              "claimed_correction_ids")
    submission = admission_gate.ActorSubmission(
        **{k: payload[k] for k in fields if k in payload})
    if isinstance(payload.get("plan_hash"), str):
        # The submission pins the plan it was written against; the gate
        # compares it against the pack's current plan hash.
        submission.plan_hash = payload["plan_hash"]

    declared = (pack.get("tests") or {}).get("test_runner") or {}
    command = test_command or declared.get("command") or None
    runner = None
    if command:
        runner = {
            "command": command,
            "timeout_seconds": int(declared.get("timeout_seconds", 120)),
        }

    state = admission_gate.CaseAttemptState(case_id=case_id)
    try:
        result = admission_gate.run_gate(
            pack,
            case_id,
            submission,
            state,
            test_runner=runner,
            baseline_path=baseline,
            workspace=workspace,
        )
    except Exception as error:  # noqa: BLE001 — a crashing gate never admits
        print(f"admit: gate failed closed: {error!r}", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(result.verdict, indent=2, sort_keys=True, default=str))
    else:
        print(result.markdown)
    return 0 if result.verdict.get("verdict") == "pass" else 1


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def cmd_policy(argv: list[str] | None = None) -> int:
    """Show or set this repository's merge policy (X-162).

    ``cosmos policy [project]`` and ``cosmos policy show [project]`` print the active protocol;
    ``cosmos policy merge <manual|pr_only|gate> [project]`` writes it to ``.cosmos/policy.json``.
    ``--json`` is accepted anywhere on the command line.
    """
    arguments = list(sys.argv[2:] if argv is None else argv)
    as_json = "--json" in arguments
    arguments = [argument for argument in arguments if argument != "--json"]

    parser = argparse.ArgumentParser(prog="cosmos policy",
                                     description="show or set the repository merge policy")
    sub = parser.add_subparsers(dest="action")
    show = sub.add_parser("show", help="show the active merge policy")
    show.add_argument("project_root", nargs="?", default=Path("."), type=Path)
    merge = sub.add_parser("merge", help="set the merge policy")
    merge.add_argument("mode", choices=list(cosmos_policy.VALID_MERGE_POLICIES))
    merge.add_argument("project_root", nargs="?", default=Path("."), type=Path)

    if not arguments:
        arguments = ["show"]
    elif arguments[0] not in ("show", "merge") and not arguments[0].startswith("-"):
        # `cosmos policy <project>` is the documented shorthand for `show`.
        arguments = ["show"] + arguments
    parsed = parser.parse_args(arguments)

    root = Path(parsed.project_root)
    if parsed.action == "merge":
        try:
            active = cosmos_policy.write_repo_policy(root, parsed.mode)
        except (OSError, ValueError) as exc:
            print(f"[error] {exc}", file=sys.stderr)
            return 1
    else:
        active = cosmos_policy.read_repo_policy(root)
    directive = cosmos_policy.merge_policy_directive(active)
    if as_json:
        print(json.dumps({**active, "directive": directive}, indent=2, sort_keys=True))
    else:
        print(f"merge_policy: {active['merge_policy']}")
        print("protected_branches: " + ", ".join(active["protected_branches"]))
        print(f"directive: {directive}")
    return 0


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
    init.add_argument("--pin", action="store_true",
                      help="also write this project's own tool configs (.mcp.json, CLAUDE.local.md, opencode.json, "
                           ".codex) instead of relying on the global registration")
    init.add_argument("--merge-policy", choices=list(cosmos_policy.VALID_MERGE_POLICIES), default=None,
                      help="how work may reach a protected branch (X-162): manual (default), pr_only or gate")

    # setup (zero-step attach)
    setup_ = sub.add_parser("setup", help="register Cosmos once in each installed tool's user config (zero-step attach)")
    setup_.add_argument("--print", dest="print_only", action="store_true",
                        help="show exactly what would be written; write nothing")
    setup_.add_argument("--remove", action="store_true", help="remove the Cosmos registration from each tool")
    setup_.add_argument("--home", type=Path, default=None,
                        help="a home folder to write into instead of your own (for tests and demos)")
    setup_.add_argument("--with-push", dest="with_push", action="store_true",
                        help="also install the context push (Claude Code prompt hook; OpenCode binds each prompt); "
                             "opt-in, off by default")

    # watchdog and scorecard forward their own arguments (see main)
    sub.add_parser("watchdog", add_help=False,
                   help="progress watchdog: status, estimate, policy (watchdog status --project .)")
    for word, text in (("ask", "ask Cosmos a question and get its own decision card back (ask \"question\" [--option ID ...])"),
                       ("next", "Cosmos tells you what to build next and claims it for you (next [--peek | --release | --claims])"),
                       ("progress", "generated project state and status report (progress [--json] [--write FILE])"),
                       ("pause", "stop every agent's side-effecting actions until `cosmos resume` (unattended safety)"),
                       ("resume", "lift `cosmos pause`"),
                       ("budget", "cap what an unattended agent may do: budget show | set | clear")):
        sub.add_parser(word, add_help=False, help=text)
    sub.add_parser("learn", add_help=False,
                   help="end-of-session learning: propose what is worth remembering, confirm to store it (learn --help)")
    sub.add_parser("scorecard", add_help=False,
                   help="record and show the milestone scorecard (scorecard show)")
    sub.add_parser("packet", add_help=False,
                   help="dependency-aware task briefs, TaskContract locks, and Honest-Broker verification (packet <brief|contract|verify>)")
    sub.add_parser("policy", add_help=False,
                   help="show or set this repository's merge policy (policy [show] | policy merge <manual|pr_only|gate>)")

    # open
    open_ = sub.add_parser("open", help="launch Cosmos Studio (or Observatory) for a World")
    open_.add_argument("project_root", type=Path, help="path to the project")
    open_.add_argument("--observatory", action="store_true", help="launch the Observatory instead of Studio")
    open_.add_argument("--port", type=int, default=None, help="override the default port")
    open_.add_argument("--browser-only", action="store_true", help="open in browser instead of native window (Studio)")
    open_.add_argument("--headless", action="store_true", help="run server only, no UI (Studio)")
    open_.add_argument("--no-browser", action="store_true",
                       help="start the Studio server but do not open a browser window")
    open_.add_argument("--desktop", action="store_true",
                       help="blocking native desktop window instead of a background server")

    # memory maintenance (F-012)
    memory_ = sub.add_parser("memory", help="keep remembered items true: check for stale or contradicting ones, retract one")
    memory_sub = memory_.add_subparsers(dest="memory_command", required=True)
    mcheck = memory_sub.add_parser("check", help="flag stale, contradicting and duplicate remembered items (changes nothing)")
    mcheck.add_argument("--project", type=Path, default=Path("."))
    mcheck.add_argument("--json", dest="as_json", action="store_true")
    mretract = memory_sub.add_parser("retract", help="retract a remembered item: it is never bound again")
    mretract.add_argument("ref", help="the item's ref (mem:...)")
    mretract.add_argument("--reason", required=True, help="why it is retracted")
    mretract.add_argument("--project", type=Path, default=Path("."))

    # observe (F-011)
    observe = sub.add_parser("observe", help="see what Cosmos knows about a project and what it last gave the agent "
                                             "(prints a summary, writes .cosmos/observe/index.html, opens nothing)")
    observe.add_argument("project_root", type=Path, nargs="?", default=Path("."), help="path to the project (default: .)")
    observe.add_argument("--json", dest="as_json", action="store_true", help="print the data as JSON")
    observe.add_argument("--no-page", dest="no_page", action="store_true", help="do not write the HTML page")

    # status
    status_ = sub.add_parser("status", help="show World health and activation state")
    status_.add_argument("project_root", type=Path, help="path to the project")

    remember_ = sub.add_parser("remember", help="record a decision, rule, fact or lesson for this project (M4)")
    remember_.add_argument("statement", help="one clear sentence")
    remember_.add_argument("--kind", default="decision", choices=["decision", "rule", "fact", "lesson"])
    remember_.add_argument("--about", action="append", default=[], help="a path or term it concerns (repeatable)")
    remember_.add_argument("--supersedes", default=None, help="ref of an earlier remembered item this replaces")
    remember_.add_argument("--project", type=Path, default=Path("."), help="the project (default: current directory)")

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

    # report (unified receipts; Delta behavior is preserved when a Delta-specific flag is present)
    report_ = sub.add_parser("report", help="receipts report (Delta with Delta-specific flags)")
    report_.add_argument("project_root", nargs="?", type=Path, default=Path("."), help="path to the project")
    report_.add_argument("--effect-log", type=Path, default=None, help="override the durable effect-log path")
    report_.add_argument("--graph", type=Path, default=None, help="override the World graph path")
    report_.add_argument("--json", dest="as_json", action="store_true", help="emit the full receipt-report payload")
    report_.add_argument("--markdown", action="store_true", help="emit the receipt report as Markdown")
    report_.add_argument("--harness", default=None, help="only receipts attributed to this harness")
    report_.add_argument("--limit", type=int, default=10, help="recent blocks to show (default 10)")
    for report_parser in (delta, report_):
        for name in ("task-ref", "project-ref", "world-ref", "session-id", "model", "actor", "action"):
            report_parser.add_argument(f"--{name}", default=None, help=f"filter events by explicit {name}; missing identity does not match")
        report_parser.add_argument("--since", default=None, help="UTC/offset ISO timestamp or inclusive UTC date")
        report_parser.add_argument("--until", default=None, help="UTC/offset ISO timestamp or inclusive UTC date")
        report_parser.add_argument("--q", default=None, help="case-insensitive event text filter")

    # receipts (X-159): raw ledger rows, newest first
    receipts_ = sub.add_parser("receipts", help="list raw receipts from the unified ledger")
    receipts_.add_argument("project_root", nargs="?", type=Path, default=Path("."), help="path to the project")
    receipts_.add_argument("--kind", default=None, choices=list(cosmos_receipts.KINDS), help="only this receipt kind")
    receipts_.add_argument("--since", default=None, help="24h, 7d, 30d, all, or an ISO timestamp/date")
    receipts_.add_argument("--harness", default=None, help="only receipts attributed to this harness")
    receipts_.add_argument("--model", default=None, help="only receipts attributed to this model")
    receipts_.add_argument("--limit", type=int, default=25, help="maximum rows to print (default 25)")
    receipts_.add_argument("--json", dest="as_json", action="store_true", help="emit the raw receipt payload")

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

    # retrieval (W1b) — repository search index
    retrieval = sub.add_parser("retrieval", help="repository retrieval index: status, build, search")
    retrieval.add_argument("retrieval_args", nargs=argparse.REMAINDER, help="status | build | search \"query\" (see `cosmos retrieval --help`)")

    # harnesses (P0.4) — external coding-tool adapter catalog
    harnesses = sub.add_parser("harnesses", help="detect and verify external coding-tool adapters on this machine")
    harnesses.add_argument("harnesses_args", nargs=argparse.REMAINDER,
                            help="detect [--json] | mcp-detect [--json] | mcp-register [project] [--registration NAME|--all] (P0.5; see `cosmos harnesses --help`)")

    # health (D8 / EXECUTION-PROTOCOL §19) — live capability assurance register
    health = sub.add_parser("health", help="live capability register — is each capability actually working right now?")
    health.add_argument("health_args", nargs=argparse.REMAINDER,
                         help="[--json] [--root PATH] [--no-write] (see `cosmos health --help`)")

    # watcher (LC1.23 H2) — continuous filesystem-watcher daemon entry point
    watcher = sub.add_parser(
        "watcher",
        help="filesystem watcher (AC-018/AC-019): run the continuous capture daemon")
    watcher.add_argument("watcher_args", nargs=argparse.REMAINDER,
                         help="--repo PATH [--paths PATH ...] [--debounce-ms N] "
                              "[--heartbeat-interval S] [--once] (full passthrough; see `cosmos watcher --help`)")

    # daemon (LC1.23 H3) — supervised watcher daemon install/lifecycle entry point
    daemon = sub.add_parser(
        "daemon",
        help="supervised watcher daemon: install [--dry-run] / status / health / start / stop / restart / alerts")
    daemon.add_argument("daemon_args", nargs=argparse.REMAINDER,
                        help="install [--dry-run] | uninstall | status | health | start | stop | restart | "
                             "alerts | supervise (full passthrough; see `cosmos daemon --help`)")
    # siem-test (LC1.19 H1) — real SIEM sink verification entry point
    siem_test = sub.add_parser(
        "siem-test",
        help="emit a verification batch to the real SIEM sink (NOT_CONNECTED without COSMOS_SIEM_ENDPOINT)")
    siem_test.add_argument(
        "siem_args", nargs=argparse.REMAINDER,
        help="[--endpoint URL] [--json-out PATH] (forwarded to the SIEM harness)")

    # continuity-demo (LC1.33 — cross-harness continuity entry point, PV-C4)
    continuity_demo = sub.add_parser(
        "continuity-demo",
        help="run the cross-harness continuity flagship demo (PV-C4)")
    continuity_demo.add_argument(
        "--directory", type=Path, default=None,
        help="sandbox directory (default: a fresh temp dir; canonical World state is never touched)")

    # admit (LC1.33 — candidate learning admission gate entry point)
    admit = sub.add_parser(
        "admit",
        help="run the candidate learning admission gate against one actor submission")
    admit.add_argument("--pack", type=Path, required=True,
                       help="admission pack JSON (top-level 'cases')")
    admit.add_argument("--case", dest="case_id", required=True,
                       help="case id the submission addresses")
    admit.add_argument("--submission", type=Path, required=True,
                       help="actor submission JSON (referenced_case_ids, touched_files, ...)")
    admit.add_argument("--test-command", default=None,
                       help="override the pack-declared test command for the running_code check")
    admit.add_argument("--workspace", type=Path, default=None,
                       help="scratch workspace the test runner executes in (required for running_code)")
    admit.add_argument("--baseline", type=Path, default=None,
                       help="pack-admin test baseline JSON (required for running_code)")
    admit.add_argument("--json", dest="as_json", action="store_true",
                       help="emit the raw verdict JSON instead of markdown")

    return parser


def main() -> int:
    """CLI entry point — dispatches to the appropriate subcommand."""
    if sys.argv[1:2] == ["watchdog"]:
        from tools import cosmos_watchdog
        return cosmos_watchdog.main(sys.argv[2:])
    if sys.argv[1:2] == ["gate"]:
        from tools import cosmos_gate
        return cosmos_gate.main(sys.argv[2:])
    if sys.argv[1:2] in (["pause"], ["resume"], ["budget"]):
        from tools import cosmos_safety
        return cosmos_safety.main(sys.argv[2:], prog=sys.argv[1])
    if sys.argv[1:2] == ["check-proposal"]:  # F-019: Cosmos writes the decision card for a proposal (tools/cosmos_check_proposal.py)
        from tools import cosmos_check_proposal
        return cosmos_check_proposal.main(sys.argv[2:])
    if sys.argv[1:2] == ["wrong-direction"]:  # F-020: the bind-time verdict, the commit and push guard, and its hook install
        from tools import cosmos_wrong_direction
        return cosmos_wrong_direction.main(sys.argv[2:])
    if sys.argv[1:2] == ["self-repair"]:  # F-014: restore Cosmos's own configs, hooks, services and stray files
        from tools import cosmos_self_repair
        return cosmos_self_repair.main(sys.argv[2:])
    if sys.argv[1:2] == ["ask"]:  # F-032: the owner types a question and gets Cosmos's decision card back
        from tools import cosmos_ask
        return cosmos_ask.main(sys.argv[2:])
    if sys.argv[1:2] == ["next"]:  # F-013: Cosmos dispatches the next task from the backlog
        from tools import cosmos_next
        return cosmos_next.main(sys.argv[2:])
    if sys.argv[1:2] == ["progress"]:  # H-15, H-33: project state and the owner's status report, generated from the backlog
        from tools import cosmos_report
        return cosmos_report.main(sys.argv[2:])
    if sys.argv[1:2] == ["trust-readiness"]:  # wave 2A: attacks Cosmos item by item and reports READY or NOT READY
        from tools import cosmos_trust_readiness
        return cosmos_trust_readiness.main(sys.argv[2:])
    if sys.argv[1:2] == ["wait"]:  # F-017: block until a gate event matches (tools/cosmos_events.py)
        from tools import cosmos_events
        return cosmos_events.main(sys.argv[2:])
    if sys.argv[1:2] == ["learn"]:  # F-010: end-of-session learning (tools/cosmos_learn.py)
        from tools import cosmos_learn
        return cosmos_learn.main(sys.argv[2:])
    if sys.argv[1:2] == ["scorecard"]:
        from tools import cosmos_scorecard
        return cosmos_scorecard.main(sys.argv[2:])
    if sys.argv[1:2] == ["packet"]:  # F-033: dependency-aware briefs, TaskContract, and Honest-Broker verification
        from tools import cosmos_packet
        return cosmos_packet.main(sys.argv[2:])
    if sys.argv[1:2] == ["policy"]:  # X-162: per-repository merge policy, visible to every agent
        return cmd_policy()
    parser = build_parser()
    args, extra = parser.parse_known_args()
    if extra and args.command not in ("pilot", "hygiene", "qualify", "bug", "feedback", "telemetry", "retrieval", "harnesses", "health", "siem-test", "watcher", "daemon"):
        # For non-forwarding subcommands, fail on unknown arguments as normal
        parser.error(f"unrecognized arguments: {' '.join(extra)}")

    delta_filters = ({key: getattr(args, key) for key in (
        "task_ref", "project_ref", "world_ref", "session_id", "model",
        "actor", "action", "since", "until", "q") if getattr(args, key, None)}
        if args.command in ("delta", "report") else None)

    if args.command == "init":
        return cmd_init(args.project_root, pin=args.pin, merge_policy=args.merge_policy)
    elif args.command == "setup":
        return cmd_setup(print_only=args.print_only, remove=args.remove, home=args.home, with_push=args.with_push)
    elif args.command == "open":
        return cmd_open(
            args.project_root,
            observatory=args.observatory,
            port=args.port,
            browser_only=args.browser_only,
            headless=args.headless,
            desktop=args.desktop,
            no_browser=args.no_browser,
        )
    elif args.command == "memory":
        return cmd_memory(args)
    elif args.command == "observe":
        return cmd_observe(args.project_root, as_json=args.as_json, write=not args.no_page)
    elif args.command == "status":
        return cmd_status(args.project_root)
    elif args.command == "remember":
        return cmd_remember(args.statement, kind=args.kind, about=args.about,
                            supersedes=args.supersedes, project=args.project)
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
        # Historical `cosmos report` is Delta-with-JSON. Preserve it exactly
        # when any Delta-specific flag is present; otherwise report receipts.
        delta_specific = any(getattr(args, name, None) for name in (
            "effect_log", "graph", "task_ref", "project_ref", "world_ref",
            "session_id", "actor", "action", "until", "q"))
        if delta_specific:
            return cmd_delta(
                args.project_root,
                as_json=True,
                effect_log=args.effect_log,
                graph=args.graph,
                filters=delta_filters,
            )
        return cmd_report(
            args.project_root,
            since=args.since,
            harness=args.harness,
            model=args.model,
            markdown=args.markdown,
            as_json=args.as_json,
            limit=args.limit,
        )
    elif args.command == "receipts":
        return cmd_receipts(
            args.project_root,
            kind=args.kind,
            since=args.since,
            harness=args.harness,
            model=args.model,
            limit=args.limit,
            as_json=args.as_json,
        )
    elif args.command == "continuity-demo":
        return cmd_continuity_demo(args.directory)
    elif args.command == "admit":
        return cmd_admit(
            args.pack,
            args.case_id,
            args.submission,
            test_command=args.test_command,
            workspace=args.workspace,
            baseline=args.baseline,
            as_json=args.as_json,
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
    elif args.command == "retrieval":
        from tools.cosmos_retrieval.cli import main as retrieval_main
        return retrieval_main(_get_sub_argv("retrieval", args.retrieval_args))
    elif args.command == "harnesses":
        sub_argv = _get_sub_argv("harnesses", args.harnesses_args)
        if sub_argv and sub_argv[0] in ("mcp-detect", "mcp-register"):
            from tools.cosmos_mcp_registration import run_mcp_register_cli
            return run_mcp_register_cli(sub_argv)
        from tools.cosmos_project_adapters import run_harnesses_cli
        return run_harnesses_cli(sub_argv)
    elif args.command == "health":
        from tools.cosmos_capability_health import main as health_main
        return health_main(_get_sub_argv("health", args.health_args))
    elif args.command == "watcher":
        # LC1.23 H2: manual-CLI-only watcher gains a first-class entry point;
        # argv passes straight through to the watcher CLI (run / --once / ...).
        from tools import cosmos_fs_watcher
        return cosmos_fs_watcher.main(_get_sub_argv("watcher", args.watcher_args))
    elif args.command == "daemon":
        # LC1.23 H3: supervised-daemon install/lifecycle entry point
        # (install / status / health / start / stop / restart / supervise / alerts).
        from tools import cosmos_daemon_supervisor
        return cosmos_daemon_supervisor.main(_get_sub_argv("daemon", args.daemon_args))
    elif args.command == "siem-test":
        # LC1.19 H1: product-mode SIEM verification through the canonical CLI.
        from tools import siem_integration_harness
        return siem_integration_harness.main(_get_sub_argv("siem-test", args.siem_args))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
