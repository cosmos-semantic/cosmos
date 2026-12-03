"""Cosmos retrieval index: build, status (freshness), and search.

The index is derived, disposable state stored at
``<project root>/.cosmos/retrieval/index.sqlite3``. It is never a source of
truth: every result carries a path and line range to verify against the
working tree, and ``status`` reports whether the index still matches HEAD.

Corpus: the files ``git ls-files`` reports for the project root (tracked
files only), minus binary, oversized, excluded-extension and
sensitive-looking paths. Content is taken from the working tree and
redacted before chunking, so secrets never become stored text or terms.

Ranking:
* always BM25 over code-aware terms (path and symbol terms boosted);
* when the index was built with a dense embedder, BM25 and cosine rankings
  are fused with reciprocal rank fusion (RRF).
"""
from __future__ import annotations

import hashlib
import math
import os
import sqlite3
from tools import cosmos_proc as subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .embedders import Embedder, LexicalEmbedder, OnnxEmbedder, RetrievalConfigError, select_embedder
from .text import chunk_lines, is_sensitive_path, path_terms, redact, tokenize
from .vectors import to_blob, try_load_sqlite_vec, vector_search

SCHEMA_VERSION = "1"
INDEX_RELATIVE_PATH = Path(".cosmos") / "retrieval" / "index.sqlite3"
DEFAULT_MAX_FILE_BYTES = 400_000
BM25_K1 = 1.2
BM25_B = 0.75
PATH_WEIGHT = 1.5
SYMBOL_WEIGHT = 2.0
RRF_K = 60
GIT_TIMEOUT_SECONDS = 60

EXCLUDED_EXTENSIONS = frozenset(
    {
        # binaries, archives, media, fonts
        ".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".webp", ".pdf", ".svgz",
        ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".whl", ".bundle", ".jar",
        ".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyo", ".class", ".o", ".a",
        ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4", ".wav", ".mov",
        ".db", ".sqlite", ".sqlite3", ".onnx", ".pt", ".npy",
        # append-only data logs and lockfiles: large, repetitive, low retrieval value
        ".jsonl", ".lock",
    }
)
EXCLUDED_FILENAMES = frozenset({"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock"})


def pipeline_fingerprint() -> str:
    """Fingerprint of everything that turns file bytes into stored chunks/terms.

    Incremental builds skip files whose content hash is unchanged, so a change
    to redaction, tokenization, chunking, weights or exclusions must force a
    full rebuild; otherwise old files would keep stale (e.g. unredacted) data.
    """
    from . import text as _text

    digest = hashlib.sha256(Path(_text.__file__).read_bytes())
    digest.update(
        repr((SCHEMA_VERSION, PATH_WEIGHT, SYMBOL_WEIGHT, sorted(EXCLUDED_EXTENSIONS), sorted(EXCLUDED_FILENAMES))).encode()
    )
    return digest.hexdigest()[:16]


class RetrievalError(RuntimeError):
    """A user-facing retrieval failure (not a git repo, index missing, ...)."""


class IndexMissingError(RetrievalError):
    pass


# ---------------------------------------------------------------------------
# git
# ---------------------------------------------------------------------------

def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        timeout=GIT_TIMEOUT_SECONDS,
        check=False,
    )


def resolve_root(path: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the git top-level directory containing ``path`` (default: cwd)."""
    start = Path(path) if path is not None else Path.cwd()
    if not start.exists():
        raise RetrievalError(f"root does not exist: {start}")
    try:
        proc = _git(start, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RetrievalError(f"git unavailable: {exc}") from exc
    if proc.returncode != 0:
        raise RetrievalError(f"not inside a git work tree: {start}")
    return Path(proc.stdout.decode("utf-8").strip()).resolve()


def git_head(root: Path) -> str | None:
    proc = _git(root, "rev-parse", "--verify", "--quiet", "HEAD")
    if proc.returncode != 0:
        return None  # repository without commits
    return proc.stdout.decode("utf-8").strip() or None


def list_git_files(root: Path) -> list[str]:
    proc = _git(root, "ls-files", "-z", "--cached")
    if proc.returncode != 0:
        raise RetrievalError(f"git ls-files failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    seen: dict[str, None] = {}
    for raw in proc.stdout.split(b"\0"):
        if raw:
            seen.setdefault(raw.decode("utf-8", "surrogateescape"), None)
    return list(seen)


def path_exclusion_reason(path: str) -> str | None:
    """Deterministic, content-independent exclusion rules."""
    lowered = path.lower()
    if lowered.startswith(".cosmos/") or "/.cosmos/" in lowered:
        return "cosmos_state"
    name = lowered.rsplit("/", 1)[-1]
    if name in EXCLUDED_FILENAMES:
        return "excluded_file"
    if Path(name).suffix in EXCLUDED_EXTENSIONS or name.endswith(".min.js"):
        return "excluded_extension"
    if is_sensitive_path(path):
        return "sensitive_path"
    return None


def _read_candidate(root: Path, path: str, max_file_bytes: int) -> tuple[bytes | None, os.stat_result | None, str | None]:
    full = root / path
    try:
        st = full.stat()
    except OSError:
        return None, None, "missing"
    if not full.is_file():
        return None, st, "not_a_file"
    if st.st_size > max_file_bytes:
        return None, st, "too_large"
    try:
        data = full.read_bytes()
    except OSError:
        return None, st, "unreadable"
    if b"\0" in data[:8192]:
        return data, st, "binary"
    return data, st, None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    chunk_count INTEGER NOT NULL,
    skip_reason TEXT,
    redactions INTEGER NOT NULL DEFAULT 0,
    indexed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    text TEXT NOT NULL,
    length INTEGER NOT NULL,
    symbols TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
CREATE TABLE IF NOT EXISTS postings (
    term TEXT NOT NULL,
    chunk_id INTEGER NOT NULL,
    tf REAL NOT NULL,
    PRIMARY KEY (term, chunk_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS postings_chunk ON postings(chunk_id);
CREATE TABLE IF NOT EXISTS vectors (chunk_id INTEGER PRIMARY KEY, embedding BLOB NOT NULL);
"""


def index_path_for(root: Path) -> Path:
    return root / INDEX_RELATIVE_PATH


def _connect_rw(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None, timeout=30)
    try:
        # Keep the default DELETE journal mode for hot-journal recovery (test_cosmos_index_hot_journal),
        # while holding SQLite temp B-trees and page cache in memory during batch index builds.
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA cache_size = -16384")
        conn.executescript(_SCHEMA)
    except BaseException:
        # Never leak an open handle on a corrupt/unreadable file: on Windows
        # the leaked connection would keep the file locked for the caller.
        conn.close()
        raise
    return conn


def _connect_ro(path: Path) -> sqlite3.Connection:
    """Open the index read-only. A hot journal (a write that was killed before it committed) cannot be rolled back
    through a read-only connection: the first read fails with "attempt to write a readonly database". The index is
    derived state, so such a journal is recovered by SQLite's own rollback: a read-write open runs it, then the
    read-only open is retried."""
    if not path.is_file():
        raise IndexMissingError(
            f"no retrieval index at {path}; build it with `python -m tools.cosmos retrieval build --root <project>`"
        )
    uri = path.resolve().as_uri() + "?mode=ro"
    probe = sqlite3.connect(uri, uri=True, timeout=30)
    try:
        probe.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()  # the first read is where a hot journal shows
        return probe
    except sqlite3.DatabaseError as exc:
        probe.close()  # never keep a handle on a file the recovery must open (Windows locks it)
        if "readonly" not in str(exc).lower():
            raise
    recover = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    try:
        recover.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()  # rolls the hot journal back
    finally:
        recover.close()
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    return conn


def _meta(conn: sqlite3.Connection) -> dict[str, str]:
    return {k: v for k, v in conn.execute("SELECT key, value FROM meta")}


def _set_meta(conn: sqlite3.Connection, values: dict[str, Any]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        [(k, "" if v is None else str(v)) for k, v in values.items()],
    )


def _delete_path(conn: sqlite3.Connection, path: str) -> None:
    ids = [row[0] for row in conn.execute("SELECT id FROM chunks WHERE path = ?", (path,))]
    for chunk_id in ids:
        conn.execute("DELETE FROM postings WHERE chunk_id = ?", (chunk_id,))
        conn.execute("DELETE FROM vectors WHERE chunk_id = ?", (chunk_id,))
    conn.execute("DELETE FROM chunks WHERE path = ?", (path,))
    conn.execute("DELETE FROM files WHERE path = ?", (path,))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def build_index(
    root: str | os.PathLike[str] | None = None,
    *,
    embedder: Embedder | None = None,
    embedder_preference: str = "auto",
    model_dir: str | os.PathLike[str] | None = None,
    full: bool = False,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    index_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Build or incrementally update the index for ``root``'s git repository.

    ``index_path`` builds into another file (the background refresh builds a temporary copy and swaps it in)."""
    started = time.perf_counter()
    root_path = resolve_root(root)
    if embedder is None:
        if model_dir is None and embedder_preference in ("auto", "onnx"):
            # LC1.22 wiring: honour the durable activation config /
            # default fetch destination so a model placed by
            # `cosmos retrieval fetch-model` activates dense search with
            # no extra flags (lazy import: activation imports this module).
            from .activation import configured_model_dir

            model_dir = configured_model_dir(root_path)
        embedder, selection = select_embedder(embedder_preference, model_dir)
    else:
        selection = {"requested": "explicit", "reason": "embedder supplied by caller"}
    signature = embedder.signature()
    head = git_head(root_path)
    listed = list_git_files(root_path)
    index_path = Path(index_path) if index_path is not None else index_path_for(root_path)

    try:
        conn = _connect_rw(index_path)
    except sqlite3.DatabaseError as exc:
        raise RetrievalError(
            f"existing index at {index_path} is unreadable ({type(exc).__name__}: {exc}); "
            f"delete the derived file and rebuild — it is safe to remove {index_path} "
            f"(the index is derived state)"
        ) from exc
    counts: Counter[str] = Counter()
    rebuild_reason = "requested (--full)" if full else None
    fingerprint = pipeline_fingerprint()
    try:
        meta = _meta(conn)
        if not rebuild_reason and meta:
            if meta.get("schema_version") != SCHEMA_VERSION:
                rebuild_reason = f"schema {meta.get('schema_version')} -> {SCHEMA_VERSION}"
            elif meta.get("pipeline_fingerprint") != fingerprint:
                rebuild_reason = f"text pipeline changed ({meta.get('pipeline_fingerprint')} -> {fingerprint})"
            elif meta.get("embedder_signature") != signature:
                rebuild_reason = f"embedder {meta.get('embedder_signature')} -> {signature}"
            elif meta.get("max_file_bytes") != str(max_file_bytes):
                rebuild_reason = f"max_file_bytes {meta.get('max_file_bytes')} -> {max_file_bytes}"
        conn.execute("BEGIN IMMEDIATE")
        if rebuild_reason:
            for table in ("postings", "vectors", "chunks", "files", "meta"):
                conn.execute(f"DELETE FROM {table}")

        known = {
            path: content_hash
            for path, content_hash in conn.execute("SELECT path, content_hash FROM files")
        }
        wanted: set[str] = set()
        pending_dense: list[tuple[int, str]] = []
        posting_batch: list[tuple[str, int, float]] = []
        now = _now()
        for path in listed:
            if path_exclusion_reason(path):
                counts["excluded_by_path"] += 1
                continue
            data, st, reason = _read_candidate(root_path, path, max_file_bytes)
            if st is None:  # tracked but missing from the working tree
                counts["missing"] += 1
                continue
            wanted.add(path)
            content_hash = _sha256(data) if data is not None else f"size:{st.st_size}"
            if known.get(path) == content_hash:
                conn.execute(
                    "UPDATE files SET size = ?, mtime_ns = ? WHERE path = ?",
                    (st.st_size, st.st_mtime_ns, path),
                )
                counts["unchanged"] += 1
                continue
            _delete_path(conn, path)
            if reason is not None:
                conn.execute(
                    "INSERT INTO files(path, content_hash, size, mtime_ns, chunk_count, skip_reason, indexed_at)"
                    " VALUES (?, ?, ?, ?, 0, ?, ?)",
                    (path, content_hash, st.st_size, st.st_mtime_ns, reason, now),
                )
                counts[f"skipped_{reason}"] += 1
                continue
            text, redactions = redact(data.decode("utf-8", errors="replace"))
            chunks = chunk_lines(text.splitlines(), Path(path).suffix.lower())
            p_terms = path_terms(path)
            for ordinal, chunk in enumerate(chunks):
                body_terms = tokenize(chunk.text)
                cur = conn.execute(
                    "INSERT INTO chunks(path, ordinal, start_line, end_line, text, length, symbols)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (path, ordinal, chunk.start_line, chunk.end_line, chunk.text, len(body_terms),
                     "\n".join(chunk.symbols)),
                )
                chunk_id = int(cur.lastrowid)
                tf: Counter[str] = Counter(body_terms)
                for term in p_terms:
                    tf[term] += PATH_WEIGHT
                for symbol in chunk.symbols:
                    for term in tokenize(symbol):
                        tf[term] += SYMBOL_WEIGHT
                posting_batch.extend((term, chunk_id, float(value)) for term, value in tf.items())
                if len(posting_batch) >= 2000:
                    conn.executemany(
                        "INSERT INTO postings(term, chunk_id, tf) VALUES (?, ?, ?)",
                        posting_batch,
                    )
                    posting_batch.clear()
                if embedder.kind == "dense":
                    pending_dense.append((chunk_id, f"{path}\n{chunk.text}"))
            conn.execute(
                "INSERT INTO files(path, content_hash, size, mtime_ns, chunk_count, skip_reason, redactions, indexed_at)"
                " VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                (path, content_hash, st.st_size, st.st_mtime_ns, len(chunks), redactions, now),
            )
            counts["indexed"] += 1
            counts["redactions"] += redactions

        if posting_batch:
            conn.executemany(
                "INSERT INTO postings(term, chunk_id, tf) VALUES (?, ?, ?)",
                posting_batch,
            )
            posting_batch.clear()

        for path in set(known) - wanted:
            _delete_path(conn, path)
            counts["removed"] += 1

        if pending_dense:
            batch = 64
            for offset in range(0, len(pending_dense), batch):
                part = pending_dense[offset : offset + batch]
                vectors = embedder.embed([text for _, text in part])
                conn.executemany(
                    "INSERT OR REPLACE INTO vectors(chunk_id, embedding) VALUES (?, ?)",
                    [(cid, to_blob(vec)) for (cid, _), vec in zip(part, vectors)],
                )
            counts["embedded_chunks"] = len(pending_dense)

        dirty = _git(root_path, "status", "--porcelain", "--untracked-files=no")
        _set_meta(
            conn,
            {
                "schema_version": SCHEMA_VERSION,
                "pipeline_fingerprint": fingerprint,
                "embedder_name": embedder.name,
                "embedder_kind": embedder.kind,
                "embedder_signature": signature,
                "embedder_dimensions": embedder.dimensions,
                "model_dir": str(getattr(embedder, "model_dir", "") or ""),
                "index_commit": head,
                "built_at": _now(),
                "worktree_dirty_at_build": "yes" if dirty.returncode == 0 and dirty.stdout.strip() else "no",
                "max_file_bytes": max_file_bytes,
            },
        )
        conn.execute("COMMIT")
        indexed_files, chunk_total = _counts(conn)
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    return {
        "schema": "cosmos.retrieval-build/1",
        "root": str(root_path),
        "index_path": str(index_path),
        "index_commit": head,
        "embedder": _embedder_block(embedder.name, embedder.kind, embedder.dimensions),
        "selection": selection,
        "rebuild_reason": rebuild_reason,
        "tracked_files": len(listed),
        "indexed_files": indexed_files,
        "chunks": chunk_total,
        "counts": dict(sorted(counts.items())),
        "duration_seconds": round(time.perf_counter() - started, 3),
    }


def _counts(conn: sqlite3.Connection) -> tuple[int, int]:
    files = conn.execute("SELECT COUNT(*) FROM files WHERE skip_reason IS NULL").fetchone()[0]
    chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    return int(files), int(chunks)


def _embedder_block(name: str, kind: str, dimensions: Any) -> dict[str, Any]:
    return {
        "name": name,
        "kind": kind,
        "semantic": kind == "dense",
        "dimensions": int(dimensions or 0),
        "label": "dense semantic embeddings" if kind == "dense" else "lexical BM25, not semantic",
    }


# ---------------------------------------------------------------------------
# freshness / status
# ---------------------------------------------------------------------------

def compute_freshness(root: Path, conn: sqlite3.Connection, *, sample: int = 10) -> dict[str, Any]:
    meta = _meta(conn)
    head = git_head(root)
    index_commit = meta.get("index_commit") or None
    max_file_bytes = int(meta.get("max_file_bytes") or DEFAULT_MAX_FILE_BYTES)
    indexed = {
        path: (content_hash, size, mtime_ns)
        for path, content_hash, size, mtime_ns in conn.execute(
            "SELECT path, content_hash, size, mtime_ns FROM files"
        )
    }
    listed = [p for p in list_git_files(root) if not path_exclusion_reason(p)]
    added: list[str] = []
    changed: list[str] = []
    seen: set[str] = set()
    for path in listed:
        full = root / path
        try:
            st = full.stat()
        except OSError:
            continue  # missing from the working tree: build skips it as well
        seen.add(path)
        if path not in indexed:
            added.append(path)
            continue
        content_hash, size, mtime_ns = indexed[path]
        if st.st_size == size and st.st_mtime_ns == mtime_ns:
            continue
        data, _st, _reason = _read_candidate(root, path, max_file_bytes)
        current = _sha256(data) if data is not None else f"size:{st.st_size}"
        if current != content_hash:
            changed.append(path)
    removed = sorted(set(indexed) - seen)
    reasons: list[str] = []
    if index_commit != head:
        reasons.append(f"index commit {_short(index_commit)} != HEAD {_short(head)}")
    if meta.get("pipeline_fingerprint") != pipeline_fingerprint():
        reasons.append("index was built by a different retrieval text pipeline (rebuild required)")
    if added:
        reasons.append(f"{len(added)} tracked file(s) not in index")
    if changed:
        reasons.append(f"{len(changed)} file(s) changed since indexing")
    if removed:
        reasons.append(f"{len(removed)} indexed file(s) no longer tracked")
    return {
        "index_commit": index_commit,
        "head": head,
        "commit_matches_head": index_commit == head,
        "stale": bool(reasons),
        "stale_reasons": reasons,
        "added": len(added),
        "changed": len(changed),
        "removed": len(removed),
        "sample": sorted(added + changed)[:sample] + removed[:sample],
        "built_at": meta.get("built_at") or None,
        "worktree_dirty_at_build": meta.get("worktree_dirty_at_build") == "yes",
    }


def _short(sha: str | None) -> str:
    return sha[:12] if sha else "(none)"


def _unreadable_fields(root_path: Path, exc: BaseException) -> dict[str, Any]:
    """Honest status fields for an index SQLite cannot read.

    A build killed mid-transaction leaves a hot journal, and a truncated or
    replaced file is simply not a database; in both cases read-only open
    fails with a raw sqlite error. LC1.22 hardening: report that state
    precisely instead of raising a traceback, and name the repair.
    """
    return {
        "healthy": False,
        "stale": True,
        "unreadable": True,
        "unreadable_reason": f"{type(exc).__name__}: {exc}",
        "index_commit": None,
        "head": git_head(root_path),
        "indexed_files": 0,
        "chunks": 0,
        "stale_reasons": ["index unreadable (hot journal or corrupt file)"],
        "freshness": {},
        "embedder": {"name": "?", "kind": "unknown", "label": "index unreadable"},
        "retrieval_backend": "none (index unreadable)",
        "vector_backend": "n/a",
        "hint": (
            f"python -m tools.cosmos retrieval build --root {root_path} --full "
            "(the index is derived state; delete .cosmos/retrieval/ if this persists)"
        ),
    }


def _unreadable_message(root_path: Path, exc: BaseException) -> str:
    return (
        f"retrieval index unreadable ({type(exc).__name__}: {exc}); rebuild with "
        f"`python -m tools.cosmos retrieval build --root {root_path} --full` "
        f"(the index is derived state)"
    )


def _vector_backend(conn: sqlite3.Connection, kind: str) -> tuple[str, bool]:
    if kind != "dense":
        return "not used (lexical backend stores no vectors)", False
    ok, detail = try_load_sqlite_vec(conn)
    if ok:
        return detail, True
    return f"python-cosine (degraded: {detail})", False


def _retrieval_backend(meta: dict[str, str], dense_active: bool) -> str:
    if meta.get("embedder_kind") == "dense" and dense_active:
        return f"hybrid-rrf(bm25 + {meta.get('embedder_name')})"
    if meta.get("embedder_kind") == "dense":
        return "bm25-lexical (degraded: index has dense vectors but the embedder is unavailable)"
    return "bm25-lexical"


def status(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    root_path = resolve_root(root)
    index_path = index_path_for(root_path)
    report: dict[str, Any] = {
        "schema": "cosmos.retrieval-status/1",
        "root": str(root_path),
        "index_path": str(index_path),
        "exists": index_path.is_file(),
    }
    if not report["exists"]:
        report.update(
            {
                "healthy": False,
                "stale": True,
                "head": git_head(root_path),
                "index_commit": None,
                "indexed_files": 0,
                "retrieval_backend": "none (index not built)",
                "hint": "python -m tools.cosmos retrieval build --root " + str(root_path),
            }
        )
        return report
    conn = None
    try:
        conn = _connect_ro(index_path)
        meta = _meta(conn)
        files, chunks = _counts(conn)
        skipped = dict(conn.execute("SELECT skip_reason, COUNT(*) FROM files WHERE skip_reason IS NOT NULL GROUP BY skip_reason"))
        freshness = compute_freshness(root_path, conn)
        vector_backend, _ = _vector_backend(conn, meta.get("embedder_kind", "lexical"))
        dense_active = False
        dense_note = None
        if meta.get("embedder_kind") == "dense":
            _emb, dense_note = _load_dense_embedder(meta, None)
            dense_active = _emb is not None
    except sqlite3.DatabaseError as exc:
        report.update(_unreadable_fields(root_path, exc))
        return report
    finally:
        if conn is not None:
            conn.close()
    report.update(
        {
            "schema_version": meta.get("schema_version"),
            "indexed_files": files,
            "chunks": chunks,
            "skipped_files": skipped,
            "index_commit": freshness["index_commit"],
            "head": freshness["head"],
            "stale": freshness["stale"],
            "stale_reasons": freshness["stale_reasons"],
            "freshness": freshness,
            "embedder": _embedder_block(meta.get("embedder_name", "?"), meta.get("embedder_kind", "lexical"),
                                        meta.get("embedder_dimensions")),
            "retrieval_backend": _retrieval_backend(meta, dense_active),
            "vector_backend": vector_backend,
            "healthy": not freshness["stale"] and files > 0,
        }
    )
    if dense_note:
        report["dense_note"] = dense_note
    return report


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------

def _load_dense_embedder(meta: dict[str, str], supplied: Embedder | None) -> tuple[Embedder | None, str | None]:
    wanted = meta.get("embedder_signature")
    if supplied is not None:
        if supplied.kind == "dense" and supplied.signature() == wanted:
            return supplied, None
        return None, f"supplied embedder {supplied.signature()} does not match index {wanted}"
    model_dir = meta.get("model_dir")
    if not model_dir:
        return None, "index built with a dense embedder that cannot be reconstructed (no model_dir recorded)"
    try:
        embedder = OnnxEmbedder(model_dir)
        if embedder.signature() != wanted:
            return None, f"model at {model_dir} ({embedder.signature()}) no longer matches index ({wanted})"
        return embedder, None
    except Exception as exc:  # noqa: BLE001 - reported as degraded
        return None, f"dense embedder unavailable: {type(exc).__name__}: {exc}"


def _normalize_query_path(query: str) -> str:
    q = query.strip().strip("'\"`").replace("\\", "/")
    while q.startswith("./"):
        q = q[2:]
    return q


def search(
    root: str | os.PathLike[str] | None,
    query: str,
    *,
    limit: int = 8,
    max_per_file: int = 2,
    max_chars: int | None = 1200,
    embedder: Embedder | None = None,
    include_freshness: bool = True,
    dense: bool = True,
) -> dict[str, Any]:
    """Rank indexed chunks for ``query``. Read-only; never builds the index.

    ``dense=False`` ranks with BM25 only: no dense model is loaded and the query is not embedded (a bind uses this).
    """
    if not isinstance(query, str) or not query.strip():
        raise RetrievalError("query must be a non-empty string")
    limit = max(1, min(int(limit), 100))
    root_path = resolve_root(root)
    try:
        conn = _connect_ro(index_path_for(root_path))
    except sqlite3.DatabaseError as exc:
        raise RetrievalError(_unreadable_message(root_path, exc)) from exc
    notes: list[str] = []
    try:
        try:
            meta = _meta(conn)
        except sqlite3.DatabaseError as exc:
            raise RetrievalError(_unreadable_message(root_path, exc)) from exc
        kind = meta.get("embedder_kind", "lexical")
        total_chunks, avgdl = conn.execute("SELECT COUNT(*), AVG(length) FROM chunks").fetchone()
        total_chunks = int(total_chunks or 0)
        avgdl = float(avgdl or 1.0) or 1.0

        # --- BM25 ---
        bm25: dict[int, float] = {}
        for term, qtf in Counter(tokenize(query)).items():
            rows = conn.execute(
                "SELECT p.chunk_id, p.tf, c.length FROM postings p JOIN chunks c ON c.id = p.chunk_id WHERE p.term = ?",
                (term,),
            ).fetchall()
            if not rows:
                continue
            df = len(rows)
            idf = math.log(1.0 + (total_chunks - df + 0.5) / (df + 0.5))
            for chunk_id, tf, length in rows:
                denom = tf + BM25_K1 * (1.0 - BM25_B + BM25_B * (length / avgdl))
                bm25[chunk_id] = bm25.get(chunk_id, 0.0) + qtf * idf * (tf * (BM25_K1 + 1.0)) / denom

        # --- exact path (ported from the snapshot's exact_path, containment enforced) ---
        exact_ids: set[int] = set()
        qpath = _normalize_query_path(query)
        if "/" in qpath or "." in qpath:
            row = conn.execute(
                "SELECT id FROM chunks WHERE path = ? ORDER BY ordinal LIMIT 1", (qpath,)
            ).fetchone()
            if row:
                exact_ids.add(int(row[0]))

        # --- dense (optional) ---
        cosine: dict[int, float] = {}
        vector_backend, use_sqlite_vec = _vector_backend(conn, kind)
        dense_active = False
        if kind == "dense" and not dense:
            notes.append("dense ranking skipped for this request (lexical ranking only)")
        elif kind == "dense":
            dense, note = _load_dense_embedder(meta, embedder)
            if dense is None:
                notes.append(f"dense ranking disabled: {note}")
            else:
                dense_active = True
                qvec = dense.embed([query], is_query=True)[0]
                for chunk_id, sim in vector_search(conn, qvec, max(limit * 10, 50), use_sqlite_vec=use_sqlite_vec):
                    cosine[chunk_id] = sim
        backend = _retrieval_backend(meta, dense_active)

        # --- fuse ---
        def ranked(scores: dict[int, float]) -> list[int]:
            return [cid for cid, _ in sorted(scores.items(), key=lambda item: (-item[1], item[0]))]

        if dense_active:
            fused: dict[int, float] = {}
            for ranking in (ranked(bm25)[:200], ranked(cosine)):
                for position, cid in enumerate(ranking, start=1):
                    fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + position)
            final, score_kind = fused, "rrf"
        else:
            final, score_kind = dict(bm25), "bm25"
        if exact_ids:
            top = max(final.values(), default=0.0)
            for cid in exact_ids:
                final[cid] = top + 1.0

        results: list[dict[str, Any]] = []
        per_file: Counter[str] = Counter()
        order = sorted(final.items(), key=lambda item: -item[1])
        rows_by_id: dict[int, tuple] = {}
        for chunk_id, score in order:
            if len(results) >= limit:
                break
            if chunk_id not in rows_by_id:
                row = conn.execute(
                    "SELECT path, start_line, end_line, text, symbols FROM chunks WHERE id = ?", (chunk_id,)
                ).fetchone()
                if row is None:
                    continue
                rows_by_id[chunk_id] = row
            path, start_line, end_line, text, symbols = rows_by_id[chunk_id]
            if max_per_file and per_file[path] >= max_per_file:
                continue
            per_file[path] += 1
            matched = []
            if chunk_id in exact_ids:
                matched.append("exact_path")
            if chunk_id in bm25:
                matched.append("bm25")
            if chunk_id in cosine:
                matched.append("dense")
            snippet = text if max_chars is None or len(text) <= max_chars else text[:max_chars] + " ..."
            results.append(
                {
                    "rank": len(results) + 1,
                    "path": path,
                    "start_line": start_line,
                    "end_line": end_line,
                    "score": round(score, 6),
                    "score_kind": score_kind,
                    "components": {
                        "bm25": round(bm25[chunk_id], 6) if chunk_id in bm25 else None,
                        "cosine": round(cosine[chunk_id], 6) if chunk_id in cosine else None,
                    },
                    "matched_by": matched,
                    "backend": backend,
                    "symbols": [s for s in symbols.split("\n") if s],
                    "snippet": snippet,
                }
            )
        if not tokenize(query) and not dense_active and not exact_ids:
            notes.append("query produced no index terms (all stopwords or punctuation)")
        freshness = compute_freshness(root_path, conn) if include_freshness else None
    except sqlite3.DatabaseError as exc:
        raise RetrievalError(_unreadable_message(root_path, exc)) from exc
    finally:
        conn.close()
    if freshness and freshness["stale"]:
        notes.append(
            "index is STALE (" + "; ".join(freshness["stale_reasons"]) + "): verify results against the working tree"
            " and rebuild with `python -m tools.cosmos retrieval build`"
        )
    return {
        "schema": "cosmos.retrieval-search/1",
        "query": query,
        "root": str(root_path),
        "backend": {
            "retrieval_backend": backend,
            "embedder": _embedder_block(meta.get("embedder_name", "?"), kind, meta.get("embedder_dimensions")),
            "vector_backend": vector_backend,
            "score_kind": score_kind,
        },
        "freshness": freshness,
        "result_count": len(results),
        "results": results,
        "notes": notes,
    }


__all__: Iterable[str] = (
    "DEFAULT_MAX_FILE_BYTES",
    "INDEX_RELATIVE_PATH",
    "IndexMissingError",
    "LexicalEmbedder",
    "RetrievalConfigError",
    "RetrievalError",
    "build_index",
    "compute_freshness",
    "index_path_for",
    "list_git_files",
    "resolve_root",
    "search",
    "status",
)
