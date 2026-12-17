"""The home-write guard, beside the repo-write guard (X-003).

``tools.cosmos_gate.write_guard`` checks that a check left the repository tree as it found it. This helper checks
that a demo or self-check left the OWNER'S HOME as it found it. It only reads bytes and directory listings;
snapshotting never mutates the home it inspects, and a failure names every changed target.

Exactly these targets are watched (owner directive 2026-11-25):

* ``startup``       — the Windows Startup folder, by directory listing (a demo must not install a logon entry);
* ``state.json``    — the gate's own state;
* ``serve-status.json`` — what the last round recorded;
* ``profile.json``  — the profile the gate runs;
* ``approvals.json`` — append-only: an owner approval may legitimately land mid-round, so this one is accepted
  whenever the file still parses as a JSON object and every entry that existed before still exists unchanged.
  A clobber, a truncation or a deletion still fails.

The service-owned files are deliberately NOT watched: ``service.json`` (the pid file), ``service-heartbeat.json``
and ``heavy.lock`` are rewritten by the gate service at arbitrary times — round start, every heartbeat tick, lock
acquisition — so a change there is not evidence about a demo, only about the service doing its job. ``pid`` and
``status.json`` never existed (the pid file is ``service.json``; the status file is ``serve-status.json``) and are
not watched either.

Never rglob/hash ``evidence/``, ``holdout/``, ``cache/``, ``repos/`` — that is tens of thousands of files and would
add minutes per round.

This is a REUSABLE HELPER, not a check: it is deliberately NOT registered in any gate profile. The gate's own
``run_checks`` wraps every round in a snapshot pair, and the existing required test modules call it around real
demo/self-check runs. ``home`` and ``startup`` are parameters so tests can point it at a fake home; callers that
omit ``home`` inspect the real owner home, with the gate files resolved through ``COSMOS_GATE_HOME`` when that is
set (so a test can redirect them) and under ``~/.cosmos/gate`` otherwise.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Optional

# The Windows Startup folder is under APPDATA, not directly under the profile root.
_STARTUP_REL = Path("Microsoft") / "Windows" / "Start Menu" / "Programs" / "Startup"

# The watched gate-home files. Cheap: file size + sha256 for the four small files, directory listing by name only.
# Service-owned files (service.json, service-heartbeat.json, heavy.lock) are excluded on purpose — see the module
# docstring: the service rewrites them at arbitrary times, so a change there says nothing about a demo.
_GATE_FILES = ("state.json", "serve-status.json", "profile.json", "approvals.json")
_APPROVALS = "approvals.json"


def _safe_home() -> Optional[Path]:
    """Return Path.home(), or None when home env vars are cleared (e.g. isolated unit tests)."""
    try:
        return Path.home()
    except RuntimeError:
        return None


def startup_path(home: Path | None = None, *, appdata: str | Path | None = None) -> Optional[Path]:
    """The Startup folder for ``home``. On a real Windows home APPDATA may be redirected, so honour it; an explicit
    ``appdata`` (or an explicitly supplied fake home) keeps the helper testable without touching the real machine."""
    if appdata is not None:
        base = Path(appdata)
    elif home is not None:
        _default = _safe_home()
        if _default is not None and Path(home) == _default and os.environ.get("APPDATA"):
            base = Path(os.environ["APPDATA"])
        else:
            base = Path(home) / "AppData" / "Roaming"
    elif env_appdata := os.environ.get("APPDATA"):
        base = Path(env_appdata)
    else:
        resolved = _safe_home()
        if resolved is None:
            return None
        base = resolved / "AppData" / "Roaming"
    return base / _STARTUP_REL


def gate_dir(home: Path | None = None) -> Optional[Path]:
    """The gate home whose files are watched. An explicit ``home`` pins them under that home (the fake home of a
    test); otherwise ``COSMOS_GATE_HOME`` is honoured so a test can redirect the real gate files, falling back to
    ``~/.cosmos/gate`` — exactly what ``tools.cosmos_gate.gate_home`` resolves to."""
    if home is not None:
        return Path(home) / ".cosmos" / "gate"
    if raw := os.environ.get("COSMOS_GATE_HOME"):
        return Path(raw)
    resolved = _safe_home()
    return (resolved / ".cosmos" / "gate") if resolved is not None else None


def watched_paths(home: Path | None = None, *, startup: Path | None = None) -> dict[str, Optional[Path]]:
    """The owner-home targets X-003 watches. A demo's temp folders are allowed precisely because they are not here.

    Only the four gate-home files are watched (cheap size+sha256), plus the Startup directory listing. Never hashes
    a deep tree, never rglobs.
    """
    gate = gate_dir(home)
    paths: dict[str, Optional[Path]] = {name: (gate / name if gate is not None else None) for name in _GATE_FILES}
    paths["startup"] = Path(startup) if startup is not None else startup_path(home)
    return paths


def _fingerprint(path: Optional[Path]) -> tuple:
    """A cheap fingerprint: file size + sha256 for files, immediate-directory entry names for directories. Missing and
    unreadable targets get their own stable markers so a create/delete is a real change. Never rglobs deep trees."""
    if path is None:
        return ("missing",)
    try:
        if not path.exists() and not path.is_symlink():
            return ("missing",)
        if path.is_dir():
            entries = []
            for child in sorted(path.iterdir(), key=lambda p: p.name):
                entries.append((child.name, "d" if child.is_dir() else "f"))
            return ("dir", tuple(entries))
        if path.is_file():
            st = path.stat()
            return ("file", st.st_size, hashlib.sha256(path.read_bytes()).hexdigest())
        return ("other",)
    except OSError as exc:
        return ("error", type(exc).__name__, str(exc)[:80])


def _approvals_state(path: Optional[Path]) -> tuple:
    """The append-only snapshot of ``approvals.json``: ``(\"approvals\", status, entries)`` where status is
    ``missing`` / ``ok`` / ``corrupt`` / ``not-object`` / ``error`` and entries is the parsed object (else None).
    The parsed object is kept so the guard can tell an append from a clobber."""
    if path is None:
        return ("approvals", "missing", None)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ("approvals", "missing", None)
    except OSError as exc:
        return ("approvals", "error", type(exc).__name__)
    try:
        data = json.loads(raw)
    except ValueError:
        return ("approvals", "corrupt", None)
    if not isinstance(data, dict):
        return ("approvals", "not-object", None)
    return ("approvals", "ok", data)


def _split_approvals(state: Any) -> tuple[str, Optional[dict]]:
    if isinstance(state, tuple) and len(state) == 3 and state[0] == "approvals":
        return str(state[1]), state[2]
    return "missing", None


def _append_only_ok(before: Any, after: Any) -> bool:
    """True when the change to ``approvals.json`` is a legitimate mid-round owner approval.

    Accepted only when the file still parses as a JSON object AND every entry that existed before still exists,
    unchanged. A clobber, a truncation (invalid JSON, or an object missing an old entry), a change to an existing
    entry, or a deletion all fail. If the file did not exist before, there are no old entries to lose, so appearing
    as a valid object is accepted (an owner approval may create it)."""
    b_status, b_entries = _split_approvals(before)
    a_status, a_entries = _split_approvals(after)
    if a_status != "ok":
        return False  # deleted, truncated to something unparseable, or not a JSON object
    if b_status == "missing":
        return True  # no old entries to lose
    if b_status != "ok":
        return False  # it was already unreadable: a change cannot be shown to be append-only
    return all(a_entries.get(key) == value for key, value in b_entries.items())


def home_snapshot(home: Path | None = None, *, startup: Path | None = None) -> dict[str, tuple]:
    """Snapshot every watched owner-home target before a demo/self-check. Read-only."""
    snapshot: dict[str, tuple] = {}
    for name, path in watched_paths(home, startup=startup).items():
        snapshot[name] = _approvals_state(path) if name == _APPROVALS else _fingerprint(path)
    return snapshot


def home_write_guard(before: dict[str, tuple], after: dict[str, tuple]) -> dict[str, Any]:
    """Compare two snapshots. Any change to a watched target fails; writes to the demo's own temp dirs are invisible
    here and therefore allowed. ``approvals.json`` is the one exception: it is append-only, so an owner approval that
    lands mid-round is accepted as long as every old entry survives and the file still parses as an object.
    The report mirrors ``write_guard`` but is ``kind='guard'``, never a required check."""
    changed = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        if name == _APPROVALS and _append_only_ok(old, new):
            continue
        changed.append(name)
    return {
        "name": "home-write-guard",
        "kind": "required",
        "class": "guard",
        "status": "fail" if changed else "pass",
        "seconds": 0.0,
        "tail": ("a demo changed the owner's home: " + ", ".join(changed)) if changed
        else "the demo left the owner's home as it found it",
        "changed": changed,
    }
