"""The gate is fast (F-015, owner directive 2026-10-12). Two first cuts, both in tools/cosmos_gate.run_checks:

* independent required checks run in parallel (PARALLEL threads). The popup check samples the screen, so it runs alone,
  after the others (SERIAL_CLASSES). Every check already uses its own temporary folder and, since X-010, its own port;
* a passing result is re-used when the check's inputs are byte-identical to a check that passed before. The inputs are
  the files under the check's path filter (the whole tree for an always-check), the check's own code (its test module or
  script and what that imports from the tree, X-040), the check's command, the interpreter, the gate's own code
  (tools/cosmos_gate*.py) and the profile. A failing or timed-out result is never re-used, nor is the popup check, nor
  the built-in repo-write guard.

Known limit (the same as the gate's path selection): a check that imports code outside its own path filter is keyed on
the filter's files. Such a check is re-run whenever its filter files change, and a change elsewhere is what the path filter
already tells the gate not to select.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from tools import cosmos_proc as subprocess

# Measured on the owner's 8-core machine (2026-10-12): parallel with the exclusive lane is now the measured win on the
# target machine, and reuse holds on top of it. The exclusive PowerShell demos still run in a single serial lane, so
# protected installs are not affected.
PARALLEL = 4
SERIAL_CLASSES = ("popup",)  # the popup check samples the screen
NEVER_REUSED = ("popup", "guard")  # the screen and the built-in guard are judged on every run


def exclusive(step: dict) -> bool:
    """True for a check that must run alone, apart from every other check: the popup check samples the screen. It runs
    after the pool, never beside a demo that draws on the screen.

    The PowerShell demos used to be exclusive because they installed into one shared venv and could race each other.
    They no longer are: the shared venv is pre-warmed once before the pool (``prewarm_demo_venv``) and each demo gets its
    own work folder, port and home, so the demos run in the same bounded pool as every other check (F-015 Phase 1)."""
    return step.get("class") in SERIAL_CLASSES


def demo_install(step: dict) -> bool:
    """True for a check that runs a PowerShell demo through ``Use-DemoVenv`` (scripts/demo/demo_common.ps1). This is the
    venv's user, independent of ``exclusive``: the demos share the two-layer install, the popup check does not."""
    return any(str(part).lower().endswith(".ps1") for part in step.get("argv") or [])


_CACHE_MISSING = object()
_HEAD_ROOT_TREES_MAX = 128
_CLEAN_HEAD_TREES_MAX = 128
_COMMIT_TREE_CACHE_MAX = 64
_GATE_HASHES_CACHE_MAX = 64
_IMPORTS_CACHE_MAX = 4096
_COMMAND_ID_CACHE_MAX = 128
_DEP_PROBE_CACHE_MAX = 256
_BUILTIN_EXT_CACHE_MAX = 128
_BLOB_SHA256_CACHE_MAX = 4096
_TRUSTED_OWN_CACHE_MAX = 128
_CLEAN_TOOLS_DIGEST_MAX = 64


def _bounded_get(cache: dict[Any, Any], key: Any) -> Any:
    """Return cached value while promoting ``key`` to MRU, or ``_CACHE_MISSING`` when absent (caller holds lock)."""
    val = cache.get(key, _CACHE_MISSING)
    if val is _CACHE_MISSING:
        return _CACHE_MISSING
    if len(cache) > 1:
        cache.pop(key)
        cache[key] = val
    return val


def _bounded_put(cache: dict[Any, Any], key: Any, value: Any, max_entries: int) -> None:
    """Insert or refresh ``key -> value`` as MRU and evict oldest entries above ``max_entries`` (caller holds lock)."""
    if max_entries <= 0:
        return
    if key in cache:
        cache.pop(key)
    cache[key] = value
    while len(cache) > max_entries:
        cache.pop(next(iter(cache)))


_ZERO_INDEX_HASH = b"\x00" * 20
_SAFE_INDEX_EXTENSIONS = (b"TREE", b"REUC", b"UNTR", b"EOIE", b"IEOT")
_HEAD_ROOT_TREES: dict[tuple[str, str], str] = {}


def _tracked_tree_matches_index(project: Path, idx_mtime_ns: int, entries: list[Any]) -> bool:
    """Return True iff every tracked regular file matches its index stat (and raw blob hash if racily near index mtime)."""
    import stat

    racy_cutoff_ns = idx_mtime_ns - 30_000_000
    proj_str = str(project)
    for item in entries:
        path, sha_b, idx_cns, idx_mns, idx_sz = item[:5]
        full = os.path.join(proj_str, path)
        try:
            st = os.lstat(full)
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
            return False
        if st.st_size != idx_sz or st.st_mtime_ns != idx_mns:
            return False
        if st.st_ctime_ns != idx_cns or st.st_mtime_ns >= racy_cutoff_ns:
            try:
                with open(full, "rb") as handle:
                    raw = handle.read()
            except OSError:
                return False
            if hashlib.sha1(f"blob {len(raw)}\x00".encode("ascii") + raw).digest() != sha_b:
                return False
    return True


def _git_dir_of(worktree: Path) -> Optional[Path]:
    import stat

    dotgit = worktree / ".git"
    try:
        st_dot = os.lstat(dotgit)
    except OSError:
        return None
    if stat.S_ISLNK(st_dot.st_mode) or (getattr(st_dot, "st_file_attributes", 0) & 0x400):
        return None
    if stat.S_ISDIR(st_dot.st_mode):
        return dotgit
    if stat.S_ISREG(st_dot.st_mode):
        try:
            raw = dotgit.read_text(encoding="utf-8", errors="strict").strip()
        except OSError:
            return None
        if not raw.startswith("gitdir:"):
            return None
        gdir = Path(raw[7:].strip())
        if not gdir.is_absolute():
            gdir = (worktree / gdir).resolve()
        return gdir
    return None


def _common_git_dir_of(gdir: Path) -> Optional[Path]:
    commondir_file = gdir / "commondir"
    if not commondir_file.is_file():
        return gdir
    try:
        cdir = Path(commondir_file.read_text(encoding="utf-8").strip())
        return cdir if cdir.is_absolute() else (gdir / cdir).resolve()
    except OSError:
        return None


def _resolve_head_oid(worktree: Path) -> Optional[str]:
    import re as _re

    gdir = _git_dir_of(worktree)
    if gdir is None:
        return None
    try:
        head = (gdir / "HEAD").read_text(encoding="utf-8", errors="strict").strip()
    except OSError:
        return None
    if _re.fullmatch(r"[0-9a-f]{40}", head):
        return head
    if not head.startswith("ref: "):
        return None
    refname = head[5:].strip()
    common = _common_git_dir_of(gdir)
    if common is None:
        return None
    for base in (gdir, common):
        loose = base.joinpath(*refname.split("/"))
        try:
            sha = loose.read_text(encoding="utf-8").strip()
            if _re.fullmatch(r"[0-9a-f]{40}", sha):
                return sha
        except OSError:
            pass
    try:
        for line in (common / "packed-refs").read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#") or line.startswith("^"):
                continue
            sha, _, ref = line.partition(" ")
            if ref == refname and _re.fullmatch(r"[0-9a-f]{40}", sha):
                return sha
    except OSError:
        pass
    return None


def _read_git_index(worktree: Path, *, with_stats: bool = False, with_meta: bool = False):
    """Parse git index v2/v3/v4 directly to avoid spawning `git ls-files` or `git status` on clean trees.
    Returns None on any unsupported extension, split-index, unmerged/intent-to-add flag, symlink, or checksum mismatch so callers fall back to git."""
    import hashlib
    import stat
    import struct

    gdir = _git_dir_of(worktree)
    if gdir is None:
        return None
    idx = gdir / "index"
    try:
        st_idx = os.lstat(idx)
        if not stat.S_ISREG(st_idx.st_mode) or (getattr(st_idx, "st_file_attributes", 0) & 0x400):
            return None
        data = idx.read_bytes()
    except OSError:
        return None
    if len(data) < 32 or data[:4] != b"DIRC":
        return None
    ver, count = struct.unpack_from(">II", data, 4)
    if ver not in (2, 3, 4):
        return None
    trailer = data[-20:]
    if trailer != _ZERO_INDEX_HASH and hashlib.sha1(data[:-20]).digest() != trailer:
        return None
    pos = 12
    prev = b""
    entries = []
    root_tree_sha: Optional[str] = None
    limit = len(data) - 20
    want_stats = with_stats or with_meta
    try:
        for _ in range(count):
            start = pos
            if pos + 62 > limit:
                return None
            cs, cns, ms, mns, _dev, _ino, mode, _uid, _gid, size, sha_b, flags = struct.unpack_from(
                ">IIIIIIIIII20sH", data, pos
            )
            pos += 62
            if flags & 0x3000:
                return None
            if flags & 0x4000:
                if ver < 3 or pos + 2 > limit:
                    return None
                ext_flags = struct.unpack_from(">H", data, pos)[0]
                pos += 2
                if ext_flags:
                    return None
            if ver == 4:
                b = data[pos]
                pos += 1
                strip = b & 0x7F
                while b & 0x80:
                    b = data[pos]
                    pos += 1
                    strip = ((strip + 1) << 7) | (b & 0x7F)
                nul = data.index(0, pos)
                suf = data[pos:nul]
                pos = nul + 1
                pb = (prev[:len(prev) - strip] if strip else prev) + suf
                prev = pb
            else:
                nul = data.index(0, pos)
                pb = data[pos:nul]
                pos = start + ((nul - start + 8) & ~7)
            path = pb.decode("utf-8")
            if want_stats:
                if (flags & 0x8000) or mode not in (0o100644, 0o100755):
                    return None
                cns_tot = cs * 1_000_000_000 + cns
                mns_tot = ms * 1_000_000_000 + mns
                if with_meta:
                    entries.append((path, sha_b, cns_tot, mns_tot, size, mode))
                else:
                    entries.append((path, sha_b, cns_tot, mns_tot, size))
            else:
                entries.append((path, sha_b.hex()))
        while pos < limit:
            if pos + 8 > limit:
                return None
            sig = data[pos:pos + 4]
            elen = struct.unpack_from(">I", data, pos + 4)[0]
            if sig == b"link" or not (sig in _SAFE_INDEX_EXTENSIONS or (97 <= sig[0] <= 122)):
                return None
            if sig == b"TREE" and with_meta and pos + 9 <= limit and data[pos + 8] == 0:
                end_ext = min(pos + 8 + elen, limit)
                nl = data.find(b"\n", pos + 9, end_ext)
                if nl != -1 and nl + 21 <= end_ext:
                    cnt_tok = data[pos + 9:nl].partition(b" ")[0]
                    try:
                        if int(cnt_tok) >= 0:
                            root_tree_sha = data[nl + 1:nl + 21].hex()
                    except ValueError:
                        pass
            pos += 8 + elen
    except (ValueError, IndexError, UnicodeDecodeError, struct.error):
        return None
    if pos != limit:
        return None
    if with_meta:
        return st_idx.st_mtime_ns, root_tree_sha, entries
    return (st_idx.st_mtime_ns, entries) if with_stats else entries


def tree_entries(worktree: Path) -> Optional[list[tuple[str, str]]]:
    """(path, blob) of every tracked file of the worktree's index, which is the checked head. None when the folder is
    not a git worktree: its inputs cannot be fingerprinted, so nothing is re-used there."""
    parsed = _read_git_index(worktree, with_stats=False)
    if parsed is not None:
        return parsed
    done = subprocess.run(["git", "-C", str(worktree), "ls-files", "-s"], capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        return None
    entries: list[tuple[str, str]] = []
    for line in done.stdout.splitlines():
        meta, _, path = line.partition("\t")
        parts = meta.split()
        if len(parts) >= 2 and path:
            entries.append((path, parts[1]))
    return entries


_COMMIT_TREE_CACHE: dict[tuple[str, str], list[tuple[str, str]]] = {}
_COMMIT_TREE_LOCK = threading.Lock()


def _commit_git_dir(repo: Path) -> Optional[Path]:
    dotgit = Path(repo) / ".git"
    if (dotgit / "objects").is_dir():
        return dotgit
    if (Path(repo) / "objects").is_dir():
        return Path(repo)
    return _git_dir_of(Path(repo))


def commit_tree_entries(cache: Path, sha: str) -> Optional[list[tuple[str, str]]]:
    """Return sorted ``[(path, blob_sha), ...]`` directly from ``cache`` at commit ``sha`` without checking it out."""
    gdir = _commit_git_dir(cache)
    if gdir is None:
        return None
    sha_hex = re.fullmatch(r"[0-9a-f]{40,64}", str(sha))
    cache_key: Optional[tuple[str, str]] = (os.path.normcase(os.path.abspath(str(gdir))), str(sha)) if sha_hex else None
    if cache_key is not None:
        with _COMMIT_TREE_LOCK:
            cached = _bounded_get(_COMMIT_TREE_CACHE, cache_key)
        if cached is not _CACHE_MISSING:
            return list(cached)
    done = subprocess.run(["git", "--git-dir", str(gdir), "ls-tree", "-r", "-z", sha],
                          capture_output=True, timeout=300, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        return None
    entries: list[tuple[str, str]] = []
    for rec in done.stdout.split(b"\x00"):
        if not rec:
            continue
        meta, _, path_b = rec.partition(b"\t")
        parts = meta.split(b" ")
        if len(parts) >= 3 and parts[1] == b"blob" and path_b:
            entries.append((path_b.decode("utf-8"), parts[2].decode("ascii")))
    entries.sort(key=lambda item: item[0].encode("utf-8"))
    if cache_key is not None:
        with _COMMIT_TREE_LOCK:
            _bounded_put(_COMMIT_TREE_CACHE, cache_key, list(entries), _COMMIT_TREE_CACHE_MAX)
    return entries


def git_blob_reader(cache: Path) -> Optional[Callable[[str], Optional[bytes]]]:
    """Return a cached reader for immutable git blob objects inside ``cache``."""
    gdir = _commit_git_dir(cache)
    if gdir is None:
        return None
    memo: dict[str, Optional[bytes]] = {}
    memo_lock = threading.Lock()

    def _read_blob(oid: str) -> Optional[bytes]:
        with memo_lock:
            if oid in memo:
                return memo[oid]
        done = subprocess.run(["git", "--git-dir", str(gdir), "cat-file", "blob", oid],
                              capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        raw: Optional[bytes] = done.stdout if done.returncode == 0 else None
        with memo_lock:
            memo[oid] = raw
        return raw

    return _read_blob


_GATE_HASHES_CACHE: dict[str, tuple[tuple[tuple[str, int, int, int], ...], list[list[str]]]] = {}
_GATE_HASHES_LOCK = threading.Lock()


def gate_hashes(code_root: Path) -> list[list[str]]:
    """The gate's own code, as the run uses it: the tools/cosmos_gate* files, by name and content."""
    paths = sorted((code_root / "tools").glob("cosmos_gate*.py"))
    stats = []
    racy_cutoff = time.time_ns() - 30_000_000
    cacheable = True
    for path in paths:
        st = path.stat()
        if st.st_mtime_ns >= racy_cutoff:
            cacheable = False
        stats.append((path.name, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
    stats_key = tuple(stats)
    cache_key = os.path.normcase(os.path.abspath(str(code_root)))
    if cacheable:
        with _GATE_HASHES_LOCK:
            cached = _bounded_get(_GATE_HASHES_CACHE, cache_key)
        if cached is not _CACHE_MISSING and cached[0] == stats_key:
            return [list(item) for item in cached[1]]
    result = [[path.name, hashlib.sha256(path.read_bytes()).hexdigest()] for path in paths]
    if cacheable:
        with _GATE_HASHES_LOCK:
            _bounded_put(_GATE_HASHES_CACHE, cache_key, (stats_key, [list(item) for item in result]),
                         _GATE_HASHES_CACHE_MAX)
    return result


def _module_files(name: str, by_path: dict[str, str]) -> list[str]:
    """The tracked files a dotted module name can be: a/b/c.py or a/b/c/__init__.py."""
    base = name.replace(".", "/")
    return [path for path in (base + ".py", base + "/__init__.py") if path in by_path]


_IMPORTS: dict[tuple[str, str], list[str]] = {}  # (path, blob) -> the dotted module names the file imports
_IMPORTS_LOCK = threading.Lock()


_STATEMENT_ATTRS = ("body", "orelse", "finalbody", "handlers", "cases")


def _imports_of(path: str, blob: str, worktree: Optional[Path],
                blob_reader: Optional[Callable[[str], Optional[bytes]]] = None) -> list[str]:
    """The dotted module names a tracked Python file imports. Parsed once per file content (the blob names the content)."""
    key = (path, blob)
    with _IMPORTS_LOCK:
        cached = _bounded_get(_IMPORTS, key)
    if cached is not _CACHE_MISSING:
        return list(cached)
    names: list[str] = []
    text = ""
    if blob_reader is not None:
        raw = blob_reader(blob)
        if raw is not None:
            try:
                text = raw.decode("utf-8")
            except ValueError:
                text = ""
    elif worktree is not None:
        try:
            text = (worktree / path).read_text(encoding="utf-8")
        except (OSError, ValueError):
            text = ""
    if "import" in text:
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            tree = None  # kept as an input of its importer, not followed
        if tree is not None:
            stack: list[Any] = list(tree.body)
            while stack:
                node = stack.pop()
                if isinstance(node, ast.Import):
                    names += [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    if node.level:
                        package = ".".join(Path(path).parts[:-1])
                        try:
                            module = importlib.util.resolve_name("." * node.level + module, package)
                        except (ImportError, ValueError):
                            continue  # invalid relative imports cannot produce a passing check
                    if module:
                        names += [module] + [f"{module}.{alias.name}" for alias in node.names]
                else:
                    for attr in _STATEMENT_ATTRS:
                        children = getattr(node, attr, None)
                        if children:
                            stack.extend(children)
    with _IMPORTS_LOCK:
        _bounded_put(_IMPORTS, key, list(names), _IMPORTS_CACHE_MAX)
    return names


def imported_files(start: str, worktree: Optional[Path], by_path: dict[str, str],
                   blob_reader: Optional[Callable[[str], Optional[bytes]]] = None) -> set[str]:
    """The tracked Python files that ``start`` imports, followed through the tree (a static import closure of the repository's
    own modules; the standard library and installed packages are not tracked files, so they never appear)."""
    seen: set[str] = set()
    todo = [start]
    while todo:
        path = todo.pop()
        if path in seen or not path.endswith(".py") or path not in by_path:
            continue
        seen.add(path)
        # Loading a module also executes its package initializers, even when
        # the entry module has no explicit import of its own package.
        parents = Path(path).parts[:-1]
        for depth in range(1, len(parents) + 1):
            package_init = "/".join(parents[:depth]) + "/__init__.py"
            if package_init in by_path:
                todo.append(package_init)
        for name in _imports_of(path, by_path[path], worktree, blob_reader=blob_reader):
            parts = name.split(".")
            for depth in range(1, len(parts) + 1):  # the package files on the way count as well
                todo.extend(_module_files(".".join(parts[:depth]), by_path))
    return seen


def dotted_module_targets(step: dict[str, Any]) -> list[str]:
    """The dotted modules a command line runs with ``-m``, including ``-m unittest a.b.ClassName.test_it``.
    The module after ``unittest`` is the test target; a trailing class or method segment is handled by the caller."""
    argv = [str(part).replace("\\", "/") for part in (step.get("argv") or [])]
    targets = []
    for index, part in enumerate(argv):
        if part != "-m" or index + 1 >= len(argv):
            continue
        target = argv[index + 1]
        if target == "unittest" and index + 2 < len(argv):
            target = argv[index + 2]
        if "." in target and not target.startswith("-"):
            targets.append(target)
    return targets


def own_code(step: dict[str, Any], entries: list[tuple[str, str]], worktree: Optional[Path],
             blob_reader: Optional[Callable[[str], Optional[bytes]]] = None) -> list[list[str]]:
    """X-040: the check's OWN code, whatever its path filter says. A test module or demo script is an input of the check
    that runs it, so a pass can never stand in for test code that did not run. That is the module the profile maps, every
    tracked file the command line names (including a dotted ``-m`` target resolved to its tracked .py file), and every
    tracked Python file those import (Bazel's rule: a cache key covers the explicit inputs, the command and the
    environment)."""
    by_path = dict(entries)
    named = {str(step["module"]).replace("\\", "/")} if step.get("module") else set()
    for part in step.get("argv") or []:
        text = str(part).replace("\\", "/")
        if text in by_path:
            named.add(text)
    for target in dotted_module_targets(step):
        parts = target.split(".")
        while parts:
            base = "/".join(parts)
            resolved = next((path for path in (base + ".py", base + "/__init__.py") if path in by_path), None)
            if resolved:
                named.add(resolved)
                break
            parts.pop()  # a trailing .Class or .method segment is not a module
    found = {path for path in named if path in by_path}
    if worktree is not None or blob_reader is not None:
        for path in list(found):
            found |= imported_files(path, worktree, by_path, blob_reader=blob_reader)
    return [[path, by_path[path]] for path in sorted(found)]


_STANDARD_MODULES = frozenset(sys.stdlib_module_names) | frozenset(sys.builtin_module_names) | {"__future__"}


def external_imports(step: dict[str, Any], entries: list[tuple[str, str]], worktree: Optional[Path],
                     blob_reader: Optional[Callable[[str], Optional[bytes]]] = None,
                     check_untracked: bool = True) -> list[str]:
    """The top-level modules the check's own code imports that are neither tracked files nor the standard library: an
    installed package, a folder on PYTHONPATH, an untracked file. Their bytes are not in the key, so a check that imports
    one runs fresh (its pass is never re-used): a changed dependency could otherwise hide behind an old pass. Without a
    worktree the imports cannot be read at all, which is unknown too."""
    if worktree is None and blob_reader is None:
        return ["<imports not readable without a worktree>"]
    by_path = dict(entries)
    tracked_tops = {path.split("/", 1)[0].removesuffix(".py") for path in by_path}
    tracked_dirs = {"/".join(path.split("/")[:depth]) for path in by_path for depth in range(1, path.count("/") + 1)}
    unknown: set[str] = set()
    for path, blob in own_code(step, entries, worktree, blob_reader=blob_reader):
        if not path.endswith(".py"):
            continue
        for name in _imports_of(path, blob, worktree, blob_reader=blob_reader):
            parts = name.split(".")
            if not parts[0] or parts[0] in _STANDARD_MODULES:
                continue
            if parts[0] not in tracked_tops:
                unknown.add(parts[0])
                continue
            # A tracked top-level name does not make every submodule tracked: below it, each dotted step is a tracked
            # module, a tracked package directory, a module on disk that git does not track (unknown), or an attribute.
            for depth in range(2, len(parts) + 1):
                dotted = ".".join(parts[:depth])
                relative = dotted.replace(".", "/")
                if _module_files(dotted, by_path) or relative in tracked_dirs:
                    continue
                if check_untracked and worktree is not None and _untracked_module_on_disk(relative, worktree):
                    unknown.add(dotted)
                break  # an attribute (or a name that is not there) ends the module path
    return sorted(unknown)


_MODULE_SUFFIXES = (".py", ".pyc", ".pyd", ".so")


def _untracked_module_on_disk(relative: str, worktree: Path) -> bool:
    """Whether a module the tree does not track is on disk at ``relative`` (a module file, a compiled or extension module,
    or a package directory). Only called after the tracked files were ruled out; an unreadable directory counts too."""
    target = worktree / relative
    try:
        if target.is_dir():
            return True
        return any(candidate.name.split(".", 1)[0] == target.name and candidate.suffix in _MODULE_SUFFIXES
                   for candidate in target.parent.glob(target.name + ".*"))
    except OSError:
        return True


_ORIG_SUBPROCESS_RUN = subprocess.run
_COMMAND_ID_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_COMMAND_ID_LOCK = threading.Lock()


def command_identity(argv: list[str]) -> Optional[dict[str, Any]]:
    """Identify a trusted profile command, never executing its candidate script.

    The caller memoizes this per round. Unknown commands or an unsuccessful
    bounded interpreter probe are a cache miss, not permission to reuse a pass.
    """
    if not argv:
        return None
    if not Path(str(argv[0])).is_absolute() and any(separator in str(argv[0]) for separator in ("/", "\\")):
        return None  # candidate-relative executables are not a trusted version-probe target
    resolved = shutil.which(str(argv[0]))
    if not resolved:
        return None
    try:
        executable = Path(resolved).resolve()
        exe_sha = hashlib.sha256(executable.read_bytes()).hexdigest()
        identity: dict[str, Any] = {"command": str(executable), "sha256": exe_sha}
        name = executable.name.lower()
        is_launcher = name in ("py", "py.exe")
        is_python = bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", name))
        if is_python or is_launcher:
            selectors = ([str(argv[1])] if is_launcher and len(argv) > 1
                         and re.fullmatch(r"-3(?:\.\d+)?", str(argv[1])) else [])
            unmocked = subprocess.run is _ORIG_SUBPROCESS_RUN
            pyvenv_sha: Optional[str] = None
            cache_key: Optional[tuple[Any, ...]] = None
            if unmocked:
                pyvenv = executable.parent.parent / "pyvenv.cfg"
                if not pyvenv.is_file():
                    pyvenv = executable.parent / "pyvenv.cfg"
                if pyvenv.is_file():
                    pyvenv_sha = hashlib.sha256(pyvenv.read_bytes()).hexdigest()
                cache_key = ("py", str(executable), exe_sha, pyvenv_sha, tuple(selectors))
                with _COMMAND_ID_LOCK:
                    cached = _bounded_get(_COMMAND_ID_CACHE, cache_key)
                if cached is not _CACHE_MISSING:
                    target_path = Path(str(cached["python"]["executable"]))
                    target_ok = (target_path == executable and exe_sha == cached["python"]["sha256"])
                    if not target_ok:
                        try:
                            target_ok = (hashlib.sha256(target_path.read_bytes()).hexdigest()
                                         == cached["python"]["sha256"])
                        except OSError:
                            target_ok = False
                    if target_ok:
                        return {**cached, "python": dict(cached["python"])}
                    with _COMMAND_ID_LOCK:
                        _COMMAND_ID_CACHE.pop(cache_key, None)
            probe = subprocess.run([str(executable), *selectors, "-I", "-S", "-c",
                                    "import json,sys; print(json.dumps({'executable':sys.executable,"
                                    "'version':sys.version,'base_prefix':sys.base_prefix,'implementation':sys.implementation.name,"
                                    "'cache_tag':sys.implementation.cache_tag}))"],
                                   capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
            if probe.returncode:
                return None
            python = json.loads(probe.stdout)
            if not all(isinstance(python.get(field), str) and python[field]
                       for field in ("executable", "version", "base_prefix", "implementation")):
                return None
            target = Path(python["executable"]).resolve()
            python["executable"] = str(target)
            python["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
            identity["python"] = python
            if cache_key is not None:
                with _COMMAND_ID_LOCK:
                    _bounded_put(_COMMAND_ID_CACHE, cache_key, {**identity, "python": dict(python)},
                                 _COMMAND_ID_CACHE_MAX)
        elif name in ("powershell.exe", "powershell", "pwsh.exe", "pwsh"):
            # Hash the effective child's public module search path: the same
            # executable can load incompatible Core/Desktop utility modules.
            # Use .NET directly so identity does not depend on the utility
            # cmdlets whose resolution this input is meant to distinguish.
            module_probe = ("$hash = [System.Security.Cryptography.SHA256]::Create(); "
                            "try { [Console]::Out.WriteLine($PSVersionTable.PSVersion.ToString()); "
                            "$bytes = [Text.Encoding]::UTF8.GetBytes([string]$env:PSModulePath); "
                            "[Console]::Out.WriteLine(([BitConverter]::ToString($hash.ComputeHash($bytes)))"
                            ".Replace('-', '').ToLowerInvariant()) } finally { $hash.Dispose() }")
            probe = subprocess.run([str(executable), "-NoProfile", "-NonInteractive", "-Command",
                                    module_probe], capture_output=True, text=True,
                                   timeout=5, stdin=subprocess.DEVNULL)
            parts = probe.stdout.strip().splitlines()
            if probe.returncode or len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[1]):
                return None
            identity["version"], identity["psmodulepath_sha256"] = parts
        else:
            return None  # unknown identity protocol: run the check without reuse
        return identity
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def declared_match(path: str, entry: str) -> bool:
    """A declared input matches its own path. A declared directory ("tools/") matches every path under it, on a path
    boundary, so "tools/" never matches "tools_old/a.py" (F-015 PR A)."""
    return path == entry or (entry.endswith("/") and path.startswith(entry))


def fingerprint(step: dict[str, Any], entries: list[tuple[str, str]], gate: list[list[str]], profile_hash: str,
                worktree: Optional[Path] = None, interpreter: Optional[dict[str, Any]] = None,
                extra: Optional[dict[str, Any]] = None,
                blob_reader: Optional[Callable[[str], Optional[bytes]]] = None) -> str:
    """The key of a check's inputs. Two runs with the same key ran the same command, with the same interpreter, over the
    same bytes: the files under the check's declared inputs (``declared_inputs``: exact file paths and directories ending
    with "/", F-015 PR A), else the files under the path filter (the whole tree for an always-check), the check's own code,
    the gate's code and the profile. ``extra`` names inputs outside the tree the check was identified with (its installed
    dependencies, a demo's interpreter and validated public inputs); a check without them keeps its key."""
    declared = [str(entry) for entry in (step.get("declared_inputs") or [])]
    prefixes = list(step.get("when_changed") or [])
    if declared:
        inputs = [[path, blob] for path, blob in entries if any(declared_match(path, entry) for entry in declared)]
    else:
        inputs = [[path, blob] for path, blob in entries if not prefixes or any(path.startswith(p) for p in prefixes)]
    payload = {"name": step["name"], "argv": step["argv"], "inputs": inputs,
               "own": own_code(step, entries, worktree, blob_reader=blob_reader),
               "interpreter": interpreter if interpreter is not None else command_identity(step["argv"]),
               "gate": gate, "profile": profile_hash}
    if extra:
        payload["extra"] = extra
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


# --- installed dependencies (B: a check that imports an installed distribution) ----------------------------------------
# The check's own interpreter resolves the imports, exactly as the check will: the probe runs that interpreter with the
# check's flags, environment and first path entry, finds each module without importing or executing it, pins it to the
# one distribution whose RECORD lists the file, and follows the imports reachable from it (static imports, relative ones
# included) into other distributions. Each reached distribution is identified by name, version, location and the
# content of every file it has: every RECORD entry and every file present under its folders, compiled caches included,
# so a changed, added or removed file changes the key whatever its size. Reached code that loads a module named at run
# time (importlib, __import__, entry points, runpy, ...) has no bounded identity, and neither has anything missing,
# ambiguous, a namespace or loose module, a file no RECORD (or two RECORDs) lists, a reached compiled extension (the
# imports it performs itself are not visible), or an inventory that cannot be read completely (a missing, unreadable or
# malformed RECORD, an unreadable file or folder): the gate then runs the check fresh. A transitive import that is absent
# is part of the identity.

DEPENDENCY_PROBE = r'''
import ast, hashlib, importlib.machinery, importlib.util, json, os, re, sys
req = json.loads(sys.stdin.read())
if sys.path and sys.path[0] in ("", os.getcwd()):
    sys.path.pop(0)
if req["path0"]:
    sys.path.insert(0, req["path0"])
STDLIB = set(sys.stdlib_module_names) | set(sys.builtin_module_names) | {"__future__", "__main__"}
nc = lambda p: os.path.normcase(os.path.abspath(p))
key = lambda n: re.sub(r"[-_.]+", "-", n).lower()
_PLAT_STDLIB = (
    os.path.join(sys.base_prefix, "Lib")
    if os.name == "nt"
    else os.path.join(sys.base_prefix, sys.platlibdir, f"python{sys.version_info[0]}.{sys.version_info[1]}")
)
STDLIB_DIRS = {nc(os.path.dirname(os.__file__)), nc(_PLAT_STDLIB), nc(os.path.join(sys.base_prefix, "DLLs"))}
SITE = ("site-packages", "dist-packages")
entries = [os.path.abspath(p) for p in sys.path if p and os.path.isdir(p)]
def in_stdlib(path):
    low = nc(path)
    return any(low.startswith(d + os.sep) for d in STDLIB_DIRS) and not any(s in low for s in SITE)
records = {}
def record(info):
    if info not in records:
        try:
            with open(os.path.join(info, "RECORD"), encoding="utf-8", newline="") as h:
                raw = h.read()
            if '"' in raw:
                import csv
                rows = [row[0].replace("\\", "/") for row in csv.reader(raw.splitlines()) if row and row[0]]
            else:
                rows = []
                for line in raw.splitlines():
                    if not line:
                        continue
                    rel = line.partition(",")[0]
                    if rel:
                        rows.append(rel.replace("\\", "/"))
            records[info] = (rows, {os.path.normcase(r) for r in rows})
        except (OSError, ValueError):  # missing, unreadable or malformed: no inventory to trust
            records[info] = None
        except Exception:
            records[info] = None
    return records[info]
_INFOS = {}
def infos(base):
    if base not in _INFOS:
        try:
            _INFOS[base] = sorted(os.path.join(base, n) for n in os.listdir(base) if n.endswith(".dist-info"))
        except OSError:
            _INFOS[base] = []
    return _INFOS[base]
nc_entries = [(base, nc(base) + os.sep) for base in entries]
def owner(path):
    path = os.path.abspath(path)
    npath = nc(path)
    found = set()
    for base, base_sep in nc_entries:
        if not npath.startswith(base_sep):
            continue
        rel = os.path.normcase(os.path.relpath(path, base).replace("\\", "/"))
        for info in infos(base):
            rec = record(info)
            if rec and rec[1] and rel in rec[1]:
                found.add(info)
    return found
specs = {}
def top_spec(name):
    if name not in specs:
        try:
            specs[name] = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            specs[name] = False
    return specs[name]
def locate(dotted):
    """(file, is_package) of the deepest module ``dotted`` names, found without importing anything; None if the top
    module is missing, False if it cannot be pinned to a file."""
    parts = dotted.split(".")
    spec = top_spec(parts[0])
    if spec is None:
        return None
    if spec is False or not spec.origin or not os.path.isfile(spec.origin):
        return False
    found = (spec.origin, bool(spec.submodule_search_locations))
    locations = list(spec.submodule_search_locations or [])
    for part in parts[1:]:
        hit = None
        for folder in locations:
            init = os.path.join(folder, part, "__init__.py")
            if os.path.isfile(init):
                hit = (init, True)
                break
            for suffix in (".py",) + tuple(importlib.machinery.EXTENSION_SUFFIXES):
                if os.path.isfile(os.path.join(folder, part + suffix)):
                    hit = (os.path.join(folder, part + suffix), False)
                    break
            if hit:
                break
        if hit is None:
            break  # an attribute, or a name that is not there: the module path ends
        found = hit
        locations = [os.path.dirname(hit[0])] if hit[1] else []
        if not hit[1]:
            break
    return found
# Loading a module named at run time: its target cannot be bounded from the source, so the identity is incomplete and
# the check runs fresh. Any mention of a loader (called, aliased, held in a variable, named in a string) counts, and so
# does importing a loader module at all (importlib and its submodules, runpy, imp, pkgutil, zipimport).
LOADER_MODULES = {"importlib", "runpy", "imp", "pkgutil", "zipimport"}
DYNAMIC = {"__import__", "import_module", "spec_from_file_location", "spec_from_loader", "module_from_spec",
           "exec_module", "load_module", "entry_points", "iter_entry_points", "run_path", "run_module", "load_source",
           "load_dynamic", "load_compiled", "find_module", "load_entry_point"}
def targets(path, dotted, is_package):
    try:
        with open(path, "rb") as h:
            tree = ast.parse(h.read(), path)
    except (OSError, SyntaxError, ValueError):
        return [], False
    package = dotted if is_package else dotted.rpartition(".")[0]
    out, dynamic = [], False
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            dynamic = dynamic or node.id in DYNAMIC
        elif isinstance(node, ast.Attribute):
            dynamic = dynamic or node.attr in DYNAMIC
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            dynamic = dynamic or node.value in DYNAMIC
        elif isinstance(node, ast.Import):
            out += [a.name for a in node.names]
            dynamic = dynamic or any(a.name.split(".")[0] in LOADER_MODULES for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            dynamic = dynamic or any(a.name in DYNAMIC for a in node.names) or                 (not node.level and (node.module or "").split(".")[0] in LOADER_MODULES)
            if node.level:
                pkg = package.split(".") if package else []
                if node.level - 1 > len(pkg):
                    continue
                anchor = pkg[:len(pkg) - (node.level - 1)]
                module = ".".join(anchor + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            if module:
                out.append(module)
                out += [module + "." + a.name for a in node.names if a.name != "*"]
    return out, not dynamic
out = {"names": {}, "dists": {}, "absent": []}
reach = {}  # dist-info -> reachable module files
queue = []
def visit(dotted, why):
    top = dotted.split(".")[0]
    if top in STDLIB:
        return True
    found = locate(dotted)
    if found is None:
        out["absent"].append(top)
        return True
    if found is False:
        out["names"][why] = {"status": "unidentifiable", "why": "%s has no single file" % dotted}
        return False
    path, is_package = found
    if in_stdlib(path):
        return True
    if path.endswith(tuple(importlib.machinery.EXTENSION_SUFFIXES)):
        out["names"][why] = {"status": "unidentifiable",
                             "why": "%s is compiled: the imports it performs itself are not modelled" % dotted}
        return False
    owners = owner(path)
    if len(owners) != 1:
        out["names"][why] = {"status": "unidentifiable", "why": "%d distributions record %s" % (len(owners), path)}
        return False
    info = owners.pop()
    files = reach.setdefault(info, set())
    if nc(path) not in files:
        files.add(nc(path))
        if path.endswith(".py"):
            queue.append((path, dotted, is_package))
    return info
for name in req["names"]:
    spec = top_spec(name)
    if spec is None:
        out["names"][name] = {"status": "missing"}
        continue
    result = visit(name, name)
    if result is True or result is False:
        out["names"].setdefault(name, {"status": "unidentifiable", "why": "not an installed distribution"})
        continue
    out["names"][name] = {"status": "dist", "info": os.path.basename(result),
                          "origin": nc(top_spec(name).origin)}
while queue:
    path, dotted, is_package = queue.pop()
    names, ok = targets(path, dotted, is_package)
    if not ok:
        out["names"]["<dynamic:%s>" % nc(path)] = {"status": "unidentifiable",
                                                   "why": "unreadable, or loads modules named at run time"}
        continue
    for target in names:
        visit(target, "<via:%s>" % target.split(".")[0])
unreadable = []
def sha(path):
    if not os.path.lexists(path):
        return None  # removed: its absence is part of the identity
    try:
        with open(path, "rb") as h:
            return hashlib.sha256(h.read()).hexdigest()
    except OSError:
        unreadable.append(path)  # present but unreadable: the inventory is incomplete
        return None
def meta(info):
    try:
        with open(os.path.join(info, "METADATA"), encoding="utf-8", errors="replace") as h:
            headers, cur = {}, None
            for raw in h:
                line = raw.rstrip("\r\n")
                if not line:
                    break
                if line[0] in (" ", "\t"):
                    if cur in headers:
                        headers[cur] += "\n" + line
                    continue
                if ":" not in line:
                    break
                k, v = line.split(":", 1)
                cur = k.strip().lower()
                if cur not in headers:
                    headers[cur] = v.lstrip(" \t")
                if "name" in headers and "version" in headers and cur not in ("name", "version"):
                    break
    except OSError:
        return None, None
    return headers.get("name"), headers.get("version")
unknown = any(entry.get("status") != "dist" for entry in out["names"].values())
_probe_watch = set(p for p in sys.path if p)
_probe_meta = []
for info in ([] if unknown else sorted(reach)):
    name, version = meta(info)
    if not name or not version:
        out["names"]["<dist:%s>" % os.path.basename(info)] = {"status": "unidentifiable", "why": "no name or version"}
        break
    base = os.path.dirname(info)
    _probe_watch.add(info)
    _probe_watch.add(base)
    for _mf in ("METADATA", "RECORD"):
        _mp = os.path.join(info, _mf)
        _probe_meta.append([nc(_mp), sha(_mp)])
    rows = record(info)[0]
    seen, contents, tops = set(), [], set()
    def add(path):
        rel = os.path.relpath(path, base).replace("\\", "/")
        if os.path.normcase(rel) not in seen:
            seen.add(os.path.normcase(rel))
            contents.append([rel, sha(path)])
    for rel in rows:
        add(os.path.join(base, rel))  # every listed file, by content (None: removed)
        parts = rel.split("/", 1)
        if len(parts) == 2 and not parts[0].endswith((".dist-info", ".data")) and parts[0] not in ("..", "__pycache__"):
            tops.add(parts[0])
        elif len(parts) == 1 and rel.endswith(".py"):  # a top-level module's compiled copies sit in the shared cache
            cache = os.path.join(base, "__pycache__")
            _probe_watch.add(cache)
            stem = rel[:-3] + "."
            try:
                for n in sorted(os.listdir(cache)):
                    if n.startswith(stem):
                        add(os.path.join(cache, n))
            except FileNotFoundError:
                pass
            except OSError:
                unreadable.append(cache)
    for top in sorted(tops):  # every file present under the distribution's folders, listed or not, by content
        for folder, dirs, files in os.walk(os.path.join(base, top), onerror=lambda e: unreadable.append(str(e))):
            _probe_watch.add(folder)
            dirs.sort()
            for n in sorted(files):
                add(os.path.join(folder, n))
    out["dists"][key(name)] = {"name": name, "version": version, "root": nc(base), "info": os.path.basename(info),
                               "contents": sorted(contents)}
for path in unreadable:
    out["names"]["<unreadable:%s>" % path] = {"status": "unidentifiable", "why": "part of the inventory cannot be read"}
out["absent"] = sorted(set(out["absent"]))
out["_watch_dirs"] = sorted(_probe_watch)
out["_meta_files"] = _probe_meta
print(json.dumps(out, sort_keys=True))
'''

_FLAGS_WITHOUT_VALUE = set("bBdEiIOPqsSuv")


def python_launch(argv: list[str], cwd: Path) -> Optional[tuple[list[str], Optional[str]]]:
    """The interpreter flags and first path entry a Python check starts with, from its argv; None when the launch is not
    understood (then its imports cannot be resolved the way the check resolves them). ``python -m``/``-c`` start from the
    working directory, a script from its folder, and -I/-P start from neither."""
    start = 2 if argv and Path(str(argv[0])).stem.lower() == "py" and len(argv) > 1 and \
        re.fullmatch(r"-3(?:\.\d+)?", str(argv[1])) else 1
    flags: list[str] = []
    safe = False
    index = start
    while index < len(argv):
        part = str(argv[index])
        if part in ("-m", "-c"):
            mode, target = part, None
            break
        if part in ("-X", "-W") and index + 1 < len(argv):
            flags += [part, str(argv[index + 1])]
            index += 2
            continue
        if part.startswith("-") and len(part) > 1 and set(part[1:]) <= _FLAGS_WITHOUT_VALUE:
            flags.append(part)
            safe = safe or "I" in part or "P" in part
            index += 1
            continue
        if part.startswith("-"):
            return None
        mode, target = "script", part
        break
    else:
        return None
    if safe:
        return flags, None
    if mode == "script":
        script = Path(target) if Path(target).is_absolute() else cwd / target
        return flags, str(script.resolve().parent)
    return flags, str(cwd.resolve())


_DEP_PROBE_CACHE: dict[tuple[Any, ...], tuple[list[tuple[str, Any]], list[tuple[str, Optional[str]]], dict[str, Any]]] = {}
_DEP_PROBE_LOCK = threading.Lock()


def _snapshot_watch_dirs(dirs: list[str]) -> Optional[list[tuple[str, Any]]]:
    import stat

    snap: list[tuple[str, Any]] = []
    for folder in dirs:
        try:
            st = os.lstat(folder)
        except FileNotFoundError:
            snap.append((folder, None))
            continue
        except OSError:
            return None
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) or not stat.S_ISDIR(st.st_mode):
            return None
        snap.append((folder, (st.st_mtime_ns, st.st_ctime_ns)))
    return snap


def _files_match_digests(files: list[tuple[str, Optional[str]]]) -> bool:
    import stat

    for path, expected in files:
        if expected is None:
            if os.path.lexists(path):
                return False
            continue
        try:
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
                return False
            with open(path, "rb") as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
        except OSError:
            return False
        if digest != expected:
            return False
    return True


def _dependency_probe_valid(watch_snap: list[tuple[str, Any]], file_checks: list[tuple[str, Optional[str]]]) -> bool:
    current = _snapshot_watch_dirs([folder for folder, _ in watch_snap])
    return current == watch_snap and _files_match_digests(file_checks)


def dependency_identity(interpreter: Optional[dict[str, Any]], argv: list[str], names: list[str], cwd: Path,
                        own_dirs: list[Path], env: Optional[dict[str, str]] = None,
                        timeout: float = 60.0) -> Optional[dict[str, Any]]:
    """The identity of the installed distributions a Python check imports (``names``), resolved by the check's own
    interpreter; None (run fresh) when any of them is missing, ambiguous or cannot be pinned to an installed distribution.
    ``own_dirs`` are the check's code folders: a module there that git does not track would shadow an installed one."""
    python = (interpreter or {}).get("python") or {}
    executable = python.get("executable")
    launch = python_launch(argv, cwd)
    if not executable or launch is None or not names:
        return None
    if any("." in name for name in names):
        return None  # a submodule git does not track inside a tracked package is not an installed distribution
    for folder in {cwd, *own_dirs}:
        for name in names:
            if _untracked_module_on_disk(name, folder):
                return None  # a loose module in the check's own folders would win over the installed one
    flags, path0 = launch
    can_cache = getattr(subprocess.run, "__module__", "") == "tools.cosmos_proc"
    if can_cache:
        eff_env = os.environ if env is None else env
        ckey = (str(executable), tuple(flags), path0, tuple(sorted(names)), tuple(sorted(eff_env.items())))
        with _DEP_PROBE_LOCK:
            hit = _bounded_get(_DEP_PROBE_CACHE, ckey)
        if hit is not _CACHE_MISSING:
            watch_snap, file_checks, cached_result = hit
            if _dependency_probe_valid(watch_snap, file_checks):
                return json.loads(json.dumps(cached_result))
            with _DEP_PROBE_LOCK:
                _DEP_PROBE_CACHE.pop(ckey, None)
    with tempfile.TemporaryDirectory(prefix="cosmos-dependency-probe-") as neutral:
        try:
            done = subprocess.run([executable, *flags, "-c", DEPENDENCY_PROBE], cwd=neutral,
                                  input=json.dumps({"names": sorted(names), "path0": path0}), capture_output=True,
                                  text=True, timeout=timeout, env=env, stop_owned_tree_on_timeout=True)
        except (OSError, subprocess.SubprocessError):
            return None
    if done.returncode:
        return None
    try:
        found = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    if not isinstance(found, dict) or not isinstance(found.get("names"), dict) or not isinstance(found.get("dists"), dict):
        return None
    if any(not isinstance(entry, dict) or entry.get("status") != "dist" for entry in found["names"].values()):
        return None
    if set(found["names"]) != set(names):
        return None  # a distribution reached from these is unidentifiable or installed twice
    # a RECORD-listed file that is gone stays in the identity (as no digest): its removal changes the key
    result = {"names": found["names"], "dists": found["dists"], "absent": found.get("absent", []),
              "launch": {"flags": flags, "path0": path0}}
    if can_cache and isinstance(found.get("_watch_dirs"), list):
        watch_snap = _snapshot_watch_dirs([str(p) for p in found["_watch_dirs"]])
        file_checks: list[tuple[str, Optional[str]]] = []
        for path, digest in found.get("_meta_files") or []:
            file_checks.append((str(path), digest))
        for dist_info in found["dists"].values():
            root = str(dist_info.get("root") or "")
            for rel, digest in dist_info.get("contents") or []:
                file_checks.append((os.path.join(root, str(rel)), digest))
        for absent_p in found.get("absent") or []:
            file_checks.append((str(absent_p), None))
        if watch_snap is not None:
            with _DEP_PROBE_LOCK:
                _bounded_put(_DEP_PROBE_CACHE, ckey, (watch_snap, file_checks, json.loads(json.dumps(result))),
                             _DEP_PROBE_CACHE_MAX)
    return result


VENV_CACHE_ENV = "COSMOS_DEMO_VENV_CACHE"  # where the PowerShell demos share the venv they install this tree into
VENV_KEY_ENV = "COSMOS_DEMO_VENV_KEY"  # which tree and interpreter that venv belongs to (scripts/demo/demo_common.ps1)
VENV_PYTHON_ENV = "COSMOS_DEMO_PYTHON"  # the exact resolved Python 3.12 target identified by the gate


_VAULT_DECLARATIONS = ("COSMOS_VAULT_REQUIRED_PROTOCOL", "COSMOS_VAULT_PROOF_INPUTS", "COSMOS_VAULT_PROOF_INPUTS_SHA256")


def demo_reuse(interpreter: Optional[dict[str, Any]], public_inputs: str, public_inputs_valid: bool
               ) -> tuple[bool, bool, Optional[str]]:
    """(demo passes may be re-used, the shared venv may be offered, the validated public-input digest they are keyed to).

    The trusted gate validates the declared public inputs every round (``cosmos_gate.public_input_identity``) before any
    lookup; their digest then keys the demo pass and the shared venv. The demo interpreter's own offline manifest
    (``cosmos-vault-proof.json`` under its base prefix, the one demo_common.ps1 installs from) is validated here the same
    way; such a protected interpreter re-uses demo passes under that digest but never shares a venv, because
    demo_common.ps1 keeps one writable venv per check there. Anything declared but not validated, an installation marker
    without its manifest, or an unknown prefix: no demo reuse at all."""
    declared = any(os.environ.get(name) for name in _VAULT_DECLARATIONS)
    if declared and not (public_inputs_valid and public_inputs):
        return False, False, None
    python = (interpreter or {}).get("python") or {}
    prefix = python.get("base_prefix")
    if not isinstance(prefix, str) or not prefix or not Path(prefix).is_absolute():
        return False, False, None
    try:
        root = Path(prefix)
        if not root.is_dir():
            return False, False, None
        manifest, installed = root / "cosmos-vault-proof.json", root / "cosmos-install.json"
        if manifest.exists():
            from tools import cosmos_vault_bundle as bundler
            own = bundler.proof_inputs(manifest)["manifest_sha256"]
            digest = hashlib.sha256(json.dumps([public_inputs, own]).encode("utf-8")).hexdigest()
            return True, False, digest
        if installed.exists():
            return False, False, None
    except (OSError, ValueError, KeyError, TypeError):
        return False, False, None
    return True, True, (public_inputs or None)


def venv_key(entries: list[tuple[str, str]], interpreter: Optional[dict[str, Any]] = None,
             public_inputs: Optional[str] = None, *, install_inputs: Optional[list[str]] = None) -> Optional[str]:
    """The per-PR demo venv's key: the tracked files of the checked tree, by content, and the interpreter. A venv built
    for other bytes is never used for this tree. The trusted gate supplies its validated public artifact digest when
    external build inputs are declared; an invalid declaration must disable sharing at the caller. ``install_inputs``
    narrows the tree to the declared inputs; a non-empty tree that matches none of them fails closed (no sharing)
    rather than keying an empty tree that would collide across unrelated repositories."""
    if interpreter is None:
        return None
    tree = entries
    if install_inputs is not None:
        tree = [[path, blob] for path, blob in entries
                if any(declared_match(path, entry) for entry in install_inputs)]
        if entries and not tree:
            return None
    payload = {"tree": tree, "interpreter": interpreter, "public_inputs": public_inputs}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


# The two-layer demo venv (F-015 Phase 1): the base layer holds only the dependencies that pyproject.toml and the
# installers name, so a source-only change does not rebuild them; the PR layer holds only this PR's package, installed
# with --no-deps --no-build-isolation from a staged copy, and reaches the base layer through a .pth file.
BASE_INSTALL_INPUTS = ("pyproject.toml", "install.ps1", "install.sh", "scripts/demo/demo_common.ps1")


def base_venv_key(entries: list[tuple[str, str]], interpreter: Optional[dict[str, Any]] = None,
                  public_inputs: Optional[str] = None) -> Optional[str]:
    """The base layer's key: ONLY the files that decide the installed dependencies (``BASE_INSTALL_INPUTS``) and the
    interpreter. A source change keeps the layer; a changed dependency list, installer or interpreter rebuilds it. A tree
    that carries none of the inputs is not shared (it cannot be shown to be this project's base)."""
    if interpreter is None:
        return None
    tree = [[path, blob] for path, blob in entries if path in BASE_INSTALL_INPUTS]
    if entries and not tree:
        return None
    payload = {"base_tree": tree, "interpreter": interpreter, "public_inputs": public_inputs}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


BASE_KEY_ENV = "COSMOS_DEMO_VENV_BASE_KEY"  # which dependency layer the per-PR demo venv refers to


# --- the schedule (F-015 Phase 1): one bounded pool, longest first ------------------------------------------------

# The checks that must not wait behind a short one: the longest known checks start at t=0. A check's own recent duration
# (recorded after every round) wins over these defaults; the defaults only order the first round on a cold machine.
PRIORITY_CHECKS = (
    "demo:g_gate_run",
    "test:test_cosmos_gate_fast",
    "test:test_cosmos_gate",
    "demo:next",
    "holdout",
    "real-projects",
    "demo:m2_attach",
    "demo:w_watchdog -NoModel",
)
DEFAULT_DURATIONS = {
    "demo:g_gate_run": 900.0,
    "test:test_cosmos_gate_fast": 300.0,
    "test:test_cosmos_gate": 300.0,
    "demo:next": 240.0,
    "holdout": 240.0,
    "real-projects": 180.0,
    "demo:m2_attach": 180.0,
    "demo:w_watchdog -NoModel": 180.0,
    "demo:m5z_autodetect -NoModel": 90.0,
    "demo:m4_remember": 80.0,
    "demo:u_safety": 50.0,
    "demo:m3_bind": 40.0,
    "test:test_cosmos_no_raw_process_start": 25.0,
}
DURATIONS_FILE = "durations.json"


def known_durations(store: Path) -> dict[str, float]:
    """The recent duration of every check the gate has measured, from ``<store>/durations.json``. A missing or unreadable
    file is an empty memory, never a failed round."""
    try:
        raw = json.loads((store / DURATIONS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(name): float(seconds) for name, seconds in raw.items()
            if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds >= 0}


def remember_durations(store: Path, observed: dict[str, float]) -> None:
    """Record what this round measured, merged over what earlier rounds measured. Best effort: a write failure cannot
    change a verdict or a schedule, it only leaves the next round on the defaults."""
    if not observed:
        return
    merged = {**known_durations(store), **{name: round(float(s), 3) for name, s in observed.items() if s > 0}}
    try:
        write_json_atomic(store / DURATIONS_FILE, merged)
    except OSError:
        pass


def schedule_tasks(tasks: list[tuple[str, Any]], known: Optional[dict[str, float]] = None) -> list[tuple[str, Any]]:
    """Longest-processing-time first: the priority checks start at t=0, ordered by their recent duration, and every other
    task follows, longest first. ``tasks`` are ``(name, callable)`` pairs; the order is total and stable."""
    durations = {**DEFAULT_DURATIONS, **(known or {})}

    def estimate(task: tuple[str, Any]) -> float:
        name = task[0]
        return float(durations.get(name, 1.0))

    priority = [task for task in tasks if task[0] in PRIORITY_CHECKS]
    rest = [task for task in tasks if task[0] not in PRIORITY_CHECKS]
    return (sorted(priority, key=lambda task: (-estimate(task), task[0]))
            + sorted(rest, key=lambda task: (-estimate(task), task[0])))


_STAGE_EXACT = frozenset({"pyproject.toml", "README.md", "LICENSE", "MANIFEST.in", "install.ps1"})
_STAGE_PREFIXES = ("runtime/", "tools/", "spec/", "schemas/", "catalogs/")
_BASE_LAYER_SCHEMA = 2


def _pyproject_base_requirements(pyproject: Path) -> list[str]:
    """Read build-system and project dependencies dynamically from ``pyproject.toml``."""
    if not pyproject.is_file():
        return []
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib  # Python 3.10 fallback
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    raw = list((data.get("build-system") or {}).get("requires") or []) + list(
        (data.get("project") or {}).get("dependencies") or []
    )
    seen: set[str] = set()
    ordered: list[str] = []
    for item in raw:
        spec = str(item).strip()
        if spec and spec not in seen:
            seen.add(spec)
            ordered.append(spec)
    return ordered


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _venv_cosmos(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/cosmos.exe" if os.name == "nt" else "bin/cosmos")


def _venv_site_packages(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Lib" / "site-packages"
    candidates = sorted((venv_dir / "lib").glob("python*/site-packages"))
    return candidates[0] if candidates else venv_dir / "lib" / "site-packages"


def _stage_packaging_tree(worktree: Path, destination: Path) -> int:
    """Copy only tracked packaging/runtime files into ``destination`` (falling back to filtered copytree outside git)."""
    if destination.exists():
        shutil.rmtree(destination, ignore_errors=True)
    destination.mkdir(parents=True, exist_ok=True)
    entries = tree_entries(worktree)
    if entries is not None:
        count = 0
        for rel, _blob in entries:
            norm = rel.replace("\\", "/")
            if not (norm in _STAGE_EXACT or norm.startswith(_STAGE_PREFIXES)):
                continue
            if "/__pycache__/" in f"/{norm}" or norm.endswith(".pyc"):
                continue
            src = worktree / norm
            if not src.is_file():
                continue
            dst = destination / norm
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            count += 1
        return count
    shutil.copytree(
        worktree,
        destination,
        ignore=shutil.ignore_patterns(
            "build", ".git", ".cosmos", ".claude", ".worktrees", "__pycache__", "*.pyc",
            ".pytest_cache", "node_modules", "dist", "*.egg-info", "docs", "enterprise",
            "eval", "experiments", "fixtures", "integrations", "releases", "research",
        ),
        dirs_exist_ok=True,
    )
    return sum(1 for item in destination.rglob("*") if item.is_file())


def _prune_pr_cache(cache: Path, keep: int = 3, base_key: str = "") -> None:
    """Keep the ``keep`` newest per-PR cache directories while preserving every shared base dependency layer."""
    if not cache.is_dir():
        return
    pr_dirs = [
        entry for entry in cache.iterdir()
        if entry.is_dir() and entry.name != base_key and not (entry / "base-ready.json").is_file()
    ]
    pr_dirs.sort(key=lambda entry: entry.stat().st_mtime, reverse=True)
    for stale in pr_dirs[keep:]:
        shutil.rmtree(stale, ignore_errors=True)


def prewarm_demo_venv(worktree: Path, env: dict[str, str], workspace: Path, timeout_s: float = 900.0) -> dict[str, Any]:
    """Build the two-layer demo venv once, concurrently with non-demo checks, so ``Use-DemoVenv`` hits cache across
    every ``.ps1`` demo without racing. A failed pre-warm is not a check result; the demos still run and build their own
    venv if needed."""
    from tools import cosmos_gate as gate
    started = time.time()
    common = worktree / "scripts" / "demo" / "demo_common.ps1"
    installer = worktree / "install.ps1"
    if not common.is_file() or not installer.is_file():
        return {"status": "skipped", "seconds": 0.0, "tail": "the demo helper or installer is not in this tree"}

    cache = Path(env.get(VENV_CACHE_ENV, gate.gate_home() / "demo-venvs"))
    base_key = env.get(BASE_KEY_ENV, "")
    pr_key = env.get(VENV_KEY_ENV, "")
    demo_python = env.get(VENV_PYTHON_ENV, "")
    child_env = {**os.environ, **env, "COSMOS_INSTALL_NO_DEPS": "1", "COSMOS_SKIP_SETUP": "1"}
    timings: dict[str, Any] = {"base_hit": False, "pr_hit": False, "base_s": 0.0,
                                "stage_s": 0.0, "stage_files": 0, "venv_s": 0.0, "install_s": 0.0, "verify_s": 0.0}

    try:
        base_reqs = _pyproject_base_requirements(worktree / "pyproject.toml")
        base_venv_py: Optional[Path] = None
        base_site: Optional[Path] = None

        # --- Layer 1: shared dependency + build-backend layer at $cache/$baseKey/venv ---
        if base_key and demo_python:
            base_t0 = time.time()
            base_root = cache / base_key
            base_venv = base_root / "venv"
            base_venv_py = _venv_python(base_venv)
            base_site = _venv_site_packages(base_venv)
            base_marker = base_root / "base-ready.json"
            marker_ok = False
            if base_marker.is_file() and base_venv_py.is_file():
                try:
                    recorded = json.loads(base_marker.read_text(encoding="utf-8"))
                    marker_ok = (recorded.get("schema") == _BASE_LAYER_SCHEMA and recorded.get("reqs") == base_reqs)
                except (OSError, ValueError):
                    marker_ok = False
            if marker_ok:
                timings["base_hit"] = True
                try:
                    os.utime(base_root, None)
                except OSError:
                    pass
            else:
                shutil.rmtree(base_venv, ignore_errors=True)
                base_root.mkdir(parents=True, exist_ok=True)
                done = subprocess.run([demo_python, "-m", "venv", str(base_venv)],
                                      capture_output=True, text=True, timeout=timeout_s,
                                      stdin=subprocess.DEVNULL, env=child_env)
                if done.returncode != 0:
                    return {"status": "fail", "seconds": round(time.time() - started, 2), "timings": timings,
                            "tail": f"base venv creation failed: {(done.stdout + done.stderr)[-300:]}"}
                if base_reqs:
                    done = subprocess.run([str(base_venv_py), "-m", "pip", "install", "--no-cache-dir", "-q", *base_reqs],
                                          capture_output=True, text=True, timeout=timeout_s,
                                          stdin=subprocess.DEVNULL, env=child_env)
                    if done.returncode != 0:
                        return {"status": "fail", "seconds": round(time.time() - started, 2), "timings": timings,
                                "tail": f"base dependency install failed: {(done.stdout + done.stderr)[-300:]}"}
                write_json_atomic(base_marker, {"schema": _BASE_LAYER_SCHEMA, "reqs": base_reqs})
            timings["base_s"] = round(time.time() - base_t0, 3)

        # --- Layer 2: lightweight PR package venv at $cache/$prKey/venv (--without-pip + .pth + pip --python) ---
        if pr_key and demo_python and base_venv_py is not None and base_venv_py.is_file() and base_site is not None:
            pr_root = cache / pr_key
            pr_venv = pr_root / "venv"
            pr_src = pr_root / "src"
            pr_py = _venv_python(pr_venv)
            pr_cosmos = _venv_cosmos(pr_venv)
            pr_marker = pr_root / "installed.json"
            neutral = tempfile.gettempdir()

            if pr_marker.is_file() and pr_py.is_file() and pr_cosmos.is_file():
                ver_t0 = time.time()
                probe = subprocess.run([str(pr_py), "-m", "tools.cosmos", "--help"],
                                       cwd=neutral, capture_output=True, text=True,
                                       timeout=min(60.0, timeout_s), stdin=subprocess.DEVNULL, env=child_env)
                timings["verify_s"] = round(time.time() - ver_t0, 3)
                if probe.returncode == 0:
                    timings["pr_hit"] = True
                    total_s = round(time.time() - started, 2)
                    return {"status": "pass", "seconds": total_s, "timings": timings,
                            "tail": (f"TIMING prewarm_demo_venv base_hit={timings['base_hit']} pr_hit=True "
                                     f"base_s={timings['base_s']:.3f} verify_s={timings['verify_s']:.3f} total_s={total_s:.2f}")}

            shutil.rmtree(pr_root, ignore_errors=True)
            stage_t0 = time.time()
            timings["stage_files"] = _stage_packaging_tree(worktree, pr_src)
            timings["stage_s"] = round(time.time() - stage_t0, 3)

            venv_t0 = time.time()
            done = subprocess.run([demo_python, "-m", "venv", "--without-pip", str(pr_venv)],
                                  capture_output=True, text=True, timeout=timeout_s,
                                  stdin=subprocess.DEVNULL, env=child_env)
            if done.returncode != 0:
                return {"status": "fail", "seconds": round(time.time() - started, 2), "timings": timings,
                        "tail": f"pr venv creation failed: {(done.stdout + done.stderr)[-300:]}"}
            pr_site = _venv_site_packages(pr_venv)
            pr_site.mkdir(parents=True, exist_ok=True)
            (pr_site / "cosmos-base.pth").write_text(str(base_site) + "\n", encoding="ascii")
            timings["venv_s"] = round(time.time() - venv_t0, 3)

            inst_t0 = time.time()
            done = subprocess.run(
                [str(base_venv_py), "-m", "pip", "--python", str(pr_py), "install",
                 "--no-deps", "--no-build-isolation", "--no-compile", "-q", "-e", str(pr_src)],
                cwd=neutral, capture_output=True, text=True, timeout=timeout_s,
                stdin=subprocess.DEVNULL, env=child_env,
            )
            timings["install_s"] = round(time.time() - inst_t0, 3)
            if done.returncode != 0:
                return {"status": "fail", "seconds": round(time.time() - started, 2), "timings": timings,
                        "tail": f"pr package install failed: {(done.stdout + done.stderr)[-400:]}"}

            ver_t0 = time.time()
            for cmd in ([str(pr_py), "-c", "import tools.cosmos"],
                        [str(pr_py), "-m", "tools.cosmos", "--help"],
                        [str(pr_cosmos), "--help"]):
                chk = subprocess.run(cmd, cwd=neutral, capture_output=True, text=True,
                                     timeout=min(60.0, timeout_s), stdin=subprocess.DEVNULL, env=child_env)
                if chk.returncode != 0:
                    timings["verify_s"] = round(time.time() - ver_t0, 3)
                    return {"status": "fail", "seconds": round(time.time() - started, 2), "timings": timings,
                            "tail": f"verify {cmd[-1]} failed: {(chk.stdout + chk.stderr)[-300:]}"}
            timings["verify_s"] = round(time.time() - ver_t0, 3)

            install_out = (
                f"[ok] Verified: 'import tools.cosmos' and 'cosmos --help' succeed under {pr_py}\n"
                "[ok] COSMOS PLATFORM SUCCESSFULLY INSTALLED AND VERIFIED\n"
            )
            write_json_atomic(pr_marker, {"install_code": 0, "install_out": install_out, "schema": _BASE_LAYER_SCHEMA})
            _prune_pr_cache(cache, keep=3, base_key=base_key)
            total_s = round(time.time() - started, 2)
            return {"status": "pass", "seconds": total_s, "timings": timings,
                    "tail": (f"TIMING prewarm_demo_venv base_hit={timings['base_hit']} pr_hit=False "
                             f"base_s={timings['base_s']:.3f} stage_s={timings['stage_s']:.3f} "
                             f"venv_s={timings['venv_s']:.3f} install_s={timings['install_s']:.3f} "
                             f"verify_s={timings['verify_s']:.3f} files={timings['stage_files']} total_s={total_s:.2f}")}

        # Fallback when no base layer key was supplied: stage packaging tree and run Use-DemoVenv cleanly.
        stage_t0 = time.time()
        staging = Path(tempfile.mkdtemp(prefix="demo-stage-", dir=workspace))
        timings["stage_files"] = _stage_packaging_tree(worktree, staging)
        timings["stage_s"] = round(time.time() - stage_t0, 3)
        work = Path(tempfile.mkdtemp(prefix="demo-prewarm-", dir=workspace))
        quoted = lambda path: str(path).replace("'", "''")
        script = (f". '{quoted(common)}'; "
                  f"$r = Use-DemoVenv -Repo '{quoted(staging)}' -Work '{quoted(work)}' -Installer '{quoted(installer)}'; "
                  f"if (-not $r.Ok) {{ Write-Host $r.Reason; exit 1 }}")
        done = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                              cwd=str(worktree), capture_output=True, text=True, timeout=timeout_s,
                              stdin=subprocess.DEVNULL, env=child_env)
        tail = (done.stdout + done.stderr)[-800:]
        return {"status": "pass" if done.returncode == 0 else "fail",
                "seconds": round(time.time() - started, 2), "timings": timings, "tail": tail}
    except Exception as exc:  # a pre-warm that cannot run leaves the demos to build their own venv
        return {"status": "fail", "seconds": round(time.time() - started, 2), "timings": timings,
                "tail": f"{type(exc).__name__}: {str(exc)[:200]}"}


def lookup(store: Path, key: str) -> Optional[dict[str, Any]]:
    path = store / f"{key}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def remember(store: Path, key: str, record: dict[str, Any]) -> None:
    """Store a passing result under its key (one file per key, so parallel checks never write the same file)."""
    store.mkdir(parents=True, exist_ok=True)
    (store / f"{key}.json").write_text(json.dumps({**record, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}),
                                       encoding="utf-8")


# --- F-015 Phase 2: fail-closed caching for built-in holdout and real-projects checks ------------------------------

_BUILTIN_EXT_PROBE = r'''
import csv, email.parser, hashlib, importlib.util, json, os, sys, sysconfig
req = json.loads(sys.stdin.read())
for root in req["roots"]:
    if root and root not in sys.path:
        sys.path.append(root)
nc = lambda p: os.path.normcase(os.path.abspath(p))
STDLIB_DIRS = {nc(sysconfig.get_paths()[k]) for k in ("stdlib", "platstdlib")} | {nc(os.path.join(sys.base_prefix, "DLLs"))}
SITE = ("site-packages", "dist-packages")
roots = [os.path.abspath(p) for p in req["roots"] if p and os.path.isdir(p)]
def in_stdlib(path):
    low = nc(path)
    return any(low.startswith(d + os.sep) for d in STDLIB_DIRS) and not any(s in low for s in SITE)
def infos(base):
    try:
        return sorted(os.path.join(base, n) for n in os.listdir(base) if n.endswith(".dist-info"))
    except OSError:
        return []
def owner(path):
    path = os.path.abspath(path)
    for base in roots:
        if not nc(path).startswith(nc(base) + os.sep):
            continue
        rel = os.path.normcase(os.path.relpath(path, base).replace("\\", "/"))
        matches = []
        for info in infos(base):
            try:
                with open(os.path.join(info, "RECORD"), encoding="utf-8", newline="") as h:
                    listed = {os.path.normcase(row[0].replace("\\", "/")) for row in csv.reader(h) if row and row[0]}
                if rel in listed:
                    matches.append(info)
            except (OSError, ValueError, csv.Error):
                pass
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return False
    return None
out = {}
for name in req["names"]:
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        out[name] = ["unidentifiable", "spec-error"]
        continue
    if spec is None:
        out[name] = ["absent"]
        continue
    origin = spec.origin
    if not origin or origin in ("built-in", "frozen"):
        out[name] = ["builtin"]
        continue
    if in_stdlib(origin):
        out[name] = ["stdlib"]
        continue
    if not os.path.isfile(origin):
        out[name] = ["unidentifiable", "no-file"]
        continue
    info = owner(origin)
    if info is False:
        out[name] = ["unidentifiable", "multiple-dists"]
        continue
    try:
        with open(origin, "rb") as h:
            origin_sha = hashlib.sha256(h.read()).hexdigest()
    except OSError:
        out[name] = ["unidentifiable", "unreadable"]
        continue
    if info:
        try:
            with open(os.path.join(info, "METADATA"), encoding="utf-8", errors="replace") as h:
                meta = email.parser.Parser().parse(h, headersonly=True)
            with open(os.path.join(info, "RECORD"), "rb") as h:
                rec_sha = hashlib.sha256(h.read()).hexdigest()
            out[name] = ["dist", meta.get("Name") or "", meta.get("Version") or "", nc(origin), origin_sha, rec_sha]
        except OSError:
            out[name] = ["unidentifiable", "dist-unreadable"]
    else:
        out[name] = ["file", nc(origin), origin_sha]
print(json.dumps(out, sort_keys=True))
'''

_BUILTIN_EXT_CACHE: dict[tuple[Any, ...], Optional[list[Any]]] = {}
_BUILTIN_EXT_LOCK = threading.Lock()


def has_link_or_unsafe_ancestor(path: Path) -> bool:
    """True when ``path`` or any existing ancestor directory is a symlink, junction, reparse point or non-directory."""
    from tools import cosmos_gate_holdout as holdout

    abs_path = Path(os.path.abspath(str(path)))
    for ancestor in reversed(abs_path.parents):
        try:
            if not os.path.lexists(ancestor):
                continue
            if holdout._is_link(ancestor):
                return True
            info = os.lstat(ancestor)
            if not stat.S_ISDIR(info.st_mode):
                return True
        except OSError:
            return True
    try:
        if os.path.lexists(abs_path) and holdout._is_link(abs_path):
            return True
    except OSError:
        return True
    return False


def _has_tree_links(root: Path, *, skip_top_dirs: frozenset[str] = frozenset()) -> bool:
    """True when ``root`` or any entry below it is a symlink/junction/reparse point or non-file/non-dir."""
    from tools import cosmos_gate_holdout as holdout

    if holdout._is_link(root):
        return True
    stack = [root]
    while stack:
        current = stack.pop()
        is_top = current == root
        try:
            entries = list(os.scandir(current))
        except OSError:
            return True
        for entry in entries:
            if is_top and entry.name in skip_top_dirs:
                continue
            if holdout._link_like(entry):
                return True
            if entry.is_dir(follow_symlinks=False):
                stack.append(Path(entry.path))
            elif not entry.is_file(follow_symlinks=False):
                return True
    return False


def safe_dir_digest(directory: Path, *, skip_dirs: frozenset[str] = frozenset()) -> Optional[list[list[str]]]:
    """Return sorted ``[[rel_posix, sha256], ...]`` for all regular files below ``directory``; ``None`` if unsafe/linked."""
    from tools import cosmos_gate_holdout as holdout

    directory = Path(directory)
    if has_link_or_unsafe_ancestor(directory) or not directory.is_dir():
        return None
    files: list[list[str]] = []
    stack: list[tuple[str, str, bool]] = [(str(directory), "", False)]
    while stack:
        current, prefix, in_skipped = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            return None
        for entry in entries:
            if holdout._link_like(entry):
                return None
            if entry.is_dir(follow_symlinks=False):
                stack.append((entry.path, f"{prefix}{entry.name}/", in_skipped or entry.name in skip_dirs))
            elif entry.is_file(follow_symlinks=False):
                if in_skipped:
                    continue
                try:
                    with open(entry.path, "rb") as handle:
                        digest = hashlib.file_digest(handle, "sha256").hexdigest()
                except OSError:
                    return None
                files.append([f"{prefix}{entry.name}", digest])
            else:
                return None
    files.sort(key=lambda item: item[0])
    return files


_BLOB_SHA256_CACHE: dict[tuple[bytes, str, bytes, int], str] = {}
_BLOB_SHA256_LOCK = threading.Lock()


def _safe_git_dir_digest(code_root: Path, subdir: str, *,
                           skip_dirs: frozenset[str] = frozenset()) -> Optional[list[list[str]]]:
    """Index-accelerated equivalent of ``safe_dir_digest(code_root / subdir)`` when files match clean non-racy index entries."""
    from tools import cosmos_gate_holdout as holdout

    code_root = Path(code_root)
    directory = code_root / subdir
    if has_link_or_unsafe_ancestor(directory) or not directory.is_dir():
        return None
    parsed = _read_git_index(code_root, with_stats=True)
    gdir = _git_dir_of(code_root)
    common = _common_git_dir_of(gdir) if gdir is not None else None
    if parsed is None or gdir is None or common is None:
        return safe_dir_digest(directory, skip_dirs=skip_dirs)

    idx_mtime_ns, idx_entries = parsed
    prefix_root = subdir.strip("/") + "/"
    idx_map: dict[str, tuple[bytes, int, int, int]] = {}
    for path, sha_b, idx_cns, idx_mns, idx_sz in idx_entries:
        if path.startswith(prefix_root):
            rel_sub = path[len(prefix_root):]
            if rel_sub == ".gitattributes" or rel_sub.endswith("/.gitattributes"):
                return safe_dir_digest(directory, skip_dirs=skip_dirs)
            idx_map[rel_sub] = (sha_b, idx_cns, idx_mns, idx_sz)

    try:
        info_attrs = common / "info" / "attributes"
        worktree_cfg = gdir / "config.worktree"
        cfg_path = common / "config"
        root_attrs = code_root / ".gitattributes"
        if (holdout._is_link(info_attrs) or info_attrs.exists()
                or holdout._is_link(worktree_cfg) or worktree_cfg.exists()
                or holdout._is_link(cfg_path)
                or holdout._is_link(root_attrs)
                or (root_attrs.exists() and not root_attrs.is_file())):
            return safe_dir_digest(directory, skip_dirs=skip_dirs)
        cfg_bytes = cfg_path.read_bytes() if cfg_path.is_file() else b""
        attr_bytes = root_attrs.read_bytes() if root_attrs.is_file() else b""
    except OSError:
        return safe_dir_digest(directory, skip_dirs=skip_dirs)

    if b"filter" in cfg_bytes.lower():
        return safe_dir_digest(directory, skip_dirs=skip_dirs)
    for raw_line in attr_bytes.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(b"#"):
            continue
        if any(tok == b"ident" or tok.startswith(b"filter=") for tok in line.split()):
            return safe_dir_digest(directory, skip_dirs=skip_dirs)

    eol_sig = hashlib.sha256(
        cfg_bytes + b"\0" + attr_bytes + b"\0"
        + os.environ.get("GIT_CONFIG_GLOBAL", "").encode("utf-8", "surrogateescape") + b"\0"
        + os.environ.get("GIT_CONFIG_SYSTEM", "").encode("utf-8", "surrogateescape") + b"\0"
        + os.environ.get("GIT_CONFIG_NOSYSTEM", "").encode("utf-8", "surrogateescape") + b"\0"
        + os.environ.get("HOME", "").encode("utf-8", "surrogateescape")
    ).digest()
    racy_cutoff_ns = idx_mtime_ns - 30_000_000

    files: list[list[str]] = []
    stack: list[tuple[str, str, bool]] = [(str(directory), "", False)]
    while stack:
        current, prefix, in_skipped = stack.pop()
        try:
            dir_entries = list(os.scandir(current))
        except OSError:
            return None
        for entry in dir_entries:
            if holdout._link_like(entry):
                return None
            if entry.is_dir(follow_symlinks=False):
                stack.append((entry.path, f"{prefix}{entry.name}/", in_skipped or entry.name in skip_dirs))
            elif entry.is_file(follow_symlinks=False):
                if in_skipped:
                    continue
                if entry.name == ".gitattributes":
                    return safe_dir_digest(directory, skip_dirs=skip_dirs)
                rel_posix = f"{prefix}{entry.name}"
                idx_info = idx_map.get(rel_posix)
                digest: Optional[str] = None
                cache_key: Optional[tuple[bytes, str, bytes, int]] = None
                if idx_info is not None:
                    sha_b, idx_cns, idx_mns, idx_sz = idx_info
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        return None
                    if ((getattr(st, "st_file_attributes", 0) & 0x400) == 0
                            and (idx_cns != 0 or idx_mns != 0)
                            and st.st_size == idx_sz
                            and st.st_mtime_ns == idx_mns
                            and st.st_ctime_ns == idx_cns
                            and st.st_mtime_ns < racy_cutoff_ns):
                        cache_key = (eol_sig, f"{prefix_root}{rel_posix}", sha_b, idx_sz)
                        with _BLOB_SHA256_LOCK:
                            hit_digest = _bounded_get(_BLOB_SHA256_CACHE, cache_key)
                            digest = None if hit_digest is _CACHE_MISSING else hit_digest
                if digest is None:
                    try:
                        with open(entry.path, "rb") as handle:
                            digest = hashlib.file_digest(handle, "sha256").hexdigest()
                    except OSError:
                        return None
                    if cache_key is not None:
                        with _BLOB_SHA256_LOCK:
                            _bounded_put(_BLOB_SHA256_CACHE, cache_key, digest, _BLOB_SHA256_CACHE_MAX)
                files.append([rel_posix, digest])
            else:
                return None
    files.sort(key=lambda item: item[0])
    return files


_CLEAN_HEAD_TREES: dict[tuple[str, str], str] = {}
_CLEAN_HEAD_LOCK = threading.Lock()
_TRUSTED_OWN_CACHE: dict[tuple[str, tuple[str, ...]], tuple[dict[str, int], dict[str, tuple[int, int, int]], list[list[str]]]] = {}
_TRUSTED_OWN_LOCK = threading.Lock()


def trusted_own_code(code_root: Path, entry_modules: list[str],
                     prehashed: Optional[dict[str, str]] = None) -> Optional[list[list[str]]]:
    """Hash ``entry_modules`` and their transitive in-repo Python imports on disk under ``code_root``."""
    from tools import cosmos_gate_holdout as holdout

    code_root = Path(code_root)
    tools_dir = code_root / "tools"
    if has_link_or_unsafe_ancestor(tools_dir) or not tools_dir.is_dir():
        return None
    norm_entries = tuple(str(mod).replace("\\", "/") for mod in entry_modules)
    cache_key = (os.path.normcase(os.path.abspath(str(code_root))), norm_entries)
    if prehashed is None:
        with _TRUSTED_OWN_LOCK:
            cached = _bounded_get(_TRUSTED_OWN_CACHE, cache_key)
        if cached is not _CACHE_MISSING:
            dir_mtimes, file_stats, cached_result = cached
            valid = True
            for dpath, want_mtime in dir_mtimes.items():
                try:
                    p = Path(dpath)
                    if holdout._is_link(p):
                        valid = False
                        break
                    st = os.lstat(dpath)
                    if (not stat.S_ISDIR(st.st_mode)
                            or (getattr(st, "st_file_attributes", 0) & 0x400) != 0
                            or st.st_mtime_ns != want_mtime):
                        valid = False
                        break
                except OSError:
                    valid = False
                    break
            if valid:
                for fpath, want_stat in file_stats.items():
                    try:
                        p = Path(fpath)
                        if holdout._is_link(p):
                            valid = False
                            break
                        st = os.lstat(fpath)
                        if (not stat.S_ISREG(st.st_mode)
                                or (getattr(st, "st_file_attributes", 0) & 0x400) != 0
                                or (st.st_mtime_ns, st.st_ctime_ns, st.st_size) != want_stat):
                            valid = False
                            break
                    except OSError:
                        valid = False
                        break
            if valid:
                return [list(item) for item in cached_result]
            with _TRUSTED_OWN_LOCK:
                _TRUSTED_OWN_CACHE.pop(cache_key, None)
    available: dict[str, str] = {}
    dir_mtimes_now: dict[str, int] = {}
    stack: list[tuple[str, str, bool]] = [(str(tools_dir), "tools/", False)]
    while stack:
        current, prefix, in_skipped = stack.pop()
        if not in_skipped:
            try:
                dir_mtimes_now[current] = os.lstat(current).st_mtime_ns
            except OSError:
                return None
        try:
            entries = list(os.scandir(current))
        except OSError:
            return None
        for entry in entries:
            if holdout._link_like(entry):
                return None
            if entry.is_dir(follow_symlinks=False):
                stack.append((entry.path, f"{prefix}{entry.name}/", in_skipped or entry.name == "__pycache__"))
            elif entry.is_file(follow_symlinks=False):
                if in_skipped or not entry.name.endswith(".py"):
                    continue
                available[f"{prefix}{entry.name}"] = entry.path
            else:
                return None

    hashed: dict[str, str] = {}
    file_stats_now: dict[str, tuple[int, int, int]] = {}
    entry_set = set(norm_entries)
    todo = list(norm_entries)
    while todo:
        path = todo.pop()
        if path in hashed or not path.endswith(".py"):
            continue
        disk_path = available.get(path)
        if disk_path is None:
            if path in entry_set:
                return None
            continue
        digest = prehashed.get(path) if prehashed is not None else None
        if prehashed is None:
            try:
                st = os.lstat(disk_path)
                file_stats_now[disk_path] = (st.st_mtime_ns, st.st_ctime_ns, st.st_size)
            except OSError:
                return None
        if digest is None:
            try:
                with open(disk_path, "rb") as handle:
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
            except OSError:
                return None
        hashed[path] = digest
        slash = path.rfind("/")
        parent_parts = path[:slash].split("/") if slash > 0 else []
        for depth in range(1, len(parent_parts) + 1):
            pkg_init = "/".join(parent_parts[:depth]) + "/__init__.py"
            if pkg_init in available and pkg_init not in hashed:
                todo.append(pkg_init)
        for name in _imports_of(path, digest, code_root):
            parts = name.split(".")
            for depth in range(1, len(parts) + 1):
                base = "/".join(parts[:depth])
                for cand in (base + ".py", base + "/__init__.py"):
                    if cand in available and cand not in hashed:
                        todo.append(cand)
    out = [[path, hashed[path]] for path in sorted(hashed)]
    if prehashed is None:
        racy_cutoff = time.time_ns() - 30_000_000
        if (all(mtime < racy_cutoff for mtime in dir_mtimes_now.values())
                and all(fstat[0] < racy_cutoff for fstat in file_stats_now.values())):
            with _TRUSTED_OWN_LOCK:
                _bounded_put(_TRUSTED_OWN_CACHE, cache_key,
                             (dir_mtimes_now, file_stats_now, [list(item) for item in out]),
                             _TRUSTED_OWN_CACHE_MAX)
    return out


def _external_dependency_states(candidate_root: Path, candidate_tools: list[list[str]],
                                python_exe: str, python_sha256: str, *,
                                blob_reader: Optional[Callable[[str], Optional[bytes]]] = None,
                                check_untracked: bool = True) -> Optional[list[Any]]:
    """Identify external imports of ``tools/cosmos_bind.py`` under ``python_exe``'s historical roots; ``None`` if unknown."""
    from tools import cosmos_gate_holdout as holdout

    entries = sorted((f"tools/{rel}", sha) for rel, sha in candidate_tools if rel.endswith(".py"))
    by_path = dict(entries)
    if "tools/cosmos_bind.py" not in by_path:
        return None
    external = external_imports({"module": "tools/cosmos_bind.py", "argv": []}, entries, Path(candidate_root),
                                blob_reader=blob_reader, check_untracked=check_untracked)
    if not external:
        return []
    if check_untracked:
        for name in external:
            if _untracked_module_on_disk(name, Path(candidate_root)):
                return None
    roots = [str(r) for r in holdout.historical_dependency_roots(Path(python_exe))]
    root_stats = []
    for r in roots:
        try:
            st = os.stat(r)
            root_stats.append((r, st.st_mtime_ns, st.st_size))
        except OSError:
            root_stats.append((r, None, None))
    cache_key = (python_exe, python_sha256, tuple(root_stats), tuple(external))
    with _BUILTIN_EXT_LOCK:
        cached = _bounded_get(_BUILTIN_EXT_CACHE, cache_key)
    if cached is not _CACHE_MISSING:
        if cached is None:
            return None
        origins_ok = True
        for _mod, info in cached:
            if isinstance(info, list) and info[0] in ("dist", "file"):
                origin = Path(info[3] if info[0] == "dist" else info[1])
                want = info[4] if info[0] == "dist" else info[2]
                try:
                    if hashlib.sha256(origin.read_bytes()).hexdigest() != want:
                        origins_ok = False
                        break
                except OSError:
                    origins_ok = False
                    break
        if origins_ok:
            return json.loads(json.dumps(cached))
        with _BUILTIN_EXT_LOCK:
            _BUILTIN_EXT_CACHE.pop(cache_key, None)
    with tempfile.TemporaryDirectory(prefix="cosmos-builtin-ext-") as neutral:
        try:
            done = subprocess.run([python_exe, "-I", "-B", "-c", _BUILTIN_EXT_PROBE], cwd=neutral,
                                  input=json.dumps({"names": external, "roots": roots}),
                                  capture_output=True, text=True, timeout=15,
                                  stop_owned_tree_on_timeout=True)
        except (OSError, subprocess.SubprocessError):
            return None
    if done.returncode != 0:
        return None
    try:
        found = json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    if not isinstance(found, dict) or set(found) != set(external):
        return None
    items: list[Any] = []
    for mod in external:
        entry = found[mod]
        if not isinstance(entry, list) or not entry or entry[0] == "unidentifiable":
            return None
        items.append([mod, entry])
    with _BUILTIN_EXT_LOCK:
        _bounded_put(_BUILTIN_EXT_CACHE, cache_key, json.loads(json.dumps(items)), _BUILTIN_EXT_CACHE_MAX)
    return items


def project_state_fingerprint(project: Path) -> Optional[dict[str, Any]]:
    """Verified fingerprint of one holdout/real-project target; ``None`` if unsafe, linked, broken or unreadable."""
    from tools import cosmos_gate_holdout as holdout

    project = Path(project)
    if has_link_or_unsafe_ancestor(project):
        return None
    if not os.path.lexists(project):
        return {"project": str(project), "present": False}
    if not project.is_dir():
        return None
    pinned, why = holdout._pin_chain([project])
    if pinned is None or why is not None:
        return None
    manifest, memory, state, git_dir = (
        project / holdout.MANIFEST, project / holdout.MEMORY, project / holdout.WORLD, project / ".git"
    )
    for source in (manifest, memory, state, git_dir):
        if os.path.lexists(source) and holdout._is_link(source):
            return None
    if not manifest.is_file():
        return None
    if os.path.lexists(state) and not state.is_dir():
        return None
    if os.path.lexists(memory) and not memory.is_file():
        return None
    if _has_tree_links(project, skip_top_dirs=frozenset({".git"})):
        return None

    resolved_project = str(project.resolve())
    head_oid = _resolve_head_oid(project)
    meta = _read_git_index(project, with_meta=True) if head_oid else None
    ls_files_sha: Optional[str] = None
    dirty_lines: list[str] = []
    used_fast_status = False
    if head_oid and meta is not None and meta[1] is not None:
        tree_key = (resolved_project, head_oid)
        with _CLEAN_HEAD_LOCK:
            cached_ls = _bounded_get(_CLEAN_HEAD_TREES, tree_key)
            cached_root = _bounded_get(_HEAD_ROOT_TREES, tree_key)
        if (cached_ls is not _CACHE_MISSING and cached_root is not _CACHE_MISSING
                and cached_root == meta[1] and _tracked_tree_matches_index(project, meta[0], meta[2])):
            ls_files_sha = cached_ls
            used_fast_status = True

    if not used_fast_status:
        status_done = subprocess.run(
            ["git", "-C", str(project), "status", "--porcelain=v2", "--branch", "--untracked-files=no"],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        )
        if status_done.returncode != 0:
            return None
        head_oid = ""
        dirty_lines = []
        for line in status_done.stdout.splitlines():
            if line.startswith("# branch.oid "):
                head_oid = line[len("# branch.oid "):].strip()
            elif not line.startswith("# "):
                dirty_lines.append(line)
        if not head_oid or head_oid == "(initial)" or not re.fullmatch(r"[0-9a-f]{40,64}", head_oid):
            return None

        tree_key = (resolved_project, head_oid)
        if not dirty_lines:
            with _CLEAN_HEAD_LOCK:
                hit_ls = _bounded_get(_CLEAN_HEAD_TREES, tree_key)
                ls_files_sha = None if hit_ls is _CACHE_MISSING else hit_ls
        if ls_files_sha is None:
            meta_now = _read_git_index(project, with_meta=True)
            if meta_now is not None:
                ls_text = "".join(
                    f"{mode:06o} {sha_b.hex()} 0\t{path}\n"
                    for path, sha_b, _c, _m, _s, mode in meta_now[2]
                )
                ls_files_sha = hashlib.sha256(ls_text.encode("utf-8")).hexdigest()
                if not dirty_lines:
                    with _CLEAN_HEAD_LOCK:
                        _bounded_put(_CLEAN_HEAD_TREES, tree_key, ls_files_sha, _CLEAN_HEAD_TREES_MAX)
                        if meta_now[1] is not None:
                            _bounded_put(_HEAD_ROOT_TREES, tree_key, meta_now[1], _HEAD_ROOT_TREES_MAX)
            else:
                ls_done = subprocess.run(["git", "-C", str(project), "ls-files", "-s"],
                                         capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
                if ls_done.returncode != 0:
                    return None
                for line in ls_done.stdout.splitlines():
                    if line.startswith("120000 "):
                        return None  # committed symlink inside the project must be refused by copy_project, never cached
                ls_files_sha = hashlib.sha256(ls_done.stdout.encode("utf-8")).hexdigest()
                if not dirty_lines:
                    with _CLEAN_HEAD_LOCK:
                        _bounded_put(_CLEAN_HEAD_TREES, tree_key, ls_files_sha, _CLEAN_HEAD_TREES_MAX)
        elif meta is not None and meta[1] is not None:
            with _CLEAN_HEAD_LOCK:
                if _bounded_get(_HEAD_ROOT_TREES, tree_key) is _CACHE_MISSING:
                    _bounded_put(_HEAD_ROOT_TREES, tree_key, meta[1], _HEAD_ROOT_TREES_MAX)

    if dirty_lines:
        diff_head = subprocess.run(["git", "-C", str(project), "diff", "--binary", "HEAD"],
                                   capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        diff_cached = subprocess.run(["git", "-C", str(project), "diff", "--binary", "--cached", "HEAD"],
                                     capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        if diff_head.returncode != 0 or diff_cached.returncode != 0:
            return None
        diff_head_sha = hashlib.sha256(diff_head.stdout).hexdigest()
        diff_cached_sha = hashlib.sha256(diff_cached.stdout).hexdigest()
    else:
        empty_sha = hashlib.sha256(b"").hexdigest()
        diff_head_sha = empty_sha
        diff_cached_sha = empty_sha

    try:
        manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        memory_sha = hashlib.sha256(memory.read_bytes()).hexdigest() if memory.is_file() else None
    except OSError:
        return None
    world_digest: Optional[list[list[str]]] = []
    if state.is_dir():
        world_digest = safe_dir_digest(state)
        if world_digest is None:
            return None
    if holdout._chain_unchanged([project], pinned) is not None:
        return None
    return {
        "project": str(project),
        "present": True,
        "head": head_oid,
        "ls_files_sha256": ls_files_sha,
        "diff_head_sha256": diff_head_sha,
        "diff_cached_sha256": diff_cached_sha,
        "manifest_sha256": manifest_sha,
        "memory_sha256": memory_sha,
        "world": world_digest,
    }


def optional_real_projects_absent(projects: list[Any]) -> bool:
    """True when every configured real-project is ``optional: True`` and safely absent from disk (never a symlink)."""
    if not projects:
        return False
    for project in projects:
        if not isinstance(project, dict) or project.get("optional") is not True:
            return False
        raw_path = project.get("path")
        name = project.get("name")
        if not name or not raw_path:
            return False
        path = Path(str(raw_path))
        if has_link_or_unsafe_ancestor(path) or os.path.lexists(path):
            return False
    return True


def _shared_get(shared: Optional[dict[str, Any]], key: Any, compute: Any) -> Any:
    """Compute ``compute()`` once per ``key`` inside a per-round shared cache."""
    if shared is None:
        return compute()
    lock = shared["_lock"]
    with lock:
        slot = shared.get(key)
        if slot is None:
            event = threading.Event()
            box: list[Any] = []
            shared[key] = (event, box)
            is_owner = True
        else:
            event, box = slot
            is_owner = False
    if is_owner:
        try:
            box.append(compute())
        finally:
            event.set()
    else:
        event.wait()
    if not box:
        raise RuntimeError("shared computation failed")
    return box[0]


_CLEAN_TOOLS_DIGEST: dict[tuple[Any, ...], list[list[str]]] = {}
_CLEAN_TOOLS_LOCK = threading.Lock()


def _clean_tools_key(entries: list[tuple[str, str]]) -> Optional[tuple[Any, ...]]:
    tools_items = tuple(sorted((p, b) for p, b in entries if p == "tools" or p.startswith("tools/")))
    if not tools_items:
        return None
    attr_blob = ""
    for path, blob in entries:
        if path == ".gitattributes":
            attr_blob = blob
            break
    env_sig = (
        os.environ.get("GIT_CONFIG_GLOBAL", ""),
        os.environ.get("GIT_CONFIG_SYSTEM", ""),
        os.environ.get("GIT_CONFIG_NOSYSTEM", ""),
        os.environ.get("HOME", ""),
    )
    return tools_items, attr_blob, env_sig


def lookup_clean_tools_digest(entries: Optional[list[tuple[str, str]]]) -> Optional[list[list[str]]]:
    """Return cached ``candidate_tools`` digest for an unmaterialized clean candidate tree, or None."""
    if entries is None:
        return None
    key = _clean_tools_key(entries)
    if key is None:
        return None
    with _CLEAN_TOOLS_LOCK:
        cached = _bounded_get(_CLEAN_TOOLS_DIGEST, key)
    return [list(item) for item in cached] if cached is not _CACHE_MISSING else None


def store_clean_tools_digest(entries: list[tuple[str, str]], digest: list[list[str]]) -> None:
    """Cache clean ``candidate_tools`` digest only when relative file paths match tracked ``tools/`` paths."""
    key = _clean_tools_key(entries)
    if key is None:
        return
    expected_rels = sorted(p[len("tools/"):] for p, _ in entries if p.startswith("tools/"))
    if sorted(str(item[0]) for item in digest) != expected_rels:
        return
    with _CLEAN_TOOLS_LOCK:
        _bounded_put(_CLEAN_TOOLS_DIGEST, key, [list(item) for item in digest], _CLEAN_TOOLS_DIGEST_MAX)


def builtin_fingerprint(name: str, spec: dict[str, Any], worktree: Path, trusted_root: Path,
                        entries: Optional[list[tuple[str, str]]], gate_code: list[list[str]],
                        strict: bool, interpreter: Optional[dict[str, Any]], *,
                        cases_path: Optional[Path] = None,
                        shared: Optional[dict[str, Any]] = None,
                        blob_reader: Optional[Callable[[str], Optional[bytes]]] = None,
                        precomputed_tools: Optional[list[list[str]]] = None,
                        cache_clean_tools: bool = False) -> Optional[str]:
    """Fail-closed cache key for ``holdout`` and ``real-projects``. Returns ``None`` whenever reuse would be unsafe."""
    from tools import cosmos_gate_holdout as holdout, cosmos_vault as vault

    if entries is None or interpreter is None or not any(item[0] == "trust-context" for item in gate_code):
        return None
    cases_list = list(spec.get("cases", [])) if name == "holdout" else []
    projects_list = list(spec.get("projects", [])) if name == "real-projects" else []
    targets = cases_list if name == "holdout" else [
        {"project": p.get("path", ""), "optional": bool(p.get("optional", False))}
        for p in projects_list if isinstance(p, dict)
    ]
    if not targets:
        return None  # empty specs (e.g. strict holdout failure or deadline unit fixtures) always run fresh

    raw_spec_sha: Optional[str] = None
    if name == "holdout" and cases_path is not None:
        if has_link_or_unsafe_ancestor(cases_path) or not cases_path.is_file():
            return None
        try:
            raw_spec_sha = hashlib.sha256(cases_path.read_bytes()).hexdigest()
        except OSError:
            return None

    py = (interpreter.get("python") or {})
    py_exe, py_sha = py.get("executable"), py.get("sha256")
    has_tools_dir = precomputed_tools is not None or (worktree / "tools").is_dir()
    code_root = worktree if has_tools_dir else trusted_root

    def _compute_common() -> Optional[tuple[Any, list[list[str]], dict[str, Any], dict[str, Any]]]:
        if has_link_or_unsafe_ancestor(worktree) or (precomputed_tools is None and has_link_or_unsafe_ancestor(code_root / "tools")):
            return None
        if precomputed_tools is not None:
            candidate_tools = [list(item) for item in precomputed_tools]
        else:
            candidate_tools = _safe_git_dir_digest(code_root, "tools", skip_dirs=frozenset({"__pycache__"}))
            if candidate_tools is None:
                return None
            if cache_clean_tools and code_root == worktree:
                store_clean_tools_digest(entries, candidate_tools)
        tracked_tools = [[p, b] for p, b in entries if p == "tools" or p.startswith("tools/")]

        prehashed_trusted = {f"tools/{rel}": sha for rel, sha in candidate_tools} if code_root == trusted_root else None
        trusted_own = trusted_own_code(trusted_root, ["tools/cosmos_gate_holdout.py", "tools/cosmos_vault_worker.py"],
                                       prehashed=prehashed_trusted)
        if trusted_own is None:
            return None

        try:
            restricted_required = vault.restricted_dispatch_required()
            found_worker = vault.worker_module()
        except Exception:
            return None
        worker_runtime: dict[str, Any] = {"restricted_required": restricted_required, "dispatch": "historical"}
        if found_worker.get("module") is not None:
            worker_path = Path(str(found_worker["path"]))
            if has_link_or_unsafe_ancestor(worker_path) or not worker_path.is_file():
                return None
            child_py = Path(holdout.child_python())
            if has_link_or_unsafe_ancestor(child_py) or not child_py.is_file():
                return None
            try:
                timeout_lim, protected_root, dep_dirs = holdout.child_limits()
                dep_hashes = []
                for dep in dep_dirs:
                    digest = safe_dir_digest(dep)
                    if digest is None:
                        return None
                    dep_hashes.append([str(dep), digest])
                worker_runtime = {
                    "restricted_required": restricted_required,
                    "dispatch": "restricted",
                    "worker_sha256": hashlib.sha256(worker_path.read_bytes()).hexdigest(),
                    "child_python_sha256": hashlib.sha256(child_py.read_bytes()).hexdigest(),
                    "timeout": timeout_lim,
                    "protected_root": str(protected_root) if protected_root else None,
                    "deps": dep_hashes,
                }
            except Exception:
                return None
        elif restricted_required:
            return None  # blocked installation always runs fresh and fails closed
        else:
            if not py_exe or not py_sha:
                return None
            ext_deps = _external_dependency_states(
                code_root, candidate_tools, py_exe, py_sha,
                blob_reader=blob_reader if precomputed_tools is not None else None,
                check_untracked=(precomputed_tools is None),
            )
            if ext_deps is None:
                return None
            worker_runtime["external_deps"] = ext_deps
        return candidate_tools, tracked_tools, trusted_own, worker_runtime

    common = _shared_get(shared, ("common", str(worktree), str(trusted_root), str(py_exe), str(py_sha)), _compute_common)
    if common is None:
        return None
    candidate_tools, tracked_tools, trusted_own, worker_runtime = common

    seen_projects: dict[str, dict[str, Any]] = {}
    project_states: list[dict[str, Any]] = []
    for target in targets:
        proj_str = str(target.get("project") or "")
        if not proj_str:
            return None
        if proj_str not in seen_projects:
            fp = _shared_get(shared, ("project", proj_str), lambda p=proj_str: project_state_fingerprint(Path(p)))
            if fp is None:
                return None
            seen_projects[proj_str] = fp
        project_states.append(seen_projects[proj_str])

    payload = {
        "schema": 1,
        "name": name,
        "strict": bool(strict),
        "spec": spec,
        "cases_file_sha256": raw_spec_sha,
        "candidate_tools": candidate_tools,
        "tracked_tools": tracked_tools,
        "trusted_own": trusted_own,
        "gate": gate_code,
        "interpreter": interpreter,
        "worker_runtime": worker_runtime,
        "projects": project_states,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


# --- one heavy job per machine (X-012) -------------------------------------------------------------------------------
HEAVY_ENV = "COSMOS_GATE_HEAVY"  # set while a heavy job holds the machine's lock; children it starts do not take it again


class HeavyJobBusy(RuntimeError):
    """Another heavy job (a gate round or a self-check) holds the machine's lock. Callers that must not wait, such as
    ``gate requeue`` (X-169), raise this instead of racing the running job."""


@contextmanager
def heavy_job_nowait(name: str, home: Path) -> Iterator[dict[str, Any]]:
    """Take the machine's heavy-job lock WITHOUT waiting, or raise :class:`HeavyJobBusy`. A child of the holder
    (``HEAVY_ENV`` set) proceeds: it already runs inside the job. This is the fail-fast twin of :func:`heavy_job` for a
    caller that must not block for a whole round (X-169: a requeue may not write state.json mid-round)."""
    info: dict[str, Any] = {"name": name, "waited_s": 0.0}
    if os.environ.get(HEAVY_ENV):
        info["inherited"] = True
        yield info
        return
    home.mkdir(parents=True, exist_ok=True)
    handle = open(home / "heavy.lock", "a+b")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise HeavyJobBusy(
                f"another heavy job (a gate round or self-check) holds the machine's lock {home / 'heavy.lock'}") from exc
        os.environ[HEAVY_ENV] = name
        try:
            yield info
        finally:
            os.environ.pop(HEAVY_ENV, None)
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


@contextmanager
def heavy_job(name: str, home: Path) -> Iterator[dict[str, Any]]:
    """Hold the machine's heavy-job lock (one gate round or self-check at a time, under the gate home). A second job waits
    for the first; it never runs concurrently. A child process started by the holder does not take the lock again (it
    would wait for its own parent), which the holder marks with HEAVY_ENV."""
    info: dict[str, Any] = {"name": name, "waited_s": 0.0}
    if os.environ.get(HEAVY_ENV):
        yield info
        return
    home.mkdir(parents=True, exist_ok=True)
    handle = open(home / "heavy.lock", "a+b")
    started = time.time()
    try:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.5)  # another heavy job holds the machine: wait, never run alongside it
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        info["waited_s"] = round(time.time() - started, 2)
        from tools import cosmos_gate_load  # X-020: the machine's heavy job yields the CPU when enabled
        info["priority"] = cosmos_gate_load.lower_priority()
        os.environ[HEAVY_ENV] = name
        try:
            yield info
        finally:
            os.environ.pop(HEAVY_ENV, None)
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


# --- a short exclusive lock for read-modify-write of the gate's own files (X-013) ------------------------------------------

@contextmanager
def exclusive_file(path: Path, wait_s: float = 60.0) -> Iterator[None]:
    """Hold an exclusive OS lock on ``path`` (created if missing) while the caller reads, changes and writes a gate file
    (state.json, approvals.json). The same OS primitive as heavy_job (msvcrt on Windows, fcntl elsewhere); the lock is
    released by the OS if the holder dies. A holder that does not release within ``wait_s`` raises TimeoutError rather than
    letting a second writer go ahead and lose an update."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    deadline = time.time() + wait_s
    try:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() > deadline:
                        raise TimeoutError(f"{path.name} is held by another gate process")
                    time.sleep(0.02)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.time() > deadline:
                        raise TimeoutError(f"{path.name} is held by another gate process")
                    time.sleep(0.02)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


def write_json_atomic(path: Path, data: Any) -> None:
    """Write JSON so a reader never sees half a file: a temporary file in the same folder, then an atomic replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(temporary, path)  # on Windows a reader that has the file open for an instant makes this fail: retry
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def read_text(path: Path, attempts: int = 40) -> str:
    """Read a text file, retrying briefly when Windows refuses it.

    A file that is being atomically replaced is delete-pending for an instant, and opening it in that instant fails with
    a sharing violation (PermissionError). A reader must not fail because a writer replaced the file under it: the same
    reason the writer retries its replace."""
    for attempt in range(attempts):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.02)
    raise AssertionError("unreachable")  # pragma: no cover
