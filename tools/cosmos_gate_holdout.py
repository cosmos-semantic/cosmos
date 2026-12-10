"""Holdout checks for the merge gate (owner milestone, 2026-10-11, G7/G8).

The reviewer's cases: unseen binding tasks with expected items, unseen memory-recall scenarios, and the real-project
checks. The cases live OUTSIDE the repository (the gate's home, ``~/.cosmos/gate/holdout/cases.json``), and the GATE runs
this module from its own trusted runtime checkout — never from the PR's worktree, so the referee is not the code under
test (a PR ships its own copy of this module for its own tests; the gate ignores it).

The boundary (F-009; the vault installation's restricted worker, ``cosmos_vault_worker.bind_candidate``):

* the trusted parent alone reads the private expectations (the cases file);
* only a disposable copy of the candidate's ``tools/``, a disposable copy of the project, and the task text enter the
  restricted child, through the frozen ``bind_candidate`` contract (``protected_root`` and ``dependency_dirs`` are
  keyword-only and required);
* the child returns the binding it produced; the parent compares the ACTUAL items with its expectations. A digest, a
  count, a boolean or a hash claim is never proof, and candidate code is never imported in this privileged process.

Without the installed worker every case is ``blocked`` — never passed, never silently skipped.

Run by the gate as: ``python -m tools.cosmos_gate_holdout <cases.json>``. The last stdout line is a JSON summary.
"""

from __future__ import annotations

import json
import shutil
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import json
import os
import re
import stat
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Optional

MANIFEST = "cosmos.environment.json"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)  # a reparse point: symlink, junction or mount
STATUSES = ("pass", "fail", "blocked", "skipped")

# the restricted-execution protocol this build wires: the holdout parent never imports candidate code; the binding runs in
# the installation's restricted child through the frozen bind_candidate contract, or the case is blocked (never passed).
from tools.cosmos_vault import CANDIDATE_EXECUTION_PROTOCOL  # noqa: E402  (the service host asserts this marker)


def holdout_store() -> Path:
    from tools.cosmos_gate import rules_home
    return rules_home() / "holdout" / "cases.json"  # F-009: the vault's copy when a vault is installed


# A case that never returns would hang the gate's round, so the historical path carries its own bound (an installation
# names one through child_limits; a host without one still needs one).
_HISTORICAL_BIND_SECONDS = 300.0

# The historical binder's child: the CANDIDATE's own binder runs in it, never the gate's (the gate's would prove
# nothing about the candidate and its passing would conceal a broken one). The frozen shape is the restricted worker's
# (_child), so both paths judge a candidate identically: the binder must import from the judged candidate, the answer
# is the last stdout line, and the parent alone compares it with its private expectations.
BINDER_CHILD = """
import json
import os
import sys
from pathlib import Path

candidate = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(candidate))
# The host interpreter's dependency roots ride along: isolated Python deliberately excludes the USER site, and a host
# whose packages live there (a very ordinary `pip install --user`) would otherwise fail every historical case with an
# import error that says nothing about the candidate. The candidate is FIRST; these are only what the candidate's
# binder imports besides itself, and the origin check below still proves whose binder ran.
for root in (part for part in sys.argv[4].split(os.pathsep) if part):
    if root not in sys.path:
        sys.path.append(root)
from tools import cosmos_bind
if not Path(cosmos_bind.__file__).resolve().is_relative_to(candidate):
    raise SystemExit("the candidate binder did not import from the judged candidate")
print(json.dumps(cosmos_bind.bind(Path(sys.argv[2]), sys.argv[3])))
"""


def historical_dependency_roots(python: Path) -> list[Path]:
    """The interpreter's real dependency roots, including the USER site that isolated Python omits.

    ``-I`` implies ``-s``, so a child launched with it cannot import a package installed with ``pip install --user``
    or into any site the interpreter only knows through ``site``. The historical binder runs the candidate's own binder
    under exactly that isolation, so the parent computes what THIS interpreter can actually import and hands the roots
    over explicitly. Nothing is guessed: a root that does not exist is not listed, and the child still proves the
    candidate's binder is the module that ran."""
    roots: list[Path] = []
    try:
        import site
        for value in (*site.getsitepackages(), site.getusersitepackages()):
            path = Path(value)
            if path.is_dir() and path not in roots:
                roots.append(path)
    except Exception:  # an interpreter without site still runs; it simply has no extra roots to offer
        pass
    return roots


def bind_in_process(candidate: Optional[Path], copy: Path, task: str, python: Path, workspace: Path, timeout: float,
                    *, protected_root: Optional[Path], dependency_dirs: list[Path]) -> dict[str, Any]:
    """The historical binding, for a host that has not installed the restricted dispatcher: the CANDIDATE's binder runs
    in a child process and this process stays the trusted parent — it parses what the child returned and compares the
    actual items with its private expectations. A candidate whose binder is absent, raises, does not return in time or
    returns something that is not a binding is a FAILED case: there is no fallback to a binder of the gate's own,
    because a passing gate binder would conceal exactly the candidate defect this case exists to find. It is never used
    when the host requires the protocol (``restricted_dispatch_required``) — an installation is then mandatory and a
    missing worker fails closed — and it is named in the check's tail so the evidence never claims a restricted child
    that did not run."""
    candidate, copy = Path(candidate), Path(copy)
    roots = historical_dependency_roots(Path(python))
    try:
        done = subprocess.run([str(python), "-I", "-B", "-c", BINDER_CHILD, str(candidate), str(copy), task,
                               os.pathsep.join(str(root) for root in roots)],
                              cwd=str(copy), capture_output=True, text=True, errors="replace",
                              timeout=max(timeout, _HISTORICAL_BIND_SECONDS), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"the candidate binder did not return within {max(timeout, _HISTORICAL_BIND_SECONDS):.0f}s") \
            from exc
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "no output").strip()
        raise RuntimeError(f"the candidate binder failed: {detail.splitlines()[-1][-200:] if detail else 'no output'}")
    try:
        reported = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise RuntimeError("the candidate binder returned no binding payload") from exc
    if not isinstance(reported, dict):
        raise RuntimeError("the candidate binder returned no binding payload")
    return reported


def bind_worker() -> tuple[Optional[Callable[..., dict]], Optional[str]]:
    """(binder, None) or (None, why). With an installation, the frozen worker is resolved in one place
    (tools.cosmos_vault.worker_module: COSMOS_VAULT_INSTALL, the protected bundle's tools/, or the rules home's install
    folder) and loaded by absolute path — never as ``tools.cosmos_vault_worker``, which sys.path could resolve to a
    candidate's copy. Without one, a host that requires the protocol fails closed (a missing or drifted worker is a blocked
    case); a host that does not require it runs the historical binder, which executes the case's own candidate binder in
    a child process (never the gate's own, and never inside this privileged process)."""
    from tools import cosmos_vault as vault
    found = vault.worker_module()
    if found["module"] is not None:
        return found["module"].bind_candidate, None
    if vault.restricted_dispatch_required():
        return None, found["why"]
    return bind_in_process, None


def child_python() -> str:
    """The interpreter the restricted child runs (the bundle's python when the installation names one)."""
    from tools import cosmos_vault as vault
    return vault.trusted_host_environment()["holdout_python"]


def child_limits() -> tuple[float, Optional[Path], list[Path]]:
    """(timeout, protected_root, dependency_dirs) from the installation's environment. A missing protected root is a
    blocked case, not an unrestricted child."""
    from tools import cosmos_vault as vault
    limits = vault.trusted_host_environment()
    protected = limits["protected_root"]
    return (float(limits["holdout_timeout"]), Path(protected) if protected else None,
            [Path(part) for part in limits["dependency_dirs"]])


def add_cases(source: Path) -> int:
    """Append reviewer cases to the holdout store (outside the repository). Returns how many were added.

    The store is the reviewer's private evidence, so it is read, compared and written under the copy lock (F-009; R05):
    a case list that cannot be read, is not a list, or holds a malformed case is an error rather than an empty store,
    because silently replacing the private cases with nothing would let a reviewer's whole evidence set disappear."""
    incoming = json.loads(Path(source).read_text(encoding="utf-8"))
    if isinstance(incoming, dict):
        incoming = incoming.get("cases", [])
    if not isinstance(incoming, list):
        raise ValueError("the holdout file must be a JSON list of cases (or {\"cases\": [...]})")
    for case in incoming:
        if not all(k in case for k in ("id", "kind", "project", "task", "expect")) or case["kind"] not in ("binding", "recall"):
            raise ValueError("each case needs id, kind (binding|recall), project, task and expect")
    store = holdout_store()
    with _COPY_LOCK:
        store.parent.mkdir(parents=True, exist_ok=True)
        if store.is_file():
            existing = json.loads(store.read_text(encoding="utf-8"))
            if not isinstance(existing, list):
                raise ValueError(f"the holdout store at {store} is not a list of cases")
        else:
            existing = []
        existing_ids = {case["id"] for case in existing if isinstance(case, dict) and "id" in case}
        added = [case for case in incoming if case["id"] not in existing_ids]
        if added:
            _write_json_atomic(store, existing + added)
    return len(added)


def _write_json_atomic(path: Path, data: Any) -> None:
    """Write beside the target and rename over it: a reader sees the old list or the new one, never half of either."""
    from tools import cosmos_vault as vault
    vault._write_json_atomic(path, data)


MEMORY = "cosmos-memory.jsonl"
WORLD = ".cosmos"

# Deterministic synchronization for every copy step: one copy at a time in this process, so a validation and the copy it
# vouches for are never interleaved by another copy of this gate. It does not defend against another process, which the
# per-object identity pinning below does.
_COPY_LOCK = threading.RLock()


def _is_link(path: Path) -> bool:
    """A symlink, junction or any other reparse point at one path. Read with ``lstat`` semantics, so the check itself
    never follows the link and never reads its target."""
    path = Path(path)
    try:
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            return True
        info = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE)


def _identity(info: os.stat_result) -> tuple[int, int]:
    """(device, object index): which object a stat describes. A replacement puts a different identity here, so a copy can
    tell that what it opened is not what it validated."""
    return info.st_dev, info.st_ino


def _pin_chain(chain: list[Path]) -> tuple[Optional[dict[Path, tuple[int, int]]], Optional[str]]:
    """The identity of every directory a read depends on, taken with ``lstat`` (never following a link). An ancestor that
    is a reparse point, is not a directory, has disappeared, or reads differently the second time is refused: swapping a
    directory for a junction makes every read below it resolve somewhere else while each object's own check still
    matches, so pinning the ancestors is what discloses it."""
    pinned: dict[Path, tuple[int, int]] = {}
    for directory in chain:
        try:
            info = os.lstat(directory)
        except OSError as exc:
            return None, f"the ancestor directory {directory} could not be read ({type(exc).__name__})"
        if getattr(info, "st_file_attributes", 0) & _REPARSE:
            return None, f"the ancestor directory {directory} is a link or reparse point; refused before copying"
        if not stat.S_ISDIR(info.st_mode):
            return None, f"the ancestor directory {directory} is not a directory"
        pinned[Path(directory)] = _identity(info)
    return pinned, None


def _chain_unchanged(chain: list[Path], pinned: dict[Path, tuple[int, int]]) -> Optional[str]:
    """Why the chain changed since it was pinned, or None. Read again after the object's own open (or listing), so an
    ancestor replaced during the step is refused before a single byte is read or handed over."""
    again, why = _pin_chain(chain)
    if why is not None:
        return why
    if again != pinned:
        return "an ancestor directory was replaced during the copy; refused before reading"
    return None


def _read_source(path: Path, chain: Optional[list[Path]] = None) -> tuple[Optional[bytes], Optional[str]]:
    """Read through stable ancestor handles, sharing the capture reader's no-follow primitive.

    Windows holds directory handles that deny replacement while the file is opened. POSIX opens the leaf relative to
    no-follow directory descriptors. The checked file identity must match the opened object; an ancestor swap followed
    by restoration cannot make a private file pass a before/after pathname comparison. ``chain`` remains accepted for
    callers traversing a tree, but the reader pins the complete ancestor path independently.
    """
    from tools.cosmos_vault_worker import read_pinned
    return read_pinned(Path(path))


def _list_source(path: Path, chain: Optional[list[Path]] = None) -> tuple[Optional[list[os.DirEntry]], Optional[str]]:
    """Validate one source directory and list it as one step. What was validated is what is listed: the directory's
    identity is taken again after the listing, and a link at either reading, a special object, or a different identity
    between the two is refused instead of walked. The ancestor directories the listing resolves through are pinned
    before it and read again after it, for the same reason a file's are: a swapped ancestor is a directory the copy
    never entered."""
    path = Path(path)
    chain = [Path(part) for part in (chain or [])]
    pinned, why = _pin_chain(chain)
    if why is not None:
        return None, f"{path.name} was listed through a replaced ancestor directory ({why}); refused"
    try:
        validated = os.lstat(path)
    except OSError as exc:
        return None, f"{path.name} could not be read through its pinned ancestor directory ({type(exc).__name__}); replaced ancestor directory refused"
    if getattr(validated, "st_file_attributes", 0) & _REPARSE:
        # a directory that is a reparse point is the ancestor of everything below it: naming it as one is what makes a
        # sub-tree re-root (or a swap between the check and the listing) a refusal instead of a walk
        return None, (f"{path}: a replaced ancestor directory {path.name} is a link or reparse point; refused before "
                      f"copying")
    if not stat.S_ISDIR(validated.st_mode):
        return None, f"{path.name} is not a directory"
    try:
        from tools.cosmos_vault_worker import pinned_parent
        with pinned_parent(path / "__cosmos_listing__") as directory:
            entries = list(os.scandir(path if directory is None else directory))
            # DirEntry metadata is captured while its directory descriptor/handle is held. On POSIX its path is only
            # the basename, so callers reconstitute source/name rather than trusting entry.path.
            for entry in entries:
                entry.stat(follow_symlinks=False)
            listed = os.lstat(path)
    except OSError as exc:
        return None, f"{path.name}: replaced ancestor directory or denied listing; refused ({type(exc).__name__})"
    why = _chain_unchanged(chain, pinned)
    if why is not None:
        return None, f"{path.name} was listed through a replaced ancestor directory ({why}); refused"
    if _identity(listed) != _identity(validated) or getattr(listed, "st_file_attributes", 0) & _REPARSE:
        return None, f"{path.name} was replaced between the check and the listing; refused"
    return entries, None


def copy_project(project: Path, dest: Path) -> tuple[bool, str]:
    """A read-only copy: a local clone (committed files) plus the Cosmos world state. Returns (copied, why). A project that
    cannot be copied never becomes a quiet omission: the caller fails a required case and may skip only an optional one.

    Every project input is checked for a link BEFORE it is copied: a link in the manifest, the memory file or the world
    state would make the copy itself follow it, and the private target's bytes would already be inside the workspace
    before any scan of the copy could refuse them. A link is therefore a refusal, not a finding."""
    manifest, memory, state = project / MANIFEST, project / MEMORY, project / WORLD
    if _is_link(project):
        # the clone and every input below it resolve through the project directory itself: a junction there would
        # make the local clone read (and hand over) whatever it points at, so it is refused before any copy
        return False, "the project itself is a link or reparse point; refused before copying"
    for source in (manifest, memory, state, project / ".git"):
        if not os.path.lexists(source):
            continue  # absent inputs are optional: not every project remembers or is attached yet
        if _is_link(source):
            return False, f"the project input {source.name} is a link or reparse point; refused before copying"
    if not manifest.is_file():
        return False, "the project is not attached to Cosmos (no cosmos.environment.json)"
    if os.path.lexists(state) and not state.is_dir():
        return False, "the Cosmos world state is not a directory"
    if os.path.lexists(memory) and not memory.is_file():
        return False, "the Cosmos memory is not a file"
    # the clone resolves through the project directory itself, so it is pinned across the clone: a directory swapped for
    # a junction while the copy works would hand over whatever it points at, and only the identity read again afterwards
    # discloses it
    pinned, why = _pin_chain([project])
    if why is not None:
        return False, f"the clone would be read through a replaced ancestor directory ({why}); refused"
    try:
        subprocess.run(["git", "clone", "-q", "--local", "--no-hardlinks", str(project), str(dest)], check=True,
                       timeout=300, capture_output=True, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, "the local clone timed out"
    except (subprocess.CalledProcessError, OSError) as exc:
        detail = ""
        if isinstance(exc, subprocess.CalledProcessError):
            stderr = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            low = stderr.lower()
            if "dubious ownership" in low:
                detail = "; dubious ownership"
            elif "permission denied" in low or "access is denied" in low:
                detail = "; permission denied"
        return False, f"the local clone failed ({type(exc).__name__}{detail})"
    why = _chain_unchanged([project], pinned)
    if why is not None:
        return False, f"the clone was read through a replaced ancestor directory ({why}); refused"
    for source in (manifest, memory):
        if os.path.lexists(source):
            # the project directory is the ancestor this read resolves through, so it is pinned with the file
            refused = _copy_plain(source, dest / source.name, [project])
            if refused:
                return False, refused
    if state.is_dir():
        refused = safe_copy_tree(state, dest / WORLD)
        if refused:
            return False, f"the Cosmos world state was refused: {refused[0]}"
    unsafe = unsafe_entries(dest)
    if unsafe:
        return False, f"the project copy contains a link or special file ({len(unsafe)})"
    return True, ""


def _copy_plain(source: Path, dest: Path, chain: Optional[list[Path]] = None) -> Optional[str]:
    """Copy one ordinary input (the manifest, the memory file) under the copy lock, as one validate-and-read step, so a
    replacement between the check and the read is refused and its bytes never reach the destination. ``chain`` names
    the ancestor directories the read resolves through and pins them with the file."""
    source, dest = Path(source), Path(dest)
    with _COPY_LOCK:
        content, why = _read_source(source, chain)
    if content is None:
        return why or f"{source.name} could not be copied"
    try:
        dest.write_bytes(content)
    except OSError as exc:
        return f"{source.name} could not be copied ({type(exc).__name__})"
    return None


def _link_like(entry: os.DirEntry) -> bool:
    """A symlink, junction, mount point or any other reparse point: never followed, never copied. Read with
    ``follow_symlinks=False`` so the test itself cannot touch the target."""
    try:
        if entry.is_symlink():
            return True
        info = entry.stat(follow_symlinks=False)
    except OSError:
        return True  # unreadable is unsafe
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE)


def unsafe_entries(root: Path) -> list[str]:
    """Every link, reparse point or special file below ``root`` (the root included). A candidate-controlled link is an
    escape attempt: it must be refused BEFORE a copy follows it, because a copy that followed it already disclosed the
    target's bytes and no later validation can undo that."""
    root = Path(root)
    if _is_link(root):  # a junction is not a symlink, and a mount or a placeholder is neither: the attribute is the check
        return [str(root)]
    found: list[str] = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            found.append(str(current))
            continue
        for entry in entries:
            if _link_like(entry):
                found.append(entry.path)
            elif entry.is_dir(follow_symlinks=False):
                stack.append(Path(entry.path))
            elif not entry.is_file(follow_symlinks=False):
                found.append(entry.path)  # a device, fifo or socket is never an input
    return found


def safe_copy_tree(source: Path, dest: Path) -> list[str]:
    """Copy ``source`` into ``dest`` under the copy lock, and validate and read each source object as one step: every
    object's identity is pinned from its check to its open, and so is every directory the read or the listing resolves
    through, so a replacement between the two is refused and its bytes never reach the destination. Returns the refused
    entries (empty on success); a refusal leaves a partial copy that is never handed over."""
    source, dest = Path(source), Path(dest)
    if _is_link(dest):
        return [f"{dest} (the destination is a link or reparse point)"]
    with _COPY_LOCK:
        dest.mkdir(parents=True, exist_ok=True)
        return _copy_tree_locked(source, dest, [])


def _copy_tree_locked(source: Path, dest: Path, ancestors: Optional[list[Path]] = None) -> list[str]:
    """The copy itself (the caller holds the lock): every directory and every file is validated and read as one step,
    with the directory chain pinned: ``ancestors`` are the directories ``source`` itself was reached through, so a
    replacement of any of them (at any depth below the validated root) is refused instead of copied through."""
    ancestors = [Path(part) for part in (ancestors or [])]
    entries, why = _list_source(source, ancestors)
    if entries is None:
        return [f"{source} ({why})"]
    chain = [*ancestors, source]  # what the objects below ``source`` resolve through
    refused: list[str] = []
    for entry in entries:
        try:
            if _link_like(entry):
                refused.append(f"{entry.path} (a link or reparse point; refused before copying)")
                continue
            target = dest / entry.name
            if entry.is_dir(follow_symlinks=False):
                if _is_link(target):
                    refused.append(f"{target} (the destination is a link or reparse point)")
                    continue
                target.mkdir(parents=True, exist_ok=True)
                refused.extend(_copy_tree_locked(source / entry.name, target, chain))
            elif entry.is_file(follow_symlinks=False):
                content, why = _read_source(source / entry.name, chain)
                if content is None:
                    refused.append(f"{entry.path} ({why})")
                else:
                    target.write_bytes(content)
            else:
                refused.append(entry.path)  # a device, fifo or socket is never an input
        except OSError as exc:
            refused.append(f"{entry.path} ({type(exc).__name__})")
    return refused


def copy_candidate(root: Optional[str], dest: Path) -> tuple[Optional[Path], str]:
    """A disposable copy of the candidate's ``tools/`` below this case's own workspace: the child's sys.path root. Only a
    copy enters the child; the gate's runtime tree and the owner's checkout are never handed over. A link, junction or
    reparse point anywhere in the candidate is refused BEFORE it is copied: post-copy validation cannot undo disclosure.

    When ``root`` is None (a historical, unprotected invocation that does not supply ``candidate_root``), fall back to
    the current working directory's ``tools/`` so the holdout can still run from the candidate's tree. Protected
    dispatch always supplies an explicit ``candidate_root`` and rejects a missing one before running the candidate;
    it never silently substitutes the trusted parent's tree. Candidate-origin validation (links, reparse points,
    copy-time changes) still applies in every case.
    """
    source = Path(root) / "tools" if root else None
    if source is None or not source.is_dir():
        if root is None:
            fallback = Path.cwd() / "tools"
            if fallback.is_dir():
                source = fallback
            else:
                return None, "the candidate's tools/ could not be found"
        else:
            return None, "the candidate's tools/ could not be found"
    unsafe = unsafe_entries(source)
    if unsafe:
        return None, f"the candidate contains a link or reparse point ({Path(unsafe[0]).name}); refused before copying"
    dest.mkdir(parents=True, exist_ok=True)
    refused = safe_copy_tree(source, dest / "tools")
    if refused:
        return None, f"the candidate changed while it was copied ({Path(refused[0]).name}); refused"
    # X-169: a namespace-only tools/ (no __init__.py) loses to any regular tools package later on sys.path, such as an
    # installed cosmos-platform wheel. Make the DISPOSABLE COPY a regular package so it wins at sys.path[0]; the source
    # candidate is never touched, and BINDER_CHILD's origin check still proves the binder ran from this copy.
    if (dest / "tools").is_dir() and not (dest / "tools" / "__init__.py").exists():
        (dest / "tools" / "__init__.py").write_text("", encoding="utf-8")
    return dest, ""


def validate_binding(case_id: str, reported: Any, expect: list[str], absent: list[str]) -> tuple[str, str]:
    """The parent-side verdict (F-009; H-06). The child returns the binding it produced; the parent compares the ACTUAL
    items with its private expectations. A digest, a count, a boolean or a hash claim is never proof: only items the parent
    can read can be compared. Pure: no file is read or written here."""
    if not isinstance(reported, dict):
        return "fail", f"{case_id}: the child returned no binding payload ({type(reported).__name__})"
    items = reported.get("items")
    if not isinstance(items, list):
        return "fail", f"{case_id}: the binding payload has no items"
    for claim in ("sha256", "digest", "hash", "count", "passed"):
        if claim in reported and not items:
            return "fail", f"{case_id}: the child returned a {claim} claim instead of a binding: only actual items can " \
                           "be compared with the expectations"
    found = " ".join(
        " ".join(str(item.get(k) or "") for k in ("ref", "statement", "source"))
        for item in items if isinstance(item, dict)
    )
    missing = [e for e in expect if e.lower() not in found.lower()]
    unwanted = [a for a in absent if a.lower() in found.lower()]
    if missing or unwanted:
        return "fail", f"{case_id}: expected item missing ({len(missing)}) or excluded item present ({len(unwanted)})"
    return "pass", ""


_SCRATCH_TEMPLATES: dict[Path, dict[Optional[str], tuple[Optional[Path], str]]] = {}
_SCRATCH_TEMPLATES_LOCK = threading.Lock()


@contextmanager
def _scratch_candidate_cache(scratch: Path, enabled: bool = True):
    """Share one validated candidate copy per multi-case holdout/real-projects run while keeping per-case workspaces isolated."""
    if not enabled:
        yield
        return
    key = Path(scratch).resolve()
    with _SCRATCH_TEMPLATES_LOCK:
        _SCRATCH_TEMPLATES.setdefault(key, {})
    try:
        yield
    finally:
        with _SCRATCH_TEMPLATES_LOCK:
            _SCRATCH_TEMPLATES.pop(key, None)


def _copy_candidate_for_case(candidate_root: Optional[str], scratch: Path, dest: Path) -> tuple[Optional[Path], str]:
    key = Path(scratch).resolve()
    with _SCRATCH_TEMPLATES_LOCK:
        bucket = _SCRATCH_TEMPLATES.get(key)
        if bucket is None:
            return copy_candidate(candidate_root, dest)
        cached = bucket.get(candidate_root)
        if cached is None:
            tmpl_dest = Path(scratch) / f"_candidate_template_{len(bucket)}"
            cached = copy_candidate(candidate_root, tmpl_dest)
            bucket[candidate_root] = cached
    template, why = cached
    if template is None:
        return None, why
    shutil.copytree(template, dest, symlinks=True, copy_function=shutil.copy2)
    return dest, ""


def _case_workspace(scratch: Path, case_id: str) -> Path:
    """A fresh workspace for one case: no earlier child can have modified what the next case is handed."""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(case_id))[:40] or "case"
    workspace = scratch / f"{safe}-{abs(hash(str(case_id))) % 10**8}"
    workspace.mkdir(parents=True, exist_ok=False)
    return workspace


def run_case(case: dict[str, Any], scratch: Path, bind: Optional[Callable[..., dict]] = None,
             blocked: Optional[str] = None, candidate_root: Optional[str] = None) -> tuple[str, str]:
    """(status, reason): pass, fail, blocked or skipped. The reason never contains the task text. Only the project copy,
    the candidate copy and the task cross into the restricted child; the parent alone reads the expectations. Each case
    gets its own workspace and its own candidate and project copies, so a child that modifies its copy cannot change what
    the next case sees.

    A required project that is absent or cannot be copied fails that case. Only a case explicitly marked ``optional``
    may be skipped. Thus a passing neighbouring case cannot hide missing required coverage."""
    project = Path(case["project"])
    optional = bool(case.get("optional"))
    if not project.is_dir():
        return ("skipped" if optional else "fail"), f"{case['id']}: {'optional' if optional else 'required'} project is not present on this machine"
    from tools import cosmos_vault as vault
    if candidate_root is None and vault.restricted_dispatch_required():
        return "fail", f"{case['id']}: protected dispatch requires a candidate root; refused before running the candidate"
    if bind is None:
        bind, why = bind_worker()
    if bind is None:
        return "blocked", f"{case['id']}: {blocked or why or 'the restricted binding worker is unavailable'}"
    historical = bind is bind_in_process
    if historical:
        timeout, protected, dependencies, python = 0.0, None, [], Path(sys.executable)
    else:
        timeout, protected, dependencies = child_limits()
        python = Path(child_python())
        if protected is None:
            return "blocked", f"{case['id']}: the installation does not name the protected root (COSMOS_VAULT_PROTECTED_ROOT)"
    workspace = _case_workspace(scratch, case["id"])
    copy = workspace / "project"
    copied, why = copy_project(project, copy)
    if not copied:
        reason = f"{case['id']}: the required project could not be copied ({why})"
        return ("skipped", f"{case['id']}: optional project not copied ({why})") if optional else ("fail", reason)
    candidate, why = _copy_candidate_for_case(candidate_root, scratch, workspace / "candidate")
    if candidate is None:
        return "fail", f"{case['id']}: {why}"
    try:
        reported = bind(candidate, copy, case["task"], python, workspace, timeout,
                        protected_root=protected, dependency_dirs=dependencies)
    except Exception as exc:  # a failed capture is a failed case, never a pass
        path = "historical binding" if historical else "restricted binding"
        return "fail", f"{case['id']}: the {path} failed: {type(exc).__name__}: {str(exc)[:120]}"
    return validate_binding(case["id"], reported, case["expect"], case.get("absent", []))


def _dispatch_name() -> str:
    """Which binder a case uses, for the check's evidence: the installation's restricted worker, the historical in-process
    binder (no installation is declared and the host does not require the protocol), or blocked (the protocol is required and
    no worker is installed)."""
    from tools import cosmos_vault as vault
    found = vault.worker_module()
    if found["module"] is not None:
        return "restricted worker"
    return "blocked (the protocol is required)" if vault.restricted_dispatch_required() else "historical (no installation)"


_COUNTER_KEYS = ("ran", "passed", "failed", "blocked", "skipped")


def _validated_summary(counts: Any) -> tuple[dict[str, Any], Optional[str]]:
    """The summary this parent prints is the only thing the gate reads, so it is validated before it is printed: a wrong
    shape, a counter that is not a non-negative number, or counters that do not add up (``ran`` must equal the cases
    judged) is reported as an error — the gate treats an error as a failure — instead of a quiet pass. Returns
    (summary, why); a pure function so the rule is testable without a run."""
    if not isinstance(counts, dict):
        return {"error": f"the holdout summary is not an object ({type(counts).__name__})"}, "wrong shape"
    for key in _COUNTER_KEYS:
        value = counts.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return {**counts, "error": f"the holdout counter {key} is not a non-negative number"}, f"counter {key}"
    if counts["ran"] != counts["passed"] + counts["failed"] + counts["blocked"]:
        return {**counts, "error": "the holdout counters do not add up: ran must equal the cases judged"}, "counters"
    return counts, None


def main(argv: list[str]) -> int:
    spec = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    cases = list(spec.get("cases", []))
    cases += [{"id": p["name"], "kind": "binding", "project": p["path"], "task": p["task"],
               "expect": p.get("expect", []), "optional": bool(p.get("optional", False))}
              for p in spec.get("projects", [])]
    candidate_root = spec.get("candidate_root")
    counts = {"ran": 0, "passed": 0, "failed": 0, "blocked": 0, "skipped": 0, "dispatch": _dispatch_name(),
              "reasons": [], "durations": {}}
    status_keys = {"pass": "passed", "fail": "failed", "blocked": "blocked", "skipped": "skipped"}
    scratch = Path(tempfile.mkdtemp(prefix="cosmos-holdout-"))
    try:
        with _scratch_candidate_cache(scratch, enabled=len(cases) > 1):
            for case in cases:
                case_id = case["id"]
                case_started = time.time()
                try:
                    status, reason = run_case(case, scratch, candidate_root=candidate_root)
                except Exception as exc:  # one broken case never aborts the rest of the run
                    status, reason = "fail", f"{case_id}: the case could not run: {type(exc).__name__}"
                counts["durations"][case_id] = round(time.time() - case_started, 3)
                key = status_keys.get(status)
                if key is None:  # an unknown verdict is a failure: the summary has no quiet place for it
                    key, status = "failed", "fail"
                counts[key] += 1
                if status == "skipped":
                    counts["reasons"].append(reason)
                    continue
                counts["ran"] += 1
                if status != "pass":
                    counts["reasons"].append(reason)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    summary, problem = _validated_summary(counts)
    print(json.dumps(summary))
    # The parent's own process result is part of the evidence (R12): a run that judged a case is not a clean pass, and
    # a summary that cannot be validated is published as an error the gate refuses. A clean pass is the only zero exit.
    if problem is not None:
        return 2
    return 1 if (counts["failed"] or counts["blocked"]) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
