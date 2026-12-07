"""``cosmos retrieval`` command line.

    python -m tools.cosmos retrieval status [--root PATH] [--json]
    python -m tools.cosmos retrieval build  [--root PATH] [--full] [--embedder auto|lexical|onnx] [--model-dir DIR] [--json]
    python -m tools.cosmos retrieval search "query" [--root PATH] [--limit N] [--max-per-file N] [--json]
    python -m tools.cosmos retrieval activate [--root PATH] [--url U] [--tokenizer-url U] [--no-fetch] [--check] [--json]
    python -m tools.cosmos retrieval probe   [--root PATH] [--no-fetch] [--json]

Exit codes: 0 success (for ``status``: index present, non-empty and fresh);
1 ``status`` found the index stale or empty, or ``probe`` returned
DEGRADED/UNKNOWN; 2 error, index missing, or ``probe`` NOT_CONNECTED
(``probe`` 0 means LIVE only — a real dense round trip ran).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .embedders import RetrievalConfigError
from .index import IndexMissingError, RetrievalError, build_index, search, status


def _yes(flag: bool) -> str:
    return "yes" if flag else "no"


def _short(sha: str | None) -> str:
    return sha[:12] if sha else "(none)"


def render_status(report: dict[str, Any]) -> str:
    lines = [f"Cosmos retrieval index: {report['index_path']}"]
    if not report["exists"]:
        lines += [
            "  state:         MISSING (index not built)",
            f"  HEAD:          {_short(report.get('head'))}",
            f"  build with:    {report['hint']}",
        ]
        return "\n".join(lines)
    embedder = report["embedder"]
    lines += [
        f"  indexed files: {report['indexed_files']} ({report['chunks']} chunks)",
        f"  index commit:  {_short(report['index_commit'])}",
        f"  HEAD:          {_short(report['head'])}",
        f"  stale:         {_yes(report['stale'])}" + (f" - {'; '.join(report['stale_reasons'])}" if report["stale"] else ""),
        f"  backend:       {report['retrieval_backend']}",
        f"  embedder:      {embedder['name']} ({embedder['label']})",
        f"  vectors:       {report['vector_backend']}",
        f"  built at:      {report['freshness'].get('built_at')}",
        f"  healthy:       {_yes(report['healthy'])}",
    ]
    if report.get("skipped_files"):
        lines.append("  skipped:       " + ", ".join(f"{k}={v}" for k, v in sorted(report["skipped_files"].items())))
    if report.get("unreadable"):
        lines.append(f"  UNREADABLE:    {report['unreadable_reason']}")
        lines.append(f"  repair:        {report['hint']}")
    if report.get("dense_note"):
        lines.append(f"  dense note:    {report['dense_note']}")
    return "\n".join(lines)


def render_build(report: dict[str, Any]) -> str:
    embedder = report["embedder"]
    lines = [
        f"Built retrieval index: {report['index_path']}",
        f"  index commit:  {_short(report['index_commit'])}",
        f"  embedder:      {embedder['name']} ({embedder['label']})",
        f"  selection:     {report['selection']['reason']}",
        f"  tracked files: {report['tracked_files']}; indexed files: {report['indexed_files']}; chunks: {report['chunks']}",
        "  this run:      " + ", ".join(f"{k}={v}" for k, v in report["counts"].items()),
        f"  duration:      {report['duration_seconds']} s",
    ]
    if report.get("rebuild_reason"):
        lines.insert(2, f"  full rebuild:  {report['rebuild_reason']}")
    return "\n".join(lines)


def render_activation(state: dict[str, Any]) -> str:
    lines = [
        f"Cosmos retrieval activation: {state['state']}",
        f"  config:        {state['config_path']} ({'present' if state['config_present'] else 'absent'})",
        f"  model dir:     {state['model_dir'] or '(none)'}",
        f"  deps:          {'ok' if state['deps_ok'] else 'missing: ' + ', '.join(state['deps_missing'])}",
        f"  would select:  {state['would_select']}",
        f"  onnx:          {state['onnx_reason']}",
        f"  mechanism:     {state['sources']['mechanism']}",
        f"  note:          {state['note']}",
    ]
    return "\n".join(lines)


def render_activate(report: dict[str, Any]) -> str:
    lines = [f"activate: {report['state']} — {report['reason']}"]
    if report.get("fetch"):
        lines.append(f"  fetch:   {'OK' if report['fetch'].get('ok') else 'incomplete'} — {report['fetch'].get('detail')}")
    if report.get("embedder"):
        emb = report["embedder"]
        lines.append(f"  embedder: {emb['name']} ({emb['kind']}, {emb['dimensions']} dims, norm={emb['probe_vector_norm']})")
    lines.append(f"  next:    {report['next']}")
    return "\n".join(lines)


def render_probe(report: dict[str, Any]) -> str:
    lines = [
        f"Cosmos semantic retrieval probe: {report['state']}",
        f"  reason:  {report['reason']}",
        f"  root:    {report['root']}",
    ]
    checks = report.get("checks") or {}
    simple = {k: v for k, v in checks.items() if not isinstance(v, (dict, list))}
    if simple:
        lines.append("  checks:  " + ", ".join(f"{k}={v}" for k, v in simple.items()))
    evidence = report.get("evidence") or {}
    dense = evidence.get("dense") or {}
    baseline = evidence.get("lexical_baseline") or {}
    if dense:
        lines.append(f"  dense:   top1={dense.get('top1')} via {dense.get('backend')}")
        lines.append(f"  lexical: top1={baseline.get('top1')} via {baseline.get('backend')}")
    if evidence.get("model_sha256"):
        lines.append(
            f"  model:   {evidence.get('model_file')} "
            f"sha256={evidence['model_sha256'][:16]}… ({evidence.get('model_bytes')} bytes)"
        )
    lines.append(f"  mechanism: {report.get('mechanism')}")
    lines.append(f"  duration:  {report.get('duration_seconds')} s")
    return "\n".join(lines)


def render_search(report: dict[str, Any], *, snippet_lines: int = 3) -> str:
    backend = report["backend"]
    fresh = report.get("freshness") or {}
    lines = [
        f"query: {report['query']}",
        f"backend: {backend['retrieval_backend']} | vectors: {backend['vector_backend']}",
        f"index commit {_short(fresh.get('index_commit'))} vs HEAD {_short(fresh.get('head'))} - stale: {_yes(bool(fresh.get('stale')))}",
    ]
    if not report["results"]:
        lines.append("(no results)")
    for item in report["results"]:
        lines.append(
            f"{item['rank']:>2}. {item['path']}:{item['start_line']}-{item['end_line']}"
            f"  score={item['score']:.4f} ({item['score_kind']}; {'+'.join(item['matched_by'])})"
        )
        shown = [l.strip() for l in item["snippet"].splitlines() if l.strip()][:snippet_lines]
        for text in shown:
            lines.append(f"      {text[:140]}")
    for note in report.get("notes", []):
        lines.append(f"note: {note}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cosmos retrieval", description="Cosmos repository retrieval index.")
    sub = parser.add_subparsers(dest="action", required=True)

    st = sub.add_parser("status", help="index health: files, index commit vs HEAD, stale, backend")
    st.add_argument("--root", type=Path, default=None, help="project (git) root; default: current directory")
    st.add_argument("--json", action="store_true")

    bd = sub.add_parser("build", help="build or incrementally update the index from git-tracked files")
    bd.add_argument("--root", type=Path, default=None)
    bd.add_argument("--full", action="store_true", help="discard and rebuild the whole index")
    bd.add_argument("--embedder", choices=("auto", "lexical", "onnx"), default="auto")
    bd.add_argument("--model-dir", type=Path, default=None, help="local ONNX sentence-embedding model directory")
    bd.add_argument("--json", action="store_true")

    se = sub.add_parser("search", help="rank indexed chunks for a query (read-only)")
    se.add_argument("query")
    se.add_argument("--root", type=Path, default=None)
    se.add_argument("--limit", type=int, default=8)
    se.add_argument("--max-per-file", type=int, default=2, help="0 = unlimited")
    se.add_argument("--json", action="store_true")

    fm = sub.add_parser("fetch-model", help="download a local ONNX embedding model so dense search auto-activates")
    fm.add_argument("--root", type=Path, default=None)
    fm.add_argument("--url", default=None, help="URL of model.onnx (or set COSMOS_RETRIEVAL_MODEL_URL)")
    fm.add_argument("--tokenizer-url", default=None, help="URL of tokenizer.json (or set COSMOS_RETRIEVAL_TOKENIZER_URL)")
    fm.add_argument("--model-dir", type=Path, default=None, help="destination dir (default: <root>/.cosmos/retrieval-model)")
    fm.add_argument("--json", action="store_true")

    ac = sub.add_parser(
        "activate",
        help="LC1.22: configure the supported semantic path and place the model through fetch-model",
    )
    ac.add_argument("--root", type=Path, default=None)
    ac.add_argument("--url", default=None, help="distribution URL of model.onnx")
    ac.add_argument("--tokenizer-url", default=None, help="distribution URL of tokenizer.json")
    ac.add_argument("--model-dir", type=Path, default=None, help="destination model directory")
    ac.add_argument("--no-fetch", action="store_true", help="configure only; do not download")
    ac.add_argument("--check", action="store_true", help="read-only: report activation state, write nothing")
    ac.add_argument("--json", action="store_true")

    pr = sub.add_parser(
        "probe",
        help="LC1.22: live semantic round trip on a fixture corpus; prints LIVE / NOT_CONNECTED / DEGRADED / UNKNOWN",
    )
    pr.add_argument("--root", type=Path, default=None)
    pr.add_argument("--model-dir", type=Path, default=None)
    pr.add_argument("--no-fetch", action="store_true", help="never download during the probe")
    pr.add_argument("--json", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    for stream in (sys.stdout, sys.stderr):
        # Snippets hold arbitrary repository text; a legacy console code page
        # must not turn a search into a UnicodeEncodeError.
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    try:
        if args.action == "status":
            report = status(args.root)
            print(json.dumps(report, indent=2, sort_keys=True) if args.json else render_status(report))
            if not report["exists"] or report.get("unreadable"):
                return 2
            return 0 if report["healthy"] else 1
        if args.action == "build":
            report = build_index(args.root, embedder_preference=args.embedder, model_dir=args.model_dir, full=args.full)
            print(json.dumps(report, indent=2, sort_keys=True) if args.json else render_build(report))
            return 0
        if args.action == "search":
            report = search(args.root, args.query, limit=args.limit, max_per_file=args.max_per_file)
            print(json.dumps(report, indent=2, sort_keys=True) if args.json else render_search(report))
            return 0
        if args.action == "fetch-model":
            from .model_fetch import fetch_model
            report = fetch_model(model_url=args.url, tokenizer_url=args.tokenizer_url,
                                 model_dir=args.model_dir, root=args.root)
            if args.json:
                print(json.dumps(report, indent=2, sort_keys=True))
            else:
                print(f"fetch-model: {'OK' if report['ok'] else 'incomplete'} — {report['detail']}")
                if report["deps_missing"]:
                    print(f"  deps missing: {', '.join(report['deps_missing'])}")
            return 0 if report["ok"] else 2
        if args.action == "activate":
            from . import activation as AC
            if args.check:
                state = AC.activation_state(args.root)
                print(json.dumps(state, indent=2, sort_keys=True) if args.json else render_activation(state))
                return 0 if state["state"] == "ready" else (1 if state["state"] == "degraded" else 2)
            report = AC.activate(
                args.root,
                model_url=args.url,
                tokenizer_url=args.tokenizer_url,
                model_dir=args.model_dir,
                fetch=not args.no_fetch,
            )
            print(json.dumps(report, indent=2, sort_keys=True) if args.json else render_activate(report))
            return {"ready": 0, "degraded": 1}.get(report["state"], 2)
        if args.action == "probe":
            from . import activation as AC
            report = AC.probe(args.root, model_dir=args.model_dir, allow_fetch=not args.no_fetch)
            print(json.dumps(report, indent=2, sort_keys=True) if args.json else render_probe(report))
            return {"LIVE": 0, "DEGRADED": 1, "UNKNOWN": 1}.get(report["state"], 2)
    except IndexMissingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (RetrievalError, RetrievalConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
