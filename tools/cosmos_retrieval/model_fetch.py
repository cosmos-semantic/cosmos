"""Clean model-fetch + auto-activation for semantic (dense) retrieval (CAS-6).

Dense search already auto-activates: ``select_embedder("auto")`` uses the ONNX
backend the moment a local model (``model.onnx`` + ``tokenizer.json``) is present
and the deps are installed, else it falls back to BM25 (see ``embedders.py``).
The only missing piece was a *clean, honest way to place a model*. This module is
that: ``fetch_model`` downloads the two files from any reachable HTTPS source into
the model dir, checks the python deps, and reports status — after which ``auto``
turns dense on with no further step.

Egress note (observed in this environment): huggingface.co and CDN mirrors are
blocked by the agent proxy (403), while GitHub release assets
(objects.githubusercontent.com) and PyPI (files.pythonhosted.org) are reachable.
So point ``--url`` at a reachable mirror / GitHub release / internal host, or the
operator allowlists huggingface.co. A blocked host is reported honestly, never
as a silent failure.
"""
from __future__ import annotations

import importlib.util
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .embedders import MODEL_DIR_ENV, onnx_availability

MODEL_URL_ENV = "COSMOS_RETRIEVAL_MODEL_URL"
TOKENIZER_URL_ENV = "COSMOS_RETRIEVAL_TOKENIZER_URL"
_DEPS = ("onnxruntime", "tokenizers", "numpy")


def default_model_dir(root: Path | str | None = None) -> Path:
    """Where a fetched model lives if none is configured: <root>/.cosmos/retrieval-model."""
    env = os.environ.get(MODEL_DIR_ENV)
    if env:
        return Path(env)
    base = Path(root).resolve() if root else Path.cwd()
    return base / ".cosmos" / "retrieval-model"


def deps_status() -> tuple[bool, list[str]]:
    missing = [m for m in _DEPS if importlib.util.find_spec(m) is None]
    return (not missing), missing


def _download(url: str, dest: Path, *, timeout: float) -> tuple[bool, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        # urllib honours HTTPS_PROXY/http_proxy from the environment (the agent proxy).
        req = urllib.request.Request(url, headers={"User-Agent": "cosmos-retrieval/1"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as fh:
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                total += len(chunk)
        if total < 1024:  # a real model/tokenizer is never this small
            tmp.unlink(missing_ok=True)
            return False, f"downloaded only {total} bytes from {url} (not a real model file)"
        tmp.replace(dest)
        return True, f"{total} bytes"
    except urllib.error.HTTPError as exc:
        tmp.unlink(missing_ok=True)
        return False, f"HTTP {exc.code} from {url}"
    except (urllib.error.URLError, OSError) as exc:
        tmp.unlink(missing_ok=True)
        reason = getattr(exc, "reason", exc)
        return False, (f"cannot reach {url}: {reason} — the host may be blocked by the egress "
                       f"policy (huggingface.co/CDNs are blocked here; use a GitHub-release or "
                       f"internal mirror URL, or have the operator allowlist the host)")


def fetch_model(
    *,
    model_url: str | None = None,
    tokenizer_url: str | None = None,
    model_dir: Path | str | None = None,
    root: Path | str | None = None,
    timeout: float = 180.0,
) -> dict[str, Any]:
    """Download model.onnx + tokenizer.json into the model dir; report status. Never raises."""
    model_url = model_url or os.environ.get(MODEL_URL_ENV)
    tokenizer_url = tokenizer_url or os.environ.get(TOKENIZER_URL_ENV)
    dest = Path(model_dir) if model_dir else default_model_dir(root)
    deps_ok, missing = deps_status()
    report: dict[str, Any] = {
        "schema": "cosmos.retrieval-model-fetch/1", "model_dir": str(dest),
        "deps_ok": deps_ok, "deps_missing": missing, "downloaded": [], "ok": False, "detail": "",
    }
    if not model_url or not tokenizer_url:
        report["detail"] = (
            f"provide --url (model.onnx) and --tokenizer-url (tokenizer.json), or set {MODEL_URL_ENV} "
            f"and {TOKENIZER_URL_ENV}. Reachable hosts here: GitHub release assets, PyPI. "
            f"huggingface.co is blocked by egress — allowlist it (operator) or use a mirror.")
        return report
    ok_m, detail_m = _download(model_url, dest / "model.onnx", timeout=timeout)
    if ok_m:
        report["downloaded"].append("model.onnx")
    ok_t, detail_t = _download(tokenizer_url, dest / "tokenizer.json", timeout=timeout)
    if ok_t:
        report["downloaded"].append("tokenizer.json")
    if not (ok_m and ok_t):
        report["detail"] = f"model.onnx: {detail_m}; tokenizer.json: {detail_t}"
        return report
    active, reason = onnx_availability(dest)
    report["ok"] = True
    report["active"] = active
    if active:
        report["detail"] = (f"model placed in {dest}; dense search auto-activates ('auto' embedder). "
                            f"Rebuild the index: `cosmos retrieval build`.")
    elif not deps_ok:
        report["detail"] = (f"model files placed in {dest}, but python deps missing: {', '.join(missing)}. "
                            f"Install: `pip install onnxruntime tokenizers numpy` (PyPI reachable), "
                            f"then `cosmos retrieval build`.")
    else:
        report["detail"] = f"model files placed in {dest} but not loadable: {reason}"
    return report
