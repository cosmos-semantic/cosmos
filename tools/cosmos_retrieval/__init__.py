"""Cosmos retrieval: a git-scoped, incrementally built repository search index.

Entry points:
    python -m tools.cosmos retrieval status|build|search "query"
    MCP tool ``cosmos_search`` (tools/cosmos_mcp_server.py)

See docs/operations/COSMOS-RETRIEVAL.md for the honest capability status.

This package lives under ``tools/`` (non-authoritative tooling) rather than
``runtime/cosmos_runtime/`` because edits inside the frozen 1.5 runtime core
are an open operator decision (X1 in the Assurance Kernel program).
"""
from .embedders import LexicalEmbedder, OnnxEmbedder, RetrievalConfigError, onnx_availability, select_embedder
from .index import (
    INDEX_RELATIVE_PATH,
    IndexMissingError,
    RetrievalError,
    build_index,
    compute_freshness,
    index_path_for,
    resolve_root,
    search,
    status,
)

__all__ = [
    "INDEX_RELATIVE_PATH",
    "IndexMissingError",
    "LexicalEmbedder",
    "OnnxEmbedder",
    "RetrievalConfigError",
    "RetrievalError",
    "build_index",
    "compute_freshness",
    "index_path_for",
    "onnx_availability",
    "resolve_root",
    "search",
    "select_embedder",
    "status",
]
