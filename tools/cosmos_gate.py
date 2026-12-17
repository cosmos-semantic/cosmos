"""Cosmos merge gate (owner milestone, 2026-10-11): every PR into main is checked by Cosmos, and merged when it passes.

The verdict is deterministic: it depends only on the REQUIRED checks (unit-test modules for the changed areas, the
deterministic demos, the repo-write guard), the holdout set and the real-project check. Advisory checks (anything
model-driven) are reported and never block.

Trust: the gate's own code, its workflows and anything under gate/ are never run from a PR. A PR that touches them is
refused with "needs owner approval" before any check runs. Forks and PRs not opened by the owner's account are refused.

The forge is an adapter. ``LocalForge`` (a bare git repository plus a PR record file) backs the demo; ``GitHubForge``
uses the owner's ``gh`` login and is what the installed service uses.

Commands:
  python -m tools.cosmos_gate once --forge local --origin <bare> --records <json> [--force] [--budget-seconds N]
  python -m tools.cosmos_gate protect --print | --apply        (branch protection for main; --apply is never run here)
  python -m tools.cosmos_gate holdout add --file <case.json>   (reviewer-owned set, outside the repository)
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import locale
import os
import re
import shutil
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
import tempfile
import threading
import time

from tools import cosmos_gate_backlog as backlog
from tools import cosmos_gate_governance as governance
from tools import cosmos_gate_profile as profile_rules
from tools import cosmos_gate_carry as carry
from tools import cosmos_gate_protect as protect
from tools import cosmos_gate_union as union
from tools import cosmos_gate_categories as categories
from tools import cosmos_gate_closure as closure
from tools import cosmos_gate_scope as scope
from tools import cosmos_gate_replacements as replacements
from tools import cosmos_gate_override as red
from tools import cosmos_gate_fast as fast
from tools import cosmos_gate_load as load
from tools import cosmos_events as events
from tools import cosmos_vault as vault  # F-009: where the approvals, holdout and override ledger live, and whether an agent can reach them
from tools import cosmos_home_guard as home_guard  # X-003: the home-write guard beside the repo-write guard

# the restricted-execution protocol this build wires: every candidate path (check steps, the holdout, the real projects)
# dispatches through the installation's restricted worker whenever the host requires the protocol, and fails closed when
# the installation is incomplete. The protected service host refuses to start without this marker and its wiring.
CANDIDATE_EXECUTION_PROTOCOL = vault.CANDIDATE_EXECUTION_PROTOCOL
from pathlib import Path
from typing import Any, Callable, Optional

SCHEMA_RESULT = "cosmos.gate-result/1"
SUCCESS = "success"
FAILURE = "failure"
CONTEXT = "cosmos/gate"
DRAFT_CONTEXT = "cosmos/governance-draft"  # wave 2A (F-020): the fast governance status a draft PR gets on every push
DEFAULT_BUDGET_S = 45 * 60
TRUST_PREFIXES = ("tools/cosmos_gate", "tools/cosmos_gate_holdout", "tools/cosmos_vault", "tools/cosmos_home_guard.py",
                  ".github/", "gate/",
                  "AGENTS.md", "docs/PRINCIPLES.md", "docs/enforcement.json",  # wave 2A (F-018): the rule files
                  "docs/decision-priorities.json", "tools/cosmos_decision_rank.py", "tools/cosmos_check_proposal.py",
                  "docs/handover-replacements.json")  # F-019: what Cosmos recommends by
LESSON_BRANCH = "cosmos/lessons"
LESSON_TITLE = "Lessons from the merge gate (cosmos/lessons)"
MEMORY_FILE = "cosmos-memory.jsonl"
GATE_LABEL = "cosmos-gate"  # the label the gate puts on the PRs it opens itself (lessons, bookkeeping); no PR needs it any more
IGNORE_LABEL = "gate-ignore"  # X-023: the gate judges every open PR into main unless it carries this label
MAIN = "main"
# Always required by a strict (real-repository) profile: the no-model M2/M3/M4 demos, on every PR.
MANDATORY_DEMOS = ["demo:m2_attach", "demo:m3_bind", "demo:m4_remember"]
GUARD_IGNORED = ("__pycache__", "build/", ".pytest_cache", ".cosmos/", ".egg-info")
GIT_ENV = {"GIT_AUTHOR_NAME": "cosmos-gate", "GIT_AUTHOR_EMAIL": "gate@cosmos.invalid",
           "GIT_COMMITTER_NAME": "cosmos-gate", "GIT_COMMITTER_EMAIL": "gate@cosmos.invalid"}


def gate_home() -> Path:
    raw = os.environ.get("COSMOS_GATE_HOME")
    return Path(raw) if raw else Path.home() / ".cosmos" / "gate"


def rules_home() -> Path:
    """Where the owner's approvals, the holdout and the override ledger live (F-009): the vault when one is installed, else
    the gate home. Everything the gate trusts to judge with is read from here; everything else (state, evidence, cache) stays
    in the gate home, where the service can write."""
    return vault.rules_home(gate_home())


def is_trust_path(path: str) -> bool:
    p = path.replace("\\", "/")
    return any(p.startswith(prefix) for prefix in TRUST_PREFIXES)


def clean_git_stderr(stderr: str) -> str:
    """git's own message, without the credential-helper noise that a machine's git prints first (X-013): the real reason
    (for example "! [rejected] ... (non-fast-forward)") is kept, and it is kept at the END so it survives truncation."""
    lines = [line for line in (stderr or "").splitlines()
             if line.strip() and "credential-manager" not in line and "is not a git command" not in line]
    return "\n".join(lines).strip()


def _git(args: list[str], cwd: Optional[Path] = None, timeout: int = 300, check: bool = True) -> str:
    env = {**os.environ, **GIT_ENV}
    done = subprocess.run(["git", *args], cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                          timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    if check and done.returncode != 0:
        reason = clean_git_stderr(done.stderr)[-300:] or "git printed no message"
        raise RuntimeError(f"git {' '.join(args[:3])} failed (exit {done.returncode}): {reason}")
    return done.stdout.strip()


def pr_fetch_refspec(number: int) -> str:
    """The refspec that fetches a PR's head into the gate's cache. The leading '+' forces the ref: after a force-push or a
    rebase the head is not a fast-forward of the cached ref, and an unforced fetch is rejected for ever (X-013)."""
    return f"+pull/{number}/head:refs/gate/pr-{number}"


def pr_fetch_args(number: int, remote: str = "origin") -> list[str]:
    """The git arguments that fetch a PR's head. No -q: a quiet fetch also hides the one line that says why a ref update was
    rejected, which is the only thing the owner needs to read when a fetch fails (X-013)."""
    return ["fetch", remote, pr_fetch_refspec(number)]


# --- forges ---------------------------------------------------------------------------------------------------------

def _minimal_git_core_config() -> str:
    return (
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = false\n\tbare = false\n"
        "\tlogallrefupdates = true\n\tsymlinks = false\n\tignorecase = true\n"
        if os.name == "nt" else
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n\tlogallrefupdates = true\n"
    )


class LocalForge:
    """A bare repository as ``origin`` and a JSON file of PR records: the fake PR source the demo uses."""

    _CHANGED_CACHE_MAX = 256

    def __init__(self, origin: Path, records: Path):
        self.origin = Path(origin)
        self.records = Path(records)
        self._changed_cache: dict[tuple[str, str], list[str]] = {}
        self._changed_lock = threading.Lock()

    def _data(self) -> dict[str, Any]:
        if not self.records.is_file():
            return {"owner": "", "prs": [], "statuses": {}, "comments": [], "merged": []}
        return json.loads(self.records.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, Any]) -> None:
        self.records.parent.mkdir(parents=True, exist_ok=True)
        self.records.write_text(json.dumps(data, indent=1), encoding="utf-8")

    def repo(self) -> str:
        return str(self.origin)

    def owner(self) -> str:
        return self._data()["owner"]

    def open_prs(self) -> list[dict[str, Any]]:
        return [pr for pr in self._data()["prs"] if pr.get("state", "open") == "open"]

    def get_pr(self, number: int) -> Optional[dict[str, Any]]:
        return next((p for p in self._data().get("prs", []) if p.get("number") == number), None)

    @staticmethod
    def _read_refs_map(git_dir: Path, prefix: str) -> dict[str, str]:
        refs: dict[str, str] = {}
        packed = git_dir / "packed-refs"
        if packed.is_file():
            try:
                for line in packed.read_text(encoding="utf-8").splitlines():
                    if not line or line.startswith(("#", "^")):
                        continue
                    parts = line.split(" ", 1)
                    if len(parts) == 2 and parts[1].startswith(prefix):
                        sha = parts[0].strip()
                        if re.fullmatch(r"[0-9a-f]{40,64}", sha):
                            refs[parts[1][len(prefix):]] = sha
            except OSError:
                return {}
        loose_dir = git_dir / prefix.rstrip("/")
        if loose_dir.is_dir():
            for root, _dirs, files in os.walk(loose_dir):
                for name in files:
                    p = Path(root) / name
                    try:
                        sha = p.read_text(encoding="utf-8").strip()
                    except OSError:
                        return {}
                    if re.fullmatch(r"[0-9a-f]{40,64}", sha):
                        refs[p.relative_to(loose_dir).as_posix()] = sha
        return refs

    def _loose_ref(self, ref: str) -> Optional[str]:
        target = self.origin / ref
        if target.is_file():
            try:
                sha = target.read_text(encoding="utf-8").strip()
                if re.fullmatch(r"[0-9a-f]{40,64}", sha):
                    return sha
            except OSError:
                return None
        packed = self.origin / "packed-refs"
        if packed.is_file():
            try:
                for line in packed.read_text(encoding="utf-8").splitlines():
                    if not line or line.startswith(("#", "^")):
                        continue
                    parts = line.split(" ", 1)
                    if len(parts) == 2 and parts[1].strip() == ref:
                        sha = parts[0].strip()
                        if re.fullmatch(r"[0-9a-f]{40,64}", sha):
                            return sha
            except OSError:
                return None
        return None

    def head_sha(self, pr: dict[str, Any]) -> str:
        ref = f"refs/heads/{pr['head_ref']}"
        return self._loose_ref(ref) or _git(["--git-dir", str(self.origin), "rev-parse", ref])

    def base_sha(self) -> str:
        ref = f"refs/heads/{MAIN}"
        return self._loose_ref(ref) or _git(["--git-dir", str(self.origin), "rev-parse", ref])

    def changed_files(self, pr: dict[str, Any]) -> list[str]:
        # three dots: what the PR changes, not what main changed since it branched
        base_sha = self.base_sha()
        head_sha = self.head_sha(pr)
        if base_sha == head_sha:
            return []
        key = (base_sha, head_sha)
        with self._changed_lock:
            cached = fast._bounded_get(self._changed_cache, key)
        if cached is not fast._CACHE_MISSING:
            return list(cached)
        out = _git(["--git-dir", str(self.origin), "diff", "--name-only",
                    f"refs/heads/{MAIN}...refs/heads/{pr['head_ref']}"])
        files = [line for line in out.splitlines() if line]
        if re.fullmatch(r"[0-9a-f]{40,64}", base_sha) and re.fullmatch(r"[0-9a-f]{40,64}", head_sha):
            with self._changed_lock:
                fast._bounded_put(self._changed_cache, key, list(files), self._CHANGED_CACHE_MAX)
        return files

    def _init_shared_cache(self, cache: Path) -> bool:
        """Initialize a shared no-checkout cache repo directly in Python (avoids git clone + hook samples)."""
        if cache.exists():
            try:
                if any(cache.iterdir()):
                    return False
            except OSError:
                return False
        origin_objs = self.origin / "objects"
        head_file = self.origin / "HEAD"
        if (not origin_objs.is_dir() or not head_file.is_file()
                or (self.origin / "reftable").exists()
                or (origin_objs / "info" / "alternates").exists()):
            return False
        tags_dir = self.origin / "refs" / "tags"
        try:
            if tags_dir.is_dir() and any(tags_dir.iterdir()):
                return False
            packed = self.origin / "packed-refs"
            if packed.is_file() and any(" refs/tags/" in line for line in packed.read_text(encoding="utf-8").splitlines()):
                return False
            head_raw = head_file.read_text(encoding="utf-8").strip()
        except OSError:
            return False
        if not head_raw.startswith("ref: refs/heads/"):
            return False
        branch = head_raw[len("ref: refs/heads/"):].strip()
        if not branch:
            return False
        origin_heads = self._read_refs_map(self.origin, "refs/heads/")
        if not origin_heads:
            return False
        git_dir = cache / ".git"
        try:
            for sub in ("objects/info", "objects/pack", "refs/heads", "refs/tags", "refs/remotes/origin", "info"):
                (git_dir / sub).mkdir(parents=True, exist_ok=True)
            (git_dir / "objects" / "info" / "alternates").write_bytes(
                (str(origin_objs.resolve()) + "\n").encode("utf-8")
            )
            (git_dir / "HEAD").write_bytes(f"ref: refs/heads/{branch}\n".encode("utf-8"))
            if branch in origin_heads:
                head_ref_file = git_dir / "refs" / "heads" / branch
                head_ref_file.parent.mkdir(parents=True, exist_ok=True)
                head_ref_file.write_bytes((origin_heads[branch] + "\n").encode("utf-8"))
                (git_dir / "refs" / "remotes" / "origin" / "HEAD").write_bytes(
                    f"ref: refs/remotes/origin/{branch}\n".encode("utf-8")
                )
            origin_url = self.origin.resolve().as_posix()
            cfg = (
                f'{_minimal_git_core_config()}[remote "origin"]\n\turl = {origin_url}\n'
                f'\tfetch = +refs/heads/*:refs/remotes/origin/*\n'
                f'[branch "{branch}"]\n\tremote = origin\n\tmerge = refs/heads/{branch}\n'
            )
            (git_dir / "config").write_bytes(cfg.encode("utf-8"))
            if not self._sync_shared_remote_refs(cache):
                shutil.rmtree(git_dir, ignore_errors=True)
                return False
        except OSError:
            shutil.rmtree(git_dir, ignore_errors=True)
            return False
        return True

    def fetch(self, pr: dict[str, Any], cache: Path) -> str:
        """Fetch objects into the gate's cache; checks get their own detached worktree.

        No caller executes candidate code or reads candidate files in this cache,
        so its otherwise redundant initial checkout is unnecessary.
        """
        if not (cache / ".git").exists():
            if not self._init_shared_cache(cache):
                _git(["clone", "-q", "--shared", "--no-checkout", str(self.origin), str(cache)], timeout=600)
        elif not self._sync_shared_remote_refs(cache):
            _git(["fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*"], cwd=cache, timeout=600)
        return self.head_sha(pr)

    def _sync_shared_remote_refs(self, cache: Path) -> bool:
        if (self.origin / "reftable").exists() or (cache / ".git" / "reftable").exists():
            return False
        alt = cache / ".git" / "objects" / "info" / "alternates"
        try:
            if not alt.is_file() or Path(alt.read_text(encoding="utf-8").strip()).resolve() != (self.origin / "objects").resolve():
                return False
        except OSError:
            return False
        origin_heads = self._read_refs_map(self.origin, "refs/heads/")
        if not origin_heads:
            return False
        cached = self._read_refs_map(cache / ".git", "refs/remotes/origin/")
        refs_root = cache / ".git" / "refs" / "remotes" / "origin"
        try:
            for rel, sha in origin_heads.items():
                if cached.get(rel) == sha:
                    continue
                target = refs_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
                tmp.write_bytes((sha + "\n").encode("utf-8"))
                os.replace(tmp, target)
        except OSError:
            return False
        return True

    def _cache_has_all_loose_refs(self, cache: Path) -> bool:
        origin_heads = self._read_refs_map(self.origin, "refs/heads/")
        if not origin_heads:
            return False
        cached = self._read_refs_map(cache / ".git", "refs/remotes/origin/")
        return all(cached.get(rel) == sha for rel, sha in origin_heads.items())

    def set_status(self, sha: str, state: str, description: str, context: str = CONTEXT) -> None:
        data = self._data()
        data["statuses"].setdefault(sha, []).append({"context": context, "state": state,
                                                     "description": description[:140]})
        self._save(data)

    def comment(self, number: int, body: str) -> None:
        data = self._data()
        data["comments"].append({"pr": number, "body": body})
        self._save(data)

    def merge(self, pr: dict[str, Any], sha: str) -> str:
        """A merge commit of the PR's head into main, pushed to origin. Refuses if the head moved."""
        if self.head_sha(pr) != sha:
            raise RuntimeError("the PR head moved after the gate checked it; not merged")
        main_sha = self.base_sha()
        tree_out = _git(["--git-dir", str(self.origin), "merge-tree", "--write-tree", main_sha, sha], timeout=600)
        tree_sha = tree_out.splitlines()[0].strip()
        merge_sha = _git(["--git-dir", str(self.origin), "commit-tree", tree_sha, "-p", main_sha, "-p", sha,
                          "-m", f"Merge PR #{pr['number']}: {pr['title']} (gate-verified {sha[:7]})"],
                         timeout=300)
        _git(["--git-dir", str(self.origin), "update-ref", f"refs/heads/{MAIN}", merge_sha, main_sha],
             timeout=300)
        data = self._data()
        for record in data["prs"]:
            if record["number"] == pr["number"]:
                record["state"] = "merged"
        data["merged"].append({"pr": pr["number"], "sha": sha, "merge": merge_sha})
        self._save(data)
        return merge_sha

    def open_bookkeeping(self, item_ids: list[str], number: int, sha: str) -> str:
        ids = ", ".join(item_ids)
        branch = _bookkeeping_branch_at(str(self.origin), item_ids, number, sha)
        if branch is None:
            return f"{ids} already done"
        self.open_pr_for_branch(branch, f"gate bookkeeping: {ids} done",
                                "\n".join([f"Bookkeeping: {ids}",
                                            f"The gate closes {ids}: PR #{number} merged at {sha[:12]}.",
                                            "It changes only the status and done_by fields of those items."]))
        return f"bookkeeping PR opened for {ids} on {branch}"

    def open_pr_for_branch(self, branch: str, title: str, body: str) -> None:
        data = self._data()
        if any(p.get("head_ref") == branch and p.get("state", "open") == "open" for p in data["prs"]):
            return
        number = max([p["number"] for p in data["prs"]] + [0]) + 1
        data["prs"].append({"number": number, "title": title, "head_ref": branch, "head_repo": self.repo(),
                            "base_repo": self.repo(), "author": data["owner"], "labels": [GATE_LABEL],
                            "body": body, "state": "open"})
        self._save(data)

    def push_lesson(self, statement: str, about: list[str], evidence: str) -> str:
        """Record a lesson on the lessons branch (never main, never directly): remembered once per statement."""
        def change(m: Path, memory: Any) -> str:
            result = memory.remember(m, statement, kind="lesson", about=about,
                                     provenance={"harness": "cosmos-gate", "session": evidence})
            return "stored" if result.get("status") == "stored" else str(result.get("status"))
        return _memory_change_at(str(self.origin), self.ensure_lesson_pr, change,
                                 f"cosmos: lesson from the gate ({evidence})")

    def remote_url(self) -> str:
        return str(self.origin)

    def protection(self) -> Optional[dict[str, Any]]:
        """The demo's stand-in for main's protection (set in the records); None when the demo does not set one."""
        return self._data().get("protection")

    def ensure_lesson_pr(self) -> None:
        """One open PR from the lessons branch into main, labelled for the gate (it auto-merges when it changes only
        the memory file)."""
        data = self._data()
        if any(p.get("head_ref") == LESSON_BRANCH and p.get("state", "open") == "open" for p in data["prs"]):
            return
        number = max([p["number"] for p in data["prs"]] + [0]) + 1
        data["prs"].append({"number": number, "title": LESSON_TITLE, "head_ref": LESSON_BRANCH,
                            "head_repo": self.repo(), "base_repo": self.repo(), "author": data["owner"],
                            "labels": [GATE_LABEL], "state": "open"})
        self._save(data)


class GitHubForge:
    """The owner's repository through the ``gh`` login. Used by the installed service. Not exercised by the demo."""

    def __init__(self, repo: str):
        self._repo = repo

    def _gh(self, args: list[str], input_text: Optional[str] = None) -> str:
        # input= feeds stdin itself; passing stdin= as well is an error in subprocess.run
        done = subprocess.run(["gh", *args], capture_output=True, text=True, input=input_text, timeout=300)
        if done.returncode != 0:
            raise RuntimeError(f"gh {' '.join(args[:2])} failed: {done.stderr.strip()[:300]}")
        return done.stdout

    def repo(self) -> str:
        return self._repo

    def owner(self) -> str:
        return self._gh(["api", "user", "--jq", ".login"]).strip()

    def open_prs(self) -> list[dict[str, Any]]:
        raw = json.loads(self._gh(["api", f"repos/{self._repo}/pulls?state=open&per_page=50"]))
        return [{"number": p["number"], "title": p["title"], "head_ref": p["head"]["ref"], "head_sha": p["head"]["sha"],
                 "head_repo": (p["head"].get("repo") or {}).get("full_name", ""),
                 "base_repo": p["base"]["repo"]["full_name"], "author": p["user"]["login"], "state": "open",
                 "labels": [label["name"] for label in p.get("labels", [])], "body": p.get("body") or "",
                 "draft": bool(p.get("draft")), "base_ref": p["base"]["ref"]}
                for p in raw]

    def get_pr(self, number: int) -> Optional[dict[str, Any]]:
        try:
            p = json.loads(self._gh(["api", f"repos/{self._repo}/pulls/{number}"]))
        except RuntimeError:
            return None
        return {"number": p["number"], "title": p.get("title", ""), "state": p.get("state", ""),
                "merged": bool(p.get("merged_at") or p.get("merged")),
                "head_sha": (p.get("head") or {}).get("sha", ""),
                "body": p.get("body") or ""}

    def head_sha(self, pr: dict[str, Any]) -> str:
        return str(pr["head_sha"])

    def base_sha(self) -> str:
        return self._gh(["api", f"repos/{self._repo}/git/ref/heads/{MAIN}", "--jq", ".object.sha"]).strip()

    def changed_files(self, pr: dict[str, Any]) -> list[str]:
        return [line for line in self._gh(["api", f"repos/{self._repo}/pulls/{pr['number']}/files", "--paginate",
                                           "--jq", ".[].filename"]).splitlines() if line]

    def fetch(self, pr: dict[str, Any], cache: Path) -> str:
        if not (cache / ".git").exists():
            _git(["clone", "-q", "--no-checkout", f"https://github.com/{self._repo}.git", str(cache)], timeout=900)
        _git(pr_fetch_args(pr["number"]), cwd=cache, timeout=900)
        return _git(["rev-parse", f"refs/gate/pr-{pr['number']}"], cwd=cache)

    def set_status(self, sha: str, state: str, description: str, context: str = CONTEXT) -> None:
        self._gh(["api", "-X", "POST", f"repos/{self._repo}/statuses/{sha}", "-f", f"state={state}",
                  "-f", f"context={context}", "-f", f"description={description[:140]}"])

    def comment(self, number: int, body: str) -> None:
        self._gh(["api", "-X", "POST", f"repos/{self._repo}/issues/{number}/comments", "-F", "body=@-"],
                 input_text=body)

    def merge(self, pr: dict[str, Any], sha: str) -> str:
        out = json.loads(self._gh(["api", "-X", "PUT", f"repos/{self._repo}/pulls/{pr['number']}/merge",
                                   "-f", "merge_method=merge", "-f", f"sha={sha}"]))
        return str(out.get("sha", ""))

    def open_bookkeeping(self, item_ids: list[str], number: int, sha: str) -> str:
        ids = ", ".join(item_ids)
        branch = _bookkeeping_branch_at(f"https://github.com/{self._repo}.git", item_ids, number, sha)
        if branch is None:
            return f"{ids} already done"
        self.open_pr_for_branch(branch, f"gate bookkeeping: {ids} done",
                                "\n".join([f"Bookkeeping: {ids}",
                                            f"The gate closes {ids}: PR #{number} merged at {sha[:12]}.",
                                            "It changes only the status and done_by fields of those items."]))
        return f"bookkeeping PR opened for {ids} on {branch}"

    def open_pr_for_branch(self, branch: str, title: str, body: str) -> None:
        owner_part = self._repo.split("/")[0]
        if json.loads(self._gh(["api", f"repos/{self._repo}/pulls?state=open&head={owner_part}:{branch}"])):
            return
        pr = json.loads(self._gh(["api", "-X", "POST", f"repos/{self._repo}/pulls", "--input", "-"],
                                 input_text=json.dumps({"title": title, "head": branch, "base": MAIN, "body": body})))
        self._gh(["api", "-X", "POST", f"repos/{self._repo}/issues/{pr['number']}/labels", "--input", "-"],
                 input_text=json.dumps({"labels": [GATE_LABEL]}))

    def push_lesson(self, statement: str, about: list[str], evidence: str) -> str:
        def change(m: Path, memory: Any) -> str:
            result = memory.remember(m, statement, kind="lesson", about=about,
                                     provenance={"harness": "cosmos-gate", "session": evidence})
            return "stored" if result.get("status") == "stored" else str(result.get("status"))
        return _memory_change_at(f"https://github.com/{self._repo}.git", self.ensure_lesson_pr, change,
                                 f"cosmos: lesson from the gate ({evidence})")

    def remote_url(self) -> str:
        return f"https://github.com/{self._repo}.git"

    def protection(self) -> dict[str, Any]:
        """Main's branch protection as GitHub reports it (read every run by gate:protection)."""
        return json.loads(self._gh(["api", f"repos/{self._repo}/branches/{MAIN}/protection"]))

    def ensure_lesson_pr(self) -> None:
        owner_part = self._repo.split("/")[0]
        open_now = json.loads(self._gh(["api", f"repos/{self._repo}/pulls?state=open&head={owner_part}:{LESSON_BRANCH}"]))
        if open_now:
            return
        body = {"title": LESSON_TITLE, "head": LESSON_BRANCH, "base": MAIN,
                "body": "Opened by the merge gate. It merges automatically only when it changes cosmos-memory.jsonl alone."}
        pr = json.loads(self._gh(["api", "-X", "POST", f"repos/{self._repo}/pulls", "--input", "-"],
                                 input_text=json.dumps(body)))
        self._gh(["api", "-X", "POST", f"repos/{self._repo}/issues/{pr['number']}/labels", "--input", "-"],
                 input_text=json.dumps({"labels": [GATE_LABEL]}))


def forge_for(args: argparse.Namespace) -> Any:
    if args.forge == "local":
        return LocalForge(Path(args.origin), Path(args.records))
    return GitHubForge(args.repo)


# --- profile --------------------------------------------------------------------------------------------------------

def load_profile(path: Optional[Path]) -> dict[str, Any]:
    if path and path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"required": [], "advisory": [], "holdout": None, "real_projects": [], "budget_seconds": DEFAULT_BUDGET_S}


def executed_paths(step: dict[str, Any]) -> set[str]:
    """The repo-relative source paths a check executes, derived from its argv with cosmos_gate_backlog.proof_keys.

    ``runtime.tests.X`` maps to ``runtime/tests/X.py`` and ``scripts/demo/y.py`` is taken as written. Other argv paths
    (proof inputs, interpreter flags, absolute external paths) are not source the check executes and are ignored. This is
    what lets X-134 re-run a check when the test or demo that PROVES an item is edited: the proof cannot be changed
    without being executed. No when_changed entry is hand-edited.
    """
    paths: set[str] = set()
    for key in backlog.proof_keys(step.get("argv") or []):
        key = str(key).replace("\\", "/")
        if key.startswith("runtime.tests."):
            module = key[len("runtime.tests."):]
            if module:
                paths.add("runtime/tests/" + module.replace(".", "/") + ".py")
        elif key.startswith("scripts/"):
            ext = Path(key).suffix.lower()
            if ext in {".py", ".ps1", ".sh", ".cmd", ".js"}:
                paths.add(key)
    return paths


def select_steps(profile: dict[str, Any], changed: list[str]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    normalised = [str(item).replace("\\", "/") for item in changed]
    for kind, group in (("required", profile.get("required", [])), ("advisory", profile.get("advisory", []))):
        for step in group:
            triggers = step.get("when_changed")
            by_trigger = bool(triggers and any(c.startswith(t) for c in normalised for t in triggers))
            by_executed = any(path in normalised for path in executed_paths(step))
            if step.get("always") or by_trigger or by_executed:
                steps.append({**step, "kind": kind})
    return steps


CAPABILITY_HELP = ("what a user can do now that they could not before, or a user-visible failure removed")


def capability_refusals(pr: dict[str, Any]) -> list[str]:
    """The feature-first claim (G-05): Backlog, Now possible and Proof. See tools/cosmos_gate_backlog.py."""
    return backlog.claim_refusals(pr.get("body"))


def safety_refusals(forge: Any, pr: dict[str, Any], changed: list[str], approved: bool = False,
                    owned: bool = False) -> list[str]:
    reasons = []
    if pr.get("head_repo") and pr.get("head_repo") != pr.get("base_repo"):
        reasons.append(f"fork PRs are refused (head repo {pr['head_repo']} is not {pr['base_repo']})")
    if pr.get("author") != forge.owner():
        reasons.append("the PR was not opened by the owner's account")
    if not owned:  # the gate's own lessons and bookkeeping PRs (decided by their content) carry no feature claim
        reasons += capability_refusals(pr)
    trust = sorted({c for c in changed if is_trust_path(c)})
    if trust and not approved:
        reasons.append("needs owner approval: the PR touches the gate's trust files (" + ", ".join(trust) + ")")
    return reasons


# --- approvals (the reviewer's, per head SHA; kept outside the repository) --------------------------------------------

def approvals_file() -> Path:
    return rules_home() / vault.APPROVALS


def approved_sha_for(repo: str, number: int) -> Optional[str]:
    """The head SHA the owner approved for this PR, or None. Whether it still covers the head is decided by carry.py.
    An approval over a rule conflict counts only once its red alert is confirmed (tools/cosmos_gate_override.py)."""
    record = _approvals_load().get(f"{repo}#{number}")
    if record and not red.in_effect(rules_home(), record):
        return None
    return record.get("sha") if record else None


def approve(repo: str, number: int, sha: str, by: str, override: Optional[str] = None) -> dict[str, Any]:
    """The owner's approval of one PR head, recorded in the vault's approval transaction (F-009; R05): the same file
    the vault's decision reads, written under the same lock, atomically. A concurrent approval, a service acceptance
    and an unrelated record all survive this write, because the record is read under the lock and written with a
    replace beside the target instead of being overwritten from a stale read."""
    record = {"sha": sha, "by": by, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if override:
        record["override"] = override  # the red alert this approval waits for (wave 2A, F-018)
    with vault.locked_approvals(rules_home()) as data:
        data[f"{repo}#{number}"] = record
    return record


def is_lesson_pr(pr: dict[str, Any], changed: list[str]) -> bool:
    """The gate's own lessons PR: from the lessons branch and changing only the memory file."""
    return pr.get("head_ref") == LESSON_BRANCH and changed == [MEMORY_FILE]


def check_memory_file(worktree: Path) -> dict[str, Any]:
    """The only required check for a lessons PR: every line of the memory file is a JSON object with a kind."""
    started = time.time()
    problems: list[str] = []
    try:
        for number, line in enumerate((worktree / MEMORY_FILE).read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                row = json.loads(line)
                if not isinstance(row, dict) or "kind" not in row:
                    problems.append(f"line {number} has no kind")
    except (OSError, ValueError) as exc:
        problems.append(str(exc)[:120])
    return {"name": MEMORY_FILE + " is valid", "kind": "required", "status": "fail" if problems else "pass",
            "seconds": round(time.time() - started, 2), "tail": "; ".join(problems) or "every line is a memory row"}


# --- the gate profile: a trust root -------------------------------------------------------------------------------

def profile_hash(profile: dict[str, Any]) -> str:
    """The profile's identity: stored in every status and evidence comment, and what the owner approves."""
    return hashlib.sha256(json.dumps(profile, sort_keys=True).encode("utf-8")).hexdigest()


def profile_problems(profile: dict[str, Any]) -> list[str]:
    """Why a profile is too weak to merge on. A compile-only or empty required set is never enough."""
    problems = []
    required = profile.get("required", [])
    if not any(step.get("class") in ("test", "demo") for step in required):
        problems.append("the required set has no test or demo check (compile alone is not a gate)")
    if profile.get("strict"):
        always = {step.get("name") for step in required if step.get("always")}
        for demo in MANDATORY_DEMOS:
            if demo not in always:
                problems.append(f"{demo} is not always required")
        if not any(step.get("class") == "guard" for step in required):
            problems.append("the repo-write guard is missing")
        if profile.get("holdout") is None:
            problems.append("the holdout set is missing (a strict profile always requires it)")
    return problems


def _approvals_load() -> dict[str, Any]:
    return vault.read_approvals(rules_home())


def approve_profile(repo: str, sha256: str, by: str, content: Optional[dict[str, Any]] = None,
                    diff: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """The approval of one profile hash, with its content (the next comparison needs it). A changed profile has a new
    hash and is not approved until it is approved again: by the owner's terminal, or by the not-weaker rule below.

    The record is written through the vault's locked approval transaction, so the owner's terminal and the gate's
    readers see the same file with one writer at a time and a reader never sees half of it (F-009; R05).

    The record also carries the accepted generation it was approved against (R04): a weaker profile the owner approves
    is authority over THAT chain, so once the chain moves on (by a non-weakening acceptance of a stronger profile) the
    approval is spent and a weaker profile needs a new one. A timestamp cannot order two events inside one second, so
    the generation is what binds the approval, not the clock."""
    root = rules_home()
    try:
        chain = (vault.read_baseline(root) or {}).get("chain") or 0
    except vault.BaselineError:
        chain = 0
    record = {"sha256": sha256, "by": by, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "approved_chain": int(chain)}
    if diff is not None:
        record["diff"] = diff
    with vault.locked_approvals(root) as data:
        data[f"profile:{repo}"] = record
        if content is not None:
            data[f"profile_content:{repo}"] = content
    return record


def approved_profile_content(repo: str) -> Optional[dict[str, Any]]:
    """The content of the last approved profile, or None when no profile was ever approved here."""
    return _approvals_load().get(f"profile_content:{repo}")


def try_auto_approve(repo: str, profile: dict[str, Any]) -> tuple[bool, list[dict[str, str]], Optional[dict[str, Any]]]:
    """Accept a changed profile by itself only when it is provably not weaker than the accepted one, and record the
    acceptance in the accepted-profile baseline (F-009; H-06).

    Returns (accepted, reasons, baseline record). Two records with two owners: the per-SHA approvals in the vault are the
    owner's and are never rewritten here; the baseline is the trusted service's. It advances atomically on every
    non-weakening acceptance and only upwards, so the next profile is judged against B after A and B were accepted, not
    against the owner's older A, which is the monotonicity the old approvals-only baseline lost. A weakening names each
    change and a safer alternative; only the owner's terminal can approve it (an owner approval runs the profile, and the
    baseline does not move). The first profile needs the owner."""
    # the checked reader: a record the vault cannot read is an error (never silently empty authority)
    with vault.locked_approvals(rules_home(), write=False) as approvals:
        owner_record = approvals.get(f"profile:{repo}") or {}
    approved = bool(owner_record) and owner_record.get("sha256") == profile_hash(profile)
    try:
        # R04: the repository is part of the approval's identity, so an approval signed for another repository never
        # refreshes this one (the acceptance consults only THIS repository's record)
        decision = vault.acceptance(rules_home(), profile,
                                    approved_by=(owner_record.get("by") or None) if approved else None,
                                    approved_content=approvals.get(f"profile_content:{repo}"), repo=repo)
    except vault.BaselineError as exc:  # fail closed: an acceptance that cannot be recorded is not an acceptance
        return False, [{"reason": f"the accepted baseline cannot be used: {exc}",
                        "alternative": "repair it from an elevated prompt (`python -m tools.cosmos_vault status`), then let "
                                       "the gate judge the profile again"}], None
    if decision["accepted"]:
        return True, [], decision
    reasons = [{"reason": reason, "alternative": alternative}
               for reason, alternative in zip(decision.get("findings") or [], decision.get("alternatives") or [])]
    return False, reasons or [{"reason": decision.get("detail") or "the profile was not accepted",
                               "alternative": "the owner approves the first profile from a terminal with "
                                              "`cosmos gate approve-profile --by <name>`"}], None


def _live_profile_python(current: dict[str, Any]) -> str:
    """The interpreter the live profile's commands already name, so a refresh keeps the profile's hash (another interpreter
    changes it). A profile that names none: this process's, with a windowless pythonw mapped to its console twin."""
    for group in ("required", "advisory"):
        for step in current.get(group) or []:
            argv = step.get("argv") if isinstance(step, dict) else None
            first = str(argv[0]) if argv else ""
            if first and os.path.basename(first).lower().startswith("python") and Path(first).is_file():
                return first
    own = Path(sys.executable)
    console = own.with_name("python.exe")
    return str(console) if own.stem.lower() == "pythonw" and console.is_file() else str(own)


def _can_replace(path: Path) -> Optional[str]:
    """Why profile.json cannot be replaced right now, or None. The refresh asks before it moves the accepted baseline: an
    acceptance whose write then fails leaves the old profile on disk refused ("predates the accepted generation")."""
    if not os.access(path, os.W_OK):
        return f"{path} is read-only"
    first, second = (path.with_name(f"{path.name}.{os.getpid()}.probe-{tag}") for tag in ("a", "b"))
    try:
        first.write_text("a", encoding="utf-8")
        second.write_text("b", encoding="utf-8")
        os.replace(first, second)  # over an existing file: the operation the refresh will do
        return None
    except OSError as exc:
        return f"{path.parent} does not let the gate replace files ({exc})"
    finally:
        for probe in (first, second):
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass


def _override_in_force(repo: str, current: dict[str, Any]) -> bool:
    """The owner approved the profile on disk although it is weaker than the accepted baseline: it runs as an override until
    the owner approves another one, and a refresh must not take it away. An approval the chain has moved past is spent (the
    acceptance refuses it as a replay), so it is no override: that is the old profile left on disk by a write that failed."""
    with vault.locked_approvals(rules_home(), write=False) as approvals:
        owner_sha = (approvals.get(f"profile:{repo}") or {}).get("sha256")
    baseline = vault.read_baseline(rules_home())
    if not baseline or owner_sha != profile_hash(current) or baseline.get("accepted_sha256") == owner_sha:
        return False
    return vault.approval_generation(rules_home(), current, int(baseline["chain"]), repo=repo) == 0


def refresh_live_profile(repo: str, profile_path: Path, *, forge_kind: str, runtime_managed: bool,
                         told: Optional[set[str]] = None) -> dict[str, Any]:
    """X-131: the running gate follows the code it merged. profile.json is written from strict_profile() by install and by
    ensure_running, never by a service that stays up, so a merged change to the profile (F-015's declared inputs) never
    reached the gate that was judging. Each round the service compares main's profile with the live one and adopts it when the
    gate's own acceptance takes it (try_auto_approve: not weaker than the accepted baseline).

    It makes the checks profile_stage makes before it accepts anything (a valid profile) and it writes before it moves the
    baseline: an invalid profile, or an acceptance whose write fails, would otherwise refuse every PR. A weaker profile is
    left for the owner: the approved profile keeps judging and the owner is told once per profile (``told``). An owner's
    override in force is never replaced. Only the gate's default profile, on the real forge, run from the managed runtime
    with no vault (the service never writes a vault's rules), is refreshed. A failure here is returned and never stops the
    round, except a write that fails after the acceptance (``pending_write``): the caller waits, so no PR meets a half-moved
    baseline."""
    try:
        if not (runtime_managed and forge_kind == "github" and rules_home().resolve() == gate_home().resolve()
                and profile_path.resolve() == (rules_home() / "profile.json").resolve() and profile_path.is_file()):
            return {"status": "skipped"}
        from tools import cosmos_gate_service as service  # lazy: that module imports this one
        current = load_profile(profile_path)
        fresh = service.strict_profile(_live_profile_python(current))
        if fresh == current:
            return {"status": "same"}
        sha = profile_hash(fresh)

        def tell(notice: str) -> None:
            if told is None or sha not in told:
                if told is not None:
                    told.add(sha)
                events.record("needs_approval", detail=notice)

        problems = profile_problems(fresh)
        if problems:
            tell(f"gate profile {sha[:12]} from merged main is not valid ({'; '.join(problems)}): fix strict_profile() in a "
                 "pull request. The approved profile keeps judging.")
            return {"status": "invalid", "sha": sha, "problems": problems}
        if _override_in_force(repo, current):
            return {"status": "override_in_force", "sha": sha}
        reason = _can_replace(profile_path)
        if reason:
            return {"status": "error", "detail": f"profile.json cannot be replaced: {reason}"}
        accepted, reasons, record = try_auto_approve(repo, fresh)
        if not accepted:
            notice = "; ".join(f"{w['reason']} (safer: {w['alternative']})" for w in reasons)
            tell(f"gate profile {sha[:12]} from merged main is not adopted: {notice}. To approve it, the owner runs `cosmos "
                 "setup` (it puts main's profile on disk), then `cosmos gate approve-profile --by <name>`. The approved "
                 "profile keeps judging until then.")
            return {"status": "owner_needed", "sha": sha, "reasons": reasons}
        try:
            fast.write_json_atomic(profile_path, fresh)
        except OSError as exc:
            return {"status": "pending_write", "sha": sha, "detail": f"accepted, not yet written: {exc}"}
        changes = profile_rules.difference(current, fresh)
        events.record("profile_auto_approved",
                      detail=f"profile {sha[:12]} adopted from merged main by the running gate: not weaker than the accepted "
                             f"one (baseline chain {(record or {}).get('chain')}); added {', '.join(changes['added'][:4]) or 'none'}"
                             f"; changed {', '.join(changes['changed'][:6]) or 'none'}")
        return {"status": "adopted", "sha": sha}
    except Exception as exc:  # never stops a round: the approved profile keeps judging
        return {"status": "error", "detail": f"{type(exc).__name__}: {str(exc)[:200]}"}


def profile_refresh_note(refreshed: dict[str, Any]) -> list[dict[str, Any]]:
    """What `cosmos status` shows while main's profile waits for the owner or cannot be adopted: one skipped entry in the round
    status (it is not printed again every round: the serve log gets one line when the outcome changes)."""
    if refreshed.get("status") not in ("owner_needed", "invalid", "error"):
        return []
    why = (refreshed["reasons"][0]["reason"] if refreshed.get("reasons")
           else "; ".join(refreshed.get("problems") or []) or refreshed.get("detail") or "")
    return [{"pr": 0, "skipped": True, "error": f"profile refresh {refreshed['status']}: {str(why)[:160]}"}]


def profile_approved(repo: str, sha256: str) -> bool:
    record = _approvals_load().get(f"profile:{repo}")
    return bool(record) and record.get("sha256") == sha256


def _worktree_head_sha(worktree: Path) -> str:
    """Resolve worktree HEAD without spawning git when a standard loose ref or detached SHA is readable."""
    git_dir = worktree / ".git"
    head_file = git_dir / "HEAD"
    try:
        if git_dir.is_dir() and head_file.is_file():
            raw = head_file.read_text(encoding="utf-8").strip()
            if len(raw) == 40 and all(c in "0123456789abcdefABCDEF" for c in raw):
                return raw.lower()
            if raw.startswith("ref: "):
                ref = raw[5:].strip()
                ref_file = git_dir / ref
                if ref_file.is_file():
                    sha = ref_file.read_text(encoding="utf-8").strip()
                    if len(sha) == 40 and all(c in "0123456789abcdefABCDEF" for c in sha):
                        return sha.lower()
    except OSError:
        pass
    done = subprocess.run(["git", "-C", str(worktree), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=120)
    return done.stdout.strip() if done.returncode == 0 else "unknown"


def _fast_clean_worktree(worktree: Path) -> bool:
    """Return True iff every index entry matches on-disk regular-file stats (and blob hash if racily near index mtime)
    and no untracked files or symlinks exist. Any discrepancy returns False so write_guard falls back to git status."""
    import hashlib
    import os
    import stat
    from tools import cosmos_gate_fast as fast

    parsed = fast._read_git_index(worktree, with_stats=True)
    if parsed is None:
        return False
    idx_mtime_ns, entries = parsed
    racy_cutoff_ns = idx_mtime_ns - 30_000_000
    expected: dict[str, tuple[bytes, int, int, int]] = {}
    expected_dirs = {""}
    for path, sha_b, cns, mns, size in entries:
        expected[path] = (sha_b, cns, mns, size)
        slash = path.find("/")
        while slash != -1:
            expected_dirs.add(path[:slash])
            slash = path.find("/", slash + 1)
    seen = 0
    stack: list[tuple[str, str]] = [(str(worktree), "")]
    try:
        while stack:
            cur_dir, prefix = stack.pop()
            with os.scandir(cur_dir) as it:
                for entry in it:
                    name = entry.name
                    if not prefix and name == ".git":
                        continue
                    rel = prefix + name
                    st = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
                        return False
                    if stat.S_ISDIR(st.st_mode):
                        if rel not in expected_dirs:
                            if name in ("__pycache__", ".pytest_cache"):
                                continue
                            return False
                        stack.append((entry.path, rel + "/"))
                    elif stat.S_ISREG(st.st_mode):
                        info = expected.get(rel)
                        if info is None:
                            return False
                        sha_b, idx_cns, idx_mns, idx_sz = info
                        if st.st_size != idx_sz or st.st_mtime_ns != idx_mns:
                            return False
                        if st.st_ctime_ns != idx_cns or st.st_mtime_ns >= racy_cutoff_ns:
                            raw = Path(entry.path).read_bytes()
                            if hashlib.sha1(f"blob {len(raw)}\x00".encode("ascii") + raw).digest() != sha_b:
                                if b"\r\n" not in raw:
                                    return False
                                norm = raw.replace(b"\r\n", b"\n")
                                if hashlib.sha1(f"blob {len(norm)}\x00".encode("ascii") + norm).digest() != sha_b:
                                    return False
                        seen += 1
                    else:
                        return False
    except OSError:
        return False
    return seen == len(expected)


def write_guard(worktree: Path) -> dict[str, Any]:
    """The checks may not change tracked files or leave stray files in the tree (caches and builds are allowed)."""
    if _fast_clean_worktree(worktree):
        return {"name": "repo-write-guard", "kind": "required", "class": "guard", "status": "pass",
                "seconds": 0.0, "tail": "the checks left the tree as they found it"}
    done = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=str(worktree),
                          capture_output=True, text=True, timeout=300)
    dirty = [line for line in done.stdout.splitlines()
             if line.strip() and not any(part in line for part in GUARD_IGNORED)]
    return {"name": "repo-write-guard", "kind": "required", "class": "guard", "status": "fail" if dirty else "pass",
            "seconds": 0.0, "tail": ("the checks changed the tree: " + "; ".join(dirty[:5])) if dirty else
            "the checks left the tree as they found it"}


# --- running -------------------------------------------------------------------------------------------------------

def candidate_executor() -> tuple[Optional[Any], Optional[type], Optional[str]]:
    """(run_candidate, CandidateOutputLimit, None) from the installation's worker, or (None, None, why). The worker is
    resolved once for the process in tools.cosmos_vault.worker_module (COSMOS_VAULT_INSTALL, the protected bundle's tools/,
    or the rules home's install folder) and loaded by absolute path — a candidate's copy is never imported here."""
    found = vault.worker_module()
    if found["module"] is None:
        return None, None, found["why"]
    module = found["module"]
    return module.run_candidate, getattr(module, "CandidateOutputLimit", None), None


def candidate_command(argv: list[str], limits: dict[str, Any]) -> list[str]:
    """Resolve profile command aliases only against the installation's reviewed executables."""
    command = [str(part) for part in argv]
    if not command:
        raise ValueError("the check does not name an executable")
    if Path(command[0]).is_absolute():
        return command
    name = command[0].lower()
    if name in ("python", "python.exe", "python3"):
        command[0] = str(limits["holdout_python"])
    elif name == "powershell.exe":
        matches = [str(path) for path in limits["system_executables"]
                   if Path(path).name.lower() == "powershell.exe" and Path(path).is_absolute()]
        if len(matches) != 1:
            raise ValueError("the installation must declare exactly one reviewed PowerShell executable")
        command[0] = matches[0]
    else:
        raise ValueError(f"the installation does not declare the command alias {command[0]}")
    return command


def candidate_repository(cache: Path, sha: str, destination: Path) -> None:
    """Fetch only the candidate's history into independent objects, without a private-cache gitdir or remote."""
    destination.mkdir(parents=True, exist_ok=False)
    git_dir = destination / ".git"
    for sub in ("objects/info", "objects/pack", "refs/heads", "refs/tags", "info"):
        (git_dir / sub).mkdir(parents=True, exist_ok=True)
    (git_dir / "HEAD").write_bytes(b"ref: refs/heads/main\n")
    (git_dir / "config").write_bytes(_minimal_git_core_config().encode("utf-8"))
    _git(["fetch", "-q", "--no-tags", str(cache), sha], cwd=destination, timeout=600)
    _git(["checkout", "-q", "--detach", "FETCH_HEAD"], cwd=destination, timeout=600)
    # FETCH_HEAD includes the source cache pathname. It is not needed after checkout.
    (destination / ".git" / "FETCH_HEAD").unlink(missing_ok=True)


def runtime_command(root: Path, arguments: list[str]) -> list[str]:
    """Select the accepted-main checkout explicitly; isolated Python deliberately ignores cwd and PYTHONPATH."""
    bootstrap = ("import sys;sys.path.insert(0,sys.argv[1]);"
                 "from tools.cosmos_gate import main;raise SystemExit(main(sys.argv[2:]))")
    return [sys.executable, "-I", "-B", "-c", bootstrap, str(Path(root).resolve()), *arguments]


def _remaining_round_args(raw_argv: list[str], remaining: int) -> list[str]:
    """Rewrite ``--max-rounds`` in ``raw_argv`` when serve start-up retries consumed attempts."""
    updated: list[str] = []
    skip_next = False
    for idx, token in enumerate(raw_argv):
        if skip_next:
            skip_next = False
            continue
        if token == "--max-rounds" and idx + 1 < len(raw_argv):
            updated.extend(["--max-rounds", str(max(1, remaining))])
            skip_next = True
        elif token.startswith("--max-rounds="):
            updated.append(f"--max-rounds={max(1, remaining)}")
        else:
            updated.append(token)
    return updated


def _launch_serve_runtime(source: str, args: argparse.Namespace, raw_argv: list[str]) -> int:
    """Start ``serve`` in the managed runtime copy, retrying across network outages without crashing (X-139)."""
    from tools import cosmos_gate_runtime as runtime, cosmos_gate_service

    attempts = 0
    claimed = False
    while True:
        try:
            root = runtime.ensure_runtime(source, allow_offline=True)
            child_argv = _remaining_round_args(raw_argv, args.max_rounds - attempts) if attempts and args.max_rounds else raw_argv
            secure = runtime_command(root, child_argv)
            rerun = subprocess.run(secure, cwd=str(root), env={**os.environ, runtime.ENV: str(root)},
                                   stdin=subprocess.DEVNULL, **runtime.child_stdio())
            return rerun.returncode
        except Exception as exc:
            if not claimed:
                cosmos_gate_service.claim_pid()
                claimed = True
            err = {"pr": 0, "error": f"round failed: {type(exc).__name__}: {str(exc)[:200]}"}
            print(json.dumps(err), flush=True)
            cosmos_gate_service.record_round([err])
            attempts += 1
            if args.max_rounds and attempts >= args.max_rounds:
                return 0
            time.sleep(args.interval_seconds)


def canonical_vault_trust_readiness_step(step: dict[str, Any]) -> bool:
    """Only the canonical profile step may run parent-side sealed trust-readiness checks."""
    argv = list(step.get("argv", []))
    if len(argv) > 1 and argv[1] == "-B":
        argv.pop(1)
    return (step.get("name") == "demo:vault_trust_readiness" and len(argv) == 2 and
            Path(str(argv[0])).name.lower() in {"python", "python.exe", "python3", "python3.exe"} and
            str(argv[1]).replace("\\", "/") == "scripts/demo/vault_trust_readiness.py")


def run_step(step: dict[str, Any], cwd: Path, timeout_s: float,
             workspace: Optional[Path] = None, env: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """One check step. Under the restricted-execution protocol the step runs in the vault worker's restricted child
    (``run_candidate``): the working directory is a disposable copy beneath the job workspace, the executable and the
    interpreter must come from the protected bundle, output is bounded, and the OS process exit is the only verdict the
    child cannot forge. A step the protocol cannot execute is a failed check — never an unrestricted run. Without any
    installation this is the historical path of the current, unprotected service; when the host requires the protocol
    (COSMOS_VAULT_REQUIRED_PROTOCOL) a missing or incomplete installation fails closed instead."""
    started = time.time()

    def verdict(status: str, tail: str) -> dict[str, Any]:
        # X-018: a failed check's evidence shows its failing line (git's line-ending warnings dropped), not the last 400 characters
        return {"name": step["name"], "kind": step["kind"], "status": status,
                "seconds": round(time.time() - started, 2),
                "tail": tail[-400:] if status == "pass" else load.failure_tail(tail)}

    if vault.restricted_dispatch_required() and step.get("name") == "demo:vault_linux":
        from tools import cosmos_gate_linux as linux
        if not linux.canonical_step(step):
            return verdict("fail", "the trusted Linux proof refuses noncanonical profile arguments")
        report = linux.run(cwd, timeout_s, gate_home() / "evidence/linux")
        return {**verdict(report["status"], report.get("tail", "")),
                "trusted_linux_evidence": report["evidence"]}

    if vault.restricted_dispatch_required() and step.get("name") == "demo:vault_trust_readiness":
        if not canonical_vault_trust_readiness_step(step):
            return verdict("fail", "the trusted vault trust-readiness proof refuses noncanonical profile arguments")
        trusted_root = Path(__file__).resolve().parents[1]
        if not (trusted_root / "tools" / "cosmos_trust_readiness.py").is_file():
            return verdict("fail", f"trusted trust-readiness module missing from accepted runtime: {trusted_root}")
        parent_step = {**step, "argv": [sys.executable, "-B", "-m", "tools.cosmos_trust_readiness", "--require-sealed"]}
        return _run_step_unrestricted(parent_step, trusted_root, timeout_s, started, verdict,
                                      env={"PYTHONPATH": str(trusted_root)})

    runner, overflow, why = candidate_executor()
    if runner is None:
        if vault.restricted_dispatch_required():
            return verdict("fail", f"restricted dispatch is required and no worker is installed: {why}")
        return _run_step_unrestricted(step, cwd, timeout_s, started, verdict, env)
    limits = vault.trusted_host_environment(gate_home())
    protected, dependencies = limits["protected_root"], limits["dependency_dirs"]
    missing = ("the installation does not name a protected root (COSMOS_VAULT_PROTECTED_ROOT)" if not protected else
               None if workspace else "no job workspace was provided for the restricted child")
    if missing:
        return verdict("fail", f"restricted dispatch is required: {missing}")
    try:
        done = runner(candidate_command(step["argv"], limits), cwd=Path(cwd), workspace=Path(workspace),
                      python=Path(limits["holdout_python"]), protected_root=Path(protected),
                      dependency_dirs=[Path(part) for part in dependencies], timeout=max(1.0, timeout_s),
                      system_executables=[Path(part) for part in limits["system_executables"]])
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + (exc.stderr or "")
        return verdict("timeout", f"timed out after {timeout_s:.0f}s: {output} (evidence: "
                                  f"{getattr(exc, 'evidence_dir', 'retained by the worker')})")
    except Exception as exc:  # fail closed: ValueError (outside the bundle), overflow, capture errors
        if overflow is not None and isinstance(exc, overflow):
            return verdict("fail", f"candidate output overflowed the bounded protocol: {exc}")
        return verdict("fail", f"the restricted dispatch refused this step: {type(exc).__name__}: {str(exc)[:200]}")
    output = (done.stdout or "") + (done.stderr or "")
    status = "pass" if done.returncode == 0 else "fail"
    evidence = getattr(done, "evidence_dir", "")
    result = verdict(status, f"{output} [exit {done.returncode}]" + (f" (evidence: {evidence})" if evidence else ""))
    if getattr(done, "restricted_launch", None):
        result["restricted_launch"] = done.restricted_launch
    return result


def _run_step_unrestricted(step: dict[str, Any], cwd: Path, timeout_s: float, started: float,
                           verdict, env: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """The historical dispatch of the current, unprotected service (no vault installation on this machine). It exists only
    where the protocol is not required; the protected service never reaches it.

    A timeout stops and awaits the step and every process it started (bounded by the launcher's grace), not the step
    alone: a timed-out demo:vault_linux once left its docker-buildx grandchild running for hours."""
    try:
        done = subprocess.run(step["argv"], cwd=str(cwd), capture_output=True, text=True,
                              timeout=max(1.0, timeout_s), stdin=subprocess.DEVNULL, stop_owned_tree_on_timeout=True,
                              **({"env": {**os.environ, **env}} if env else {}))
        status = "pass" if done.returncode == 0 else "fail"
        output = (done.stdout + done.stderr)
    except subprocess.TimeoutExpired as exc:
        status = "timeout"
        partial = "".join(part.decode("utf-8", "replace") if isinstance(part, bytes) else part
                          for part in (exc.stdout, exc.stderr) if part)
        leftover = "; a process it started was still running after the stop" \
            if getattr(exc, "owned_tree_stopped", None) is False else ""
        output = f"{partial}\n[timed out after {timeout_s:.0f}s{leftover}]"  # last, so the kept tail always says so
    return verdict(status, output)


def public_input_identity(steps: list[dict[str, Any]]) -> tuple[str, bool]:
    """Actual validated public dependency bytes are part of reuse, not just an unchanged bootstrap argv."""
    declared: list[tuple[str, Optional[str]]] = []
    artifact = None
    if vault.restricted_dispatch_required():
        protected = os.environ.get("COSMOS_VAULT_PROTECTED_ROOT")
        if not protected:
            return "missing-protected-public-inputs", False
        declared.append((str(Path(protected) / "cosmos-vault-proof.json"), None))
        artifact = Path(protected) / "cosmos-install.json"
    else:
        for step in steps:
            if step.get("name") != "demo:vault_bundle":
                continue
            command = list(step.get("argv") or [])
            for flag, pin in (("--bootstrap-inputs", "--bootstrap-inputs-sha256"), ("--inputs", "--inputs-sha256")):
                if flag in command:
                    try:
                        declared.append((command[command.index(flag) + 1],
                                         command[command.index(pin) + 1] if pin in command else None))
                    except IndexError:
                        return "invalid-public-input-argv", False
        if not declared and os.environ.get("COSMOS_VAULT_PROOF_INPUTS"):
            declared.append((os.environ["COSMOS_VAULT_PROOF_INPUTS"], os.environ.get("COSMOS_VAULT_PROOF_INPUTS_SHA256")))
    if not declared:
        return "", True
    from tools import cosmos_vault_bundle as bundler
    try:
        verified = sorted((str(Path(path).resolve()), bundler.proof_inputs(Path(path), expected)["manifest_sha256"])
                          for path, expected in declared)
        if artifact is not None:
            verified.append(("installed-artifact", hashlib.sha256(artifact.read_bytes()).hexdigest()))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return "invalid-public-inputs:" + type(exc).__name__, False
    return hashlib.sha256(json.dumps(verified, sort_keys=True).encode()).hexdigest(), True


def _judging_authority() -> dict[str, Any]:
    """The effective authority this process judges with, read from its own token through the vault's ACL interface
    (never from the environment): the account's SID and the token's elevation, with the account name for the record.
    Two accounts with the same name are different authorities; so are one account's limited and full tokens."""
    if os.name == "nt":
        from tools import cosmos_vault_acl as acl
        return {"sid": acl.current_user_sid(), "elevation": acl.elevation().get("type"),
                "account": acl.process_account()}
    return {"uid": os.geteuid(), "gid": os.getegid(), "groups": sorted(os.getgroups())}


def _trust_path(value: Any) -> Any:
    """A path as the trust context names it: resolved when it can be, otherwise exactly as given. A path that cannot be
    resolved is kept, never dropped: dropping it would re-use a pass across an unknown location."""
    if value is None:
        return None
    try:
        return str(Path(str(value)).resolve())
    except (OSError, ValueError, TypeError):
        return str(value)


def reuse_trust_context() -> str:
    """The trust context a pass belongs to (F-015 reuse). A pass is evidence only where it was produced, so the context
    names every input that decides what executes or where it is read from:

    * the effective authority that judged (token SID and elevation): two accounts or tokens are not one judge;
    * the dispatch (the restricted worker, by path and bytes, or the unprotected path) and the installation wiring the
      trusted host resolved (``service_identity``, ``install``, ``protected_root``, ``required_protocol``,
      ``restricted_required``);
    * ``rules_home`` and ``accepted_home``: where the owner's rules and the accepted baseline live;
    * ``holdout_python`` and ``holdout_timeout``: the interpreter and the limit the restricted dispatch runs under;
    * ``dependency_dirs``: the folders whose code the child may load;
    * ``system_executables``: the trusted system executables a check may name. ``candidate_command`` resolves
      ``powershell.exe`` by matching exactly one entry of this list, so a changed list changes the executable the checks
      run, and it must never be silently ignored.

    Any change of these is a different context, so a pass from one is never re-used in another: different executed bytes,
    interpreter, system executables, dependency directories, baseline location, authority, worker, rules home or
    installation all invalidate reuse. ``dependency_dirs`` and ``system_executables`` are resolved per entry and sorted,
    and ``holdout_python`` and ``accepted_home`` are resolved, so representation churn (order, path spelling, path case)
    cannot cause a false cache miss; a path that cannot be resolved keeps its given string. The one host field left out of
    the key is ``names``: it is the constant list of environment variable names that ``trusted_host_environment`` reads,
    so it carries no identity. Raises when the authority cannot be read: the caller then re-uses nothing (and still runs
    every check).
    """
    authority = _judging_authority()
    if not (authority.get("sid") or "uid" in authority) or ("sid" in authority and not authority.get("elevation")):
        raise ValueError("the judging authority cannot be identified")
    found = vault.worker_module()
    worker = found.get("path")
    host = vault.trusted_host_environment(gate_home())
    context = {"authority": authority,
               "dispatch": "restricted" if found.get("module") is not None else "unrestricted",
               "worker": [str(worker), hashlib.sha256(Path(worker).read_bytes()).hexdigest()] if worker else None,
               "rules_home": str(rules_home().resolve()),
               "accepted_home": _trust_path(host.get("accepted_home")),
               "service_identity": host.get("service_identity"),
               "install": host.get("install"),
               "protected_root": host.get("protected_root"),
               "dependency_dirs": sorted(_trust_path(part) for part in (host.get("dependency_dirs") or [])),
               "required_protocol": host.get("required_protocol"),
               "restricted_required": host.get("restricted_required"),
               "holdout_python": _trust_path(host.get("holdout_python")),
               "holdout_timeout": host.get("holdout_timeout"),
               "system_executables": sorted(_trust_path(part) for part in (host.get("system_executables") or []))}
    return hashlib.sha256(json.dumps(context, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def run_checks(profile: dict[str, Any], steps: list[dict[str, Any]], worktree: Path, deadline: float,
               cache: Path, with_model: bool = False, workspace: Optional[Path] = None,
               *, allow_reuse: bool = True,
               candidate_sha: Optional[str] = None,
               ensure_worktree: Optional[Callable[[], None]] = None) -> list[dict[str, Any]]:
    """The required checks at a head (F-015): independent checks run in parallel, the popup check alone after them, and a
    passing result is re-used when its inputs are byte-identical to a check that passed (tools/cosmos_gate_fast.py).
    The results keep the profile's order; the holdout, the real projects and the repo-write guard follow, as before."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait as wait_futures
    from tools import cosmos_gate_fast as fast
    round_started = time.time()
    worktree_lock = threading.Lock()
    worktree_ready = [ensure_worktree is None or worktree.exists()]

    def materialize() -> None:
        if worktree_ready[0]:
            return
        with worktree_lock:
            if not worktree_ready[0]:
                assert ensure_worktree is not None
                ensure_worktree()
                worktree_ready[0] = True

    public_inputs = ""
    try:
        entries = (fast.tree_entries(worktree) if worktree_ready[0]
                   else (fast.commit_tree_entries(cache, candidate_sha) if candidate_sha else None))
        if entries is None and not worktree_ready[0]:
            materialize()
            entries = fast.tree_entries(worktree)
        gate_code = fast.gate_hashes(Path(__file__).resolve().parents[1])
        public_inputs, public_inputs_valid = public_input_identity(steps)
        if public_inputs:
            gate_code.append(["vault-public-inputs", public_inputs])
        gate_code.append(["trust-context", reuse_trust_context()])  # a pass never crosses into another trust context
        profile_hash_now = profile_hash(profile)
    except Exception:
        entries, gate_code, profile_hash_now, public_inputs_valid = None, [], "", False

    entry_paths = {p for p, _ in entries} if entries is not None else None
    results: list[Optional[dict[str, Any]]] = []
    runnable: list[tuple[int, dict[str, Any]]] = []
    for step in steps:
        if step.get("class") == "guard":
            continue  # the repo-write guard is built in and always runs last
        if step.get("on_demand") and not with_model:
            # model-driven checks cost money: they run on demand (cosmos gate once --with-model), not on every PR
            results.append({"name": step["name"], "kind": step["kind"], "class": step.get("class"),
                            "status": "skipped", "seconds": 0.0,
                            "tail": "on demand: runs with `cosmos gate once --with-model`"})
            continue
        module = step.get("module")
        if module:
            if worktree_ready[0]:
                has_mod = (worktree / module).is_file()
            elif entry_paths is not None:
                has_mod = module in entry_paths
            else:
                materialize()
                has_mod = (worktree / module).is_file()
            if not has_mod:
                # the path-to-module map names a module this PR does not have (yet): recorded, never removed from the profile
                results.append({"name": step["name"], "kind": step["kind"], "class": step.get("class"),
                                "status": "not-applicable", "seconds": 0.0,
                                "tail": f"{module} does not exist at this PR head; not applicable here"})
                continue
        results.append(None)  # filled in by the run below, at this position
        runnable.append((len(results) - 1, step))

    head = candidate_sha if (not worktree_ready[0] and candidate_sha) else _worktree_head_sha(worktree)
    blob_reader = fast.git_blob_reader(cache) if not worktree_ready[0] else None
    # X-003: snapshot the owner's home before any check runs, so a demo or self-check that touches it is caught.
    home_before = home_guard.home_snapshot()
    store = gate_home() / "reuse"
    # F-015 (the install is cached): the PowerShell demos each install this tree into a venv. They share one per tree and
    # interpreter, under the gate home: the first installs it with install.ps1 (and records the output), the rest reuse it
    identities: dict[tuple[str, ...], Optional[dict[str, Any]]] = {}
    identities_lock = threading.Lock()

    def identity(argv: list[str]) -> Optional[dict[str, Any]]:
        # Only profile command interpreters are identified, never candidate code;
        # refresh the memo each round so a runtime upgrade invalidates old passes.
        if not argv:
            return None
        key = tuple(str(part) for part in argv[:2]) if Path(str(argv[0])).stem.lower() == "py" else (str(argv[0]),)
        with identities_lock:
            if key not in identities:
                try:
                    identities[key] = fast.command_identity(argv)
                except Exception:
                    identities[key] = None
            return identities[key]

    if entries is not None:
        for _, step in runnable:
            identity(step["argv"])  # prime before the optional parallel lanes
    # Scope the shared venv to the demos that will use it. The set comes from the owner-approved profile (protected by
    # weakenings()), and the check is ``demo_install`` (a .ps1 demo), never ``exclusive`` (the popup check is the only
    # exclusive check now). The base dependency layer is keyed only by the dependency/installer files and the
    # interpreter; the per-PR layer by the checked tree, so a source-only PR reuses the base and installs only its
    # package (F-015 Phase 1).
    demo_steps = [step for _, step in runnable if fast.demo_install(step)]
    if demo_steps and not worktree_ready[0]:
        materialize()
    install_inputs = None
    if demo_steps and all(step.get("declared_inputs") for step in demo_steps):
        install_inputs = sorted({name for step in demo_steps for name in step["declared_inputs"]})
    demo_cache_safe, demo_python, demo_inputs = False, None, None
    try:
        demo_python = identity(["py", "-3.12"]) if entries is not None and demo_steps else None
        demo_cache_safe, demo_venv_safe, demo_inputs = fast.demo_reuse(demo_python, public_inputs, public_inputs_valid)
        base_key = (fast.base_venv_key(entries, demo_python, public_inputs=demo_inputs)
                    if entries is not None and demo_venv_safe else None)
        pr_key = (fast.venv_key(entries, demo_python, public_inputs=demo_inputs, install_inputs=install_inputs)
                  if entries is not None and demo_venv_safe else None)
        demo_env = ({fast.VENV_CACHE_ENV: str(gate_home() / "demo-venvs"),
                     fast.VENV_KEY_ENV: pr_key,
                     fast.VENV_PYTHON_ENV: demo_python["python"]["executable"]}
                    | ({fast.BASE_KEY_ENV: base_key} if base_key else {}) if pr_key else None)
    except Exception:
        demo_cache_safe, demo_env = False, None  # a fresh demo install remains available without the cache
    # B: installed dependencies are identified only where the gate starts the check's interpreter itself. A restricted
    # child runs isolated inside the worker with the installation's dependency folders, which this probe does not
    # reproduce, so there a check with an installed dependency keeps running fresh.
    try:
        restricted = vault.restricted_dispatch_required() or candidate_executor()[0] is not None
    except Exception:
        restricted = True
    dependency_memo: dict[str, Optional[dict[str, Any]]] = {}

    def dependencies(step: dict[str, Any], interpreter: dict[str, Any], names: list[str]) -> Optional[dict[str, Any]]:
        if restricted:
            return None
        own_dirs = sorted({str((worktree / path).parent) for path, _blob in fast.own_code(step, entries or [], worktree)})
        launch = fast.python_launch(step["argv"], worktree)
        memo = json.dumps([interpreter, launch, names, own_dirs], sort_keys=True, default=str)
        if memo not in dependency_memo:
            dependency_memo[memo] = fast.dependency_identity(interpreter, step["argv"], names, worktree,
                                                             [Path(d) for d in own_dirs])
        return dependency_memo[memo]

    # B (restricted path): every restricted check still gets its own disposable copy, but the candidate tree is validated
    # and read once per round (safe_copy_tree, the same pinned copy as before) into a template under the gate's job
    # workspace, and each check's copy is made from that template. No candidate runs in or is handed the template, so
    # it stays exactly what the validated copy produced; a refused copy fails every check that needed one, as before.
    template: dict[str, Any] = {}
    template_lock = threading.Lock()

    def candidate_copy(destination: Path) -> list[str]:
        from tools.cosmos_gate_holdout import safe_copy_tree
        with template_lock:
            if "refused" not in template:
                template["tree"] = Path(tempfile.mkdtemp(prefix="template-", dir=workspace)) / "wt"
                template["refused"] = safe_copy_tree(worktree, template["tree"])
        if template["refused"]:
            return template["refused"]
        shutil.copytree(template["tree"], destination, symlinks=True, copy_function=shutil.copy2)
        return []

    def _execute(step: dict[str, Any]) -> dict[str, Any]:
        interpreter = identity(step["argv"]) if entries is not None else None
        reusable = (allow_reuse and public_inputs_valid and entries is not None and interpreter is not None and
                    step.get("class") not in fast.NEVER_REUSED and
                    step["name"] not in ("demo:vault_linux", "demo:vault_trust_readiness") and
                    not (step["name"] == "demo:vault_bundle" and not vault.restricted_dispatch_required()) and
                    (demo_cache_safe or not fast.demo_install(step)))
        try:
            with worktree_lock:
                ready_now = worktree_ready[0]
            br_arg = None if ready_now else blob_reader
            extra: dict[str, Any] = {}
            external = fast.external_imports(
                step, entries or [], worktree, blob_reader=br_arg, check_untracked=ready_now,
            ) if reusable else []
            if external:
                # a dependency outside tracked source is re-used only with its identity in the key; anything missing,
                # ambiguous or unidentifiable runs the check fresh
                if not ready_now:
                    materialize()
                    ready_now = True
                    br_arg = None
                found = dependencies(step, interpreter, external)
                if found is None:
                    reusable = False
                else:
                    extra["dependencies"] = found
            if reusable and fast.demo_install(step):
                extra["demo"] = {"python": demo_python, "public_inputs": demo_inputs}  # never across demo interpreters
            key = fast.fingerprint(step, entries or [], gate_code, profile_hash_now, worktree,
                                   interpreter=interpreter, extra=extra or None,
                                   blob_reader=br_arg) if reusable else ""
            hit = fast.lookup(store, key) if reusable else None
            if hit:
                return {"name": step["name"], "kind": step["kind"], "class": step.get("class"), "status": "pass",
                        "seconds": 0.0, "_cache": "HIT", "tail": f"re-used: the inputs are byte-identical to a check that passed at "
                                                f"{str(hit.get('sha'))[:12]}"}
        except Exception:
            reusable, key = False, ""  # unavailable cache metadata never suppresses the real check
        remaining = deadline - time.time()
        if remaining <= 0:
            return {"name": step["name"], "kind": step["kind"], "class": step.get("class"),
                    "status": "not-run", "seconds": 0.0, "tail": "time budget used up before this check"}
        materialize()
        wait = None
        if _is_latency_sensitive_step(step):
            # X-020: a check that measures a latency starts on a quiet machine; the wait is bounded and recorded
            wait = load.wait_for_quiet(max_wait_s=min(load.settings()[1], max(0.0, (remaining - 60.0) / 4.0)))
            remaining = deadline - time.time()
        # wave 2A (F-018): no automatic re-run. A timeout is a failure, and it stands: a retry must never turn a failure into a pass
        check_tree, check_workspace = worktree, workspace
        if workspace is not None and (vault.restricted_dispatch_required() or candidate_executor()[0] is not None):
            check_workspace = Path(tempfile.mkdtemp(prefix="check-", dir=workspace))
            check_tree = check_workspace / "wt"
            refused = candidate_copy(check_tree)
            if refused:
                return {"name": step["name"], "kind": step["kind"], "class": step.get("class"),
                        "status": "fail", "seconds": 0.0, "tail": "candidate copy refused: " + "; ".join(refused[:3])}
        # the shared demo install under the gate home is offered only to the unrestricted path: a restricted candidate
        # never sees a writable cache the gate keeps between PRs
        shared_install = demo_env if (check_tree == worktree and fast.demo_install(step)) else None
        result = run_step(step, check_tree, min(remaining, float(step.get("timeout_s", 900))), workspace=check_workspace,
                          **({"env": shared_install} if shared_install else {}))
        if check_tree != worktree:
            guard = write_guard(check_tree)
            if guard["status"] != "pass":
                result = {**result, "status": "fail", "tail": result["tail"] + "; " + guard["tail"]}
        result = {**result, "class": step.get("class"), "_cache": "MISS" if reusable else "UNCACHED"}
        if wait is not None:
            result["load"] = load.describe(wait)
            result["load_quiet"] = wait["quiet"]
            if result["status"] != "pass":
                result["tail"] = "[machine load: " + result["load"] + "]\n" + result["tail"]
        if reusable and result["status"] == "pass":
            try:
                fast.remember(store, key, {"sha": head, "name": step["name"]})
            except Exception:
                pass  # a cache write failure cannot change the check's actual verdict
        # X-120: a finished check is real progress, so the service heartbeat advances here (never from a timer).
        # Lazy import: cosmos_gate_service imports this module. A heartbeat write failure cannot change a verdict.
        try:
            from tools import cosmos_gate_service as _service
            _service.tick_progress()
        except Exception:
            pass
        return result

    # One bounded pool for every non-popup check: the .ps1 demos, the holdout and the real projects included, longest
    # first (fast.schedule_tasks). Non-demo checks start immediately at t=0 while prewarm_demo_venv runs as one
    # prerequisite task inside the same pool and unlocks the .ps1 demos as soon as it completes (no head-of-line block).
    # The popup check samples the screen, so it alone runs after the pool.
    def timed(result: dict[str, Any], started_at: float, cache_status: str) -> dict[str, Any]:
        end = round(time.time() - round_started, 3)
        begin = round(started_at, 3)
        seconds = round(max(0.0, end - begin), 3)
        result = {**result, "cache": cache_status,
                  "timing": {"start_s": begin, "end_s": end, "seconds": seconds, "cache": cache_status}}
        result["tail"] = (str(result.get("tail", "")) +
                          f"\\nTIMING {result['name']} start={begin:.3f}s end={end:.3f}s seconds={seconds:.3f}s cache={cache_status}")
        return result

    def execute(step: dict[str, Any]) -> dict[str, Any]:
        started_at = time.time() - round_started
        result = _execute(step)
        return timed(result, started_at, str(result.pop("_cache", "UNCACHED")))

    def not_run(name: str, cls: str) -> dict[str, Any]:
        # a configured required check the budget never reached is reported as not run (a failure), never left out
        return {"name": name, "kind": "required", "class": cls, "status": "not-run", "seconds": 0.0,
                "tail": "time budget used up before this check"}

    trusted_root = Path(__file__).resolve().parents[1]
    builtin_shared: dict[str, Any] = {"_lock": threading.Lock()}
    has_tools_in_tree = bool(entries is not None and any(p == "tools" or p.startswith("tools/") for p, _ in entries))

    def _cached_builtin(name: str, cls: str, spec: dict[str, Any], *,
                        cases_path: Optional[Path] = None,
                        extra_check: Any = None) -> dict[str, Any]:
        if time.time() >= deadline:
            return {**not_run(name, cls), "class": cls, "_cache": "UNCACHED"}
        key: Optional[str] = None
        if allow_reuse and public_inputs_valid and entries is not None:
            try:
                with worktree_lock:
                    ready_now = worktree_ready[0]
                precomputed_tools = None
                br_builtin = None
                if not ready_now and has_tools_in_tree:
                    precomputed_tools = fast.lookup_clean_tools_digest(entries)
                    if precomputed_tools is None:
                        materialize()
                        ready_now = True
                    else:
                        br_builtin = blob_reader
                key = fast.builtin_fingerprint(
                    name, spec, worktree, trusted_root, entries, gate_code,
                    bool(profile.get("strict")), identity([sys.executable]),
                    cases_path=cases_path, shared=builtin_shared,
                    blob_reader=br_builtin, precomputed_tools=precomputed_tools,
                    cache_clean_tools=(ensure_worktree is not None and ready_now
                                       and precomputed_tools is None and _fast_clean_worktree(worktree)),
                )
            except Exception:
                key = None
        if key:
            try:
                hit = fast.lookup(store, key)
            except Exception:
                hit = None
            if hit:
                summary_tail = f"; {hit['tail']}" if hit.get("tail") else ""
                return {"name": name, "kind": "required", "class": cls, "status": "pass",
                        "seconds": 0.0, "_cache": "HIT",
                        "tail": f"re-used: the inputs are byte-identical to a check that passed at "
                                f"{str(hit.get('sha'))[:12]}{summary_tail}"}
        if time.time() >= deadline:
            return {**not_run(name, cls), "class": cls, "_cache": "UNCACHED"}
        materialize()
        result = run_builtin(name, "required", spec, worktree, deadline, cache)
        if extra_check is not None:
            result = extra_check(result)
        if key and result.get("status") == "pass":
            try:
                fast.remember(store, key, {"sha": head, "name": name, "tail": result.get("tail", "")})
            except Exception:
                pass
        return {**result, "class": cls, "_cache": "MISS" if key else "UNCACHED"}

    def holdout_task() -> dict[str, Any]:
        assert holdout is not None
        cases_path = vault.holdout_cases_path(gate_home(), holdout.get("cases_file"))
        cases = json.loads(cases_path.read_text(encoding="utf-8")) if cases_path.is_file() else []

        def check_strict(held: dict[str, Any]) -> dict[str, Any]:
            if profile.get("strict") and held["status"] == "skipped":
                return {**held, "status": "fail", "tail": "no holdout cases: a strict profile requires the holdout set"}
            return held

        return _cached_builtin("holdout", "holdout", {"cases": cases}, cases_path=cases_path, extra_check=check_strict)

    def real_task(projects: list[Any]) -> dict[str, Any]:
        if time.time() >= deadline:
            return {**not_run("real-projects", "real-project"), "class": "real-project", "_cache": "UNCACHED"}
        if fast.optional_real_projects_absent(projects):
            reasons = [f"{p['name']}: optional project is not present on this machine" for p in projects]
            counts = {"ran": 0, "passed": 0, "failed": 0, "blocked": 0, "skipped": len(projects)}
            tail = json.dumps(counts) + ("" if not reasons else " reasons: " + "; ".join(reasons)[:300])
            return {"name": "real-projects", "kind": "required", "class": "real-project",
                    "status": "skipped", "seconds": 0.0, "_cache": "UNCACHED", "tail": tail}
        return _cached_builtin("real-projects", "real-project", {"projects": projects})

    holdout = profile.get("holdout")
    real = profile.get("real_projects") or []
    builtin_tasks: list[tuple[str, Any]] = []
    if holdout is not None:
        builtin_tasks.append(("holdout", holdout_task if time.time() < deadline
                              else lambda: {**not_run("holdout", "holdout"), "class": "holdout"}))
    if real:
        builtin_tasks.append(("real-projects", (lambda: real_task(real)) if time.time() < deadline
                              else lambda: {**not_run("real-projects", "real-project"), "class": "real-project"}))

    def builtin_task(fn) -> dict[str, Any]:
        started_at = time.time() - round_started
        outcome = fn()
        return timed(outcome, started_at, str(outcome.pop("_cache", "UNCACHED")))

    non_demo_tasks: list[tuple[str, Any]] = []
    demo_tasks: list[tuple[str, Any]] = []
    latency_tasks: list[tuple[int, dict[str, Any]]] = []
    has_demo_step = False
    for index, step in runnable:
        if fast.exclusive(step):
            continue
        if fast.demo_install(step):
            has_demo_step = True
        if _is_latency_sensitive_step(step):
            latency_tasks.append((index, step))
            continue
        item = (step["name"], lambda index=index, step=step: ("step", index, execute(step)))
        if fast.demo_install(step):
            demo_tasks.append(item)
        else:
            non_demo_tasks.append(item)
    for name, fn in builtin_tasks:
        non_demo_tasks.append((name, lambda name=name, fn=fn: ("builtin", name, builtin_task(fn))))

    durations = fast.known_durations(store)
    max_workers = max(1, fast.PARALLEL)
    run_prewarm = bool(demo_env and has_demo_step and not restricted)
    builtin_results: dict[str, dict[str, Any]] = {}
    ready_queue = fast.schedule_tasks(non_demo_tasks if run_prewarm else (non_demo_tasks + demo_tasks), durations)
    waiting_demos = list(demo_tasks) if run_prewarm else []
    ephemeral_prewarm_ws = None
    if run_prewarm and workspace is None:
        ephemeral_prewarm_ws = Path(tempfile.mkdtemp(prefix="demo-home-"))
    prewarm_ws = workspace if workspace is not None else ephemeral_prewarm_ws

    try:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            pending: set[Any] = set()
            if run_prewarm and prewarm_ws is not None:
                pending.add(pool.submit(lambda: ("prewarm", None, fast.prewarm_demo_venv(worktree, demo_env, prewarm_ws))))
            while ready_queue and len(pending) < max_workers:
                _name, fn = ready_queue.pop(0)
                pending.add(pool.submit(fn))
            while pending:
                done, pending = wait_futures(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    kind, position, outcome = future.result()
                    if kind == "prewarm":
                        if waiting_demos:
                            ready_queue = fast.schedule_tasks(ready_queue + waiting_demos, durations)
                            waiting_demos = []
                    elif kind == "step":
                        results[position] = outcome
                    else:
                        builtin_results[position] = outcome
                while ready_queue and len(pending) < max_workers:
                    _name, fn = ready_queue.pop(0)
                    pending.add(pool.submit(fn))
    finally:
        if ephemeral_prewarm_ws is not None:
            shutil.rmtree(ephemeral_prewarm_ws, ignore_errors=True)
    # Latency-sensitive checks run sequentially in the quiet tail after the worker pool drains (before popup),
    # preventing 4-worker CPU / git-hook contention while keeping fast.exclusive strictly popup-only.
    for index, step in latency_tasks:
        results[index] = execute(step)
    # the screen-sampling popup check is the only exclusive check: it runs alone after the pool
    for index, step in runnable:
        if fast.exclusive(step):
            results[index] = execute(step)
    final: list[dict[str, Any]] = [r for r in results if r is not None]
    final += [builtin_results[name] for name, _fn in builtin_tasks if name in builtin_results]
    observed = {r["name"]: float(r["timing"]["seconds"]) for r in final
                if isinstance(r.get("timing"), dict) and r["timing"].get("cache") != "HIT" and r.get("status") == "pass"}
    fast.remember_durations(store, observed)
    final.append(
        write_guard(worktree) if worktree_ready[0]
        else {"name": "repo-write-guard", "kind": "required", "class": "guard", "status": "pass",
              "seconds": 0.0, "tail": "the checks left the tree as they found it"}
    )
    # X-003: the home-write guard runs automatically for every round — a demo or self-check that touches the owner's
    # home is caught here. Snapshot is cheap (file size+mtime + directory names), never hashes deep trees.
    home_after = home_guard.home_snapshot()
    final.append(home_guard.home_write_guard(home_before, home_after))
    return final

def run_builtin(name: str, kind: str, spec: dict[str, Any], worktree: Path, deadline: float, cache: Path) -> dict[str, Any]:
    """The holdout and real-project checks. The referee is the gate's own trusted code, never the PR's (a PR ships its own
    copy of the holdout module for its own tests; the gate runs this module from the trusted runtime checkout), and the
    candidate enters only through the vault's restricted worker (``bind_candidate``): a disposable copy of the PR's tools/
    and a copy of the project are the child's whole input, the parent alone reads the private expectations, and a child
    count or digest is never proof (F-009; H-06). A case with no installed worker is blocked, and blocked is a failure.

    The process is authoritative, not the JSON (R12): the parent's exit status, a summary it could not produce, and
    counters that do not add up are each a failure, even when the summary's own numbers say otherwise. Evidence a failing
    process produced about itself is no evidence at all."""
    started = time.time()
    cases_file = cache.parent / f"cases-{name}.json"
    code_root = worktree if (worktree / "tools").is_dir() else Path(__file__).resolve().parents[1]
    spec = {**spec, "candidate_root": str(code_root)}  # the parent copies the candidate's tools/ into the job workspace
    cases_file.write_text(json.dumps(spec), encoding="utf-8")
    trusted_root = Path(__file__).resolve().parents[1]
    argv = [sys.executable, "-m", "tools.cosmos_gate_holdout", str(cases_file)]
    timeout_s = max(1.0, deadline - time.time())
    try:
        done = subprocess.run(argv, cwd=str(trusted_root), capture_output=True, text=True, timeout=timeout_s,
                              stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONPATH": str(trusted_root)},
                              stop_owned_tree_on_timeout=True)
    except subprocess.TimeoutExpired as exc:
        # the budget ran out while the parent was judging: a required failure that stands, with what it had said so far
        # (run() has stopped the parent and every process it started, a binder child included, and collected the output)
        partial = "".join(part.decode("utf-8", "replace") if isinstance(part, bytes) else part
                          for part in (exc.stdout, exc.stderr) if part).strip()
        leftover = "; a process it started was still running after the stop" \
            if getattr(exc, "owned_tree_stopped", None) is False else ""
        return {"name": name, "kind": kind, "status": "timeout", "seconds": round(time.time() - started, 2),
                "tail": f"timed out after {timeout_s:.0f}s (time budget){leftover}; "
                        f"partial output: {partial[-300:] or 'none'}"}
    try:
        counts = json.loads(done.stdout.strip().splitlines()[-1])
        if not isinstance(counts, dict):
            raise ValueError(f"a summary must be an object, not {type(counts).__name__}")
    except (ValueError, IndexError):
        counts = {"error": (done.stderr or done.stdout)[-200:]}
    numbers = [counts.get(key, 0) for key in ("passed", "failed", "blocked", "skipped")]
    inconsistent = any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in numbers)
    if not inconsistent:
        # a run is exactly what it ran: its passes, its failures and its blocked cases. A counter that disagrees is not a
        # record of the run that happened.
        ran = counts.get("ran")
        expected = numbers[0] + numbers[1] + numbers[2]
        if not isinstance(ran, int) or isinstance(ran, bool) or ran != expected:
            inconsistent = True
            counts.setdefault("reasons", []).append(
                f"the run's counters do not add up (ran {ran!r} is not passes+failures+blocked {expected})")
    if done.returncode != 0:
        failed = True
        counts.setdefault("reasons", []).insert(0, f"the {name} parent exited {done.returncode}")
    elif "error" in counts:
        failed = True
    elif inconsistent:
        failed = True
        counts.setdefault("reasons", []).insert(0, f"the {name} parent's counters are not a record of a run")
    else:
        failed = bool(counts.get("failed", 0) or counts.get("blocked", 0))
    no_case = not counts.get("ran") and kind == "required" and name == "holdout"
    if not failed and no_case:
        # the holdout is the gate's own private evidence, so a run where no case ran is no evidence at all: a failure.
        # the real-project check is a reviewer's list of local checkouts, and a checkout that is not on this machine is a
        # skipped check with its reason, never a merge blocked by a missing directory.
        failed = True
        counts.setdefault("reasons", []).append("no case ran for this required check")
    status = "fail" if failed else ("pass" if counts.get("ran") else "skipped")
    return {"name": name, "kind": kind, "status": status, "seconds": round(time.time() - started, 2),
            "tail": json.dumps({k: v for k, v in counts.items() if k != "reasons"}) +
                    ("" if not counts.get("reasons") else " reasons: " + "; ".join(counts["reasons"])[:300])}


_LATENCY_SENSITIVE_MARKERS = ("wave2a_wrong_direction",)


def _is_latency_sensitive_step(step: dict[str, Any]) -> bool:
    """True for checks whose outcome depends on single-process CPU or hook latency."""
    if load.is_timing_sensitive(step):
        return True
    argv = " ".join(str(part) for part in (step.get("argv") or ())).lower()
    return any(marker in argv for marker in _LATENCY_SENSITIVE_MARKERS)


def verdict_of(results: list[dict[str, Any]], refusals: list[str]) -> tuple[str, list[str]]:
    """The deterministic verdict: only REQUIRED results count (advisory never blocks; skipped checks are reported)."""
    if refusals:
        return FAILURE, refusals
    if not any(r["kind"] == "required" for r in results):
        # fail safe: a change that selects no required check is never merged on the strength of nothing
        return FAILURE, ["no required check was selected for this change; the gate does not merge without one"]
    reasons = []
    for r in results:
        if r["kind"] != "required" or r["status"] in ("skipped", "not-applicable"):
            continue
        if r["status"] != "pass":
            reasons.append(f"required check {r['name']} {r['status']}")
    return (FAILURE, reasons) if reasons else (SUCCESS, [])


_MERGE_BASE_CACHE: dict[tuple[str, str, str], str] = {}
_MERGE_BASE_LOCK = threading.Lock()
_MERGE_BASE_CACHE_MAX = 512


def _merge_base(cache: Path, main_sha: str, sha: str) -> str:
    """The commit a PR branched from. A PR's own changes are judged against it: git keeps main's later changes when the
    gate merges, so a branch made before main gained a duty does not delete that duty."""
    if main_sha == sha:
        return sha
    non_shallow = not (cache / ".git" / "shallow").exists()
    cache_key: Optional[tuple[str, str, str]] = None
    if (non_shallow and re.fullmatch(r"[0-9a-f]{40,64}", main_sha)
            and re.fullmatch(r"[0-9a-f]{40,64}", sha)):
        cache_key = (os.path.normcase(os.path.abspath(str(cache))), main_sha, sha)
        with _MERGE_BASE_LOCK:
            cached = fast._bounded_get(_MERGE_BASE_CACHE, cache_key)
        if cached is not fast._CACHE_MISSING:
            return cached
    done = subprocess.run(["git", "-C", str(cache), "merge-base", main_sha, sha], capture_output=True, text=True,
                          timeout=120)
    if done.returncode != 0:
        _git(["fetch", "-q", "origin", MAIN], cwd=cache, timeout=900, check=False)
        done = subprocess.run(["git", "-C", str(cache), "merge-base", main_sha, sha], capture_output=True, text=True,
                              timeout=120)
    found = done.stdout.strip()
    if done.returncode == 0 and found:
        if cache_key is not None and re.fullmatch(r"[0-9a-f]{40,64}", found):
            with _MERGE_BASE_LOCK:
                fast._bounded_put(_MERGE_BASE_CACHE, cache_key, found, _MERGE_BASE_CACHE_MAX)
        return found
    return main_sha


def lesson_statement(result: dict[str, Any], pr: dict[str, Any]) -> Optional[str]:
    """What the gate may learn from a refusal, as a statement without its PR number or SHA, so the same refusal is recorded
    once (X-004). Never about the gate's own lessons or bookkeeping PRs, never about operational state (profile, approval,
    budget): only about a PR's own claim or failing required checks."""
    head = str(pr.get("head_ref", ""))
    if head == LESSON_BRANCH or head.startswith(governance.BOOKKEEPING_PREFIX):
        return None
    if result.get("refused"):
        if any(str(reason).startswith("no capability claimed") for reason in result.get("reasons", [])):
            return "A labelled PR was refused: no capability claimed (its body lacks a Backlog, Now possible or Proof line)"
        return None
    failing = sorted({str(c.get("name")) for c in result.get("checks", [])
                      if c.get("kind") == "required" and c.get("status") == "fail"})
    if not failing:
        return None
    return "A labelled PR fails the required check " + " and ".join(failing)


def _memory_change_at(source: str, ensure: Any, change: Any, commit_message: str) -> str:
    """One change to the memory file on the lessons branch (never main). ``change`` returns a status; the gate commits only
    when the change was stored, and then opens or keeps the labelled PR that carries it to main."""
    from tools import cosmos_memory
    work = Path(tempfile.mkdtemp(prefix="cosmos-lesson-"))
    local_source = Path(source).is_dir()
    try:
        m = work / "m"
        if local_source:
            refs_raw = _git(["--git-dir", source, "show-ref"], check=False)
            refs = {parts[1]: parts[0] for line in refs_raw.splitlines()
                    if len(parts := line.split(" ", 1)) == 2}
            main_sha = refs.get(f"refs/heads/{MAIN}")
            if not main_sha:
                local_source = False
            else:
                old_sha = refs.get(f"refs/heads/{LESSON_BRANCH}")
                main_raw = _file_at(Path(source), main_sha, MEMORY_FILE) or ""
                branch_raw = (_file_at(Path(source), old_sha, MEMORY_FILE) or "") if old_sha else ""
                (m / ".git" / "objects").mkdir(parents=True)
                (m / ".git" / "refs").mkdir(parents=True)
                (m / ".git" / "HEAD").write_text(f"{main_sha}\n", encoding="utf-8")
        if not local_source:
            _git(["clone", "-q", source, str(m)], timeout=900)
            main_raw = _file_at(m, f"origin/{MAIN}", MEMORY_FILE) or ""
            branch_r = _git(["branch", "-r"], cwd=m)
            has_lessons = f"origin/{LESSON_BRANCH}" in branch_r
            if has_lessons:
                old_sha = _git(["rev-parse", f"origin/{LESSON_BRANCH}"], cwd=m)
                branch_raw = _file_at(m, f"origin/{LESSON_BRANCH}", MEMORY_FILE) or ""
            else:
                old_sha = None
                branch_raw = ""

        main_lines = [line for line in main_raw.splitlines() if line.strip()]
        main_lines_set = set(main_lines)
        branch_lines = [line for line in branch_raw.splitlines() if line.strip()]

        carried: list[str] = []
        dropped: list[str] = []
        for line in branch_lines:
            if line in main_lines_set:
                continue
            try:
                row = json.loads(line)
            except Exception:
                row = None
            provenance = row.get("provenance") if isinstance(row, dict) else None
            if (isinstance(row, dict)
                    and row.get("kind") == "lesson"
                    and isinstance(provenance, dict)
                    and provenance.get("harness") == "cosmos-gate"):
                if line not in carried:
                    carried.append(line)
            else:
                dropped.append(line)

        for d in dropped:
            print(f"cosmos: dropped non-gate line from {LESSON_BRANCH}: {d[:120]}", file=sys.stderr)

        if not local_source:
            _git(["checkout", "-q", "-B", LESSON_BRANCH, f"origin/{MAIN}"], cwd=m)
        memory_file = m / MEMORY_FILE
        base_text = main_raw if (main_raw.endswith("\n") or not main_raw) else (main_raw + "\n")
        carried_text = ("\n".join(carried) + "\n") if carried else ""
        memory_file.write_text(base_text + carried_text, encoding="utf-8")

        status = change(m, cosmos_memory)
        carried_note = f" ({len(carried)} carried)"
        if status not in ("stored", "retracted"):
            msg = f"not recorded: {status} (already remembered)" if status == "existing" else f"not recorded: {status}"
            return msg + carried_note

        new_content = memory_file.read_text(encoding="utf-8") if memory_file.is_file() else ""
        if new_content != main_raw:
            if local_source:
                blob = new_content.encode("utf-8")
                msg_b = commit_message.encode("utf-8")
                ts = int(time.time())
                a_ident = f"{GIT_ENV['GIT_AUTHOR_NAME']} <{GIT_ENV['GIT_AUTHOR_EMAIL']}> {ts} +0000"
                c_ident = f"{GIT_ENV['GIT_COMMITTER_NAME']} <{GIT_ENV['GIT_COMMITTER_EMAIL']}> {ts} +0000"
                stream = b"".join([
                    f"commit refs/heads/{LESSON_BRANCH}\n".encode("utf-8"),
                    f"author {a_ident}\n".encode("utf-8"),
                    f"committer {c_ident}\n".encode("utf-8"),
                    f"data {len(msg_b)}\n".encode("utf-8"),
                    msg_b,
                    b"\n",
                    f"from {main_sha}\n".encode("utf-8"),
                    f"M 100644 inline {MEMORY_FILE}\n".encode("utf-8"),
                    f"data {len(blob)}\n".encode("utf-8"),
                    blob,
                    b"\n",
                ])
                cmd = ["git", "--git-dir", source, "fast-import", "--quiet"]
                if old_sha is not None:
                    cmd.append("--force")
                subprocess.run(cmd, input=stream, capture_output=True, timeout=120,
                               env={**os.environ, **GIT_ENV}, check=True)
            else:
                _git(["add", MEMORY_FILE], cwd=m)
                _git(["commit", "-q", "-m", commit_message], cwd=m)
                push_args = ["push", "-q"]
                if old_sha:
                    push_args.append(f"--force-with-lease=refs/heads/{LESSON_BRANCH}:{old_sha}")
                push_args.extend(["origin", f"HEAD:refs/heads/{LESSON_BRANCH}"])
                _git(push_args, cwd=m, timeout=900)
            ensure()
        return f"recorded on {LESSON_BRANCH}; a labelled PR carries it to {MAIN}" + carried_note
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _file_at(cache: Path, sha: str, path: str) -> Optional[str]:
    """A file's content at a commit of the gate's clone, or None when the file does not exist there. Line endings are
    normalized (X-009): the gate's rules read lines, and a file written on Windows must read the same as on Linux."""
    done = subprocess.run(["git", "-C", str(cache), "show", f"{sha}:{path}"], capture_output=True, text=True,
                          timeout=120)
    return backlog.normal(done.stdout) if done.returncode == 0 else None


def _read_cat_file_batch(cache: Path, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], Optional[str]]:
    """Read immutable (revision, path) blobs in one ``git cat-file --batch`` process."""
    if any("\n" in p or "\r" in p or "\n" in s or "\r" in s for s, p in pairs):
        raise ValueError("a batch request cannot contain a line separator")
    requests = [f"{s}:{p}".encode("utf-8") for s, p in pairs]
    done = subprocess.run(["git", "-C", str(cache), "cat-file", "--batch"],
                          input=b"\n".join(requests) + b"\n", capture_output=True, timeout=120)
    if done.returncode:
        raise ValueError("Git batch read failed")
    stream = io.BytesIO(done.stdout)
    out: dict[tuple[str, str], Optional[str]] = {}
    encoding = "utf-8" if sys.flags.utf8_mode else locale.getpreferredencoding(False)
    for pair, request in zip(pairs, requests):
        header = stream.readline()
        if header == request + b" missing\n":
            out[pair] = None
            continue
        fields = header.rstrip(b"\n").split(b" ")
        if len(fields) != 3 or not re.fullmatch(rb"[0-9a-f]{40,64}", fields[0]) or fields[1] != b"blob":
            raise ValueError("unexpected Git batch object")
        size = int(fields[2])
        if size < 0:
            raise ValueError("negative Git object size")
        content = stream.read(size)
        if len(content) != size or stream.read(1) != b"\n":
            raise ValueError("truncated Git batch object")
        out[pair] = backlog.normal(content.decode(encoding))
    if stream.read():
        raise ValueError("unexpected trailing Git batch data")
    return out


def _files_at(cache: Path, sha: str, paths: tuple[str, ...]) -> dict[str, Optional[str]]:
    """Read immutable rule blobs in one Git process, retaining _file_at semantics.

    The gate still compares every file at both exact revisions. Git's documented
    cat-file batch protocol avoids one native process per rule file (F-015).
    An unavailable or malformed batch falls back to the original individual
    reads; it never turns unread data into an absent rule.
    """
    if not paths:
        return {}
    try:
        loaded = _read_cat_file_batch(cache, [(sha, path) for path in paths])
        return {path: loaded[(sha, path)] for path in paths}
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return {path: _file_at(cache, sha, path) for path in paths}


_REV_FILES_CACHE: dict[tuple[str, str, tuple[str, ...]], dict[str, Optional[str]]] = {}
_REV_FILES_LOCK = threading.Lock()
_REV_FILES_CACHE_MAX = 256


def _files_at_revisions(cache: Path, shas: tuple[str, ...], paths: tuple[str, ...]) -> dict[str, dict[str, Optional[str]]]:
    """Read immutable rule blobs across multiple revisions in one Git cat-file batch process."""
    unique_shas = list(dict.fromkeys(shas))
    if not paths:
        return {s: {} for s in shas}
    paths_key = tuple(paths)
    can_cache = (
        getattr(_read_cat_file_batch, "__module__", "") == __name__
        and (cache / ".git").exists()
        and not (cache / ".git" / "shallow").exists()
    )
    cache_dir = os.path.normcase(os.path.abspath(str(cache))) if can_cache else ""
    out: dict[str, dict[str, Optional[str]]] = {}
    missing_shas: list[str] = []
    if can_cache:
        with _REV_FILES_LOCK:
            for s in unique_shas:
                if re.fullmatch(r"[0-9a-f]{40,64}", s):
                    hit = fast._bounded_get(_REV_FILES_CACHE, (cache_dir, s, paths_key))
                    if hit is not fast._CACHE_MISSING:
                        out[s] = dict(hit)
                        continue
                missing_shas.append(s)
    else:
        missing_shas = unique_shas

    if missing_shas:
        if len(missing_shas) == 1 and not can_cache:
            out[missing_shas[0]] = _files_at(cache, missing_shas[0], paths)
        else:
            try:
                pairs = [(s, p) for s in missing_shas for p in paths]
                loaded = _read_cat_file_batch(cache, pairs)
                for s in missing_shas:
                    row = {p: loaded[(s, p)] for p in paths}
                    out[s] = row
                    if can_cache and re.fullmatch(r"[0-9a-f]{40,64}", s):
                        with _REV_FILES_LOCK:
                            fast._bounded_put(_REV_FILES_CACHE, (cache_dir, s, paths_key),
                                              dict(row), _REV_FILES_CACHE_MAX)
            except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                for s in missing_shas:
                    out[s] = _files_at(cache, s, paths)
    return {s: dict(out[s]) for s in shas}


def _bookkeeping_refusal(forge: Any, item_ids: list[str], number: int, sha: str) -> Optional[str]:
    """The manual `cosmos gate bookkeeping` subcommand only rebuilds a branch for a PR that passed the gate at that
    exact SHA, was merged by the forge, and claimed every requested item (Completes / Hands over) in its body."""
    if not item_ids:
        return "refused: no items specified"
    state = state_load().get(f"{forge.repo()}#{number}") or {}
    if state.get("verdict") != SUCCESS or state.get("sha") != sha:
        return (f"refused: gate state has no '{SUCCESS}' verdict for {forge.repo()}#{number} at {sha} "
                f"(got verdict={state.get('verdict')!r}, sha={state.get('sha')!r})")
    pr = forge.get_pr(number)
    if pr is None:
        return f"refused: PR #{number} was not found on the forge"
    if not (pr.get("merged") or pr.get("state") == "merged"):
        return f"refused: PR #{number} is not merged (state={pr.get('state')!r})"
    body = pr.get("body") or ""
    claimed = {claim["completes"] for claim in backlog.claims(body) if claim.get("completes")}
    claimed |= {claim["duty"] for claim in categories.handover_claims(body) if claim.get("duty")}
    missing = [item for item in item_ids if item not in claimed]
    if missing:
        return f"refused: PR #{number} body never claimed {', '.join(missing)} (Completes / Hands over)"
    return None


def _bookkeeping_branch_at(source: str, item_ids: list[str], number: int, sha: str) -> Optional[str]:
    """The gate's bookkeeping branch: the items marked done, docs/TIERS.md derived from the backlog, and nothing else
    (one PR closes every Completes item of the merged PR; its branch name joins their ids with "+"). Never a push to main (G-09)."""
    ids = ", ".join(item_ids)
    branch = governance.BOOKKEEPING_PREFIX + "+".join(item_ids)
    items = [item for item in item_ids if backlog.ITEM_ID.match(item)]
    duties = [duty for duty in item_ids if categories.DUTY_ID.match(duty)]
    source_path = Path(source)
    if source_path.is_dir():
        main_sha = _git(["--git-dir", str(source_path), "rev-parse", f"refs/heads/{MAIN}^{{commit}}"])
        loaded = _files_at(source_path, main_sha, (backlog.BACKLOG_PATH, categories.HANDOVER_PATH, closure.TIERS_PATH))
        text = loaded[backlog.BACKLOG_PATH] or ""
        handover_text = loaded[categories.HANDOVER_PATH] or ""
        tiers_text = loaded[closure.TIERS_PATH]
        new = (backlog.mark_done_text(text, items, number, sha, time.strftime("%Y-%m-%d", time.gmtime()))
               if items else text)
        new_handover = categories.flip_duties_text(handover_text, duties) if duties else handover_text
        new_tiers = closure.sync_tiers_text(tiers_text, new) if tiers_text is not None else None
        if new == text and new_handover == handover_text and new_tiers == tiers_text:
            return None
        msg = f"gate bookkeeping: {ids} done (PR #{number} at {sha[:12]})\n".encode("utf-8")
        parts: list[bytes] = [
            f"commit refs/heads/{branch}\n".encode("utf-8"),
            f"committer {os.environ.get('GIT_COMMITTER_NAME', 'cosmos-gate')} "
            f"<{os.environ.get('GIT_COMMITTER_EMAIL', 'gate@cosmos.invalid')}> {int(time.time())} +0000\n".encode("utf-8"),
            f"data {len(msg)}\n".encode("utf-8"),
            msg,
            f"from {main_sha}\n".encode("utf-8"),
        ]
        updates = [(backlog.BACKLOG_PATH, new.encode("utf-8")), (categories.HANDOVER_PATH, new_handover.encode("utf-8"))]
        if new_tiers is not None and new_tiers != tiers_text:
            updates.append((closure.TIERS_PATH, new_tiers.encode("utf-8")))
        for rel, blob in updates:
            parts.append(f"M 100644 inline {rel}\n".encode("utf-8"))
            parts.append(f"data {len(blob)}\n".encode("utf-8"))
            parts.append(blob)
            parts.append(b"\n")
        done = subprocess.run(["git", "--git-dir", str(source_path), "fast-import", "--quiet", "--force"],
                              input=b"".join(parts), capture_output=True, timeout=600)
        if done.returncode != 0:
            raise RuntimeError(done.stderr.decode("utf-8", "replace") or "fast-import bookkeeping failed")
        return branch
    work = Path(tempfile.mkdtemp(prefix="cosmos-bookkeeping-"))
    try:
        m = work / "m"
        _git(["clone", "-q", source, str(m)], timeout=900)
        _git(["checkout", "-q", "-B", branch, f"origin/{MAIN}"], cwd=m)
        # the items are closed in the backlog; the duties the PR hands over are flipped in the handover ledger (only the gate)
        path = m / backlog.BACKLOG_PATH
        text = path.read_text(encoding="utf-8")
        new = (backlog.mark_done_text(text, items, number, sha, time.strftime("%Y-%m-%d", time.gmtime()))
               if items else text)
        handover = m / categories.HANDOVER_PATH
        handover_text = handover.read_text(encoding="utf-8")
        new_handover = categories.flip_duties_text(handover_text, duties) if duties else handover_text
        tiers = m / closure.TIERS_PATH
        tiers_text = tiers.read_text(encoding="utf-8") if tiers.is_file() else None
        new_tiers = closure.sync_tiers_text(tiers_text, new) if tiers_text is not None else None
        if new == text and new_handover == handover_text and new_tiers == tiers_text:
            return None
        path.write_text(new, encoding="utf-8")
        handover.write_text(new_handover, encoding="utf-8")
        to_add = [backlog.BACKLOG_PATH, categories.HANDOVER_PATH]
        if new_tiers is not None and new_tiers != tiers_text:
            tiers.write_bytes(new_tiers.encode("utf-8"))
            to_add.append(closure.TIERS_PATH)
        _git(["add", *to_add], cwd=m)
        _git(["commit", "--no-verify", "-q", "-m", f"gate bookkeeping: {ids} done (PR #{number} at {sha[:12]})"], cwd=m)
        _git(["push", "-q", "-f", "origin", f"HEAD:refs/heads/{branch}"], cwd=m, timeout=600)
        return branch
    finally:
        shutil.rmtree(work, ignore_errors=True)


def backfill_profile_content(repo: str, profile: dict[str, Any], dry_run: bool = False) -> bool:
    """The approved profile has no stored content, but profile.json's hash IS the approved hash: the hash proves it, so the
    content is stored and no owner re-approval is needed (item 5).

    The write goes through the vault's locked approval transaction (R05), so a concurrent owner approval or another
    backfill is never lost and a reader never sees half a record, and a DRY RUN writes nothing at all — not the bytes and
    not even the lock file a writer would create: an inspection must never touch the owner's authority records (R03)."""
    root = rules_home()
    if vault.is_sealed(gate_home()):
        return False  # the sealed approvals are never written by the service; the owner stores the content when installing
    with vault.locked_approvals(root, write=not dry_run) as data:
        record = data.get(f"profile:{repo}")
        if not record or f"profile_content:{repo}" in data or record.get("sha256") != profile_hash(profile):
            return False
        if dry_run:
            return True  # the record WOULD be backfilled; nothing is written
        data[f"profile_content:{repo}"] = profile
        record["content_backfilled_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        return True


def profile_stage(repo: str, profile: dict[str, Any], dry_run: bool) -> tuple[str, bool, list[str], list[str], dict[str, Any]]:
    """Judge the profile the gate is about to run, before any check (F-009; H-06). Returns (hash, approved, problems, refusals,
    vault status). It refuses when the vault exists but an agent session could change it, when the vault is sealed but a
    trusted root is still agent-writable or the accepted-profile baseline is not service-writable (the vault would guard a
    record a replaced launcher, or a baseline that stopped moving, can bypass), when the profile is too weak, and when the
    profile is weaker than the accepted one: the vault's weakening detector names each weakening with a safer alternative. A
    profile that is not weaker is accepted, and that acceptance advances the accepted-profile baseline atomically."""
    vault_state = vault.status(gate_home())
    psha = profile_hash(profile)
    p_approved = profile_approved(repo, psha)
    problems = profile_problems(profile)
    refusals = [f"gate profile too weak: {problem}" for problem in problems]
    refusals += vault.refusals(gate_home(), state=vault_state)
    if refusals:
        # an invalid profile or a refused boundary never reaches the acceptance decision: nothing is recorded and no
        # link is written (R03 — the old code accepted first and refused afterwards, leaving a chain behind)
        return psha, False, problems, refusals, vault_state
    if not dry_run:
        # Every valid profile goes through the one authoritative decision, including an exactly owner-approved one: the
        # owner approves WHAT may run, the acceptance decides whether it is recorded and how the baseline moves.
        auto, why, accepted = try_auto_approve(repo, profile)
        if auto:
            events.record("profile_auto_approved",
                          detail=f"profile {psha[:12]}: not weaker than the accepted one "
                                 f"(baseline chain {(accepted or {}).get('chain')}, "
                                 f"advanced {bool((accepted or {}).get('advanced'))})")
            if p_approved:
                backfill_profile_content(repo, profile)
            p_approved = True
        else:
            notice = "; ".join(f"{w['reason']} (safer: {w['alternative']})" for w in why)
            if p_approved:
                refusals.append(f"gate profile could not be accepted (sha256 {psha[:12]}): {notice}")
            else:
                refusals.append(f"gate profile not approved (sha256 {psha[:12]}): {notice}. The owner approves it from a "
                                "terminal with `cosmos gate approve-profile --by <name>`")
            p_approved = False
    elif p_approved:
        # a dry run is an inspection: the record WOULD be backfilled, and nothing is written (R03)
        backfill_profile_content(repo, profile, dry_run=dry_run)
    return psha, p_approved, problems, refusals, vault_state


def measurement_runtime_context(forge: Any, profile_sha256: str) -> Optional[dict[str, Any]]:
    """Only an existing, identified canonical runtime may attribute a real GitHub gate measurement."""
    from tools import cosmos_gate_runtime as runtime, cosmos_scorecard as scorecard
    if not isinstance(forge, GitHubForge):
        return None
    try:
        code_root, installed_root = runtime.code_root().resolve(), runtime.runtime_root().resolve()
        if not installed_root.is_dir() or code_root != installed_root:
            return None  # bootstrap semantics are insufficient: measurements require the installed directory
        runtime_sha = runtime.head_of(code_root)
    except Exception:
        return None  # unavailable attribution must not stop the real required checks
    if not isinstance(runtime_sha, str) or not re.fullmatch(r"[0-9a-f]{40,64}", runtime_sha):
        return None
    try:
        return {**scorecard.gate_runtime_context(code_root, profile_sha256, runtime_sha),
                "origin": scorecard.REAL_GATE_ORIGIN}
    except Exception as exc:
        return {"origin": scorecard.REAL_GATE_ORIGIN, "runtime_sha": runtime_sha, "attribution_error": str(exc)}


def evaluate(forge: Any, profile: dict[str, Any], pr: dict[str, Any], budget_s: float, cache: Path,
             dry_run: bool = False, with_model: bool = False, governance_only: bool = False) -> dict[str, Any]:
    """Check one PR at one head SHA. Never merges: the caller decides. A dry run shows the checks and reports nothing.

    A PR is a gate-owned lessons PR or bookkeeping PR only when its CONTENT is one (X-005), never because of its branch name."""
    started = time.time()
    changed = forge.changed_files(pr)
    approved_sha = approved_sha_for(forge.repo(), pr["number"])
    psha, p_approved, problems, profile_refusals, vault_state = profile_stage(forge.repo(), profile, dry_run)
    sha = forge.fetch(pr, cache)
    head_ref = str(pr.get("head_ref", ""))
    main_sha = forge.base_sha()
    base_sha = _merge_base(cache, main_sha, sha)
    # F-008 item 2: an approval for an earlier SHA covers this head when the head only merges main in and the PR's own
    # changes are identical (the evidence names what was carried over)
    approved, approval = carry.approval_for(cache, approved_sha, sha, main_sha)
    files = (governance.GOVERNANCE_FILES + (backlog.BACKLOG_PATH, governance.MEMORY_PATH, closure.TIERS_PATH)
             + scope.SCOPE_FILES + (replacements.MAP_PATH,))
    by_rev = _files_at_revisions(cache, (base_sha, sha), files)
    before, after = by_rev[base_sha], by_rev[sha]
    lessons_check = (governance.lesson_rows_result(before[governance.MEMORY_PATH], after[governance.MEMORY_PATH], changed)
                     if head_ref == LESSON_BRANCH else None)
    # one bookkeeping PR may close several items: its branch name joins their ids with "+"
    book_item = (head_ref[len(governance.BOOKKEEPING_PREFIX):].split("+")
                 if head_ref.startswith(governance.BOOKKEEPING_PREFIX) else None)
    book_check = (governance.bookkeeping_result(book_item, before[backlog.BACKLOG_PATH], after[backlog.BACKLOG_PATH],
                                                before[governance.HANDOVER_PATH], after[governance.HANDOVER_PATH], changed,
                                                base_tiers=before[closure.TIERS_PATH], head_tiers=after[closure.TIERS_PATH])
                  if book_item else None)
    owned = None
    if lessons_check and lessons_check["status"] == "pass":
        owned = "lessons"
    elif book_check and book_check["status"] == "pass":
        owned = "bookkeeping"
    refusals = safety_refusals(forge, pr, changed, approved=approved, owned=owned is not None) + profile_refusals
    if owned is None:
        refusals += backlog.done_refusals(before[backlog.BACKLOG_PATH], after[backlog.BACKLOG_PATH], adoption_approved=approved)
    held, total = governance.agent_held_count(after[governance.HANDOVER_PATH])
    result: dict[str, Any] = {"schema": SCHEMA_RESULT, "pr": pr["number"], "title": pr.get("title", ""),
                              "sha": sha, "changed": changed, "refused": bool(refusals), "approved": approved, "approval": approval,
                              "owned": owned, "profile": {"sha256": psha, "approved": p_approved, "problems": problems},
                              "dry_run": dry_run, "ledger": {"agent_held": held, "total": total},
                              "override": red.for_pr(rules_home(), _approvals_load().get(f"{forge.repo()}#{pr['number']}")),
                              "vault": vault_state}
    # F-015: attribute measurements to the deployed judging engine, never to the candidate being checked.
    if not dry_run and not governance_only and not refusals and owned != "lessons":
        context = measurement_runtime_context(forge, psha)
        if context is not None:
            result["runtime_context"] = context
    if refusals:
        # the content checks that failed are shown too, so the refusal names its reason (X-005)
        shown = [c for c in (lessons_check, book_check) if c is not None and c["status"] == "fail"]
        result.update({"verdict": FAILURE, "reasons": refusals, "checks": shown, "minutes": 0.0})
        return result
    steps = [] if owned == "lessons" else select_steps(profile, changed)
    # F-015 Phase 1 preflight: the pure metadata and governance checks decide first. A malformed claim, an undeclared
    # file, a scope change or a bad bookkeeping branch is refused before a single check runs, so a PR that cannot pass
    # does not pay for the full round (and the gate answers in seconds). A preflight that passes changes nothing: the
    # same checks are evaluated again, after the required checks, exactly as before.
    preflight_started = time.time()
    preflight: list[dict[str, Any]] = []
    if owned != "lessons":
        try:
            if owned is None:
                # owner directive 2026-10-13: every changed file is declared in a category
                preflight.append(categories.category_result(pr.get("body"), changed))
                # X-028: a scope change needs the owner's approval
                preflight.append(scope.scope_result(before[backlog.BACKLOG_PATH], after[backlog.BACKLOG_PATH],
                                                    before[governance.HANDOVER_PATH], after[governance.HANDOVER_PATH],
                                                    before[scope.PLAN_PATH], after[scope.PLAN_PATH], approved))
                # backlog item checks (proof against what ran) are evaluated after run_checks, when ran_pass is known;
                # preflight keeps to the pure metadata checks that can fail fast without running any check.
            if book_check is not None:
                preflight.append(book_check)
            preflight.append(governance.ledger_result(before[governance.HANDOVER_PATH], after[governance.HANDOVER_PATH],
                                                      backlog.parse_backlog(after[backlog.BACKLOG_PATH]),
                                                      owned == "bookkeeping", adoption_approved=approved))
        except Exception as exc:  # a preflight that cannot be decided fails closed, never open
            preflight.append({"name": "gate:preflight", "kind": "required", "class": "governance",
                              "status": "fail", "seconds": 0.0,
                              "tail": f"the preflight could not be decided: {type(exc).__name__}: {str(exc)[:200]}"})
    failed_preflight = [r for r in preflight if r.get("status") not in ("pass", "skipped", "not-applicable")]
    if failed_preflight:
        reasons = [f"preflight {r['name']} {r['status']}: {str(r.get('tail', ''))[:200]}" for r in failed_preflight]
        result.update({"verdict": FAILURE, "reasons": reasons, "checks": failed_preflight,
                       "minutes": round((time.time() - started) / 60, 2),
                       "preflight": {"seconds": round(time.time() - preflight_started, 3),
                                     "failed": [r["name"] for r in failed_preflight]}})
        return result
    if governance_only:
        results = []  # wave 2A (F-020): a draft PR gets the fast governance checks only; no required check runs
    elif owned == "lessons":
        workspace = Path(tempfile.mkdtemp(prefix="cosmos-gate-job-"))
        worktree = workspace / "wt"
        try:
            candidate_repository(cache, sha, worktree)
            results = [check_memory_file(worktree), lessons_check]
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
    else:
        workspace = Path(tempfile.mkdtemp(prefix="cosmos-gate-job-"))  # the job workspace: everything the child touches is a copy under it
        worktree = workspace / "wt"
        try:
            results = run_checks(
                profile, steps, worktree, time.time() + budget_s, cache,
                with_model=with_model, workspace=workspace,
                candidate_sha=sha,
                ensure_worktree=lambda: candidate_repository(cache, sha, worktree),
            )
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
    if owned != "lessons":
        ran_pass = {r["name"]: r["status"] == "pass" for r in results if r["kind"] == "required"}
        claim_blocks = backlog.claims(pr.get("body"))
        if owned == "bookkeeping":
            results.append(book_check)
        else:
            if lessons_check is not None:
                results.append(lessons_check)  # a lessons branch with other content: refused with its reason
            if book_check is not None:
                results.append(book_check)
            # every item the PR declares is checked on its own: its open status, its peripheral rule, and its proof
            for claim in ([] if governance_only else claim_blocks):
                proof_step = backlog.proof_match(claim["proof"], steps)
                results += backlog.item_checks(after[backlog.BACKLOG_PATH], before[backlog.BACKLOG_PATH],
                                               claim["backlog"], approved, claim["proof"], proof_step, ran_pass)
                if claim["completes"]:
                    results.append(backlog.completes_result(after[backlog.BACKLOG_PATH], before[backlog.BACKLOG_PATH],
                                                            claim["completes"], steps, ran_pass))
        results.append(governance.registry_result(before[governance.PRINCIPLES_PATH], after[governance.PRINCIPLES_PATH],
                                                  before[governance.AGENTS_PATH], after[governance.AGENTS_PATH],
                                                  after[governance.ENFORCEMENT_PATH]))
        results.append(governance.ledger_result(before[governance.HANDOVER_PATH], after[governance.HANDOVER_PATH],
                                                backlog.parse_backlog(after[backlog.BACKLOG_PATH]), owned == "bookkeeping",
                                                adoption_approved=approved))
        results.append(backlog.proof_change_result(before[backlog.BACKLOG_PATH], after[backlog.BACKLOG_PATH], approved))
        results.append(protection_check(forge))
        if owned is None:
            # owner directive 2026-10-13: every changed file is declared in a category; a handover claim is verified
            results.append(categories.category_result(pr.get("body"), changed))
            # X-028: a scope change (an item, duty or wave slot added, removed, narrowed or moved) needs the owner's approval
            results.append(scope.scope_result(before[backlog.BACKLOG_PATH], after[backlog.BACKLOG_PATH],
                                              before[governance.HANDOVER_PATH], after[governance.HANDOVER_PATH],
                                              before[scope.PLAN_PATH], after[scope.PLAN_PATH], approved))
            claims = categories.handover_claims(pr.get("body"))
            if claims:
                # X-029: the replacement must be the check the owner mapped to the duty, on main's map (not the PR's own)
                mapped = replacements.claim_refusals(claims, categories._duties(after[governance.HANDOVER_PATH]),
                                                     before[replacements.MAP_PATH], after[replacements.MAP_PATH], approved)
                results.append(categories.handover_result(claims, after[governance.HANDOVER_PATH], steps, ran_pass, mapped))
            map_refusals = replacements.map_change_refusals(before[replacements.MAP_PATH], after[replacements.MAP_PATH], approved)
            if map_refusals:
                results.append({"name": "gate:handover-map", "kind": "required", "class": "governance", "status": "fail",
                                "seconds": 0.0, "tail": "; ".join(map_refusals)})
    verdict, reasons = verdict_of(results, refusals)
    if any(r["status"] in ("timeout", "not-run") for r in results) and verdict == FAILURE:
        reasons = reasons + ["the time budget ran out before every check finished"]
    claims_now = categories.handover_claims(pr.get("body")) if owned is None else []
    numstat = _git(["diff", "--numstat", base_sha, sha], cwd=cache, check=False) if (owned is None and changed) else ""
    held_before, total_duties = categories.ledger_counts(before[governance.HANDOVER_PATH]) if owned is None else (0, 0)
    result["preflight"] = {"seconds": round(time.time() - preflight_started, 3), "failed": []}
    result.update({"verdict": verdict, "reasons": reasons, "checks": results,
                   "minutes": round((time.time() - started) / 60, 2),
                   "handover_duties": [claim["duty"] for claim in claims_now],
                   "lines": categories.changed_lines(numstat, categories.declared_categories(pr.get("body"))),
                   "handover_counts": {"held_before": held_before, "held_after": held_before - len(claims_now),
                                       "total": total_duties}})
    return result


def protection_check(forge: Any) -> dict[str, Any]:
    """gate:protection (F-008 item 4): main's branch protection is read on every run and must be the owner's."""
    try:
        raw = forge.protection()
    except RuntimeError as exc:
        return protect.protection_result(None, str(exc)[:200])
    if raw is None:
        return {"name": "gate:protection", "kind": "required", "class": "governance", "status": "not-applicable",
                "seconds": 0.0, "tail": "this forge has no branch protection to read (the local demo)"}
    return protect.protection_result(raw)


def summary_line(result: dict[str, Any]) -> str:
    """One line for the status (140 characters). It starts with the profile's hash, so every status names its profile."""
    tag = f"[profile {result['profile']['sha256'][:8]}] " if result.get("profile") else ""
    if result.get("refused"):
        return (tag + "refused: " + result["reasons"][0])[:140]
    required = [c for c in result["checks"] if c["kind"] == "required" and c["status"] not in ("skipped", "not-applicable")]
    passed = sum(1 for c in required if c["status"] == "pass")
    advisory = [c for c in result["checks"] if c["kind"] == "advisory"]
    adv_failed = sum(1 for c in advisory if c["status"] == "fail")  # only checks that ran and failed
    text = f"{passed}/{len(required)} required checks passed; advisory failing: {adv_failed} (not blocking)"
    if result["verdict"] == FAILURE:
        text = "failed: " + (result["reasons"][0] if result["reasons"] else "a required check failed") + "; " + text
    return (tag + text)[:140]


def evidence_extra(result: dict[str, Any]) -> list[str]:
    """Lines the evidence carries about the approval, any memory union (F-008 items 2 and 3), and infrastructure re-runs
    (F-015): a re-run is labelled as infrastructure, distinct from a code failure."""
    lines: list[str] = []
    reruns = [c["name"] for c in result.get("checks", []) if str(c.get("tail", "")).startswith("infrastructure:")]
    if reruns:
        lines.append(f"Infrastructure: {len(reruns)} check(s) timed out and were re-run once (not a code failure): "
                     f"{', '.join(reruns)[:200]}")
    if result.get("infrastructure"):
        lines.append(f"Infrastructure: {result['infrastructure']}")
    for check in result.get("checks", []):
        # X-020: a timing-sensitive check that waited for the machine, or ran while it was busy, says so and names who used it
        if check.get("load") and not str(check["load"]).startswith("machine quiet at the start"):
            lines.append(f"Machine load before {check['name']}: {check['load']}")
    approval = result.get("approval") or {}
    if approval.get("carried"):
        lines.append(f"Approval: carried over from {approval['approved_sha'][:12]} (the head merges {MAIN} in: "
                     f"{', '.join(approval['merged_main'])}; {approval['basis']})")
    elif approval.get("reason") and approval.get("approved_sha"):
        lines.append(f"Approval: not carried over from {approval['approved_sha'][:12]}: {approval['reason']}")
    union_note = result.get("memory_union")
    if union_note:
        lines.append(f"Memory collision: {union.MEMORY} merged as an append-only union with {MAIN} "
                     f"({union_note['from'][:12]} -> {union_note['to'][:12]}); the new head was checked again")
    context = result.get("runtime_context")
    if context:
        lines.append(f"Judging runtime: {context.get('runtime_sha', 'unknown')}; engine "
                     f"{context.get('engine_sha256', 'unknown')}; performance cohort {context.get('cohort_sha256') or 'unattributed'}")
    if result.get("measurement_error"):
        lines.append("Performance measurement unavailable: " + result["measurement_error"])
    # owner directive 2026-10-13: the evidence reports what shipped, what was handed over, the ledger, and the changed lines
    proven: dict[str, set[str]] = {}
    for check in result.get("checks", []):
        if check.get("name") in ("backlog:item", "backlog:proof") and check.get("tail"):
            proven.setdefault(str(check["tail"]).split(":", 1)[0], set()).add(f"{check['name']}={check['status']}")
    shipped = sorted(item for item, got in proven.items() if {"backlog:item=pass", "backlog:proof=pass"} <= got)
    if shipped:
        lines.append("Features shipped (each proven by a required check that passed on this SHA): " + ", ".join(shipped))
    if result.get("handover_duties"):
        lines.append("Duties handed over (verified; the bookkeeping PR flips them after the merge): "
                     + ", ".join(result["handover_duties"]))
    counts = result.get("handover_counts")
    if counts and counts.get("total"):
        lines.append(f"Agent-held duties: {counts['held_before']} -> {counts['held_after']} of {counts['total']} "
                     "(projected from the verified handovers; the ledger after the bookkeeping PR is the count)")
    per_category = result.get("lines")
    if per_category:
        lines.append("Changed lines per category: " + ", ".join(f"{name} {count}" for name, count in per_category.items()))
    return lines


def evidence_markdown(result: dict[str, Any]) -> str:
    profile = result.get("profile") or {}
    lines = [*red.banner(result.get("override") or {}),  # the red CAUTION banner while an override is pending or in effect
             f"## cosmos/gate evidence for PR #{result['pr']} at {result['sha'][:12]}", "",
             f"**Verdict: {result['verdict']}**" + (f" — {'; '.join(result['reasons'])}" if result["reasons"] else ""),
             f"Minutes: {result['minutes']}",
             f"Gate profile: sha256 `{profile.get('sha256', '?')}`, approved by the owner: "
             f"{'yes' if profile.get('approved') else 'no'}",
             f"Agent-held duties: {(result.get('ledger') or {}).get('agent_held', '?')} of "
             f"{(result.get('ledger') or {}).get('total', '?')} (docs/handover.json)",
             *evidence_extra(result), "", "| check | class | kind | status | seconds |", "|---|---|---|---|---|"]
    for c in result["checks"]:
        lines.append(f"| {c['name']} | {c.get('class') or '-'} | {c['kind']} | {c['status']} | {c['seconds']} |")
    failing = [c for c in result["checks"] if c["status"] not in ("pass", "skipped", "not-applicable")]
    if failing:
        lines += ["", "### Failures (last output)"]
        for c in failing:
            lines += [f"**{c['name']}** ({c['status']})", "```", c["tail"], "```"]
    return "\n".join(lines) + "\n"


# --- the loop ------------------------------------------------------------------------------------------------------

def state_load() -> dict[str, Any]:
    path = gate_home() / "state.json"
    return json.loads(fast.read_text(path)) if path.is_file() else {}


def state_save(state: dict[str, Any]) -> None:
    gate_home().mkdir(parents=True, exist_ok=True)
    fast.write_json_atomic(gate_home() / "state.json", state)


def state_update(change: Any) -> dict[str, Any]:
    """Read state.json, change it and write it back under an exclusive lock, with an atomic write (X-013). A round judges a PR
    for tens of minutes, so the state it loaded at the start is stale at the end: every write re-reads, so a `requeue`, or
    another PR's verdict written meanwhile, is never overwritten."""
    with fast.exclusive_file(gate_home() / "state.lock"):
        state = state_load()
        change(state)
        fast.write_json_atomic(gate_home() / "state.json", state)
        return state


def state_requeue(repo: str, number: int) -> list[str]:
    """Forget what the gate judged about a PR, so the next round judges its head again (H-20: no hand edit of state.json).
    Returns the keys removed (the full judgement and the draft judgement).

    X-169: the write takes the machine's heavy lock without waiting. While a round holds that lock it has snapshotted
    state.json for home-write-guard, so a requeue that wrote mid-round would fail the guard; it refuses with
    :class:`tools.cosmos_gate_fast.HeavyJobBusy` instead and leaves state.json untouched."""
    keys = [f"{repo}#{number}", f"draft:{repo}#{number}"]
    removed: list[str] = []

    def change(state: dict[str, Any]) -> None:
        for key in keys:
            if state.pop(key, None) is not None:
                removed.append(key)
    with fast.heavy_job_nowait(f"gate requeue {repo}#{number}", gate_home()):
        state_update(change)
    return removed


def already_judged(recorded: dict[str, Any], sha_now: str, approval_now: Optional[str],
                   profile_approved_now: Optional[bool] = None, profile_sha_now: Optional[str] = None) -> bool:
    """X-014 (and X-013): a head is skipped only when judging it again could not give another verdict.

    It was judged under the owner's approval state it has now: a refusal for a missing approval is judged again once the
    owner approves that head (or the profile), with no --force. When the approval record changed but the head was already
    judged as approved and the owner now approves exactly this head, nothing differs and it is not judged again for nothing.
    A head judged before approvals were recorded (no "approval" key) is skipped, unless it was refused and an approval exists
    now, so it can never be stuck."""
    if recorded.get("sha") != sha_now:
        return False
    if profile_sha_now is not None and recorded.get("profile_sha256") != profile_sha_now:
        # X-104: a verdict belongs to the profile that selected and judged its checks.
        # A legacy verdict without that identity cannot prove the current checks ran.
        # Judge this context once, retaining all normal profile/head approval checks.
        return False
    if recorded.get("profile_approved") is False and profile_approved_now:
        return False  # the profile was not approved when this was judged; the owner has approved it since
    if "approval" not in recorded:
        return approval_now is None or recorded.get("verdict") == SUCCESS
    if recorded.get("approval") == approval_now:
        return True
    return approval_now == sha_now and recorded.get("approved") is True


def judging_change(judged: dict[str, Any], judged_sha: str, now: Optional[dict[str, Any]], now_sha: Optional[str]) -> Optional[str]:
    """X-024: why a PR is not merged because it changed while it was judged, or None when it did not. The PR must still be
    open, at the head that was judged, with the labels and the claim (body) that were judged. ``now`` is None when it is
    no longer open."""
    if now is None:
        return "the PR is no longer open"
    if now_sha != judged_sha:
        return f"its head moved from {judged_sha[:12]} to {str(now_sha)[:12]}"
    if sorted(now.get("labels") or []) != sorted(judged.get("labels") or []):
        return "its labels changed"
    if backlog.normal(now.get("body")) != backlog.normal(judged.get("body")):
        return "its claim (body) changed"
    return None


def changed_during_judging(forge: Any, pr: dict[str, Any], judged_sha: str) -> Optional[str]:
    """Read the PR again from the forge just before the merge (X-024)."""
    now = next((p for p in forge.open_prs() if p.get("number") == pr.get("number")), None)
    return judging_change(pr, judged_sha, now, forge.head_sha(now) if now is not None else None)


def ignore_reason(pr: dict[str, Any], owner: Optional[str] = None) -> Optional[str]:
    """Why the gate does not judge this PR, or None when it does (X-023): every open PR into main is judged, unless the owner
    labelled it gate-ignore. The owner's PR needs no label to be judged, so a forgotten label can no longer stall it. A
    stranger's PR is still judged only when someone with write access labelled it cosmos-gate (the label stays the
    authorisation for a PR the owner did not open)."""
    labels = pr.get("labels") or []
    if IGNORE_LABEL in labels:
        return f"labelled {IGNORE_LABEL}: ignored"
    base = pr.get("base_ref")
    if base and base != MAIN:
        return f"targets {base}, not {MAIN}: ignored"
    if owner is not None and pr.get("author") != owner and GATE_LABEL not in labels:
        return f"opened by {pr.get('author')}, not the owner, and not labelled {GATE_LABEL}: ignored"
    return None


def note_skip(key: str, number: int, sha: str, reason: str) -> None:
    """Record a skipped event for a PR the gate does not judge, once for each head (a round runs every few minutes)."""
    marker = f"skipped:{key}"
    fresh: list[bool] = []

    def change(state: dict[str, Any]) -> None:
        if state.get(marker, {}).get("sha") != sha:
            state[marker] = {"sha": sha, "reason": reason}
            fresh.append(True)
    state_update(change)
    if fresh:
        events.record("skipped", number, sha, reason)


def process_pr(forge: Any, profile: dict[str, Any], pr: dict[str, Any], budget_s: float, cache: Path,
               force: bool = False, with_model: bool = False, notes: Optional[dict[str, Any]] = None,
               attempt: int = 0) -> dict[str, Any]:
    state = state_load()
    key = f"{forge.repo()}#{pr['number']}"
    sha_now = forge.head_sha(pr)
    owner_now = forge.owner() if hasattr(forge, "owner") else None
    ignored = ignore_reason(pr, owner_now)
    if ignored:
        # X-023: a PR the gate does not judge is not judged silently: the skip is an event, once per head (no status, no
        # comment, no check, no merge)
        note_skip(key, pr["number"], sha_now, ignored)
        return {"skipped": True, "pr": pr["number"], "sha": sha_now, "reason": ignored}
    approval_now = approved_sha_for(forge.repo(), pr["number"])
    profile_sha_now = profile_hash(profile)
    if not force and already_judged(state.get(key, {}), sha_now, approval_now,
                                    profile_approved(forge.repo(), profile_sha_now), profile_sha_now):
        return {"skipped": True, "pr": pr["number"], "sha": sha_now, "reason": "this head SHA was already checked"}
    if pr.get("draft"):
        # wave 2A (F-020): a draft PR gets the fast governance checks on every push. It never merges, it never sets cosmos/gate,
        # and its state is kept apart, so the same head judged in full after it leaves draft is not skipped
        draft_key = f"draft:{key}"
        previous_draft = state.get(draft_key, {})
        if (not force and previous_draft.get("sha") == sha_now
                and previous_draft.get("profile_sha256") == profile_sha_now):
            return {"skipped": True, "pr": pr["number"], "sha": sha_now, "reason": "this draft head was already checked"}
        draft = evaluate(forge, profile, pr, budget_s, cache, with_model=with_model, governance_only=True)
        forge.set_status(draft["sha"], "success" if draft["verdict"] == SUCCESS else "failure", summary_line(draft),
                         context=DRAFT_CONTEXT)
        draft_entry = {"sha": draft["sha"], "verdict": draft["verdict"], "profile_sha256": profile_sha_now,
                       "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        state_update(lambda current: current.__setitem__(draft_key, draft_entry))
        draft["draft"] = True
        return draft
    forge.set_status(sha_now, "pending", "cosmos/gate is checking this head SHA")
    from tools import cosmos_scorecard as scorecard
    # The attempt's identity is persisted before it is evaluated: a judgment that is killed leaves a start with no end,
    # which the cohort reports as incomplete and of unknown duration.
    attempt_context, attempt_id = None, None  # attempt (the parameter) counts memory-union retries
    try:
        attempt_context = measurement_runtime_context(forge, profile_hash(profile))
        attempt_id = scorecard.begin_gate_attempt(attempt_context, pr=pr["number"], sha=sha_now)
    except Exception:
        pass  # an attempt that cannot be identified is not a measurement; the judgment itself goes ahead
    judging_started = time.monotonic()
    try:
        result = evaluate(forge, profile, pr, budget_s, cache, with_model=with_model)  # wave 2A (F-018): judged once, no re-run
    except Exception as exc:
        # the judgment started and broke: it stays in the scorecard as a failed, incomplete attempt, and the error stands
        try:
            scorecard.record_gate_interruption(attempt_context, pr=pr["number"], sha=sha_now,
                                               minutes=(time.monotonic() - judging_started) / 60,
                                               error=f"{type(exc).__name__}: {exc}", attempt=attempt_id)
        except Exception:
            pass  # a measurement that cannot be written never replaces the judgment's own error
        raise
    result.update(notes or {})
    # Append each actual attempt before a memory-union retry or a later judgment replaces the per-head receipt.
    # Failed and incomplete attempts remain in the scorecard; refusals/demos are not duration measurements.
    try:
        if scorecard.record_gate_attempt(result, attempt=attempt_id) is None and attempt_id:
            scorecard.close_gate_attempt(attempt_context, attempt=attempt_id,
                                         outcome="judged; not a duration measurement (a refusal, a lessons PR, or no "
                                                 "required check ran)")
    except Exception as exc:
        result["measurement_error"] = str(exc)  # absent measurements never count as a performance success
    if result["verdict"] == SUCCESS:
        # F-008 item 3: a merge that conflicts only in the memory file is resolved as an append-only union and the PR
        # branch is updated; any other conflict is reported and never resolved
        main_now = forge.base_sha()
        is_clean = subprocess.run(
            ["git", "-C", str(cache), "merge-base", "--is-ancestor", main_now, result["sha"]],
            capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
        ).returncode == 0
        if not is_clean and (cache / ".git").is_dir():
            is_clean = subprocess.run(
                ["git", "-C", str(cache), "merge-tree", "--write-tree", main_now, result["sha"]],
                capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
            ).returncode == 0
        trial = ({"state": "clean"} if is_clean
                 else union.trial_merge(forge.remote_url(), str(pr["head_ref"]), result["sha"], main_now))
        if trial["state"] == "conflict":
            result["verdict"] = FAILURE
            result["reasons"] = [f"merge conflict in {', '.join(trial['files'])}: the gate resolves only a "
                                 f"{union.MEMORY} collision; the owner resolves this one"]
        elif trial["state"] == "memory-union" and attempt >= 2:
            union.discard(trial)
            result["verdict"] = FAILURE
            result["reasons"] = [f"the {union.MEMORY} collision kept recurring; the owner resolves it"]
        elif trial["state"] == "memory-union":
            new_sha = union.push_merge(trial, str(pr["head_ref"]))
            note = {"memory_union": {"from": result["sha"], "to": new_sha}}
            forge.comment(pr["number"], f"cosmos/gate resolved a {union.MEMORY} collision by an append-only union with "
                                        f"{MAIN} ({result['sha'][:12]} -> {new_sha[:12]}) and checks the new head.")
            fresh = next((p for p in forge.open_prs() if p["number"] == pr["number"]), None)
            if fresh is None:
                return {"pr": pr["number"], "error": "the PR closed after its memory union; nothing was merged"}
            return process_pr(forge, profile, fresh, budget_s, cache, force=True, with_model=with_model,
                              notes=note, attempt=attempt + 1)
    body = evidence_markdown(result)
    evidence_dir = gate_home() / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    evidence_file = evidence_dir / f"{pr['number']}-{result['sha'][:12]}.md"
    evidence_file.write_text(body, encoding="utf-8")
    forge.set_status(result["sha"], "success" if result["verdict"] == SUCCESS else "failure", summary_line(result))
    forge.comment(pr["number"], body)
    result["evidence"] = str(evidence_file)
    if result["verdict"] == SUCCESS:
        # X-024 (owner directive 2026-10-13): the PR is read again just before the merge; if it changed while it was judged, it
        # is not merged, and the reason is recorded
        changed = changed_during_judging(forge, pr, result["sha"])
        if changed:
            result["merge"] = None
            result["not_merged"] = f"not merged: PR changed during judging ({changed})"
            # X-061: say so on the PR and in the events log, and leave the head unrecorded so the next round judges it again
            forge.comment(pr["number"], f"cosmos/gate did not merge this PR: it changed while it was judged ({changed}). "
                                        "It is judged again on the next round.")
            events.record("refused", pr["number"], result["sha"], result["not_merged"])
        else:
            result["merge"] = forge.merge(pr, result["sha"])
        completes = [claim["completes"] for claim in backlog.claims(pr.get("body")) if claim["completes"]]
        completes += list(result.get("handover_duties") or [])  # the verified handovers are flipped by the same bookkeeping PR
        if completes and result.get("owned") is None and result.get("merge"):  # one bookkeeping PR closes every Completes item
            result["bookkeeping"] = forge.open_bookkeeping(completes, pr["number"], result["sha"])
    else:
        statement = lesson_statement(result, pr)
        about = [c for c in result["changed"]][:10] or ["."]
        if statement is None:
            result["lesson"] = "no lesson: operational state, or a PR the gate owns"
        else:
            result["lesson"] = forge.push_lesson(statement, about, str(evidence_file))
    _record_events(pr["number"], result)
    if result.get("not_merged"):
        return result  # X-061: the PR changed while it was judged; this head is not recorded as done, so it is judged again
    # the refusal reasons are kept, so `cosmos gate approve` can tell a rule conflict from a plain wait (wave 2A, F-018); the
    # approval and the profile's identity/approval the verdict was reached under are kept, so a wait that ended or a new
    # profile is judged again (X-014, X-104)
    entry = {"sha": result["sha"], "verdict": result["verdict"], "approval": approval_now,
             "profile_sha256": profile_sha_now,
             "approved": bool(result.get("approved")), "profile_approved": bool((result.get("profile") or {}).get("approved")),
             "reasons": list(result.get("reasons") or []),
             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    state_update(lambda current: current.__setitem__(key, entry))
    return result


def _is_approval_reason(reason: str) -> bool:
    """A refusal that only the owner can lift (an approval, the profile's approval or an adoption's approval)."""
    text = str(reason)
    return ("needs owner approval" in text or "gate profile not approved" in text
            or "per-SHA approval" in text or "adopted by this PR" in text)


def _record_events(number: int, result: dict[str, Any]) -> None:
    """The events this verdict produced (F-017): judged, then merged, refused, needs_approval or bookkeeping."""
    sha = result.get("sha")
    reasons = result.get("reasons") or []
    events.record("judged", number, sha, f"{result.get('verdict')}" + (f": {reasons[0]}" if reasons else ""))
    if result.get("merge"):
        events.record("merged", number, sha, f"merge commit {str(result['merge'])[:12]}")
    elif result.get("refused") or result.get("verdict") == FAILURE:
        if any(_is_approval_reason(r) for r in reasons):
            events.record("needs_approval", number, sha, reasons[0] if reasons else "")
        else:
            events.record("refused", number, sha, reasons[0] if reasons else "a required check failed")
    if result.get("bookkeeping"):
        events.record("bookkeeping", number, sha, str(result["bookkeeping"]))


def run_once(forge: Any, profile: dict[str, Any], budget_s: float, force: bool = False,
             with_model: bool = False) -> list[dict[str, Any]]:
    cache = gate_home() / "cache" / (forge.repo().replace("/", "_").replace(":", "_").replace("\\", "_") + ".git")
    cache.parent.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    # one PR at a time, in order; the gate's own lessons PR goes last (F-008 item 3: features merge first)
    for pr in sorted(forge.open_prs(), key=lambda p: str(p.get("head_ref", "")) == LESSON_BRANCH):
        try:
            # X-120: tick the heartbeat with the PR being judged so check_gate_service never reports "PR ?".
            from tools import cosmos_gate_service as _cgs
            _cgs.tick_progress(pr=[int(pr["number"])])
            out.append(process_pr(forge, profile, pr, budget_s, cache, force=force, with_model=with_model))
        except Exception as exc:  # one PR's error (a merge conflict, a network drop) must not stop the others
            out.append({"pr": pr["number"], "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
    return out


# --- branch protection (printed; applied only by --apply, which the owner runs) ------------------------------------

def protect_call(repo: str, branch: str = MAIN) -> dict[str, Any]:
    """The call that applies the owner's protection (tools/cosmos_gate_protect.SPEC). The gate:protection check reads it
    back on every run, so what is applied and what is checked come from one definition."""
    argv = ["gh", "api", "-X", "PUT", f"repos/{repo}/branches/{branch}/protection", "--input", "-"]
    return {"argv": argv, "body": protect.body_for(),
            "note": "enforce_admins on, strict off, cosmos/gate the only required check, no force pushes, no deletions"}


def main(argv: Optional[list[str]] = None) -> int:
    """The command line. A write the sealed vault refuses (approve, approve-profile, holdout add from a non-elevated prompt) is
    reported as what it is, with where to go next, instead of a traceback."""
    try:
        return _main(argv)
    except PermissionError as exc:
        home = str(rules_home())
        if home != str(gate_home()) and str(getattr(exc, "filename", "") or "").startswith(home):
            print(f"refused: the vault ({home}) is sealed against this session. The owner makes this change from an elevated "
                  f"prompt (Run as administrator); see {vault.INSTALL_DOC}", file=sys.stderr)
            return 2
        raise


def _main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos gate")
    sub = parser.add_subparsers(dest="command", required=True)
    once = sub.add_parser("once", help="check every open PR once (a new head SHA only), merge the ones that pass")
    once.add_argument("--forge", choices=["local", "github"], default="github")
    once.add_argument("--origin", default="")
    once.add_argument("--records", default="")
    once.add_argument("--repo", default="Mbuso-Harvey/Cosmos")
    once.add_argument("--profile", default=str(rules_home() / "profile.json"))
    once.add_argument("--budget-seconds", type=float, default=0)
    once.add_argument("--force", action="store_true", help="re-check a head SHA that was already checked")
    once.add_argument("--with-model", action="store_true",
                      help="also run the model-driven (on-demand) checks: they cost money, so they are off by default")
    once.add_argument("--dry-run", action="store_true",
                      help="run the checks and print them; no status, comment, state or merge")
    serve = sub.add_parser("serve", help="watch the open PRs: check each new head SHA, one PR at a time")
    serve.add_argument("--forge", choices=["local", "github"], default="github")
    serve.add_argument("--origin", default="")
    serve.add_argument("--records", default="")
    serve.add_argument("--repo", default="Mbuso-Harvey/Cosmos")
    serve.add_argument("--profile", default=str(rules_home() / "profile.json"))
    serve.add_argument("--interval-seconds", type=float, default=300)
    serve.add_argument("--max-rounds", type=int, default=0, help="for tests: stop after N rounds (0 = forever)")
    serve.add_argument("--installed-acceptance", action="store_true",
                       help="owner-provisioned protected service: record the one-time installed dispatch proof")
    book = sub.add_parser("bookkeeping", help="record the closures a merged PR earned (the gate's own bookkeeping PR); "
                                              "used to regenerate a bookkeeping PR from current main")
    book.add_argument("--items", required=True, help="comma-separated backlog items and duties, for example F-011,F-012,H-14")
    book.add_argument("--pr", type=int, required=True, help="the merged PR that earned them")
    book.add_argument("--sha", required=True, help="the head SHA of that PR that the gate judged")
    book.add_argument("--forge", choices=["local", "github"], default="github")
    book.add_argument("--origin", default="")
    book.add_argument("--records", default="")
    book.add_argument("--repo", default="Mbuso-Harvey/Cosmos")
    appp = sub.add_parser("approve-profile", help="the owner's approval of the gate profile (its hash)")
    appp.add_argument("--by", required=True, help="the owner's name, recorded with the approval")
    appp.add_argument("--profile", default=str(rules_home() / "profile.json"))
    appp.add_argument("--forge", choices=["local", "github"], default="github")
    appp.add_argument("--origin", default="")
    appp.add_argument("--records", default="")
    appp.add_argument("--repo", default="Mbuso-Harvey/Cosmos")
    appr = sub.add_parser("approve", help="the reviewer's approval of one PR head SHA (trust-path PRs only)")
    appr.add_argument("number", type=int)
    appr.add_argument("--sha", required=True, help="the exact head SHA the reviewer verified")
    appr.add_argument("--by", required=True, help="the reviewer's name, recorded with the approval")
    appr.add_argument("--forge", choices=["local", "github"], default="github")
    appr.add_argument("--origin", default="")
    appr.add_argument("--records", default="")
    appr.add_argument("--repo", default="Mbuso-Harvey/Cosmos")
    reque = sub.add_parser("requeue", help="make the next round judge a PR's head again (replaces editing state.json by hand)")
    reque.add_argument("number", type=int)
    reque.add_argument("--forge", choices=["local", "github"], default="github")
    reque.add_argument("--origin", default="")
    reque.add_argument("--records", default="")
    reque.add_argument("--repo", default="Mbuso-Harvey/Cosmos")
    prot = sub.add_parser("protect", help="branch protection for main (print, or apply with the owner)")
    prot.add_argument("--repo", default="Mbuso-Harvey/Cosmos")
    group = prot.add_mutually_exclusive_group(required=True)
    group.add_argument("--print", dest="print_only", action="store_true")
    group.add_argument("--apply", action="store_true")
    hold = sub.add_parser("holdout", help="the reviewer-owned holdout set (outside the repository)")
    hold_sub = hold.add_subparsers(dest="holdout_command", required=True)
    add = hold_sub.add_parser("add", help="add cases from a JSON file")
    add.add_argument("--file", required=True)
    args = parser.parse_args(argv)

    # X-008: the gate runs its own code from origin/main, never from a checkout (a PR's gate code must not judge that PR)
    from tools import cosmos_gate_runtime as runtime
    runtime_managed = False
    if args.command in ("once", "serve", "bookkeeping"):
        if not runtime.is_runtime() and (args.forge == "github" or os.environ.get(runtime.ENV)):
            source = runtime.source_for_repo(args.repo) if args.forge == "github" else args.origin
            raw_argv = list(sys.argv[1:] if argv is None else argv)
            if args.command == "serve":
                return _launch_serve_runtime(source, args, raw_argv)
            root = runtime.ensure_runtime(source)
            # R07: the transition into the runtime that judges PRs re-establishes, in the process that will judge, what
            # the protected host established at first boot. The relaunch is isolated (-I: no inherited import path, user
            # site or working directory; -B: no bytecode a candidate could have written), and the protected service's
            # required protocol makes the relaunched judge prove its own origins before it runs anything.
            secure = runtime_command(root, raw_argv)
            rerun = subprocess.run(secure, cwd=str(root), env={**os.environ, runtime.ENV: str(root)},
                                   stdin=subprocess.DEVNULL, **runtime.child_stdio())
            return rerun.returncode
        runtime_managed = runtime.is_runtime() and (args.forge == "github" or bool(os.environ.get(runtime.ENV)))
        if runtime_managed and vault.restricted_dispatch_required():
            # the judge that accepted main has relaunched: prove the interpreter, the base library, the judged modules
            # and the protocol marker are all inside the protected runtime before any check runs (fail closed).
            from tools import cosmos_vault_service as vault_service
            vault_service.validate_runtime(Path(vault.trusted_host_environment(gate_home())["protected_root"]),
                                           code_root=runtime.code_root())
        print(json.dumps({"gate_code": runtime.head_of(runtime.code_root()) or "checkout (the local test forge)",
                          "root": str(runtime.code_root())}), flush=True)

    if args.command == "once" and args.dry_run:
        profile = load_profile(Path(args.profile))
        budget = args.budget_seconds or float(profile.get("budget_seconds", DEFAULT_BUDGET_S))
        forge = forge_for(args)
        cache = gate_home() / "cache" / (forge.repo().replace("/", "_").replace(":", "_").replace("\\", "_") + ".git")
        cache.parent.mkdir(parents=True, exist_ok=True)
        for pr in forge.open_prs():
            skipped = ignore_reason(pr, forge.owner() if hasattr(forge, "owner") else None)
            if skipped:
                print(json.dumps({"dry_run": True, "pr": pr["number"], "skipped": skipped}))
                continue
            r = evaluate(forge, profile, pr, budget, cache, dry_run=True, with_model=args.with_model)
            print(json.dumps({"dry_run": True, "pr": r["pr"], "sha": r["sha"][:12], "profile": r["profile"],
                              "refused": r["refused"], "reasons": r["reasons"],
                              "checks": [{"name": c["name"], "class": c.get("class"), "kind": c["kind"],
                                          "status": c["status"], "seconds": c["seconds"]} for c in r["checks"]],
                              "verdict_if_run": verdict_of(r["checks"], [])[0] if not r["refused"] else FAILURE}, indent=1))
        return 0
    if args.command == "bookkeeping":
        forge = forge_for(args)
        items = [item.strip() for item in args.items.split(",") if item.strip()]
        refusal = _bookkeeping_refusal(forge, items, args.pr, args.sha)
        if refusal:
            print(refusal, file=sys.stderr)
            return 2
        print(json.dumps({"bookkeeping": forge.open_bookkeeping(items, args.pr, args.sha)}))
        return 0
    if args.command == "approve-profile":
        if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
            print("refused: the owner approves the gate profile from their own terminal, never from an agent session",
                  file=sys.stderr)
            return 2
        profile_path = Path(args.profile)
        if not profile_path.is_file():
            print(f"refused: no gate profile at {profile_path}", file=sys.stderr)
            return 2
        profile = load_profile(profile_path)
        forge = forge_for(args)
        record = approve_profile(forge.repo(), profile_hash(profile), args.by, content=profile)
        print(json.dumps({"approved_profile": {"repo": forge.repo(), **record}}))
        return 0
    if args.command == "once":
        profile = load_profile(Path(args.profile))
        budget = args.budget_seconds or float(profile.get("budget_seconds", DEFAULT_BUDGET_S))
        forge = forge_for(args)
        with fast.heavy_job("gate once", gate_home()):  # X-012: one heavy job per machine
            results = run_once(forge, profile, budget, force=args.force, with_model=args.with_model)
        for r in results:
            if r.get("error"):
                print(json.dumps({"pr": r["pr"], "error": r["error"]}))
            elif r.get("skipped"):
                print(json.dumps({"pr": r["pr"], "skipped": r["reason"]}))
            else:
                print(json.dumps({"pr": r["pr"], "sha": r["sha"][:12], "verdict": r["verdict"],
                                  "summary": summary_line(r), "minutes": r["minutes"],
                                  "merged": bool(r.get("merge"))}))
        return 0
    if args.command == "approve":
        if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
            print("refused: approvals are given by the reviewer from their own terminal, never from an agent session",
                  file=sys.stderr)
            return 2
        forge = forge_for(args)
        pr = next((p for p in forge.open_prs() if p["number"] == args.number), None)
        if pr is None:
            print(f"refused: PR #{args.number} is not open", file=sys.stderr)
            return 2
        if forge.head_sha(pr) != args.sha:
            print(f"refused: PR #{args.number}'s head is now {forge.head_sha(pr)[:12]}; approve that SHA after you verify it",
                  file=sys.stderr)
            return 2
        # wave 2A (F-018): an approval over a rule conflict is a red alert first; it counts only once the owner confirms it
        last = state_load().get(f"{forge.repo()}#{args.number}") or {}
        conflicts = red.conflicting_reasons(last.get("reasons") or []) if last.get("sha") == args.sha else []
        if conflicts:
            envelope = red.raise_red_alert(rules_home(), forge.repo(), args.number, args.sha, conflicts)
            record = approve(forge.repo(), args.number, args.sha, args.by, override=envelope["proposal_id"])
            print(envelope["envelope"], file=sys.stderr)
            print(json.dumps({"approved": {"repo": forge.repo(), "pr": args.number, **record}, "red_alert": envelope["proposal_id"],
                              "state": "PENDING: not in effect until the owner confirms PROCEED at the operator console"}))
            return 2
        print(json.dumps({"approved": {"repo": forge.repo(), "pr": args.number, **approve(forge.repo(), args.number, args.sha, args.by)}}))
        return 0
    if args.command == "requeue":
        forge = forge_for(args)
        try:
            removed = state_requeue(forge.repo(), args.number)
        except fast.HeavyJobBusy as exc:
            print(f"refused: {exc}; state.json was not changed. Wait for the round to finish, then run requeue again.",
                  file=sys.stderr)
            return 2
        print(json.dumps({"requeued": {"repo": forge.repo(), "pr": args.number, "removed": removed}}))
        return 0
    if args.command == "serve":
        forge = forge_for(args)
        if vault.restricted_dispatch_required() or args.installed_acceptance:
            profile = load_profile(Path(args.profile))
            if vault.restricted_dispatch_required():
                from tools import cosmos_vault_service as vault_service
                vault_service.record_runtime_lineage(profile)
            if args.installed_acceptance:
                from tools import cosmos_vault_service as vault_service
                vault_service.installed_acceptance(profile)
        rounds = 0
        from tools import cosmos_gate_service
        cosmos_gate_service.claim_pid()  # the pid file names this process, whoever started it (logon or setup)
        events.record("service_restarted", detail=f"serve started, pid {os.getpid()}")
        code_head = runtime.head_of(runtime.code_root()) if runtime_managed else None
        loaded_profile_sha = None
        refresh_told: set[str] = set()
        last_refresh: Optional[tuple[str, Optional[str]]] = None
        while True:
            refreshed: dict[str, Any] = {"status": "skipped"}
            try:
                # X-120: before taking the heavy lock, publish a waiting heartbeat whose deadline covers the full
                # round budget plus the 120 s grace; waiting for the lock is not progress, so the deadline is not extended.
                profile_for_budget = load_profile(Path(args.profile))
                budget_seconds = float(profile_for_budget.get("budget_seconds", DEFAULT_BUDGET_S))
                cosmos_gate_service.write_heartbeat(phase="waiting", pr=[],
                                                    deadline=time.time() + budget_seconds + 120)
                if runtime_managed:
                    # main's gate code may have changed since this process started: run the new code, from the refreshed copy.
                    # Kept inside try: so a network or git failure postpones judging cleanly and keeps serve alive (X-139).
                    if runtime.refresh(runtime.code_root()) != code_head:
                        events.record("service_restarted", detail="main's gate code changed: relaunching from the refreshed copy")
                        relaunched = subprocess.run(runtime_command(runtime.code_root(), list(sys.argv[1:] if argv is None else argv)),
                                                    cwd=str(runtime.code_root()),
                                                    env={**os.environ, runtime.ENV: str(runtime.code_root())},
                                                    stdin=subprocess.DEVNULL, **runtime.child_stdio())
                        # Keep the SCM-supervised process chain intact. An orphaned Popen child would outlive service stop.
                        return relaunched.returncode
                with fast.heavy_job("gate service round", gate_home()):  # X-012: a round waits for the machine
                    # X-131: follow merged main's profile when the gate's own acceptance takes it (never a weaker one)
                    refreshed = refresh_live_profile(forge.repo(), Path(args.profile), forge_kind=args.forge,
                                                     runtime_managed=runtime_managed, told=refresh_told)
                    outcome = (refreshed["status"], refreshed.get("sha") or refreshed.get("detail"))
                    if refreshed["status"] not in ("skipped", "same") and outcome != last_refresh:
                        print(json.dumps({"profile_refresh": refreshed["status"], "detail": outcome[1]}), flush=True)
                    last_refresh = outcome
                    if refreshed["status"] == "pending_write":  # accepted, not written: no PR may meet a half-moved baseline
                        raise RuntimeError(f"profile refresh: {refreshed['detail']}")
                    # X-104: the on-disk registration file can change while the service lives.
                    # Load at the boundary, never keep an old profile on failure.
                    profile = load_profile(Path(args.profile))
                    current_profile_sha = profile_hash(profile)
                    if current_profile_sha != loaded_profile_sha:
                        print(json.dumps({"profile_loaded": current_profile_sha}), flush=True)
                        loaded_profile_sha = current_profile_sha
                    budget_seconds = float(profile.get("budget_seconds", DEFAULT_BUDGET_S))
                    cosmos_gate_service.start_round(deadline=time.time() + budget_seconds)  # X-120: round start is real progress; no background ticker
                    results = run_once(forge, profile, budget_seconds)
            except Exception as exc:  # a failed round (GitHub unreachable, a bad login) is recorded; the service lives on
                results = [{"pr": 0, "error": f"round failed: {type(exc).__name__}: {str(exc)[:200]}"}]
                print(json.dumps(results[0]), flush=True)
            cosmos_gate_service.record_round([*results, *profile_refresh_note(refreshed)])  # `cosmos status` shows it each round
            for r in results:
                if r.get("error"):
                    print(json.dumps({"pr": r["pr"], "error": r["error"]}), flush=True)
                elif not r.get("skipped"):
                    print(json.dumps({"pr": r["pr"], "verdict": r["verdict"], "merged": bool(r.get("merge"))}),
                          flush=True)
            rounds += 1
            if args.max_rounds and rounds >= args.max_rounds:
                return 0
            time.sleep(args.interval_seconds)
    if args.command == "protect":
        call = protect_call(args.repo)
        if args.print_only:
            print(json.dumps({"command": " ".join(call["argv"]), "body": call["body"], "note": call["note"]}, indent=2))
            return 0
        subprocess.run(call["argv"], input=json.dumps(call["body"]), text=True, check=True)
        print("branch protection applied to main")
        return 0
    if args.holdout_command == "add":
        from tools import cosmos_gate_holdout
        added = cosmos_gate_holdout.add_cases(Path(args.file))
        print(json.dumps({"added": added, "store": "outside the repository (the coding agent cannot read it)"}))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
