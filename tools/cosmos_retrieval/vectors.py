"""Vector similarity for the dense backend, with ``sqlite_vec`` optional.

Vectors are stored as little-endian float32 BLOBs in an ordinary table
(``vectors``), so the on-disk index is identical whether or not
``sqlite_vec`` is installed. At query time:

* if ``sqlite_vec`` imports and loads into the connection, the scalar
  ``vec_distance_cosine`` SQL function ranks the rows;
* otherwise an exact brute-force cosine search runs in Python (numpy when
  available), and the backend is reported as degraded.

Nothing in this module imports ``sqlite_vec`` at module import time.
"""
from __future__ import annotations

import array
import importlib
import math
import os
import sqlite3
import sys
from typing import Sequence

DISABLE_SQLITE_VEC_ENV = "COSMOS_RETRIEVAL_DISABLE_SQLITE_VEC"


def to_blob(vector: Sequence[float]) -> bytes:
    values = array.array("f", (float(x) for x in vector))
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def from_blob(blob: bytes) -> array.array:
    values = array.array("f")
    values.frombytes(blob)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def try_load_sqlite_vec(conn: sqlite3.Connection) -> tuple[bool, str]:
    """Load sqlite-vec into ``conn`` if possible; never raises."""
    if os.environ.get(DISABLE_SQLITE_VEC_ENV):
        return False, f"sqlite_vec disabled by {DISABLE_SQLITE_VEC_ENV}"
    try:
        sqlite_vec = importlib.import_module("sqlite_vec")
    except Exception as exc:  # ImportError, or a broken install
        return False, f"sqlite_vec not importable ({type(exc).__name__}: {exc})"
    try:
        conn.enable_load_extension(True)
        try:
            sqlite_vec.load(conn)
        finally:
            conn.enable_load_extension(False)
        version = conn.execute("select vec_version()").fetchone()[0]
    except Exception as exc:  # noqa: BLE001 - reported as degraded
        return False, f"sqlite_vec failed to load ({type(exc).__name__}: {exc})"
    return True, f"sqlite-vec {version}"


def vector_search(
    conn: sqlite3.Connection,
    query: Sequence[float],
    k: int,
    *,
    use_sqlite_vec: bool,
) -> list[tuple[int, float]]:
    """Return ``(chunk_id, cosine_similarity)`` best first."""
    if k <= 0:
        return []
    if use_sqlite_vec:
        rows = conn.execute(
            "SELECT chunk_id, vec_distance_cosine(embedding, ?) AS d FROM vectors ORDER BY d ASC LIMIT ?",
            (to_blob(query), int(k)),
        ).fetchall()
        return [(int(cid), 1.0 - float(d)) for cid, d in rows]
    rows = conn.execute("SELECT chunk_id, embedding FROM vectors").fetchall()
    if not rows:
        return []
    qnorm = math.sqrt(sum(float(x) * float(x) for x in query)) or 1.0
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        matrix = np.frombuffer(b"".join(blob for _, blob in rows), dtype="<f4").reshape(len(rows), -1)
        q = np.asarray(query, dtype=np.float32) / qnorm
        norms = np.linalg.norm(matrix, axis=1)
        norms[norms == 0] = 1.0
        sims = (matrix @ q) / norms
        order = np.argsort(-sims, kind="stable")[:k]
        return [(int(rows[i][0]), float(sims[i])) for i in order]
    scored: list[tuple[int, float]] = []
    for chunk_id, blob in rows:
        vec = from_blob(blob)
        vnorm = math.sqrt(sum(x * x for x in vec)) or 1.0
        dot = sum(a * float(b) for a, b in zip(vec, query))
        scored.append((int(chunk_id), dot / (vnorm * qnorm)))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:k]
