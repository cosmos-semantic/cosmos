"""Pluggable embedders for Cosmos retrieval.

Two backends exist, and status always names the active one:

* ``bm25-lexical`` (kind ``lexical``) — the always-available deterministic
  fallback. It produces no vectors; ranking is BM25 over code-aware terms.
  It is lexical retrieval and is never reported as semantic.
* ``onnx:<model>`` (kind ``dense``) — a real local sentence-embedding model
  run with ``onnxruntime`` + ``tokenizers`` + ``numpy`` from a directory that
  contains ``model.onnx`` (or ``onnx/model.onnx``) and ``tokenizer.json``
  (e.g. an ONNX export of ``sentence-transformers/all-MiniLM-L6-v2`` or
  ``BAAI/bge-small-en-v1.5``). Nothing is downloaded: the directory must
  already exist locally, given by ``--model-dir`` or
  ``COSMOS_RETRIEVAL_MODEL_DIR``.

The snapshot's ``simple_embedding`` (a hashed bag-of-words vector labelled
"semantic") was deliberately not ported: it is lexical overlap in vector
form, and BM25 is the stronger lexical ranker.
"""
from __future__ import annotations

import importlib.util
import math
import os
from pathlib import Path
from typing import Any, Protocol, Sequence

MODEL_DIR_ENV = "COSMOS_RETRIEVAL_MODEL_DIR"


class RetrievalConfigError(RuntimeError):
    """Raised when an explicitly requested backend cannot be used."""


class Embedder(Protocol):
    name: str
    kind: str  # "lexical" | "dense"

    @property
    def dimensions(self) -> int: ...

    def signature(self) -> str: ...

    def embed(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]]: ...


class LexicalEmbedder:
    """Marker backend: BM25 only, no vectors."""

    name = "bm25-lexical"
    kind = "lexical"

    @property
    def dimensions(self) -> int:
        return 0

    def signature(self) -> str:
        return "bm25-lexical/1"

    def embed(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]]:
        raise RetrievalConfigError("the lexical backend does not produce embeddings")


def _normalize(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in vector))
    if norm == 0.0:
        return [0.0 for _ in vector]
    return [float(x) / norm for x in vector]


def _find_model_files(model_dir: Path) -> tuple[Path | None, Path | None]:
    model = None
    for candidate in (model_dir / "model.onnx", model_dir / "onnx" / "model.onnx"):
        if candidate.is_file():
            model = candidate
            break
    tokenizer = model_dir / "tokenizer.json"
    return model, (tokenizer if tokenizer.is_file() else None)


def onnx_availability(model_dir: str | os.PathLike[str] | None) -> tuple[bool, str]:
    """Report whether the ONNX backend can run, and why not if it cannot."""
    missing = [m for m in ("onnxruntime", "tokenizers", "numpy") if importlib.util.find_spec(m) is None]
    if missing:
        return False, "python packages not installed: " + ", ".join(missing) + " (pip install cosmos-platform[retrieval-semantic])"
    if not model_dir:
        return False, f"no local ONNX embedding model configured (set {MODEL_DIR_ENV} or pass --model-dir)"
    path = Path(model_dir)
    if not path.is_dir():
        return False, f"model directory does not exist: {path}"
    model, tokenizer = _find_model_files(path)
    if model is None:
        return False, f"no model.onnx or onnx/model.onnx in {path}"
    if tokenizer is None:
        return False, f"no tokenizer.json in {path}"
    return True, f"local ONNX model at {path}"


class OnnxEmbedder:
    """Dense sentence embeddings from a local ONNX model (mean pooled, L2 normalized)."""

    kind = "dense"

    def __init__(
        self,
        model_dir: str | os.PathLike[str],
        *,
        max_length: int = 256,
        batch_size: int = 16,
        session: Any = None,
        tokenizer: Any = None,
    ) -> None:
        import numpy as np  # optional dependency, imported lazily

        self._np = np
        self.model_dir = Path(model_dir)
        model_path, tokenizer_path = _find_model_files(self.model_dir)
        if session is None or tokenizer is None:
            ok, reason = onnx_availability(self.model_dir)
            if not ok:
                raise RetrievalConfigError(reason)
        self.name = f"onnx:{self.model_dir.name}"
        self._model_size = model_path.stat().st_size if model_path is not None else 0
        self.batch_size = max(1, int(batch_size))
        if tokenizer is None:
            from tokenizers import Tokenizer

            tokenizer = Tokenizer.from_file(str(tokenizer_path))
        tokenizer.enable_truncation(max_length=max_length)
        pad_id = 0
        pad_token = "[PAD]"
        for candidate in ("[PAD]", "<pad>"):
            token_id = tokenizer.token_to_id(candidate)
            if token_id is not None:
                pad_id, pad_token = token_id, candidate
                break
        tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_token)
        self._tokenizer = tokenizer
        if session is None:
            import onnxruntime

            session = onnxruntime.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        self._session = session
        self._input_names = [i.name for i in session.get_inputs()]
        self._dimensions: int | None = None

    @property
    def dimensions(self) -> int:
        if self._dimensions is None:
            self._dimensions = len(self.embed(["dimension probe"])[0])
        return self._dimensions

    def signature(self) -> str:
        return f"{self.name}:{self._model_size}:{self.dimensions}"

    def embed(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]]:
        np = self._np
        vectors: list[list[float]] = []
        for offset in range(0, len(texts), self.batch_size):
            batch = list(texts[offset : offset + self.batch_size])
            encodings = self._tokenizer.encode_batch(batch)
            ids = np.array([e.ids for e in encodings], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
            feed: dict[str, Any] = {}
            for name in self._input_names:
                if name == "input_ids":
                    feed[name] = ids
                elif name == "attention_mask":
                    feed[name] = mask
                elif name == "token_type_ids":
                    feed[name] = np.zeros_like(ids)
                else:
                    raise RetrievalConfigError(f"unsupported ONNX model input: {name}")
            output = np.asarray(self._session.run(None, feed)[0], dtype=np.float32)
            if output.ndim == 3:
                weights = mask[:, :, None].astype(np.float32)
                pooled = (output * weights).sum(axis=1) / np.clip(weights.sum(axis=1), 1e-9, None)
            elif output.ndim == 2:
                pooled = output
            else:
                raise RetrievalConfigError(f"unexpected ONNX output rank {output.ndim}")
            for row in pooled:
                vectors.append(_normalize(row.tolist()))
        if vectors and self._dimensions is None:
            self._dimensions = len(vectors[0])
        return vectors


def select_embedder(
    preference: str = "auto",
    model_dir: str | os.PathLike[str] | None = None,
) -> tuple[Embedder, dict[str, Any]]:
    """Choose the embedder and explain the choice.

    ``auto`` uses the ONNX backend only when a local model is configured and
    loadable, otherwise the lexical backend. ``onnx`` fails closed with the
    reason. ``lexical`` always uses BM25.
    """
    model_dir = model_dir or os.environ.get(MODEL_DIR_ENV) or None
    if preference not in ("auto", "lexical", "onnx"):
        raise RetrievalConfigError(f"unknown embedder preference: {preference}")
    if preference == "lexical":
        return LexicalEmbedder(), {"requested": preference, "reason": "lexical backend requested"}
    ok, reason = onnx_availability(model_dir)
    if ok:
        try:
            embedder = OnnxEmbedder(model_dir)  # type: ignore[arg-type]
            _ = embedder.dimensions  # prove the model actually runs
            return embedder, {"requested": preference, "reason": reason}
        except Exception as exc:  # noqa: BLE001 - reported, never silent
            ok, reason = False, f"ONNX model failed to load/run: {type(exc).__name__}: {exc}"
    if preference == "onnx":
        raise RetrievalConfigError(reason)
    return LexicalEmbedder(), {"requested": preference, "reason": f"dense backend unavailable: {reason}"}
