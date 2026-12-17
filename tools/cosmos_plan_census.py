#!/usr/bin/env python3
"""LC1.2 — plan / tracker / investigation / audit / decision census.

Indexes historical planning documents and their **stated** claims, then derives
an **observed** classification per document. Stated status (a document *claiming*
ACTIVE / DONE / CURRENT) is kept strictly separate from observed truth.

Truth planes inspected (never collapsed): canonical main, divergent/unmerged
branch-unique content, linked worktrees, local-only commits, staged/unstaged/
untracked planning documents, open PRs, and the serving-copy planning state
where materially distinct. Identity dedups across planes by path + content hash
while preserving every provenance location.

Observed classifications (required by the contract):
ACTIVE_AUTHORITY, HISTORICAL, SUPERSEDED, COMPLETED/CLOSED, DRAFT, ORPHANED,
CONTRADICTORY, UNMERGED, UNCOMMITTED, UNKNOWN/INSUFFICIENT_EVIDENCE.

Reuses existing machinery (no second obligation registry / authority DB): the
designated authority is derived from ``governance/policy/scope-freeze.json``
``programme_plans`` corroborated by an **ATTESTED** decision record, and
obligation representation is checked against the existing obligation sources.

Read-only: no mutation, merge, delete, clean, stash or reconciliation of any
source plane.

CLI::

    python tools/cosmos_plan_census.py --root . [--json] [--output <path>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from tools import cosmos_proc as subprocess
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import cosmos_obligations as obl

SCHEMA = "cosmos.plan-census/1"
UNAVAILABLE = "UNAVAILABLE"

# ---- document kind detection (path-based, explicit) ------------------------
def planning_kind(path: str) -> str | None:
    p = path.replace("\\", "/")
    name = Path(p).name.upper()
    if p.startswith("governance/decisions/") and p.endswith(".md"):
        return "decision"
    if p.startswith("docs/investigations/") and p.endswith(".md"):
        return "investigation"
    if p.startswith("docs/audits/") and p.endswith(".md"):
        return "audit"
    if p.startswith("docs/plans/") and p.endswith(".md"):
        return "tracker" if "TRACKER" in name else "plan"
    if p.startswith("docs/operations/") and p.endswith(".md") and "PLAN" in name:
        return "plan"
    return None


def _norm(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def _sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


# ---- stated-claim extraction ----------------------------------------------
STATUS_RE = re.compile(r"^\s*\**Status:?\**:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
SUPERSEDES_RE = re.compile(r"\bsupersedes\s+([A-Za-z0-9._/-]+)", re.IGNORECASE)
SUPERSEDED_BY_RE = re.compile(r"\bsuperseded\s+by\s*:?\s*([A-Za-z0-9._/-]+)", re.IGNORECASE)
WORK_UNIT_RE = re.compile(r"\bLC\d+\.\d+\b")
OBLIGATION_RE = re.compile(r"\bOBL-[A-Z0-9]+-[A-Za-z0-9._-]+")
PLAN_REF_RE = re.compile(r"(docs/(?:plans|operations)/[A-Za-z0-9._-]+\.md)")


def extract_stated_status(text: str) -> str | None:
    m = STATUS_RE.search(text or "")
    if not m:
        return None
    raw = m.group(1).strip().strip("*").strip()
    # Keep only the leading status tokens (before long prose after an em dash).
    head = re.split(r"\s+[—-]{1,2}\s+", raw, maxsplit=1)[0]
    head = re.split(r"\s{2,}", head)[0]
    return head.strip() or None


def _status_tokens(status: str | None) -> set[str]:
    if not status:
        return set()
    up = status.upper()
    tokens = set(re.findall(r"[A-Z]{4,}", up))
    return tokens


# ---- authority derivation (governed, attested) ----------------------------
def derive_active_authority(root: Path) -> dict[str, Any]:
    """Designated current authority from governed state + an ATTESTED decision.

    Returns {designated, evidence, established}. Never hand-maintained: the plan
    set comes from scope-freeze.json and authority requires an attested decision
    referencing that plan. A decision record without valid attestation does NOT
    establish governing authority.
    """
    evidence: list[str] = []
    policy_path = root / "governance" / "policy" / "scope-freeze.json"
    plans: list[str] = []
    if policy_path.is_file():
        try:
            policy = json.loads(policy_path.read_text(encoding="utf-8"))
            plans = [str(p) for p in policy.get("programme_plans", [])]
            if plans:
                evidence.append(f"governance/policy/scope-freeze.json programme_plans -> {plans[0]}")
        except (OSError, json.JSONDecodeError):
            pass
    if not plans:
        return {"designated": None, "established": False, "evidence": evidence}
    target = plans[0]
    decisions_dir = root / "governance" / "decisions"
    attested = False
    if decisions_dir.is_dir():
        for dec in sorted(decisions_dir.glob("*.md")):
            try:
                text = dec.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            status = extract_stated_status(text) or ""
            if "ATTESTED" in status.upper() and target.replace("\\", "/") in text.replace("\\", "/"):
                attested = True
                evidence.append(f"ATTESTED decision {dec.as_posix()} references {target}")
                break
    return {"designated": target if attested else None, "established": attested, "evidence": evidence}


# ---- truth-plane collectors -----------------------------------------------
def _git(root: Path, *args: str, timeout: int = 45) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def _read_blob(root: Path, ref: str, path: str) -> bytes | None:
    proc = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{path}"],
                          capture_output=True, timeout=45)
    if proc.returncode != 0:
        return None
    return proc.stdout


def _add_provenance(acc: dict[str, dict[str, Any]], path: str, *, plane: str,
                    content: bytes | None, unmerged: bool, uncommitted: bool,
                    location: str, content_ref: str | None) -> None:
    key = _norm(path)
    entry = acc.setdefault(key, {"identity": key, "kind": planning_kind(key), "provenance": []})
    entry["provenance"].append({
        "truth_plane": plane,
        "location": location,
        "content_ref": content_ref,  # git ref to re-read content from, or None for working tree
        "content_hash": _sha(content) if content is not None else None,
        "readable": content is not None,
        "unmerged": unmerged,
        "uncommitted": uncommitted,
    })


def _plane_canonical_main(root: Path, acc: dict[str, dict[str, Any]]) -> None:
    proc = _git(root, "ls-tree", "-r", "--name-only", "origin/main")
    if proc is None or proc.returncode != 0:
        return
    for path in proc.stdout.splitlines():
        if planning_kind(path):
            _add_provenance(acc, path, plane="canonical_main", content=_read_blob(root, "origin/main", path),
                            unmerged=False, uncommitted=False, location="origin/main", content_ref="origin/main")


def _plane_branches(root: Path, acc: dict[str, dict[str, Any]]) -> list[str]:
    """Branch-unique planning content (local + remote, excluding main)."""
    branches: list[str] = []
    for args in (["for-each-ref", "refs/heads", "--format=%(refname:short)"],
                 ["for-each-ref", "refs/remotes/origin", "--format=%(refname:short)"]):
        proc = _git(root, *args)
        if proc is None or proc.returncode != 0:
            continue
        branches.extend(b.strip() for b in proc.stdout.splitlines() if b.strip())
    seen: list[str] = []
    for branch in sorted(set(branches)):
        if branch in ("main", "origin/main") or branch.endswith("/main"):
            continue
        if branch in seen:
            continue
        seen.append(branch)
        # `origin/main...<branch>` must be a single argv entry (git rejects a
        # range split across arguments with a usage error / rc 129).
        diff = _git(root, "diff", "--name-only", f"origin/main...{branch}")
        if diff is None or diff.returncode != 0:
            continue
        for path in diff.stdout.splitlines():
            path = path.strip()
            if planning_kind(path):
                _add_provenance(acc, path, plane="branch", content=_read_blob(root, branch, path),
                                unmerged=True, uncommitted=False, location=branch, content_ref=branch)
    return sorted(set(seen))


def _plane_worktrees(root: Path, acc: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    proc = _git(root, "worktree", "list", "--porcelain")
    if proc is None or proc.returncode != 0:
        return out
    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] = {}
    for line in proc.stdout.splitlines():
        if not line.strip():
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            if cur:
                entries.append(cur)
            cur = {"path": value.strip()}
        elif key == "HEAD":
            cur["head"] = value.strip()
        elif key == "branch":
            cur["branch"] = value.strip().removeprefix("refs/heads/")
    if cur:
        entries.append(cur)
    main_path = str(root).replace("\\", "/").rstrip("/")
    for entry in entries:
        wt_path = entry.get("path", "")
        if wt_path.replace("\\", "/").rstrip("/") == main_path:
            continue  # main checkout is its own plane
        out.append({"path": wt_path, "head": entry.get("head"), "branch": entry.get("branch")})
        status = _git(wt_path, "status", "--porcelain")
        if status is None or status.returncode != 0:
            continue
        for line in status.stdout.splitlines():
            code = line[:2]
            path = line[3:].strip().strip('"')
            if not path or not planning_kind(path):
                continue
            full = path if not path.startswith("/") else path
            try:
                content = (Path(wt_path) / path).read_bytes()
            except OSError:
                content = None
            _add_provenance(acc, full, plane="linked_worktree", content=content,
                            unmerged=False, uncommitted=True, location=wt_path, content_ref=None)
    return out


def _plane_local_only(root: Path, acc: dict[str, dict[str, Any]]) -> list[str]:
    proc = _git(root, "rev-list", "--branches", "--not", "--remotes=origin")
    if proc is None or proc.returncode != 0:
        return []
    commits = [c.strip() for c in proc.stdout.splitlines() if c.strip()]
    for commit in commits:
        show = _git(root, "show", "--name-only", "--format=", commit)
        if show is None or show.returncode != 0:
            continue
        for path in show.stdout.splitlines():
            path = path.strip()
            if planning_kind(path):
                _add_provenance(acc, path, plane="local_only_commit", content=_read_blob(root, commit, path),
                                unmerged=True, uncommitted=False, location=f"local-commit:{commit[:12]}", content_ref=commit)
    return commits


def _plane_uncommitted(root: Path, acc: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    proc = _git(root, "status", "--porcelain", "-uall")
    if proc is None or proc.returncode != 0:
        return []
    rows: list[dict[str, str]] = []
    for line in proc.stdout.splitlines():
        code = line[:2]
        path = line[3:].strip().strip('"')
        if not path or not planning_kind(path):
            continue
        rows.append({"code": code, "path": path})
        plane = "uncommitted_untracked" if code.strip() == "??" else "uncommitted_tracked"
        try:
            content = (root / path).read_bytes()
        except OSError:
            content = None
        _add_provenance(acc, path, plane=plane, content=content,
                        unmerged=False, uncommitted=True, location="working-tree", content_ref=None)
    return rows


def _default_pr_lister() -> tuple[list[dict[str, Any]] | None, dict[str, str] | None]:
    """Forge truth via gh. Returns (prs, None) or (None, UNAVAILABLE status)."""
    try:
        proc = subprocess.run(
            ["gh", "pr", "list", "--state", "open", "--limit", "100",
             "--json", "number,title,isDraft,headRefOid,headRefName,baseRefName,files"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, {"status": UNAVAILABLE, "reason": f"gh unavailable: {exc}"}
    if proc.returncode != 0:
        return None, {"status": UNAVAILABLE, "reason": f"gh pr list failed: {(proc.stderr or proc.stdout or '').strip()[:200]}"}
    try:
        return json.loads(proc.stdout or "[]"), None
    except json.JSONDecodeError as exc:
        return None, {"status": UNAVAILABLE, "reason": f"gh pr list returned unparseable JSON: {exc}"}


def _plane_open_prs(root: Path, acc: dict[str, dict[str, Any]],
                    pr_lister) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    """Returns (open_prs, unavailable_status_or_None).

    An absent forge/network reports UNAVAILABLE with a reason — never an empty
    list that could be misread as "no open PRs".
    """
    prs, status = pr_lister()
    if status is not None:
        return [], status
    out: list[dict[str, Any]] = []
    for pr in prs or []:
        head = pr.get("headRefOid")
        planning_files = [f["path"] for f in pr.get("files", []) if planning_kind(f.get("path", ""))]
        for path in planning_files:
            content = _read_blob(root, head, path) if head else None
            _add_provenance(acc, path, plane="open_pr", content=content,
                            unmerged=True, uncommitted=False, location=f"PR#{pr.get('number')}", content_ref=head)
        out.append({"number": pr.get("number"), "title": pr.get("title"), "isDraft": pr.get("isDraft"),
                    "head_sha": head, "head_ref": pr.get("headRefName"), "base_ref": pr.get("baseRefName"),
                    "planning_files": planning_files})
    return out, None


def _plane_serving(root: Path, acc: dict[str, dict[str, Any]]) -> dict[str, Any]:
    from tools import cosmos_serving
    state = {}
    try:
        state = cosmos_serving.load_state()
    except Exception:  # noqa: BLE001
        state = {}
    if not state or not state.get("commit"):
        return {"status": UNAVAILABLE, "reason": "no serving state"}
    head = str(state.get("commit"))
    distinct: list[str] = []
    proc = _git(root, "ls-tree", "-r", "--name-only", head)
    if proc is None or proc.returncode != 0:
        return {"status": UNAVAILABLE, "reason": "serving commit not resolvable in this clone", "head": head}
    for path in proc.stdout.splitlines():
        if not planning_kind(path):
            continue
        serving_blob = _read_blob(root, head, path)
        main_blob = _read_blob(root, "origin/main", path)
        if serving_blob is None:
            continue
        if main_blob is None or _sha(serving_blob) != _sha(main_blob):
            distinct.append(path)
            _add_provenance(acc, path, plane="serving_copy", content=serving_blob,
                            unmerged=True, uncommitted=False, location=f"serving:{head[:12]}", content_ref=head)
    return {"head": head, "materially_distinct": sorted(distinct),
            "source": "tools.cosmos_serving.load_state + git show <serving commit>:<path>"}


# ---- classification --------------------------------------------------------
AUTHORITY_STATUS_TOKENS = {"GOVERNING", "CURRENT"}
COMPLETED_TOKENS = {"COMPLETE", "COMPLETED", "CLOSED", "CLOSE", "DONE", "FINISHED"}
DRAFT_TOKENS = {"DRAFT", "PROPOSED", "PROPOSAL", "WIP"}
SCHEDULED_TOKENS = {"SCHEDULED", "DEFERRED"}
HISTORICAL_TOKENS = {"HISTORICAL", "SUPERSEDED", "ARCHIVED", "RETIRED", "LEGACY"}
IMPL_AUTHORITY_RE = re.compile(r"^\s*\**Implementation authority:?\**:\s*(.+)$", re.IGNORECASE | re.MULTILINE)


def _classify(doc: dict[str, Any], authority: dict[str, Any]) -> tuple[str, list[str]]:
    flags: list[str] = []
    status = doc.get("stated_status")
    tokens = _status_tokens(status)
    designated = authority.get("designated")

    unmerged = any(p["unmerged"] for p in doc["provenance"])
    uncommitted = any(p["uncommitted"] for p in doc["provenance"])
    on_main = any(p["truth_plane"] == "canonical_main" for p in doc["provenance"])

    if doc.get("identity") == designated and designated:
        flags.append("ACTIVE_AUTHORITY")
    if doc.get("superseded_by"):
        flags.append("SUPERSEDED")
    claims_authority = bool(tokens & AUTHORITY_STATUS_TOKENS) and doc.get("kind") in ("plan", "tracker")
    if claims_authority and doc.get("identity") != designated:
        flags.append("CONTRADICTORY")
    if tokens & COMPLETED_TOKENS:
        flags.append("COMPLETED_CLOSED")
    if tokens & DRAFT_TOKENS or (tokens & SCHEDULED_TOKENS and doc.get("kind") in ("investigation", "plan")):
        # Scheduled / deferred / proposed work is planned but not executed: in the
        # required taxonomy that is DRAFT (never promoted to ACTIVE, never to
        # COMPLETED, and never treated as an architectural decision).
        flags.append("DRAFT")
    if doc.get("orphaned"):
        flags.append("ORPHANED")
    if unmerged and not on_main:
        flags.append("UNMERGED")
    if uncommitted:
        flags.append("UNCOMMITTED")
    if not flags and tokens & HISTORICAL_TOKENS:
        flags.append("HISTORICAL")
    if not flags:
        # Pre-authority predecessor or insufficient evidence -> HISTORICAL if an
        # authority is established and this doc is older/superseded-in-place,
        # otherwise UNKNOWN (never guessed).
        flags.append("HISTORICAL" if (authority.get("established") and not claims_authority) else "UNKNOWN")

    # Priority for the single observed classification.
    priority = ["ACTIVE_AUTHORITY", "SUPERSEDED", "CONTRADICTORY", "UNMERGED", "UNCOMMITTED",
                "COMPLETED_CLOSED", "DRAFT", "ORPHANED", "HISTORICAL", "UNKNOWN"]
    for name in priority:
        if name in flags:
            return name, flags
    return "UNKNOWN", flags


# ---- collect / render ------------------------------------------------------
def collect(root: Path | str, *, pr_lister=None) -> dict[str, Any]:
    root = Path(root)
    acc: dict[str, dict[str, Any]] = {}
    authority = derive_active_authority(root)

    _plane_canonical_main(root, acc)
    branches = _plane_branches(root, acc)
    worktrees = _plane_worktrees(root, acc)
    local_only_commits = _plane_local_only(root, acc)
    uncommitted = _plane_uncommitted(root, acc)
    open_prs, open_prs_status = _plane_open_prs(root, acc, pr_lister or _default_pr_lister)
    serving = _plane_serving(root, acc)

    # Obligation-source representation (existing machinery, no second registry).
    try:
        source_paths = {str(s.get("path")).replace("\\", "/") for s in obl.load_sources(root)}
    except Exception:  # noqa: BLE001
        source_paths = set()
    try:
        _reg = obl.load_registry(root)
        known_ids = {o.obligation_id for o in _reg.values()}
        known_ids |= {str(o.local_id) for o in _reg.values() if o.local_id}
        # Governed alias canonical ids (e.g. LC4.7 -> OBL-PROGRAM-P2.4) are real
        # identities even though no obligation opens under the canonical id.
        for _s in obl.load_sources(root):
            known_ids |= {str(k) for k in (_s.get("aliases") or {})}
    except Exception:  # noqa: BLE001
        known_ids = set()

    documents: list[dict[str, Any]] = []
    for identity, doc in acc.items():
        # Stated claim from the best available content (canonical main preferred).
        content_by_plane = {p["truth_plane"]: p for p in doc["provenance"]}
        best = content_by_plane.get("canonical_main") or doc["provenance"][0]
        text = ""
        if best.get("readable"):
            blob: bytes | None = None
            if best.get("content_ref"):
                blob = _read_blob(root, best["content_ref"], identity)
            elif best["truth_plane"] in ("uncommitted_tracked", "uncommitted_untracked"):
                try:
                    blob = (root / identity).read_bytes()
                except OSError:
                    blob = None
            elif best["truth_plane"] == "linked_worktree":
                try:
                    blob = (Path(best["location"]) / identity).read_bytes()
                except OSError:
                    blob = None
            text = blob.decode("utf-8", "replace") if blob else ""
        status = extract_stated_status(text)
        sup_by = sorted({m for m in SUPERSEDED_BY_RE.findall(text)})
        sup_from = sorted({m for m in SUPERSEDES_RE.findall(text)})
        work_units = sorted(set(WORK_UNIT_RE.findall(text)) | set(OBLIGATION_RE.findall(text)))
        governing_refs = sorted(set(PLAN_REF_RE.findall(text)))
        impl_auth_match = IMPL_AUTHORITY_RE.search(text)
        impl_auth = impl_auth_match.group(1).strip().strip("*").strip() if impl_auth_match else None
        tokens = _status_tokens(status)
        if tokens & SCHEDULED_TOKENS:
            execution_state = "SCHEDULED_NOT_EXECUTED"
        elif tokens & COMPLETED_TOKENS:
            execution_state = "EXECUTED"
        else:
            execution_state = "UNKNOWN"
        # ORPHANED = a claim that points at nothing: a declared work-unit that
        # resolves to no obligation, or a governing parent absent from every
        # observed truth plane AND from the working tree (self-references and
        # non-planning sibling docs such as runbooks excluded). Never inferred
        # from age.
        governing_refs = [r for r in governing_refs if r != identity]
        dangling_work_units = [w for w in work_units if w not in known_ids]
        dangling_parents = [r for r in governing_refs if r not in acc and not (root / r).is_file()]
        orphaned = bool(dangling_work_units) or bool(dangling_parents)
        doc.update({
            "stated_status": status,
            "stated_current_task": None,
            "governing_refs": governing_refs,
            "supersedes": sup_from,
            "superseded_by": sup_by,
            "work_units": work_units,
            "implementation_authority": impl_auth,
            "execution_state": execution_state,
            "represented_by_obligation_sources": identity in source_paths,
            "canonical_main_present": any(p["truth_plane"] == "canonical_main" for p in doc["provenance"]),
            "orphaned": orphaned,
        })
        documents.append(doc)

    documents.sort(key=lambda d: d["identity"])

    # Propagate explicit supersession across documents BEFORE classification:
    # "X supersedes Y" (stated in X) => Y.superseded_by += X, so an explicit
    # supersession relationship overrides a stale ACTIVE wording on Y. Never
    # inferred merely from age.
    by_ident = {d["identity"]: d for d in documents}

    def _match_ref(ref: str) -> str | None:
        r = _norm(ref).rstrip(".,;:)]}")  # strip trailing prose punctuation
        if not r:
            return None
        if r in by_ident:
            return r
        for ident in by_ident:
            if ident.endswith("/" + r) or Path(ident).name == Path(r).name:
                return ident
        return None

    for doc in documents:
        for ref in doc.get("supersedes") or []:
            target = _match_ref(ref)
            if target and target != doc["identity"]:
                bucket = by_ident[target].setdefault("superseded_by", [])
                if doc["identity"] not in bucket:
                    bucket.append(doc["identity"])
                    bucket.sort()

    # Classify only after supersession + authority facts are complete.
    for doc in documents:
        classification, flags = _classify(doc, authority)
        doc["observed_classification"] = classification
        doc["observed_flags"] = flags
        doc["authority_relation"] = (
            "CURRENT_AUTHORITY" if doc.get("identity") == authority.get("designated") and authority.get("established")
            else "COMPETING_CLAIM" if "CONTRADICTORY" in flags
            else "HISTORICAL" if classification == "HISTORICAL" else "UNRELATED"
        )

    # Contradiction set: competing authority claims vs the designated authority.
    contradictory = sorted({d["identity"] for d in documents if "CONTRADICTORY" in d["observed_flags"]})
    counts: dict[str, int] = {}
    for d in documents:
        for flag in d["observed_flags"]:
            counts[flag] = counts.get(flag, 0) + 1

    census: dict[str, Any] = {
        "schema": SCHEMA,
        "authority": authority,
        "truth_planes": ["canonical_main", "branch", "linked_worktree", "local_only_commit",
                         "uncommitted_tracked", "uncommitted_untracked", "open_pr", "serving_copy"],
        "documents": documents,
        "counts": {
            "total_documents": len(documents),
            "unique_identities": len({d["identity"] for d in documents}),
            **counts,
        },
        "contradictions": contradictory,
        "open_prs": open_prs,
        "open_prs_status": open_prs_status,
        "branch_count": len(branches),
        "worktrees": worktrees,
        "local_only_commits": local_only_commits,
        "uncommitted_planning": uncommitted,
        "serving_copy": serving,
    }
    census["unobservable"] = _unobservable(census)
    return census


def _unobservable(census: dict[str, Any]) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for key in ("serving_copy", "open_prs_status"):
        val = census.get(key)
        if isinstance(val, dict) and val.get("status") == UNAVAILABLE:
            found.append({"item": key, "status": UNAVAILABLE, "reason": str(val.get("reason"))})
    for d in census.get("documents", []):
        for prov in d.get("provenance", []):
            if prov.get("readable") is False:
                found.append({"item": d["identity"], "status": UNAVAILABLE,
                              "reason": f"content unreadable at {prov['location']}"})
    return found


def render_summary(census: dict[str, Any]) -> str:
    c = census["counts"]
    a = census["authority"]
    return "\n".join([
        f"documents: {c.get('total_documents', 0)} ({c.get('unique_identities', 0)} unique identities)",
        f"active authority: {a.get('designated') or 'UNKNOWN'} (established={a.get('established')})",
        f"ACTIVE_AUTHORITY={c.get('ACTIVE_AUTHORITY', 0)} HISTORICAL={c.get('HISTORICAL', 0)} "
        f"SUPERSEDED={c.get('SUPERSEDED', 0)} COMPLETED_CLOSED={c.get('COMPLETED_CLOSED', 0)}",
        f"DRAFT={c.get('DRAFT', 0)} ORPHANED={c.get('ORPHANED', 0)} CONTRADICTORY={c.get('CONTRADICTORY', 0)} "
        f"UNMERGED={c.get('UNMERGED', 0)} UNCOMMITTED={c.get('UNCOMMITTED', 0)} UNKNOWN={c.get('UNKNOWN', 0)}",
        f"truth planes: {len(census.get('truth_planes', []))} | branches scanned: {census.get('branch_count', 0)} "
        f"| worktrees: {len(census.get('worktrees', []))} | local-only commits: {len(census.get('local_only_commits', []))}",
        "open PRs: " + (
            str(len(census.get('open_prs', [])))
            if not census.get("open_prs_status")
            else f"UNAVAILABLE ({census['open_prs_status'].get('reason', '')[:80]})"
        ) + f" | unobservable: {len(census.get('unobservable', []))}",
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos-plan-census", description="LC1.2 plan census (read-only)")
    parser.add_argument("--root", default=".")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    census = collect(Path(args.root).resolve())
    if args.output:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(census, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        sys.stdout.write(json.dumps(census, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(render_summary(census) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
