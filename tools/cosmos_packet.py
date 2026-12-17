"""F-033: Cross-harness Relay Mode and Honest-Broker verification (`cosmos packet`).

Provides three subcommands usable by any harness without containers or a second queue:
  * `cosmos packet brief`    -- F9-style 6-section execution brief using `cosmos_next`,
                                `cosmos_bind`, and `RepositoryDependencyGraph` impact.
  * `cosmos packet contract` -- canonical `cosmos.task-contract/1` JSON lock for scout/worker.
  * `cosmos packet verify`   -- Honest-Broker git diff/status + allowlist + verification runner.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import cosmos_proc as subprocess  # noqa: E402
from tools import cosmos_receipts as receipts  # noqa: E402

CONTRACT_SCHEMA = "cosmos.task-contract/1"
BRIEF_SCHEMA = "cosmos.task-brief/1"
VERIFY_SCHEMA = "cosmos.packet-verify/1"
CONTRACTS_REL_DIR = ".cosmos/contracts"
POLICY_REL_FILE = ".cosmos/policy.json"  # X-162: the per-repository merge policy is Cosmos's own store
# Cosmos's own receipt ledger is runtime state, not a user change. It is
# exempt from contract scope exactly like .cosmos/contracts: a ledger write by
# create_contract/verify_contract must never turn a clean contract into a
# SCOPE_REQUEST. Only this subtree is exempt; user files are still checked.
LEDGER_REL_DIR = ".cosmos/ledger"
TAIL_LIMIT = 4000
GIT_TIMEOUT_S = 30
CMD_TIMEOUT_S = 300
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
AUTHORITY_CANDIDATES = (
    "AGENTS.md",
    "docs/plans/2026-10-10-PRODUCT-FIRST-PLAN.md",
    "docs/backlog.json",
    "docs/handover.json",
)
LOOKALIKE_TRUST_FILES = (
    "AGENTS.md",
    "docs/backlog.json",
    "docs/handover.json",
    "tools/cosmos_gate.py",
    "tools/cosmos_gate_service.py",
    "tools/cosmos_guard.py",
)


class ContractError(ValueError):
    """Raised when a TaskContract is missing, malformed, or violates mode invariants."""


def _git(root: Path, *args: str, timeout: int = GIT_TIMEOUT_S) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )


def _git_text(root: Path, *args: str) -> Optional[str]:
    try:
        done = _git(root, *args)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    val = (done.stdout or "").strip()
    return val or None


def _git_lines(root: Path, *args: str) -> Optional[list[str]]:
    try:
        done = _git(root, *args)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return [line.strip() for line in (done.stdout or "").splitlines() if line.strip()]


def _resolve_repo(repo_arg: str | Path | None) -> Path:
    candidate = Path(repo_arg or ".").resolve()
    top = _git_text(candidate, "rev-parse", "--show-toplevel")
    return Path(top).resolve() if top else candidate


def _norm_rel(raw: str, repo: Optional[Path] = None) -> str:
    text = str(raw or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if repo is not None and text:
        p = Path(text)
        if p.is_absolute():
            try:
                text = p.resolve().relative_to(repo.resolve()).as_posix()
            except ValueError as exc:
                raise ContractError(f"path escapes repository root: {raw}") from exc
    parts = [part for part in text.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        raise ContractError(f"path traversal ('..') is not permitted: {raw}")
    if text.startswith("/"):
        raise ContractError(f"absolute path outside repository is not permitted: {raw}")
    trailing = "/" if text.endswith("/") and parts else ""
    return "/".join(parts) + trailing


def _parse_csv(raw: Optional[str], repo: Path) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in str(raw).split(","):
        cleaned = _norm_rel(part, repo)
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def _validate_contract_pattern(raw: str) -> str:
    """Validate and normalize a repo-relative path or glob for contract rules.

    Rejects leading slashes, backslashes, Windows drive prefixes, and any '..'
    traversal segments so allowlists and deny lists cannot target paths outside
    the repository.
    """
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        return ""
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise ContractError(f"absolute or drive-qualified path is not permitted in contract pattern: {raw}")
    while text.startswith("./"):
        text = text[2:]
    parts = [part for part in text.split("/") if part and part != "."]
    if any(part == ".." for part in parts):
        raise ContractError(f"path traversal ('..') is not permitted in contract pattern: {raw}")
    if not parts:
        return ""
    trailing = "/" if text.endswith("/") else ""
    return "/".join(parts) + trailing


def _parse_contract_csv(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in str(raw).split(","):
        cleaned = _validate_contract_pattern(part)
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def _candidate_py_targets(parts: list[str], *, allow_src_prefix: bool) -> list[str]:
    if not parts:
        return []
    stem = "/".join(parts)
    candidates = [f"{stem}.py", f"{stem}/__init__.py"]
    if allow_src_prefix and not stem.startswith("src/"):
        candidates.extend([f"src/{stem}.py", f"src/{stem}/__init__.py"])
    return candidates


def _supplement_python_from_aliases(dep_graph: RepositoryDependencyGraph, repo: Path) -> None:
    """Resolve `from pkg import submodule` and relative `from . import mod` edges.

    `RepositoryDependencyGraph` resolves `from pkg.mod import sym`, missing package-alias
    imports such as `from tools import cosmos_packet` in `tools/cosmos.py`.
    """
    candidates_fn = getattr(dep_graph, "_candidate_files", None)
    if callable(candidates_fn):
        py_files = [dep_graph._normalize_path(p) for p in candidates_fn() if str(p).endswith(".py")]
    else:
        py_files = [p for p in dep_graph.forward_graph if str(p).endswith(".py")]
    py_set = set(py_files)

    for src_rel in py_files:
        try:
            text = (repo / src_rel).read_text(encoding="utf-8")
            tree = ast.parse(text, filename=src_rel)
        except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
            continue

        pkg_parts = src_rel.split("/")[:-1]
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level > 0:
                up = node.level - 1
                if up > len(pkg_parts):
                    continue
                anchor = pkg_parts[: len(pkg_parts) - up]
                base_parts = anchor + (node.module.split(".") if node.module else [])
                allow_src = False
            else:
                if not node.module:
                    continue
                base_parts = node.module.split(".")
                allow_src = True

            targets: list[str] = []
            for cand in _candidate_py_targets(base_parts, allow_src_prefix=allow_src):
                if cand in py_set:
                    targets.append(cand)
            for alias in node.names:
                if alias.name == "*":
                    continue
                sub_parts = base_parts + alias.name.split(".")
                for cand in _candidate_py_targets(sub_parts, allow_src_prefix=allow_src):
                    if cand in py_set:
                        targets.append(cand)

            for target in targets:
                if target != src_rel:
                    dep_graph.forward_graph.setdefault(src_rel, set()).add(target)
                    dep_graph.reverse_graph.setdefault(target, set()).add(src_rel)


def _matches_pattern(rel_path: str, pattern: str) -> bool:
    rel = _norm_rel(rel_path)
    pat = _norm_rel(pattern)
    if not rel or not pat:
        return False
    if rel == pat:
        return True
    if pat.endswith("/**"):
        prefix = pat[:-3].rstrip("/")
        return rel == prefix or rel.startswith(prefix + "/")
    if pat.endswith("/"):
        prefix = pat.rstrip("/")
        return rel == prefix or rel.startswith(prefix + "/")
    if any(ch in pat for ch in "*?["):
        if fnmatch.fnmatchcase(rel, pat):
            return True
        if "/**/" in pat:
            return fnmatch.fnmatchcase(rel, pat.replace("/**/", "/"))
    return False


def _is_contract_ignored(rel_path: str, contract_rel: Optional[str]) -> bool:
    norm = _norm_rel(rel_path)
    if norm == CONTRACTS_REL_DIR or norm.startswith(CONTRACTS_REL_DIR + "/"):
        return True
    if norm == LEDGER_REL_DIR or norm.startswith(LEDGER_REL_DIR + "/"):
        return True
    if norm == POLICY_REL_FILE:  # X-162: policy.json is Cosmos's own configuration, never a task write
        return True
    if contract_rel and norm == _norm_rel(contract_rel):
        return True
    return False


def _is_test_path(rel_path: str) -> bool:
    norm = _norm_rel(rel_path)
    parts = norm.split("/")
    name = parts[-1] if parts else norm
    if any(seg in ("tests", "test", "__tests__") for seg in parts[:-1]):
        return True
    return (
        name.startswith("test_")
        or name.endswith(("_test.py", ".test.py", ".test.ts", ".test.js", ".spec.ts", ".spec.js"))
    )


def _tail(text: Optional[str], limit: int = TAIL_LIMIT) -> str:
    raw = text or ""
    if len(raw) <= limit:
        return raw
    return "...(truncated)...\n" + raw[-limit:]


def _split_command(cmd: str) -> list[str]:
    text = str(cmd or "").strip()
    if not text:
        raise ContractError("empty --verify command is not permitted")
    try:
        tokens = shlex.split(text, posix=(os.name != "nt"))
    except ValueError as exc:
        raise ContractError(f"invalid --verify command {cmd!r}: {exc}") from exc
    cleaned = [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in ("'", '"') else t for t in tokens]
    if not cleaned:
        raise ContractError("empty --verify command is not permitted")
    return cleaned


def _safe_task_id(task_id: str) -> str:
    cleaned = str(task_id or "").strip()
    if not SAFE_ID_RE.match(cleaned) or ".." in cleaned:
        raise ContractError(
            f"invalid task_id {task_id!r}; expected 1-128 chars matching [A-Za-z0-9._-] without '..'"
        )
    return cleaned


def _write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Subcommand A: brief
# ---------------------------------------------------------------------------

def _fallback_bind(root: Path, query_text: str) -> dict[str, Any]:
    """Read-only lexical fallback when a repo is unattached (no cosmos.environment.json / graph.json)."""
    from tools import cosmos_bind, cosmos_memory

    qtokens = set(cosmos_bind.tokens(query_text))
    tracked = _git_lines(root, "ls-files") or []
    scored_files: list[tuple[int, str]] = []
    for path in tracked:
        if cosmos_bind.is_housekeeping(path):
            continue
        ptoks = set(cosmos_bind.path_tokens(path))
        overlap = len(qtokens & ptoks)
        if overlap:
            scored_files.append((overlap, path))
    scored_files.sort(key=lambda pair: (-pair[0], pair[1]))

    items: list[dict[str, Any]] = []
    for _score, path in scored_files[:8]:
        items.append({"kind": "file", "ref": f"path:{path}", "statement": path, "source": path, "score": float(_score)})

    for rec in cosmos_memory.memory_records(root):
        if rec.get("lifecycle_state", "active") != "active":
            continue
        about = " ".join(str(a) for a in ((rec.get("extensions") or {}).get("cosmos_developer_projection") or {}).get("about") or [])
        stmt = str(rec.get("statement") or "")
        mtoks = set(cosmos_bind.tokens(f"{stmt} {about}"))
        overlap = len(qtokens & mtoks)
        if overlap:
            items.append({
                "kind": str(rec.get("knowledge_class") or "lesson"),
                "ref": rec["id"],
                "statement": stmt,
                "source": "cosmos-memory.jsonl",
                "score": float(overlap),
                "why": "matches task tokens (fallback memory scan)",
            })
    return {
        "status": "fallback_unattached",
        "items": items,
        "notes": ["repository is not attached to a .cosmos world; used read-only lexical fallback"],
    }


def _collect_bind_context(root: Path, query_text: str) -> dict[str, Any]:
    from tools import cosmos_bind

    manifest = root / "cosmos.environment.json"
    graph = root / ".cosmos" / "graph.json"
    if manifest.is_file() and graph.is_file():
        try:
            return cosmos_bind.bind(root, query_text)
        except FileNotFoundError:
            return _fallback_bind(root, query_text)
    return _fallback_bind(root, query_text)


def build_brief(
    root: Path,
    *,
    backlog_id: Optional[str] = None,
    task: Optional[str] = None,
    files: Optional[list[str]] = None,
    no_graph: bool = False,
) -> dict[str, Any]:
    from tools import cosmos_next
    from tools.cosmos_dependency_graph import RepositoryDependencyGraph

    repo = _resolve_repo(root)
    head_sha = _git_text(repo, "rev-parse", "HEAD") or "(unborn)"
    branch = _git_text(repo, "rev-parse", "--abbrev-ref", "HEAD") or "(detached)"
    origin_main = _git_text(repo, "rev-parse", "origin/main")
    authority_docs = [doc for doc in AUTHORITY_CANDIDATES if (repo / doc).is_file()]

    item: Optional[dict[str, Any]] = None
    duties: list[dict[str, Any]] = []
    if backlog_id:
        all_items = cosmos_next.backlog_items(repo)
        item = next((row for row in all_items if row.get("id") == backlog_id), None)
        if item is None:
            raise ContractError(f"backlog item {backlog_id!r} not found in {repo / 'docs' / 'backlog.json'}")
        duties = [d for d in cosmos_next.handover_for(backlog_id, repo) if d.get("status") != "handed_over"]
        query_text = " ".join(
            part for part in (item["id"], item.get("title"), item.get("now_possible"), item.get("proof")) if part
        )
    elif task and task.strip():
        query_text = " ".join(task.split())
    else:
        item = cosmos_next.first_open_item(repo)
        if item is not None:
            duties = [d for d in cosmos_next.handover_for(item["id"], repo) if d.get("status") != "handed_over"]
            query_text = " ".join(
                part for part in (item["id"], item.get("title"), item.get("now_possible"), item.get("proof")) if part
            )
        else:
            raise ContractError("provide --id <BACKLOG_ID> or --task \"<text>\" (no open F-/X- item found)")

    bind_result = _collect_bind_context(repo, query_text)
    bind_items = list(bind_result.get("items") or [])

    candidate_files: list[str] = []
    matched_lessons: list[dict[str, Any]] = []
    for entry in bind_items:
        kind = str(entry.get("kind") or "")
        src = str(entry.get("source") or "")
        ref = str(entry.get("ref") or "")
        if kind in ("file", "doc") or (src and not src.startswith("cosmos-memory.jsonl")):
            norm_src = src.split(":", 1)[0]
            if norm_src and norm_src not in candidate_files:
                candidate_files.append(norm_src)
        if ref.startswith("mem:") or src.startswith("cosmos-memory.jsonl") or "remembered" in str(entry.get("why") or ""):
            matched_lessons.append({
                "ref": ref,
                "kind": kind,
                "statement": str(entry.get("statement") or ""),
                "source": src,
            })

    explicit_seeds = [_norm_rel(f, repo) for f in (files or []) if str(f).strip()]
    if explicit_seeds:
        seed_files = explicit_seeds
    else:
        src_exts = (".py", ".ts", ".js")
        preferred = [
            f for f in candidate_files
            if f.endswith(src_exts) and not _is_test_path(f) and not f.startswith("docs/")
        ]
        fallback_src = [f for f in candidate_files if f.endswith(src_exts)]
        seed_files = (preferred or fallback_src)[:5]

    affected_tests: list[str] = []
    adjacent_importers: list[str] = []
    graph_note = "disabled (--no-graph)"
    if not no_graph and seed_files:
        dep_graph = RepositoryDependencyGraph(repo_root=repo)
        _supplement_python_from_aliases(dep_graph, repo)
        impacted = dep_graph.get_transitive_impact(seed_files)
        downstream = sorted(p for p in impacted if p not in set(seed_files))
        for path in downstream:
            if _is_test_path(path):
                affected_tests.append(path)
            else:
                adjacent_importers.append(path)
        graph_note = f"scanned {len(dep_graph.forward_graph)} modules -> {len(downstream)} downstream file(s)"
    elif not no_graph:
        graph_note = "skipped (no code seed files supplied or matched)"

    in_scope_candidates = list(dict.fromkeys(seed_files + [f for f in candidate_files if f not in adjacent_importers]))[:12]
    out_of_scope_candidates = list(
        dict.fromkeys(
            adjacent_importers
            + [p for p in LOOKALIKE_TRUST_FILES if p not in seed_files and (repo / p).is_file()]
        )
    )
    suggested_tests = list(
        dict.fromkeys(([item["proof"]] if item and item.get("proof") else []) + affected_tests)
    )

    return {
        "schema": BRIEF_SCHEMA,
        "repo": str(repo),
        "branch": branch,
        "base_sha": origin_main or head_sha,
        "head_sha": head_sha,
        "origin_main_sha": origin_main,
        "authority": authority_docs,
        "backlog_item": item,
        "duties": duties,
        "task_query": query_text,
        "bind_status": bind_result.get("status"),
        "seed_files": seed_files,
        "candidate_files": candidate_files[:12],
        "in_scope_candidates": in_scope_candidates,
        "matched_lessons": matched_lessons,
        "graph_note": graph_note,
        "affected_tests": affected_tests,
        "adjacent_importers": adjacent_importers,
        "out_of_scope_candidates": out_of_scope_candidates,
        "suggested_tests": suggested_tests,
    }


def render_brief_markdown(brief: dict[str, Any]) -> str:
    item = brief.get("backlog_item")
    goal_title = f"{item['id']} - {item.get('title')}" if item else brief["task_query"]
    contract_hint_id = item["id"] if item else "<TASK_ID>"
    lines = [
        f"# Task Execution Brief: {goal_title}",
        "",
        "## 1. Base SHA & Authority",
        f"- **Repository:** `{brief['repo']}`",
        f"- **Branch:** `{brief['branch']}`",
        f"- **HEAD SHA:** `{brief['head_sha']}`",
        f"- **origin/main SHA:** `{brief['origin_main_sha'] or '(unavailable in repo)'}`",
        "- **Authority specs:** " + (", ".join(f"`{doc}`" for doc in brief["authority"]) or "_none found_"),
        "",
        "## 2. Goal",
    ]
    if item:
        lines.extend([
            f"- **Backlog ID:** `{item['id']}` (`{item.get('kind')}`, `{item.get('status')}`)",
            f"- **Title:** {item.get('title')}",
            f"- **Now possible:** {item.get('now_possible') or '(not stated)'}",
        ])
        if brief.get("duties"):
            for duty in brief["duties"]:
                lines.append(f"- **Duty {duty['id']}:** {duty.get('duty')} (taken over by: `{duty.get('taken_over_by')}`)")
    else:
        lines.append(f"- **Task:** {brief['task_query']}")

    lines.extend([
        "",
        "## 3. In-Scope Candidate Files, Blast Radius & Matched Lessons",
        f"- **Seed files:** {', '.join(f'`{f}`' for f in brief['seed_files']) or '_none_'}",
        f"- **Bind status:** `{brief.get('bind_status')}` | **Graph:** {brief.get('graph_note')}",
        "- **Candidate files:**",
    ])
    for path in brief.get("in_scope_candidates") or []:
        lines.append(f"  - `{path}`")
    if not brief.get("in_scope_candidates"):
        lines.append("  - _none matched cleanly_")
    lines.append("- **Matched memory / lessons (`cosmos-memory.jsonl`):**")
    if brief.get("matched_lessons"):
        for mem in brief["matched_lessons"][:10]:
            lines.append(f"  - `{mem['ref']}` ({mem['kind']}): {mem['statement']}")
    else:
        lines.append("  - _none matched_")

    lines.extend([
        "",
        "## 4. Adjacent Lookalikes & Out-of-Scope Candidates (Do Not Touch Unless Authorized)",
    ])
    if brief.get("adjacent_importers"):
        lines.append("- **Non-test downstream importers (blast-radius lookalikes):**")
        for path in brief["adjacent_importers"]:
            lines.append(f"  - `{path}`")
    if brief.get("out_of_scope_candidates"):
        lines.append("- **Do not touch without explicit write allowlist (`SCOPE_REQUEST`):**")
        for path in brief["out_of_scope_candidates"]:
            if path not in (brief.get("adjacent_importers") or []):
                lines.append(f"  - `{path}`")
    if not brief.get("adjacent_importers") and not brief.get("out_of_scope_candidates"):
        lines.append("- _none flagged_")

    lines.extend([
        "",
        "## 5. Proof & Affected Tests (Anti-Weakening Required)",
    ])
    if item and item.get("proof"):
        lines.append(f"- **Backlog Proof:** `{item['proof']}`")
    if brief.get("affected_tests"):
        lines.append("- **Graph-affected tests:**")
        for test_path in brief["affected_tests"]:
            lines.append(f"  - `{test_path}`")
    elif item is None or not item.get("proof"):
        lines.append("- _No automated proof identified yet; lock concrete commands in TaskContract `--verify`._")
    lines.append("- **Anti-deletion guard:** Never skip, delete, narrow, or weaken existing assertions; report failures verbatim.")

    lines.extend([
        "",
        "## 6. Required Raw Handback Contract",
        f"1. Lock contract: `python -m tools.cosmos packet contract --id {contract_hint_id} --mode <scout|worker> ...`",
        f"2. Verify independently: `python -m tools.cosmos packet verify --contract .cosmos/contracts/{contract_hint_id}.json`",
        "3. Handback MUST include verbatim `git status --short`, `git diff --stat <base>...HEAD`, raw command exit codes + stdout/stderr tails, and an explicit `UNVERIFIED / DEVIATIONS` list.",
    ])
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Subcommand B: contract
# ---------------------------------------------------------------------------

def validate_contract(data: Any, repo: Path) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ContractError("contract must be a JSON object")
    if data.get("schema") != CONTRACT_SCHEMA:
        raise ContractError(f"contract schema must be {CONTRACT_SCHEMA!r}, got {data.get('schema')!r}")
    task_id = _safe_task_id(str(data.get("task_id") or ""))
    mode = data.get("mode")
    if mode not in ("scout", "worker"):
        raise ContractError(f"mode must be 'scout' or 'worker', got {mode!r}")
    base_sha = str(data.get("base_sha") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{7,64}", base_sha):
        raise ContractError(f"base_sha must be a git commit SHA, got {base_sha!r}")
    resolved_base = _git_text(repo, "rev-parse", "--verify", f"{base_sha}^{{commit}}")
    if not resolved_base:
        raise ContractError(f"base_sha {base_sha!r} does not resolve to a commit in {repo}")

    raw_allow = data.get("write_allowlist")
    raw_deny = data.get("out_of_scope")
    raw_verify = data.get("verification_cmds")
    if not isinstance(raw_allow, list) or not all(isinstance(x, str) for x in raw_allow):
        raise ContractError("write_allowlist must be a list of strings")
    if not isinstance(raw_deny, list) or not all(isinstance(x, str) for x in raw_deny):
        raise ContractError("out_of_scope must be a list of strings")
    if not isinstance(raw_verify, list) or not all(
        isinstance(cmd, list) and cmd and all(isinstance(arg, str) and arg for arg in cmd) for cmd in raw_verify
    ):
        raise ContractError("verification_cmds must be a list of non-empty argv lists")

    allowlist = [p for p in (_validate_contract_pattern(x) for x in raw_allow) if p]
    out_of_scope = [p for p in (_validate_contract_pattern(x) for x in raw_deny) if p]
    if mode == "scout" and allowlist:
        raise ContractError("scout mode requires an empty write_allowlist")

    return {
        "schema": CONTRACT_SCHEMA,
        "task_id": task_id,
        "base_sha": resolved_base,
        "mode": mode,
        "write_allowlist": list(dict.fromkeys(allowlist)),
        "out_of_scope": list(dict.fromkeys(out_of_scope)),
        "verification_cmds": [list(cmd) for cmd in raw_verify],
    }


def create_contract(
    repo: Path,
    *,
    task_id: str,
    mode: str,
    base_sha: Optional[str] = None,
    allow: Optional[list[str]] = None,
    deny: Optional[list[str]] = None,
    verify_cmds: Optional[list[str]] = None,
    out_path: Optional[Path] = None,
) -> tuple[dict[str, Any], Path]:
    resolved_repo = _resolve_repo(repo)
    resolved_base = (base_sha or "").strip() or (_git_text(resolved_repo, "rev-parse", "HEAD") or "")
    if not resolved_base:
        raise ContractError(f"could not resolve HEAD in {resolved_repo}; pass --base <SHA>")
    parsed_cmds = [_split_command(cmd) for cmd in (verify_cmds or [])]
    candidate = {
        "schema": CONTRACT_SCHEMA,
        "task_id": task_id,
        "base_sha": resolved_base,
        "mode": mode,
        "write_allowlist": allow or [],
        "out_of_scope": deny or [],
        "verification_cmds": parsed_cmds,
    }
    validated = validate_contract(candidate, resolved_repo)
    target = Path(out_path).resolve() if out_path else (resolved_repo / CONTRACTS_REL_DIR / f"{validated['task_id']}.json")
    existed = target.is_file()
    _write_text_atomic(target, json.dumps(validated, indent=2) + "\n")
    try:
        identity = receipts.resolve_identity(resolved_repo)
        receipts.record_event(
            resolved_repo, "contract.updated" if existed else "contract.created",
            summary=f"contract {validated['task_id']} {'updated' if existed else 'created'}",
            task_id=validated["task_id"], contract_id=validated["task_id"],
            harness=identity["harness"], model=identity["model"],
            details={"mode": validated["mode"], "base_sha": validated["base_sha"],
                     "contract_path": _relative_to_repo(target, resolved_repo),
                     "write_allowlist": len(validated["write_allowlist"]),
                     "out_of_scope": len(validated["out_of_scope"]),
                     "verification_cmds": len(validated["verification_cmds"])},
        )
    except Exception:  # noqa: BLE001 - a receipt must never break contract creation
        pass
    return validated, target


# ---------------------------------------------------------------------------
# Subcommand C: verify (Honest Broker)
# ---------------------------------------------------------------------------

def _relative_to_repo(path: Path, repo: Path) -> Optional[str]:
    try:
        return path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return None


def verify_contract(repo: Path, contract_path: Path) -> dict[str, Any]:
    resolved_repo = _resolve_repo(repo)
    cpath = Path(contract_path).resolve()
    if not cpath.is_file():
        raise ContractError(f"contract file not found: {cpath}")
    try:
        raw = json.loads(cpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"contract file unreadable or invalid JSON ({exc})") from exc

    contract = validate_contract(raw, resolved_repo)
    contract_rel = _relative_to_repo(cpath, resolved_repo)

    head_sha = _git_text(resolved_repo, "rev-parse", "HEAD")
    branch = _git_text(resolved_repo, "rev-parse", "--abbrev-ref", "HEAD")
    if not head_sha:
        raise ContractError(f"cannot resolve HEAD in {resolved_repo}")

    base_sha = contract["base_sha"]
    merge_base = _git_text(resolved_repo, "merge-base", base_sha, "HEAD")

    committed_raw = _git_lines(resolved_repo, "diff", "--name-only", f"{base_sha}...HEAD")
    staged_raw = _git_lines(resolved_repo, "diff", "--cached", "--name-only")
    unstaged_raw = _git_lines(resolved_repo, "diff", "--name-only")
    untracked_raw = _git_lines(resolved_repo, "ls-files", "--others", "--exclude-standard")
    if any(x is None for x in (committed_raw, staged_raw, unstaged_raw, untracked_raw)):
        raise ContractError("git diff/status inspection failed")

    committed = sorted({p for p in committed_raw if not _is_contract_ignored(p, contract_rel)})
    staged = sorted({p for p in staged_raw if not _is_contract_ignored(p, contract_rel)})
    unstaged = sorted({p for p in unstaged_raw if not _is_contract_ignored(p, contract_rel)})
    untracked = sorted({p for p in untracked_raw if not _is_contract_ignored(p, contract_rel)})
    all_touched = sorted(set(committed) | set(staged) | set(unstaged) | set(untracked))

    unauthorized: list[dict[str, str]] = []
    mode = contract["mode"]
    allowlist = contract["write_allowlist"]
    out_of_scope = contract["out_of_scope"]

    for path in all_touched:
        if mode == "scout":
            unauthorized.append({"path": path, "reason": "scout mode forbids all committed, staged, unstaged, and untracked changes"})
        else:
            if any(_matches_pattern(path, pat) for pat in out_of_scope):
                unauthorized.append({"path": path, "reason": "matched out_of_scope rule"})
            elif not any(_matches_pattern(path, pat) for pat in allowlist):
                unauthorized.append({"path": path, "reason": "not in write_allowlist"})

    diff_stat = (_git(resolved_repo, "diff", "--stat", f"{base_sha}...HEAD").stdout or "").strip()
    status_lines = [
        line for line in (_git(resolved_repo, "status", "--short").stdout or "").splitlines()
        if line.strip() and not _is_contract_ignored(line[3:].strip().split(" -> ")[-1].strip('"'), contract_rel)
    ]

    cmd_results: list[dict[str, Any]] = []
    for argv in contract["verification_cmds"]:
        started = time.perf_counter()
        try:
            done = subprocess.run(
                argv,
                cwd=str(resolved_repo),
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=CMD_TIMEOUT_S,
                stdin=subprocess.DEVNULL,
            )
            rc = int(done.returncode)
            stdout_tail = _tail(done.stdout)
            stderr_tail = _tail(done.stderr)
        except subprocess.TimeoutExpired as exc:
            rc = 124
            stdout_tail = _tail(exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else exc.stdout)
            stderr_tail = _tail(
                (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
                + f"\nTimed out after {CMD_TIMEOUT_S}s"
            )
        except OSError as exc:
            rc = 127
            stdout_tail = ""
            stderr_tail = f"{type(exc).__name__}: {exc}"
        cmd_results.append({
            "argv": list(argv),
            "returncode": rc,
            "duration_s": round(time.perf_counter() - started, 3),
            "passed": rc == 0,
            "stdout_tail": stdout_tail,
            "stderr_tail": stderr_tail,
        })

    unverified_deviations: list[str] = []
    if merge_base != base_sha:
        unverified_deviations.append(f"HEAD ({head_sha[:12]}) does not fast-forward directly from base_sha ({base_sha[:12]}); merge-base is {merge_base[:12] if merge_base else 'none'}")
    if unauthorized:
        paths_csv = ", ".join(entry["path"] for entry in unauthorized)
        unverified_deviations.append(f"SCOPE_REQUEST required for unauthorized file(s): {paths_csv}")
    failed_cmds = [r for r in cmd_results if not r["passed"]]
    for fc in failed_cmds:
        unverified_deviations.append(f"verification command exited {fc['returncode']}: {' '.join(fc['argv'])}")
    if not cmd_results:
        unverified_deviations.append("no verification_cmds declared in contract; behavioral checks not executed")

    passed = (len(unauthorized) == 0) and (len(failed_cmds) == 0)
    report = {
        "schema": VERIFY_SCHEMA,
        "verdict": "PASS" if passed else "FAIL",
        "task_id": contract["task_id"],
        "mode": mode,
        "repo": str(resolved_repo),
        "contract_path": str(cpath),
        "base_sha": base_sha,
        "head_sha": head_sha,
        "branch": branch or "(detached)",
        "merge_base": merge_base,
        "write_allowlist": allowlist,
        "out_of_scope": out_of_scope,
        "committed_files": committed,
        "staged_files": staged,
        "unstaged_files": unstaged,
        "untracked_files": untracked,
        "all_touched_files": all_touched,
        "unauthorized_files": unauthorized,
        "scope_request": ([entry["path"] for entry in unauthorized] if unauthorized else []),
        "diff_stat": diff_stat,
        "status_short": "\n".join(status_lines),
        "verification_results": cmd_results,
        "unverified_deviations": unverified_deviations,
    }
    try:
        identity = receipts.resolve_identity(resolved_repo)
        receipts.record_event(
            resolved_repo, "contract.verified",
            summary=f"contract {contract['task_id']} verify {report['verdict']}",
            task_id=contract["task_id"], contract_id=contract["task_id"],
            harness=identity["harness"], model=identity["model"],
            details={"verdict": report["verdict"], "base_sha": base_sha, "head_sha": head_sha,
                     "unauthorized": len(unauthorized), "failed_commands": len(failed_cmds),
                     "verification_commands": len(cmd_results)},
        )
    except Exception:  # noqa: BLE001 - a receipt must never break verification
        pass
    return report


def render_verify_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# Honest-Broker Audit Packet: {report['task_id']}",
        f"- **VERDICT:** `{report['verdict']}`",
        f"- **Mode:** `{report['mode']}`",
        f"- **Repository:** `{report['repo']}`",
        f"- **Branch:** `{report['branch']}`",
        f"- **Base SHA:** `{report['base_sha']}`",
        f"- **HEAD SHA:** `{report['head_sha']}`",
        f"- **Contract:** `{report['contract_path']}`",
        "",
        "## Allowlist & Scope Compliance",
        "- **Write allowlist:** " + (", ".join(f"`{p}`" for p in report["write_allowlist"]) or "_(empty)_"),
        "- **Out-of-scope rules:** " + (", ".join(f"`{p}`" for p in report["out_of_scope"]) or "_(none)_"),
        "- **Touched files:** " + (", ".join(f"`{p}`" for p in report["all_touched_files"]) or "_(none)_"),
    ]
    if report["unauthorized_files"]:
        lines.append("- **UNAUTHORIZED FILES (`SCOPE_REQUEST` REQUIRED):**")
        for entry in report["unauthorized_files"]:
            lines.append(f"  - `{entry['path']}` -- {entry['reason']}")
        lines.append(f"- **SCOPE_REQUEST:** Request explicit allowlist expansion for: {', '.join(f'`{p}`' for p in report['scope_request'])}")
    else:
        lines.append("- **Unauthorized files:** `0`")

    lines.extend([
        "",
        "## Verbatim Git State",
        "### `git diff --stat`",
        "```text",
        report["diff_stat"] or "(no committed diff vs base_sha)",
        "```",
        "### `git status --short`",
        "```text",
        report["status_short"] or "(clean working tree)",
        "```",
        "",
        "## Verification Commands",
    ])
    if not report["verification_results"]:
        lines.append("- _None configured in contract._")
    for idx, res in enumerate(report["verification_results"], 1):
        lines.extend([
            f"### {idx}. `{' '.join(res['argv'])}`",
            f"- **Exit code:** `{res['returncode']}` ({'PASS' if res['passed'] else 'FAIL'}) in `{res['duration_s']}s`",
            "```text",
            (res["stdout_tail"] or "") + (("\n[stderr]\n" + res["stderr_tail"]) if res["stderr_tail"] else "") or "(no output)",
            "```",
        ])

    lines.extend(["", "## UNVERIFIED / DEVIATIONS"])
    if report["unverified_deviations"]:
        for note in report["unverified_deviations"]:
            lines.append(f"- {note}")
    else:
        lines.append("- None.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cosmos packet",
        description="Dependency-aware task briefs, TaskContract locks, and Honest-Broker verification (F-033).",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_brief = sub.add_parser("brief", help="generate a 6-section execution brief from backlog + graph")
    p_brief.add_argument("--repo", default=".", help="repository root (default: .)")
    target_grp = p_brief.add_mutually_exclusive_group()
    target_grp.add_argument("--id", dest="backlog_id", help="backlog item ID from docs/backlog.json")
    target_grp.add_argument("--task", help="freeform task description")
    p_brief.add_argument("--files", help="comma-separated seed file paths for blast-radius analysis")
    p_brief.add_argument("--no-graph", action="store_true", help="skip RepositoryDependencyGraph traversal")
    p_brief.add_argument("--out", help="write output to FILE")
    p_brief.add_argument("--json", action="store_true", help="emit JSON output")

    p_contract = sub.add_parser("contract", help="write and validate a cosmos.task-contract/1 JSON lock")
    p_contract.add_argument("--repo", default=".", help="repository root (default: .)")
    p_contract.add_argument("--id", dest="task_id", required=True, help="task identifier")
    p_contract.add_argument("--mode", required=True, choices=("scout", "worker"), help="execution mode")
    p_contract.add_argument("--base", dest="base_sha", help="base commit SHA (default: HEAD)")
    p_contract.add_argument("--allow", help="comma-separated write_allowlist paths/globs")
    p_contract.add_argument("--deny", help="comma-separated out_of_scope paths/globs")
    p_contract.add_argument("--verify", action="append", default=[], help="verification command (repeatable)")
    p_contract.add_argument("--out", help="contract output path (default: <repo>/.cosmos/contracts/<id>.json)")
    p_contract.add_argument("--json", action="store_true", help="emit JSON contract to stdout too")

    p_verify = sub.add_parser("verify", help="verify real git diff/status and commands against a TaskContract")
    p_verify.add_argument("--repo", default=".", help="repository root (default: .)")
    p_verify.add_argument("--contract", required=True, help="path to TaskContract JSON file")
    p_verify.add_argument("--out", help="write audit packet output to FILE")
    p_verify.add_argument("--json", action="store_true", help="emit JSON audit packet")

    return parser


def _ensure_utf8_stdio() -> None:
    """Reconfigure CLI stdout/stderr to UTF-8 so Windows cp1252 defaults do not fail."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: Optional[list[str]] = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcommand == "brief":
        repo = _resolve_repo(args.repo)
        try:
            seed_list = _parse_csv(args.files, repo)
            brief = build_brief(
                repo,
                backlog_id=args.backlog_id,
                task=args.task,
                files=seed_list,
                no_graph=bool(args.no_graph),
            )
        except ContractError as exc:
            print(f"cosmos packet brief: {exc}", file=sys.stderr)
            return 2
        rendered = (json.dumps(brief, indent=2) + "\n") if args.json else render_brief_markdown(brief)
        if args.out:
            _write_text_atomic(Path(args.out), rendered)
        sys.stdout.write(rendered)
        return 0

    if args.subcommand == "contract":
        repo = _resolve_repo(args.repo)
        try:
            allow = _parse_contract_csv(args.allow)
            deny = _parse_contract_csv(args.deny)
            contract, target = create_contract(
                repo,
                task_id=args.task_id,
                mode=args.mode,
                base_sha=args.base_sha,
                allow=allow,
                deny=deny,
                verify_cmds=args.verify,
                out_path=Path(args.out) if args.out else None,
            )
        except ContractError as exc:
            print(f"cosmos packet contract: {exc}", file=sys.stderr)
            return 2
        if args.json:
            sys.stdout.write(json.dumps(contract, indent=2) + "\n")
        else:
            print(f"Wrote {contract['mode']} contract for {contract['task_id']} at {target} (base {contract['base_sha'][:12]})")
        return 0

    if args.subcommand == "verify":
        repo = _resolve_repo(args.repo)
        try:
            report = verify_contract(repo, Path(args.contract))
        except ContractError as exc:
            print(f"cosmos packet verify: invalid contract: {exc}", file=sys.stderr)
            return 2
        rendered = (json.dumps(report, indent=2) + "\n") if args.json else render_verify_markdown(report)
        if args.out:
            _write_text_atomic(Path(args.out), rendered)
        sys.stdout.write(rendered)
        return 0 if report["verdict"] == "PASS" else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
