"""Zero-step attach: a git project gets its own Cosmos world the first time an agent uses it.

Used by the MCP server (tools/cosmos_mcp_server.py). Nothing here runs at install time and nothing
writes into a project except what a world needs: ``cosmos.environment.json`` and ``.cosmos/`` (both
kept out of git through ``.git/info/exclude``), plus ``cosmos-memory.jsonl`` when something is
remembered (tools/cosmos_memory.py).

The attach runs in a background thread so the first call is not blocked by the projection (about 90 s
on a mid-size repository). While it runs, ``state()`` says "attaching"; the server answers from what is
already there and never waits on it.

Safety (Z4): the home folder, the usual user folders, drive roots, system and program folders, the temp
root itself, and anything inside ``.git``, ``.cosmos`` or ``node_modules`` are never attached or initialised.
A plain project folder (X-025) that is safe is initialised as a git repo through ``tools/cosmos_proc`` before
its world is attached, so Cosmos works in a folder the agent simply opened.
"""
from __future__ import annotations

import os
import tempfile
from tools import cosmos_proc as subprocess
import threading
import time
from pathlib import Path
from typing import Any

MANIFEST_NAME = "cosmos.environment.json"
GRAPH_RELATIVE = Path(".cosmos") / "graph.json"
LOCK_RELATIVE = Path(".cosmos") / "attach.lock"
STALE_LOCK_SECONDS = 15 * 60
GIT_TIMEOUT = 60
EXCLUDE_ENTRIES = (MANIFEST_NAME, ".cosmos/")

# Folders under the user profile that are never a project on their own (the agent may be opened there).
_USER_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "OneDrive", "Dropbox",
                 "AppData", "Favorites", "Links", "Saved Games", "Contacts", "Searches")
_SYSTEM_FOLDERS = ("Windows", "Program Files", "Program Files (x86)", "ProgramData", "System Volume Information")
_NEVER_INSIDE = {".git", ".cosmos", "node_modules"}

_STATES: dict[Path, str] = {}
_LOCK = threading.Lock()


def git_top(folder: Path) -> Path | None:
    """The git top-level of ``folder`` (its repository root), or None if it is not in a repository."""
    try:
        completed = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-toplevel"],
                                   capture_output=True, text=True, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0 or not completed.stdout.strip():
        return None
    return Path(completed.stdout.strip()).resolve()


def _temp_root() -> Path:
    return Path(tempfile.gettempdir()).resolve()


def _system_roots() -> list[Path]:
    """System/program roots from the environment, so an alternate Windows drive is covered too (X-025)."""
    roots = [Path(os.environ.get("SystemDrive", "C:") + os.sep) / name for name in _SYSTEM_FOLDERS]
    for key in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        value = os.environ.get(key)
        if value:
            roots.append(Path(value))
    return [root.resolve() for root in roots]


def refusal_reason(folder: Path) -> str | None:
    """Why ``folder`` must never be attached or git-initialised, or None if it may be. Compares resolved paths."""
    path = folder.resolve()
    home = Path(os.path.expanduser("~")).resolve()
    if path == home:
        return "the home folder is never attached; open the project folder itself"
    if path.anchor and path == Path(path.anchor).resolve():
        return "a drive or filesystem root is never attached"
    if path == _temp_root():
        return "the temp root itself is never attached; open the project folder inside it"
    for name in _USER_FOLDERS:
        if path == (home / name).resolve():
            return f"the {name} folder is not a project; open the project folder inside it"
    for base in _system_roots():
        if path == base or _is_under(path, base):
            return f"{base.name} is a system folder and is never attached"
    if any(part in _NEVER_INSIDE for part in path.parts):
        return "folders inside .git, .cosmos or node_modules are never attached"
    return None


def safe_git_init(folder: Path) -> tuple[bool, str]:
    """X-025: initialise a plain, safe project folder as a git repository; return ``(ok, reason)``.

    Refused folders are never initialised. The git start goes through ``tools/cosmos_proc``, so Windows never
    opens a console window (G-07). A folder already inside a repository is left alone.
    """
    reason = refusal_reason(folder)
    if reason:
        return False, reason
    if git_top(folder) is not None:
        return True, ""
    try:
        completed = subprocess.run(["git", "init", "-q", str(folder)], capture_output=True, text=True,
                                   timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"git init failed: {exc}"
    if completed.returncode != 0:
        return False, f"git init failed: {(completed.stderr or '').strip()[:200]}"
    return True, ""


def _is_under(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        return subprocess.is_alive(pid)  # in-process Win32 (tools/cosmos_proc), no tasklist process
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _lock_active(root: Path) -> bool:
    """An attach is running if its lock exists and the process that wrote it is alive (and it is not stale)."""
    lock = root / LOCK_RELATIVE
    if not lock.is_file():
        return False
    try:
        age = time.time() - lock.stat().st_mtime
        owner = int((lock.read_text(encoding="utf-8").strip() or "0"))
    except (OSError, ValueError):
        owner = 0
    if age > STALE_LOCK_SECONDS or (owner != os.getpid() and not _pid_alive(owner)):
        try:
            lock.unlink()
        except OSError:
            pass
        return False
    return True


def world_ready_on_disk(root: Path) -> bool:
    # bootstrap writes the manifest last, so a manifest means the world is complete. The graph is derived
    # data that a bind refresh rebuilds if it is missing.
    return (root / MANIFEST_NAME).is_file()


def state(root: Path) -> str:
    """"ready", "attaching", "failed", or "absent" for a git project root."""
    with _LOCK:
        recorded = _STATES.get(root)
    if recorded == "attaching" or _lock_active(root):
        return "attaching"
    if world_ready_on_disk(root):
        return "ready"
    if recorded and recorded.startswith("failed"):
        return recorded
    return "absent"


def failure(root: Path) -> str:
    with _LOCK:
        return _STATES.get(root, "")


def _exclude(root: Path) -> None:
    exclude = root / ".git" / "info" / "exclude"
    if not (root / ".git").exists():
        return
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    have = {line.strip() for line in existing.splitlines()}
    missing = [entry for entry in EXCLUDE_ENTRIES if entry not in have]
    if missing:
        prefix = "" if not existing or existing.endswith("\n") else "\n"
        exclude.write_text(existing + prefix + "\n".join(missing) + "\n", encoding="utf-8")


def _worker(root: Path) -> None:
    lock = root / LOCK_RELATIVE
    try:
        from tools.cosmos15_operator import bootstrap_developer_project
        from tools.cosmos_retrieval import build_index
        _exclude(root)
        bootstrap_developer_project(root)
        build_index(root, embedder_preference="lexical")
        with _LOCK:
            _STATES[root] = "ready"
    except Exception as exc:  # noqa: BLE001 - recorded and reported to the agent, never raised into a request
        with _LOCK:
            _STATES[root] = f"failed: {type(exc).__name__}: {exc}"
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def start(root: Path) -> str:
    """Begin attaching ``root`` in the background (idempotent). Returns the state after starting."""
    current = state(root)
    if current != "absent":
        return current
    lock = root / LOCK_RELATIVE
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return "attaching" if _lock_active(root) else start(root)
    os.write(fd, str(os.getpid()).encode("ascii"))
    os.close(fd)
    with _LOCK:
        _STATES[root] = "attaching"
    threading.Thread(target=_worker, args=(root,), name=f"cosmos-attach-{root.name}", daemon=True).start()
    return "attaching"


def wait(root: Path, timeout: float = 600.0) -> str:
    """Block until the attach started for ``root`` finishes (used by tests and the demo, never by a request)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        current = state(root)
        if current != "attaching":
            return current
        time.sleep(0.2)
    return state(root)
