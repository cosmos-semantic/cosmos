"""World identity preservation: a stable SHA-256 of a World's durable graph.

Extracted from the retired Studio host (X-170) so the World's identity stays
hash-proven across model/harness swaps without any UI: the digest is derived
from the graph bytes in ``.cosmos/graph.json`` and nothing else. The graph
belongs to the World the caller names; when none is named, the active World
(the invoking project) is used. If no World has been bootstrapped, a stable
"empty-world" digest is returned so callers can still verify identity
preservation across a swap.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


def _active_project_root() -> Path:
    """The active World: ``COSMOS_PROJECT_ROOT``, else the nearest folder above the
    working folder that holds a ``.git`` entry, else the working folder itself."""
    raw = os.environ.get("COSMOS_PROJECT_ROOT")
    if raw:
        return Path(raw).resolve()
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    return here


def world_identity_hash(root: str | Path | None = None) -> str:
    """Return a stable SHA-256 of the named World's graph.

    ``root`` is the World folder; when omitted, the active World is used. The
    graph lives at ``<root>/.cosmos/graph.json``. If it is missing, return a
    stable "empty-world" digest so callers can still verify identity
    preservation across a swap.
    """
    base = Path(root).resolve() if root is not None else _active_project_root()
    graph_path = base / ".cosmos" / "graph.json"
    if graph_path.exists():
        raw = graph_path.read_bytes()
    else:
        raw = b'{"nodes":[],"edges":[]}'
    return hashlib.sha256(raw).hexdigest()


# Backwards-compatible private name for callers that imported the Studio helper.
_world_identity_hash = world_identity_hash
