"""Semantic retrieval activation + live probe (LC1.22, DEC-2026-0927-01).

This module closes the gap between "the dense mechanism exists" and "the
dense path is actually activated through the supported distribution route
and proven live". It is configuration + wiring + an honest probe — never a
certificate.

The supported mechanism (as designated by ``docs/operations/COSMOS-RETRIEVAL.md``
and ``tools/cosmos_retrieval/model_fetch.py``):

    distribution : ``cosmos retrieval fetch-model`` — HTTPS GET of
                   ``model.onnx`` + ``tokenizer.json`` from any reachable
                   host (official model host, GitHub release, PyPI, mirror)
    activation   : ``select_embedder("auto")`` → ``OnnxEmbedder`` the moment
                   a local model directory is present and loadable
    ranking      : ``hybrid-rrf(bm25 + onnx:<model>)`` over the fixture corpus

No ad-hoc embedding route exists here by design: the snapshot's hashed
"simple_embedding" was rejected as lexical-in-vector-form and is not a
supported mechanism (see ``embedders.py``).

Wiring closed by this module:

* ``<root>/.cosmos/retrieval/config.json`` — durable activation config
  (embedder preference, model dir, distribution sources) written by
  ``activate()``;
* ``index.build_index()`` consults ``configured_model_dir()`` when no
  explicit ``--model-dir`` is given, so a fetched model activates the dense
  backend with no extra flags — the previously dormant "auto" behaviour
  (build never looked at the default fetch destination) is now connected.

Honesty contract (LC1.22 gate): ``probe()`` returns exactly one of

* ``LIVE``         — a real dense round trip ran end to end on a fixture
                     corpus (real ONNX inference, real hybrid ranking) and
                     the semantic target ranked first where the lexical
                     baseline did not;
* ``NOT_CONNECTED``— the supported path could not run, with the precise
                     missing dependency, host or distribution failure;
* ``DEGRADED``     — the path ran but did not prove the semantic claim;
* ``UNKNOWN``      — probe could not decide (reported with a reason).

A rendered file, an existing config, or a written report is never evidence
of ``LIVE``.
"""
from __future__ import annotations

import hashlib
import json
import os
from tools import cosmos_proc as subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .embedders import MODEL_DIR_ENV, onnx_availability, select_embedder
from .index import resolve_root
from .model_fetch import (
    MODEL_URL_ENV,
    TOKENIZER_URL_ENV,
    default_model_dir,
    deps_status,
    fetch_model,
)

CONFIG_SCHEMA = "cosmos.retrieval-activation/1"
PROBE_SCHEMA = "cosmos.retrieval-probe/1"
CONFIG_RELPATH = Path(".cosmos") / "retrieval" / "config.json"

DEFAULT_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2 (ONNX, CPU)"
DEFAULT_MODEL_URL = (
    "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/main/onnx/model.onnx"
)
DEFAULT_TOKENIZER_URL = (
    "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/main/tokenizer.json"
)

MECHANISM = (
    "cosmos retrieval fetch-model (HTTPS distribution of model.onnx + tokenizer.json) "
    "-> select_embedder('auto') -> OnnxEmbedder -> hybrid-rrf(bm25 + onnx:<model>)"
)

# --- fixture corpus --------------------------------------------------------
# Deliberately lexical-disjoint: the probe query shares no indexed terms with
# the target document, so the lexical baseline cannot retrieve it and only a
# real dense embedding can. If the lexical baseline ever ranks the target
# first, the fixture stops isolating semantics and the probe says DEGRADED.
PROBE_CORPUS: dict[str, str] = {
    "notes/mascot.md": (
        "# Office mascot\n\n"
        "A cantankerous tomcat detests bathing, avoids swimming, and will hiss "
        "whenever a faucet runs. The feline loathes damp conditions and "
        "rain-soaked fur, so keep towels handy after every wash because being "
        "dripped on ruins its mood.\n"
    ),
    "docs/ledger.md": (
        "# Obligation ledger\n\n"
        "The append-only ledger stores each record's digest of the previous "
        "record, forming a hash chain. Tampering breaks verification of the "
        "whole sequence.\n"
    ),
    "docs/scoring.md": (
        "# Scoring\n\n"
        "compute_score normalizes a raw value by dividing it by 100.0 so the "
        "dashboard can compare runs of different magnitudes on one axis.\n"
    ),
    "hooks/session_start.py": (
        '"""SessionStart hook."""\n\n\n'
        "def on_session_start(event):\n"
        "    return {'additionalContext': render_brief(event)}\n"
    ),
    "docs/release-notes.md": (
        "# Release notes\n\n"
        "This release improves dashboard colours and the installer wizard. "
        "Nothing here concerns billing, invoices or payroll in any depth.\n"
    ),
}
PROBE_QUERY = "which animals hate getting wet"
PROBE_EXPECTED = "notes/mascot.md"


def _utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def config_path(root: str | os.PathLike[str] | None = None) -> Path:
    return Path(resolve_root(root)) / CONFIG_RELPATH


def load_config(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    path = config_path(root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(root: str | os.PathLike[str] | None, config: dict[str, Any]) -> Path:
    path = config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def configured_model_dir(
    root: str | os.PathLike[str] | None = None,
    explicit: str | os.PathLike[str] | None = None,
) -> str | None:
    """Resolve the model directory for the *supported* activation path.

    Precedence: explicit argument → ``COSMOS_RETRIEVAL_MODEL_DIR`` → the
    durable activation config written by ``activate()`` → the default fetch
    destination ``<root>/.cosmos/retrieval-model`` — but only when that
    directory actually exists, so an unfetched install keeps the honest
    "no local ONNX embedding model configured" reason instead of pointing at
    a directory that is not there.
    """
    if explicit:
        return str(explicit)
    env = os.environ.get(MODEL_DIR_ENV)
    if env:
        return env
    root_path = resolve_root(root)
    cfg = load_config(root_path)
    candidates: list[str] = []
    if cfg.get("model_dir"):
        candidates.append(str(cfg["model_dir"]))
    candidates.append(str(default_model_dir(root_path)))
    for candidate in candidates:
        if Path(candidate).is_dir():
            return candidate
    return None


def sources_from_config(root: str | os.PathLike[str] | None = None) -> tuple[str | None, str | None]:
    cfg = load_config(root)
    model_url = cfg.get("model_url") or os.environ.get(MODEL_URL_ENV) or DEFAULT_MODEL_URL
    tokenizer_url = cfg.get("tokenizer_url") or os.environ.get(TOKENIZER_URL_ENV) or DEFAULT_TOKENIZER_URL
    return model_url, tokenizer_url


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def activation_state(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Honest, read-only picture of the activation (never claims LIVE)."""
    root_path = resolve_root(root)
    cfg = load_config(root_path)
    model_dir = configured_model_dir(root_path)
    deps_ok, missing = deps_status()
    model_file = tokenizer_file = None
    if model_dir:
        base = Path(model_dir)
        model_file = next(
            (str(p) for p in (base / "model.onnx", base / "onnx" / "model.onnx") if p.is_file()), None
        )
        tok = base / "tokenizer.json"
        tokenizer_file = str(tok) if tok.is_file() else None
    ok, reason = onnx_availability(model_dir)
    selection_label = "dense (auto)" if ok else "bm25-lexical (auto fallback)"
    if ok:
        state = "ready"
    elif cfg and not (model_file and tokenizer_file):
        state = "configured-not-connected"
    elif model_file or tokenizer_file:
        state = "degraded"
    else:
        state = "not-configured"
    return {
        "schema": CONFIG_SCHEMA,
        "root": str(root_path),
        "state": state,
        "config_present": bool(cfg),
        "config_path": str(config_path(root_path)),
        "embedder_preference": cfg.get("embedder_preference", "auto"),
        "model_dir": model_dir,
        "model_file": model_file,
        "tokenizer_file": tokenizer_file,
        "deps_ok": deps_ok,
        "deps_missing": missing,
        "onnx_ok": ok,
        "onnx_reason": reason,
        "would_select": selection_label,
        "sources": {
            "model_url": cfg.get("model_url") or os.environ.get(MODEL_URL_ENV) or DEFAULT_MODEL_URL,
            "tokenizer_url": cfg.get("tokenizer_url")
            or os.environ.get(TOKENIZER_URL_ENV)
            or DEFAULT_TOKENIZER_URL,
            "mechanism": MECHANISM,
        },
        "activated_at": cfg.get("activated_at"),
        "note": (
            "activation readiness only — run `python -m tools.cosmos retrieval probe` "
            "for the live semantic round trip"
        ),
    }


def activate(
    root: str | os.PathLike[str] | None = None,
    *,
    model_url: str | None = None,
    tokenizer_url: str | None = None,
    model_dir: str | os.PathLike[str] | None = None,
    fetch: bool = True,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """Configure the supported path, place the model through it, verify it runs.

    Writes the durable config, runs ``fetch_model`` (the supported
    distribution mechanism) when the model files are absent, then proves the
    backend actually loads and produces an embedding. Returns a report whose
    ``state`` is ``ready``, ``not-connected`` or ``degraded`` — activation
    readiness only; live proof is ``probe()``.
    """
    root_path = resolve_root(root)
    dest = Path(model_dir) if model_dir else default_model_dir(root_path)
    model_url = model_url or sources_from_config(root_path)[0]
    tokenizer_url = tokenizer_url or sources_from_config(root_path)[1]
    config = {
        "schema": CONFIG_SCHEMA,
        "embedder_preference": "auto",
        "model_dir": str(dest),
        "model_url": model_url,
        "tokenizer_url": tokenizer_url,
        "model_name": DEFAULT_MODEL_NAME,
        "mechanism": MECHANISM,
        "activated_at": _utcnow(),
        "root": str(root_path),
    }
    save_config(root_path, config)

    report: dict[str, Any] = {
        "schema": CONFIG_SCHEMA,
        "root": str(root_path),
        "config": config,
        "fetch": None,
        "embedder": None,
        "state": "not-connected",
        "reason": "",
        "next": "python -m tools.cosmos retrieval probe --root " + str(root_path),
    }
    deps_ok, missing = deps_status()
    if not deps_ok:
        report["reason"] = (
            "python packages not installed: "
            + ", ".join(missing)
            + " (pip install cosmos-platform[retrieval-semantic]; PyPI reachable here)"
        )
        return report

    have_model = onnx_availability(dest)
    if fetch and not have_model[0]:
        report["fetch"] = fetch_model(
            model_url=model_url, tokenizer_url=tokenizer_url, model_dir=dest, root=root_path, timeout=timeout
        )

    ok, reason = onnx_availability(dest)
    if not ok:
        report["reason"] = reason
        if report["fetch"] and not report["fetch"].get("ok"):
            report["reason"] += " — distribution step: " + str(report["fetch"].get("detail"))
        return report

    try:
        embedder, selection = select_embedder("auto", dest)
        dims = embedder.dimensions  # real inference: proves the model runs
        probe_vec = embedder.embed(["activation dimension probe"])
    except Exception as exc:  # noqa: BLE001 - reported honestly, never silent
        report["state"] = "degraded"
        report["reason"] = f"ONNX model failed to load/run: {type(exc).__name__}: {exc}"
        return report
    report["embedder"] = {
        "name": embedder.name,
        "kind": embedder.kind,
        "dimensions": dims,
        "signature": embedder.signature(),
        "selection": selection,
        "probe_vector_norm": round(sum(x * x for x in probe_vec[0]) ** 0.5, 6),
    }
    report["state"] = "ready"
    report["reason"] = f"dense backend loads and embeds ({embedder.name}, {dims} dims)"
    return report


def _materialize_corpus(root: Path, corpus: dict[str, str]) -> Path:
    """Write the fixture corpus and commit it (index reads git-tracked files)."""
    root.mkdir(parents=True, exist_ok=True)
    for rel, text in corpus.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1")
    git_cmds = [
        ["git", "init", "-q"],
        ["git", "add", "-A"],
        [
            "git",
            "-c", "user.name=Cosmos Retrieval Probe",
            "-c", "user.email=retrieval-probe@example.invalid",
            "-c", "commit.gpgsign=false",
            "-c", "core.hooksPath=" + str(root.parent / "nohooks"),
            "-c", "core.autocrlf=false",
            "commit", "-q", "-m", "probe fixture",
        ],
    ]
    for cmd in git_cmds:
        subprocess.run(
            cmd, cwd=str(root), env=env, check=True, capture_output=True, text=True, timeout=60
        )
    return root


def _top1(report: dict[str, Any]) -> tuple[str | None, list[str]]:
    results = report.get("results") or []
    if not results:
        return None, []
    return results[0].get("path"), [r.get("path") for r in results]


def probe(
    root: str | os.PathLike[str] | None = None,
    *,
    model_dir: str | os.PathLike[str] | None = None,
    allow_fetch: bool = True,
    corpus: dict[str, str] | None = None,
    query: str = PROBE_QUERY,
    expected: str = PROBE_EXPECTED,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """Run a real retrieval round trip through the supported mechanism.

    Returns ``LIVE`` only when dense inference and hybrid ranking actually
    executed on a fixture corpus and produced the semantic result the
    lexical baseline could not. Failures are reported as ``NOT_CONNECTED`` /
    ``DEGRADED`` / ``UNKNOWN`` with a precise reason and never raised.
    """
    started = time.perf_counter()
    report: dict[str, Any] = {
        "schema": PROBE_SCHEMA,
        "mechanism": MECHANISM,
        "root": str(resolve_root(root)) if root is not None else str(Path.cwd()),
        "state": "UNKNOWN",
        "reason": "",
        "checks": {},
        "evidence": {},
        "duration_seconds": 0.0,
    }

    def finish(state: str, reason: str) -> dict[str, Any]:
        report["state"] = state
        report["reason"] = reason
        report["duration_seconds"] = round(time.perf_counter() - started, 3)
        return report

    deps_ok, missing = deps_status()
    report["checks"]["deps"] = {"ok": deps_ok, "missing": missing}
    if not deps_ok:
        return finish(
            "NOT_CONNECTED",
            "semantic path needs python packages not installed here: " + ", ".join(missing),
        )

    resolved_root = resolve_root(root)
    if root is not None:
        report["root"] = str(resolved_root)
    mdir = configured_model_dir(resolved_root, model_dir)
    state = activation_state(resolved_root)
    report["checks"]["activation_state"] = state["state"]

    if mdir is None or not onnx_availability(mdir)[0]:
        if allow_fetch:
            model_url, tokenizer_url = sources_from_config(resolved_root)
            dest = str(Path(mdir) if mdir else default_model_dir(resolved_root))
            fetched = fetch_model(
                model_url=model_url,
                tokenizer_url=tokenizer_url,
                model_dir=dest,
                root=resolved_root,
                timeout=timeout,
            )
            report["checks"]["fetch"] = {
                "ok": fetched.get("ok"),
                "detail": fetched.get("detail"),
                "downloaded": fetched.get("downloaded"),
            }
            mdir = configured_model_dir(resolved_root, model_dir)
        if mdir is None or not onnx_availability(mdir)[0]:
            ok, reason = onnx_availability(mdir)
            fetch_note = ""
            if report.get("checks", {}).get("fetch"):
                fetch_note = " — distribution step: " + str(report["checks"]["fetch"]["detail"])
            return finish(
                "NOT_CONNECTED",
                f"no loadable local ONNX model ({reason}) via the supported "
                f"distribution route `cosmos retrieval fetch-model`{fetch_note}",
            )

    ok, reason = onnx_availability(mdir)
    if not ok:
        return finish("NOT_CONNECTED", f"local model present but not usable: {reason}")

    model_path = next(
        (p for p in (Path(mdir) / "model.onnx", Path(mdir) / "onnx" / "model.onnx") if p.is_file()), None
    )
    evidence = report["evidence"]
    evidence["model_dir"] = str(mdir)
    evidence["model_file"] = str(model_path) if model_path else None
    if model_path is not None:
        evidence["model_sha256"] = _sha256_file(model_path)
        evidence["model_bytes"] = model_path.stat().st_size

    try:
        with tempfile.TemporaryDirectory(prefix="cosmos-retrieval-probe-") as tmp:
            tmp_path = Path(tmp)
            dense_root = _materialize_corpus(tmp_path / "corpus", corpus or PROBE_CORPUS)
            build_report = build(dense_root, model_dir=mdir, full=True)
            embedder_block = build_report.get("embedder", {})
            evidence["build"] = {
                "embedder": embedder_block.get("name"),
                "kind": embedder_block.get("kind"),
                "selection": build_report.get("selection"),
                "chunks": build_report.get("chunks"),
                "duration_seconds": build_report.get("duration_seconds"),
            }
            report["checks"]["dense_build"] = embedder_block.get("kind") == "dense"
            dense_search = do_search(dense_root, query, limit=5)
            dense_top, dense_paths = _top1(dense_search)
            evidence["dense"] = {
                "query": query,
                "top1": dense_top,
                "top5": dense_paths,
                "backend": (dense_search.get("backend") or {}).get("retrieval_backend"),
                "vector_backend": (dense_search.get("backend") or {}).get("vector_backend"),
                "notes": dense_search.get("notes", []),
            }

            lexical_root = _materialize_corpus(tmp_path / "corpus-lexical", corpus or PROBE_CORPUS)
            build(lexical_root, embedder_preference="lexical", full=True)
            lexical_search = do_search(lexical_root, query, limit=5)
            lexical_top, lexical_paths = _top1(lexical_search)
            evidence["lexical_baseline"] = {
                "top1": lexical_top,
                "top5": lexical_paths,
                "backend": (lexical_search.get("backend") or {}).get("retrieval_backend"),
            }
    except Exception as exc:  # noqa: BLE001 - a probe must report, never crash
        return finish("UNKNOWN", f"probe run failed: {type(exc).__name__}: {exc}")

    backend = str(evidence.get("dense", {}).get("backend") or "")
    checks = report["checks"]
    checks["hybrid_backend"] = backend.startswith("hybrid-rrf")
    checks["dense_top1_is_target"] = dense_top == expected
    checks["lexical_isolated"] = lexical_top != expected

    if not checks["dense_build"]:
        return finish("DEGRADED", f"index was not built with the dense embedder (selection ran lexical)")
    if not checks["hybrid_backend"]:
        return finish("DEGRADED", f"dense build reported backend {backend!r}, not hybrid-rrf")
    if not checks["dense_top1_is_target"]:
        return finish(
            "DEGRADED",
            f"semantic target {expected!r} ranked #{dense_paths.index(expected) + 1 if expected in dense_paths else 'n/a'} "
            f"(top1={dense_top!r}) — dense ran but did not retrieve the target",
        )
    if not checks["lexical_isolated"]:
        return finish(
            "DEGRADED",
            f"lexical baseline also ranked {expected!r} first — fixture no longer isolates "
            f"the semantic contribution",
        )
    return finish(
        "LIVE",
        f"real dense round trip: {embedder_block.get('name')} → {backend}; "
        f"top1={dense_top} for a zero-term-overlap query the lexical baseline missed "
        f"(lexical top1={lexical_top})",
    )


# Late imports keep the module import graph acyclic (index → activation → …)
# while giving callers one import surface.
def build(root: str | os.PathLike[str] | None = None, **kwargs: Any) -> dict[str, Any]:
    from .index import build_index

    return build_index(root, **kwargs)


def do_search(root: str | os.PathLike[str] | None, query: str, **kwargs: Any) -> dict[str, Any]:
    from .index import search as _search

    return _search(root, query, **kwargs)


def _render(report: dict[str, Any]) -> str:
    lines = [f"state:  {report['state']}", f"reason: {report['reason']}"]
    if report.get("checks"):
        lines.append("checks: " + ", ".join(f"{k}={v}" for k, v in report["checks"].items() if not isinstance(v, (dict, list))))
    evidence = report.get("evidence") or {}
    if evidence.get("dense"):
        lines.append(f"top1:   {evidence['dense'].get('top1')} (dense) vs {evidence.get('lexical_baseline', {}).get('top1')} (lexical)")
    if evidence.get("model_sha256"):
        lines.append(f"model:  {evidence.get('model_file')} sha256={evidence['model_sha256'][:16]}… ({evidence.get('model_bytes')} bytes)")
    lines.append(f"mechanism: {report.get('mechanism')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - thin shim
    raise SystemExit("use `python -m tools.cosmos retrieval activate|probe`")


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
