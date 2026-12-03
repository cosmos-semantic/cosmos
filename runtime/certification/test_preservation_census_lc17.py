"""LC1.7 regression guards: the preservation census + durable refs.

Proves the required adversarial matrix for ``tools.cosmos_preservation_census`` —
the census recomputes a *live* preservation view of the repository, classifies
every candidate with a deterministic bias-to-preserve disposition, creates only
*additional* durable ``preserve/lc1.7-*`` refs (tags, never branches), and
proves no loss machine-verifiably. It never merges, cherry-picks, rewrites or
deletes preserved work. Mapping of the 20 required proofs to tests:

 1. every local branch appears exactly once ...
        AccountingProofs.test_01_branch_accounting
 2. remote-tip accounting ..................... AccountingProofs.test_02_remote_tip_accounting
 3. worktree accounting ....................... AccountingProofs.test_03_worktree_accounting
 4. detached HEAD accounting .................. AccountingProofs.test_04_detached_head_accounting
 5. unique-commit accounting ................. AccountingProofs.test_05_unique_commit_accounting
 6. stash accounting .......................... AccountingProofs.test_06_stash_accounting
 7. staged content preserved ................. SnapshotProofs.test_07_staged_content_preserved
 8. unstaged content preserved ............... SnapshotProofs.test_08_unstaged_content_preserved
 9. untracked content preserved .............. SnapshotProofs.test_09_untracked_content_preserved
10. no iterator exhaustion ................... AccountingProofs.test_10_no_iterator_exhaustion
11. no double counting ........................ AccountingProofs.test_11_no_double_counting
12. name is not a SHA ......................... AccountingProofs.test_12_name_is_not_sha
13. remote reachability = exact objects ....... AccountingProofs.test_13_remote_reachability_exact_objects
14. dirty preserved before destructive ops ... SnapshotProofs.test_14_dirty_preserved_before_destructive
15. generated exclusion needs evidence ....... ClassificationProofs.test_15_generated_exclusion_needs_evidence
16. ambiguous is preserved ................... ClassificationProofs.test_16_ambiguous_is_preserved
17. no main-behavior change .................. ClassificationProofs.test_17_no_main_behavior_change
18. ref resolves to claimed object ........... AssuranceProofs.test_18_ref_resolves_to_claimed_object
19. vulnerable_after == 0 .................... AssuranceProofs.test_19_vulnerable_after_zero
20. deterministic rerun ...................... AssuranceProofs.test_20_deterministic_rerun

Plus assurance proofs for the remaining invariants (INV-21..INV-24), the
committed artifact (structural always; live self-verification only when the
apply-ops handoff exists locally, i.e. never in CI), and the non-commit (tree)
preservation edge case.

Fixture world (``build_world`` with all knobs on) — expected census:

* 25 candidates / 13 vulnerable candidates / 10 distinct preservation units;
* dispositions: NEEDS_PRESERVATION 13, SAFE_CANONICAL 7, SAFE_REMOTE_REF 3,
  DUPLICATE_REPRESENTATION 1, EPHEMERAL_GENERATED 1, others 0;
* by_kind: local_branch 7, remote_branch 2, tag 1, stash 2, dirty_file 3,
  reflog_commit 2, nonstandard_ref 3, worktree 5;
* unique-commit union == claimed == 11 (c3, d1, e1, b1, s1 + its index
  commit, s2 + its index commit, g1, r1, r2);
* deduplicated units: c3 (branch + worktree HEAD) and the wt-dirty snapshot
  (staged + unstaged + untracked) — 13 candidates collapse to 10 units;
* local ``safe-on-origin`` runs ahead of its pinned remote tip (b1) — the
  same-named local/remote pair with different tips that proved INV-12's
  remote-vs-local resolution requirement.

Adversarial cases mutate *fixture* repositories in temp dirs or doctored
census/ops inputs only — destructive simulation never touches the real repo.
"""

from __future__ import annotations

import atexit
import copy
import json
import shutil
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tools import cosmos_preservation_census as C

REPO = Path(__file__).resolve().parents[2]
ARTIFACT_PATH = REPO / C.ARTIFACT

LC17_BASE = "236649212bb54bfc0639b9019a1cc18c6ba3f04d"
FAKE_SHA = "f" * 40

CODEX_TREE_REF = "refs/codex/turn-diffs/checkpoints/a/b/1"

EXPECTED_BRANCHES = {
    "main", "safe-on-origin", "feature-unique", "experiment", "dup-of-c2",
    "program/wt-clean", "program/wt-dirty",
}
EXPECTED_BY_KIND = {
    C.KIND_LOCAL_BRANCH: 7,
    C.KIND_REMOTE_BRANCH: 2,
    C.KIND_TAG: 1,
    C.KIND_STASH: 2,
    C.KIND_DIRTY_FILE: 3,
    C.KIND_REFLOG_COMMIT: 2,
    C.KIND_NONSTANDARD_REF: 3,
    C.KIND_WORKTREE: 5,
}
EXPECTED_DISPOSITIONS = {
    C.NEEDS_PRESERVATION: 13,
    C.SAFE_CANONICAL: 7,
    C.SAFE_REMOTE_REF: 3,
    C.DUPLICATE_REPRESENTATION: 1,
    C.EPHEMERAL_GENERATED: 1,
    C.SAFE_DURABLE_PRESERVATION: 0,
    C.AMBIGUOUS_REQUIRES_PRESERVATION: 0,
}
TOTAL_CANDIDATES = 25
VULNERABLE_CANDIDATES = 13
VULNERABLE_UNITS = 10
UNION_COMMITS = 11  # c3, d1, e1, b1, s1, I1, s2, I2, g1, r1, r2


# --------------------------------------------------------------------------------------
# fixture plumbing
# --------------------------------------------------------------------------------------

def force_rmtree(path: Path) -> None:
    """rmtree that tolerates Windows read-only + transient handle latency."""

    def _on_error(func, p, _exc):  # pragma: no cover - defensive
        try:
            func(p)
        except OSError:
            pass

    for _ in range(3):
        try:
            shutil.rmtree(path, onexc=_on_error)
            return
        except FileNotFoundError:
            return
        except OSError:
            import time
            time.sleep(0.2)


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )


def rev(root: Path, spec: str) -> str:
    return git(root, "rev-parse", spec).stdout.strip()


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def build_world(base: Path, *, origin: bool = True, marker: bool = True,
                dup: bool = True, reflog: bool = True, stashes: bool = True,
                worktrees: bool = True, nonstd: bool = True) -> dict[str, Any]:
    """Deterministic preservation world (all knobs on = the counted fixture).

    Knobs:
      origin      bare origin + push of main and of safe-on-origin pinned at
                  c1 (the local branch then advances: diverged tips)
      marker      commit tools/cosmos_check_runner.py generator marker file
      dup         dup-of-c2 branch, patch-identical to origin/main
      reflog      r1/r2 commits reachable only through reflogs
      stashes     two stash entries (refs/stash is a mutable stack ref)
      worktrees   linked worktrees: clean, dirty (staged+unstaged+untracked),
                  branch-shared (feature-unique), generated (cosmos-check-*)
      nonstd      refs/copilot (canonical), refs/codex + refs/cosmos (trees)
    """
    base.mkdir(parents=True, exist_ok=True)
    repo = base / "repo"
    repo.mkdir()
    origin_dir = base / "origin.git"
    if origin:
        git(base, "init", "--bare", "-q", str(origin_dir))
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "cosmos-lc17@example.invalid")
    git(repo, "config", "user.name", "Cosmos LC1.7 Tests")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "config", "tag.gpgsign", "false")
    git(repo, "config", "core.autocrlf", "false")
    if origin:
        git(repo, "remote", "add", "origin", str(origin_dir))

    # c1: base state; the generator marker lives in-tree so INV-15 can cite it
    write(repo / "a.txt", "one\n")
    if marker:
        write(repo / "tools/cosmos_check_runner.py",
              "# cosmos-check- generated-state marker for LC1.7 fixtures\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "c1")
    c1 = rev(repo, "HEAD")

    # c2: the canonical origin/main tip (a.txt one -> two)
    write(repo / "a.txt", "two\n")
    git(repo, "commit", "-am", "c2")
    c2 = rev(repo, "HEAD")

    git(repo, "branch", "safe-on-origin", c1)
    # annotated tag at c1 (reach = peeled c1 on origin => SAFE_REMOTE_REF)
    git(repo, "tag", "-a", "v0.1", "-m", "fixture base tag", c1)
    if origin:
        # pin safe-on-origin on the remote at c1 first, then advance the LOCAL
        # branch — a same-named local/remote pair with different tips, the
        # exact shape that exposed the INV-12 remote-resolution bug live
        git(repo, "push", "-q", "origin", "safe-on-origin")
    git(repo, "checkout", "-q", "safe-on-origin")
    write(repo / "local-ahead.txt", "local only\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "b1 local ahead of remote")
    git(repo, "checkout", "-q", "main")

    # feature-unique: unique work -> NEEDS_PRESERVATION
    git(repo, "checkout", "-q", "-b", "feature-unique")
    write(repo / "unique.txt", "unique work\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "c3 unique")
    c3 = rev(repo, "HEAD")
    git(repo, "checkout", "-q", "main")

    # experiment: second unique branch -> NEEDS_PRESERVATION
    git(repo, "checkout", "-q", "-b", "experiment")
    write(repo / "experiment.md", "experiment\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "e1 experiment")
    e1 = rev(repo, "HEAD")
    git(repo, "checkout", "-q", "main")

    d1 = None
    if dup:
        # same change as c2 with parent c1 -> `git cherry origin/main` marker "-"
        git(repo, "branch", "dup-of-c2", c1)
        git(repo, "checkout", "-q", "dup-of-c2")
        write(repo / "a.txt", "two\n")
        git(repo, "commit", "-am", "dup of c2")
        d1 = rev(repo, "HEAD")
        git(repo, "checkout", "-q", "main")

    r1 = r2 = None
    if reflog:
        write(repo / "reflog-one.txt", "one\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "r1 reflog-only")
        r1 = rev(repo, "HEAD")
        git(repo, "reset", "-q", "--hard", c2)
        write(repo / "reflog-two.txt", "two\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "r2 reflog-only")
        r2 = rev(repo, "HEAD")
        git(repo, "reset", "-q", "--hard", c2)

    stash_pairs: list[tuple[str, str]] = []
    if stashes:
        write(repo / "a.txt", "stash one\n")
        git(repo, "stash", "push", "-m", "s1")
        # second stash carries *staged* content: its index commit has a
        # different tree, so the two stash index commits can never collide
        # into one sha (same-second commit-tree reuse) — union stays 10
        write(repo / "a.txt", "stash two\n")
        git(repo, "add", "a.txt")
        git(repo, "stash", "push", "-m", "s2")
        for i in (0, 1):
            stash_pairs.append((f"stash@{{{i}}}", rev(repo, f"stash@{{{i}}}")))

    wt_paths: dict[str, Path] = {}
    if worktrees:
        wt_clean = base / "wt-clean"
        wt_dirty = base / "wt-dirty"
        wt_unique = base / "wt-unique"
        gen_wt = base / "cosmos-check-gen"
        git(repo, "worktree", "add", "-q", "-b", "program/wt-clean",
            wt_clean.as_posix(), c2)
        git(repo, "worktree", "add", "-q", "-b", "program/wt-dirty",
            wt_dirty.as_posix(), c2)
        # checks out the existing feature-unique branch (shares its head target)
        git(repo, "worktree", "add", "-q", wt_unique.as_posix(), "feature-unique")
        git(repo, "worktree", "add", "-q", "--detach", gen_wt.as_posix(), c2)
        wt_paths = {"wt-clean": wt_clean, "wt-dirty": wt_dirty,
                    "wt-unique": wt_unique, "cosmos-check-gen": gen_wt}
        # dirty state: staged + unstaged + untracked -> 3 candidates, 1 unit
        write(wt_dirty / "staged.txt", "staged\n")
        git(wt_dirty, "add", "staged.txt")
        write(wt_dirty / "a.txt", "unstaged change\n")
        write(wt_dirty / "untracked.txt", "untracked\n")
        # generated state: unique commit inside a cosmos-check-* worktree
        write(gen_wt / "result.log", "generated output\n")
        git(gen_wt, "add", "-A")
        git(gen_wt, "commit", "-m", "g1 generated")
    g1 = rev(wt_paths["cosmos-check-gen"], "HEAD") if worktrees else None

    tree_c1 = rev(repo, f"{c1}^{{tree}}")
    tree_c3 = rev(repo, f"{c3}^{{tree}}")
    if nonstd:
        git(repo, "update-ref", "refs/copilot/checkpoints/lc17-fx", c2)
        git(repo, "update-ref", CODEX_TREE_REF, tree_c1)
        git(repo, "update-ref", "refs/cosmos/checkpoints/lc17-fx", tree_c3)

    if origin:
        # safe-on-origin already pinned at c1 on the remote; pushing only main
        # keeps the local/remote divergence intact for INV-12
        git(repo, "push", "-q", "origin", "main")

    return {
        "repo": repo, "base": base,
        "origin": origin_dir if origin else None,
        "c1": c1, "c2": c2, "c3": c3, "e1": e1, "d1": d1,
        "r1": r1, "r2": r2, "g1": g1,
        "stashes": stash_pairs, "worktrees": wt_paths,
        "trees": {"c1": tree_c1, "c3": tree_c3},
    }


# --------------------------------------------------------------------------------------
# shared worlds (built once, cleaned at process exit; PASS verifications are cached
# so the suite verifies each environment once instead of once per test)
# --------------------------------------------------------------------------------------

_WORLDS: dict[str, dict[str, Any]] = {}


def _cached_world(name: str, factory) -> dict[str, Any]:
    if name not in _WORLDS:
        base = Path(tempfile.mkdtemp(prefix=f"lc17-{name}-"))
        atexit.register(force_rmtree, base)
        _WORLDS[name] = factory(base)
    return _WORLDS[name]


def _pre(name: str, **knobs) -> dict[str, Any]:
    """Build-only world: census_before/after captured, nothing applied."""

    def make(b: Path) -> dict[str, Any]:
        w = build_world(b, **knobs)
        w["before"] = C.scan(w["repo"], mask_lc17=True)
        w["after"] = C.scan(w["repo"], mask_lc17=False)
        return w
    return _cached_world(name, make)


def pre_world() -> dict[str, Any]:
    return _pre("pre")


def nomarker_world() -> dict[str, Any]:
    return _pre("nomarker", marker=False)


def feat_world() -> dict[str, Any]:
    """Minimal world whose HEAD moved to a branch containing only allowlisted files."""
    def make(b: Path) -> dict[str, Any]:
        w = build_world(b, dup=False, reflog=False, stashes=False,
                        worktrees=False, nonstd=False)
        git(w["repo"], "checkout", "-q", "-b", "feat/lc17-files")
        for rel in C.DEFAULT_ALLOWLIST:
            write(w["repo"] / rel, f"# fixture stand-in for {rel}\n")
        git(w["repo"], "add", "-A")
        git(w["repo"], "commit", "-m", "f2 lc1.7 allowlisted files")
        w["head"] = rev(w["repo"], "HEAD")
        return w
    return _cached_world("feat", make)


def _applied(name: str, *, push: bool, **knobs) -> dict[str, Any]:
    def make(b: Path) -> dict[str, Any]:
        w = build_world(b, **knobs)
        w["before"] = C.scan(w["repo"], mask_lc17=True)
        w["ops"] = C.apply(w["repo"], census=w["before"])
        if push:
            C.push(w["repo"])
        # post-apply masked scan reproduces the pre-apply view (lc17 invisible
        # to classification, but recorded in lc17_refs) — required by INV-10/INV-20
        w["masked"] = C.scan(w["repo"], mask_lc17=True)
        w["after"] = C.scan(w["repo"], mask_lc17=False)
        return w
    return _cached_world(name, make)


def applied_world() -> dict[str, Any]:
    return _applied("applied", push=True)


def unpushed_world() -> dict[str, Any]:
    return _applied("unpushed", push=False, worktrees=False)


def noorigin_world() -> dict[str, Any]:
    return _applied("noorigin", push=False, origin=False)


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------

def cand(census: dict[str, Any], cid: str) -> dict[str, Any]:
    return next(c for c in census["candidates"] if c["id"] == cid)


def worktree_cand(census: dict[str, Any], suffix: str) -> dict[str, Any]:
    return next(c for c in census["candidates"]
                if c["kind"] == C.KIND_WORKTREE and str(c["name"]).endswith(suffix))


def status(result: dict[str, Any], inv_key: str) -> str:
    return result["invariants"][inv_key]["status"]


def evidence(result: dict[str, Any], inv_key: str) -> dict[str, Any]:
    return result["invariants"][inv_key]["evidence"]


def vpre(w: dict[str, Any], before: dict[str, Any] | None = None,
         after: dict[str, Any] | None = None, **kw) -> dict[str, Any]:
    return C.verify(w["repo"], ops=None,
                    census_before=w["before"] if before is None else before,
                    census_after=w["after"] if after is None else after, **kw)


def vapplied(w: dict[str, Any], before: dict[str, Any] | None = None,
             after: dict[str, Any] | None = None,
             ops: dict[str, Any] | None = None, **kw) -> dict[str, Any]:
    return C.verify(w["repo"],
                    ops=w["ops"] if ops is None else ops,
                    census_before=w["masked"] if before is None else before,
                    census_after=w["after"] if after is None else after, **kw)


def all_test_names() -> set[str]:
    names: set[str] = set()
    for obj in list(globals().values()):
        if isinstance(obj, type) and issubclass(obj, unittest.TestCase):
            names.update(k for k in vars(obj) if k.startswith("test_"))
    return names


# --------------------------------------------------------------------------------------
# 1-6, 10-13: accounting proofs against raw git truth (pre-apply)
# --------------------------------------------------------------------------------------

class AccountingProofs(unittest.TestCase):
    """Census accounting == live git inventory, pre-apply."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.w = pre_world()
        cls.census = cls.w["before"]
        cls.res = vpre(cls.w)
        # Pre-apply, exactly the apply-dependent invariants fail: snapshots, the
        # ops log, resolvable tags, non-zero vulnerable count, remote tags.
        expected = {"INV-07", "INV-14", "INV-18", "INV-19", "INV-22"}
        if set(cls.res["reasons"]) != expected:
            raise AssertionError(
                f"unexpected pre-apply verdict: {cls.res['reasons']}")

    def test_01_branch_accounting(self) -> None:
        c = self.census
        self.assertEqual(c["counts"]["by_kind"][C.KIND_LOCAL_BRANCH], 7)
        ids = [x["id"] for x in c["candidates"] if x["kind"] == C.KIND_LOCAL_BRANCH]
        self.assertEqual(len(ids), len(set(ids)), "duplicate branch candidates")
        self.assertEqual({x["name"] for x in c["candidates"]
                          if x["kind"] == C.KIND_LOCAL_BRANCH}, EXPECTED_BRANCHES)
        self.assertEqual(status(self.res, "INV-01"), "PASS")
        self.assertEqual(evidence(self.res, "INV-01")["branches_on_disk"], 7)
        # adversarial: a dropped branch must be reported as missing
        d = copy.deepcopy(c)
        d["candidates"] = [x for x in d["candidates"]
                           if x["id"] != "local_branch:experiment"]
        r = vpre(self.w, before=d)
        self.assertEqual(status(r, "INV-01"), "FAIL")
        self.assertIn("INV-01", r["reasons"])
        self.assertTrue(any("experiment" in m for m in
                            evidence(r, "INV-01")["missing"]))
        # adversarial: a duplicated branch candidate must trip the dup guard
        d2 = copy.deepcopy(c)
        d2["candidates"].append(copy.deepcopy(
            next(x for x in c["candidates"] if x["kind"] == C.KIND_LOCAL_BRANCH)))
        r2 = vpre(self.w, before=d2)
        self.assertEqual(status(r2, "INV-01"), "FAIL")
        self.assertEqual(evidence(r2, "INV-01")["duplicate_ids"], 1)

    def test_02_remote_tip_accounting(self) -> None:
        c = self.census
        self.assertEqual(c["counts"]["by_kind"][C.KIND_REMOTE_BRANCH], 2)
        remotes = [x for x in c["candidates"] if x["kind"] == C.KIND_REMOTE_BRANCH]
        self.assertEqual({x["name"] for x in remotes}, {"main", "safe-on-origin"})
        self.assertTrue(all(x["disposition"] == C.SAFE_REMOTE_REF for x in remotes))
        self.assertEqual(status(self.res, "INV-02"), "PASS")
        self.assertEqual(evidence(self.res, "INV-02")["remote_heads"], 2)
        # adversarial: dropped remote candidate vs live ls-remote
        d = copy.deepcopy(c)
        d["candidates"] = [x for x in d["candidates"]
                           if x["kind"] != C.KIND_REMOTE_BRANCH]
        r = vpre(self.w, before=d)
        self.assertEqual(status(r, "INV-02"), "FAIL")
        self.assertIn("INV-02", r["reasons"])
        # adversarial: a non-SAFE remote tip cannot pass the all_safe clause
        d2 = copy.deepcopy(c)
        next(x for x in d2["candidates"]
             if x["kind"] == C.KIND_REMOTE_BRANCH)["disposition"] = C.NEEDS_PRESERVATION
        r2 = vpre(self.w, before=d2)
        self.assertEqual(status(r2, "INV-02"), "FAIL")

    def test_03_worktree_accounting(self) -> None:
        c = self.census
        self.assertEqual(c["counts"]["by_kind"][C.KIND_WORKTREE], 5)
        names = {str(x["name"]).replace("\\", "/") for x in c["candidates"]
                 if x["kind"] == C.KIND_WORKTREE}
        self.assertTrue(any(n.endswith("cosmos-check-gen") for n in names))
        self.assertTrue(any(n.endswith("wt-dirty") for n in names))
        self.assertEqual(status(self.res, "INV-03"), "PASS")
        self.assertEqual(evidence(self.res, "INV-03")["worktrees_on_disk"], 5)
        # adversarial: a dropped worktree candidate vs `git worktree list`
        d = copy.deepcopy(c)
        d["candidates"] = [x for x in d["candidates"]
                           if x["kind"] != C.KIND_WORKTREE]
        r = vpre(self.w, before=d)
        self.assertEqual(status(r, "INV-03"), "FAIL")
        self.assertTrue(evidence(r, "INV-03")["missing"])

    def test_04_detached_head_accounting(self) -> None:
        c = self.census
        detached = [x for x in c["candidates"]
                    if x["kind"] == C.KIND_WORKTREE and x.get("detached")]
        self.assertEqual(len(detached), 1, "only cosmos-check-gen is detached")
        self.assertTrue(detached[0]["evidence"].get("detached_head"))
        self.assertIsInstance(detached[0].get("unique_commits"), int)
        self.assertEqual(status(self.res, "INV-04"), "PASS")
        self.assertEqual(evidence(self.res, "INV-04")["detached_worktrees"], 1)
        # adversarial: non-integer unique-commit evidence cannot pass
        d = copy.deepcopy(c)
        next(x for x in d["candidates"]
             if x["kind"] == C.KIND_WORKTREE and x.get("detached")
             )["unique_commits"] = None
        r = vpre(self.w, before=d)
        self.assertEqual(status(r, "INV-04"), "FAIL")
        self.assertTrue(evidence(r, "INV-04")["violations"])

    def test_05_unique_commit_accounting(self) -> None:
        c = self.census
        self.assertEqual(c["counts"]["unique_commits_union"], UNION_COMMITS)
        self.assertEqual(status(self.res, "INV-05"), "PASS")
        ev = evidence(self.res, "INV-05")
        self.assertEqual(ev["union"], UNION_COMMITS)
        self.assertEqual(ev["claimed"], UNION_COMMITS)
        self.assertEqual(ev["missing_sample"], [])
        self.assertEqual(ev["extra_sample"], [])
        # adversarial: a candidate that stops claiming its uniquely-owned commit
        # (g1 is claimed by the generated worktree alone)
        d = copy.deepcopy(c)
        worktree_cand(d, "cosmos-check-gen")["evidence"]["unique_shas"] = []
        r = vpre(self.w, before=d)
        self.assertEqual(status(r, "INV-05"), "FAIL")
        self.assertTrue(evidence(r, "INV-05")["missing_sample"])

    def test_06_stash_accounting(self) -> None:
        c = self.census
        self.assertEqual(c["counts"]["by_kind"][C.KIND_STASH], 2)
        self.assertEqual({x["name"] for x in c["candidates"]
                          if x["kind"] == C.KIND_STASH}, {"stash@{0}", "stash@{1}"})
        self.assertEqual(status(self.res, "INV-06"), "PASS")
        self.assertEqual(evidence(self.res, "INV-06")["stashes_on_disk"], 2)
        # adversarial: a dropped stash candidate vs `git stash list`
        d = copy.deepcopy(c)
        d["candidates"] = [x for x in d["candidates"]
                           if x["id"] != "stash:stash@{1}"]
        r = vpre(self.w, before=d)
        self.assertEqual(status(r, "INV-06"), "FAIL")
        self.assertFalse(evidence(r, "INV-06")["match"])

    def test_10_no_iterator_exhaustion(self) -> None:
        c = self.census
        self.assertEqual(c["counts"]["total"], TOTAL_CANDIDATES)
        self.assertEqual(sum(c["counts"]["by_kind"].values()), TOTAL_CANDIDATES)
        self.assertEqual(sum(c["counts"]["dispositions"].values()), TOTAL_CANDIDATES)
        self.assertEqual(status(self.res, "INV-10"), "PASS")
        self.assertEqual(evidence(self.res, "INV-10")["mismatches"], [])
        # adversarial: doctored kind histogram vs a fresh full rescan
        d = copy.deepcopy(c)
        d["counts"]["by_kind"][C.KIND_LOCAL_BRANCH] += 1
        r = vpre(self.w, before=d)
        self.assertEqual(status(r, "INV-10"), "FAIL")
        self.assertTrue(any("branch_candidates" in m for m in
                            evidence(r, "INV-10")["mismatches"]))
        # adversarial: phantom LC1.7 ref inflates the lc17_refs side
        d2 = copy.deepcopy(c)
        d2["lc17_refs"] = ["refs/tags/preserve/lc1.7-phantom-" + "0" * 12]
        r2 = vpre(self.w, before=d2)
        self.assertEqual(status(r2, "INV-10"), "FAIL")
        self.assertTrue(any("refs_total" in m for m in
                            evidence(r2, "INV-10")["mismatches"]))

    def test_11_no_double_counting(self) -> None:
        c = self.census
        counts = c["counts"]
        self.assertEqual(counts["vulnerable_candidates"], VULNERABLE_CANDIDATES)
        self.assertEqual(counts["vulnerable"], VULNERABLE_UNITS)
        self.assertEqual(counts["dispositions"], EXPECTED_DISPOSITIONS)
        self.assertEqual(counts["by_kind"], EXPECTED_BY_KIND)
        dedup = counts["deduplicated_units"]
        self.assertEqual(len(dedup), 2, "exactly two shared preservation targets")
        by_target = {u["target"]: u for u in dedup}
        shared_branch = next((t for t in by_target if t == self.w["c3"]), None)
        self.assertIsNotNone(shared_branch, "c3 must be the shared branch/worktree unit")
        branch_unit = by_target[shared_branch]
        self.assertEqual(branch_unit["unit_kind"], C.KIND_LOCAL_BRANCH)
        self.assertEqual(len(branch_unit["candidate_ids"]), 2)
        self.assertTrue(any(i.startswith("local_branch:") for i in
                            branch_unit["candidate_ids"]))
        self.assertTrue(any(i.startswith("worktree:") for i in
                            branch_unit["candidate_ids"]))
        snapshot_unit = next(u for u in dedup if u["target"].startswith("@snapshot:"))
        self.assertEqual(snapshot_unit["unit_kind"], C.KIND_DIRTY_FILE)
        self.assertEqual(len(snapshot_unit["candidate_ids"]), 3)
        self.assertEqual(status(self.res, "INV-11"), "PASS")
        self.assertEqual(evidence(self.res, "INV-11")["vulnerable_units"],
                         VULNERABLE_UNITS)
        self.assertEqual(evidence(self.res, "INV-11")["deduplicated_units"], 2)
        self.assertEqual(sum(counts["by_kind_vulnerable"].values()),
                         VULNERABLE_UNITS)
        # adversarial: dropped dedup map cannot equal the fresh computation
        d = copy.deepcopy(c)
        d["counts"]["deduplicated_units"] = []
        r = vpre(self.w, before=d)
        self.assertEqual(status(r, "INV-11"), "FAIL")
        self.assertFalse(evidence(r, "INV-11")["recorded_matches_fresh"])

    def test_12_name_is_not_sha(self) -> None:
        self.assertEqual(status(self.res, "INV-12"), "PASS")
        self.assertEqual(evidence(self.res, "INV-12")["violations"], [])
        for x in self.census["candidates"]:
            self.assertNotEqual(x.get("name"), x.get("sha"),
                                f"{x['id']}: name must not be the raw sha")
        # adversarial: a reflog candidate whose name is its full sha
        d = copy.deepcopy(self.w["after"])
        rc = next(x for x in d["candidates"] if x["kind"] == C.KIND_REFLOG_COMMIT)
        rc["name"] = rc["sha"]
        r = vpre(self.w, before=self.census, after=d)
        self.assertEqual(status(r, "INV-12"), "FAIL")
        self.assertTrue(any("equals sha" in v for v in
                            evidence(r, "INV-12")["violations"]))
        # the fixture's diverged pair (local safe-on-origin runs ahead of its
        # pinned remote tip) is what forces remote candidates to resolve
        # against the live origin, not the same-named local branch
        local_so = cand(self.census, "local_branch:safe-on-origin")
        remote_so = cand(self.census, "remote_branch:safe-on-origin")
        self.assertNotEqual(local_so["sha"], remote_so["sha"],
                            "fixture must diverge local/remote safe-on-origin")
        # adversarial: a wrong claimed remote tip must still be caught —
        # skipping remote candidates entirely would silently pass here
        d2 = copy.deepcopy(self.w["after"])
        cand(d2, "remote_branch:safe-on-origin")["sha"] = "b" * 40
        r2 = vpre(self.w, before=self.census, after=d2)
        self.assertEqual(status(r2, "INV-12"), "FAIL")
        self.assertTrue(any("resolves to" in v for v in
                            evidence(r2, "INV-12")["violations"]))

    def test_13_remote_reachability_exact_objects(self) -> None:
        self.assertEqual(status(self.res, "INV-13"), "PASS")
        self.assertEqual(evidence(self.res, "INV-13")["violations"], [])
        self.assertGreaterEqual(evidence(self.res, "INV-13")["checked"], 3)
        # adversarial: a unique commit mislabelled SAFE_REMOTE_REF with no
        # ls-remote citation and a reach_sha that is not origin-reachable
        d = copy.deepcopy(self.w["after"])
        fc = cand(d, "local_branch:feature-unique")
        fc["disposition"] = C.SAFE_REMOTE_REF
        r = vpre(self.w, before=self.census, after=d)
        self.assertEqual(status(r, "INV-13"), "FAIL")
        self.assertIn("INV-13", r["reasons"])


# --------------------------------------------------------------------------------------
# 7-9, 14: snapshot proofs (applied world)
# --------------------------------------------------------------------------------------

class SnapshotProofs(unittest.TestCase):
    """Dirty-tree snapshot layer: staged/unstaged/untracked preserved before tags."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.w = applied_world()
        cls.res = vapplied(cls.w)
        if cls.res["verdict"] != "PASS":
            raise AssertionError(
                f"applied fixture must verify green: {cls.res['reasons']}")

    def test_07_staged_content_preserved(self) -> None:
        self.assertEqual(status(self.res, "INV-07"), "PASS")
        ev = evidence(self.res, "INV-07")
        self.assertEqual(ev["snapshots"], 1)
        self.assertEqual(ev["dirty_candidates"], 3)
        # adversarial: dropping the snapshot op loses the staged layer
        ops = copy.deepcopy(self.w["ops"])
        ops["ops"] = [o for o in ops["ops"] if o["op"] != "snapshot"]
        r = vapplied(self.w, ops=ops)
        self.assertEqual(status(r, "INV-07"), "FAIL")
        # adversarial: a snapshot tag pointing at unrelated content
        ftag = next(o["tag"] for o in self.w["ops"]["ops"]
                    if o["op"] == "tag" and
                    o.get("owner_id") == "local_branch:feature-unique")
        ops2 = copy.deepcopy(self.w["ops"])
        snap = next(o for o in ops2["ops"] if o["op"] == "snapshot")
        snap["tag"] = ftag
        r2 = vapplied(self.w, ops=ops2)
        self.assertEqual(status(r2, "INV-07"), "FAIL")
        self.assertTrue(evidence(r2, "INV-07")["violations"])

    def test_08_unstaged_content_preserved(self) -> None:
        self.assertEqual(status(self.res, "INV-08"), "PASS")
        self.assertEqual(evidence(self.res, "INV-08")["violations"], [])
        # adversarial: tag tree no longer equals the live worktree tree
        ftag = next(o["tag"] for o in self.w["ops"]["ops"]
                    if o["op"] == "tag" and
                    o.get("owner_id") == "local_branch:feature-unique")
        ops = copy.deepcopy(self.w["ops"])
        next(o for o in ops["ops"] if o["op"] == "snapshot")["tag"] = ftag
        r = vapplied(self.w, ops=ops)
        self.assertEqual(status(r, "INV-08"), "FAIL")
        self.assertTrue(evidence(r, "INV-08")["violations"])

    def test_09_untracked_content_preserved(self) -> None:
        self.assertEqual(status(self.res, "INV-09"), "PASS")
        self.assertEqual(evidence(self.res, "INV-09")["untracked_paths"],
                         ["untracked.txt"])
        # adversarial: a dirty candidate whose path is absent from the snapshot
        d = copy.deepcopy(self.w["masked"])
        uc = next(x for x in d["candidates"]
                  if x["kind"] == C.KIND_DIRTY_FILE and
                  x.get("flags", {}).get("untracked"))
        uc["name"] = "ghost-untracked.txt"
        r = vapplied(self.w, before=d)
        self.assertEqual(status(r, "INV-09"), "FAIL")
        self.assertTrue(evidence(r, "INV-09")["violations"])

    def test_14_dirty_preserved_before_destructive(self) -> None:
        self.assertEqual(status(self.res, "INV-14"), "PASS")
        ev = evidence(self.res, "INV-14")
        self.assertEqual(ev["snapshot_ops"], 1)
        self.assertEqual(ev["tag_ops"], 9)
        self.assertTrue(ev["snapshots_precede_tags"],
                        "snapshot must be recorded before any tag op")
        self.assertEqual(ev["refs_deleted"], [])
        self.assertEqual(ev["refs_retargeted"], [])
        # adversarial: a tag op sequenced before the snapshot
        ops = copy.deepcopy(self.w["ops"])
        next(o for o in ops["ops"] if o["op"] == "snapshot")["seq"] = 99
        r = vapplied(self.w, ops=ops)
        self.assertEqual(status(r, "INV-14"), "FAIL")
        self.assertFalse(evidence(r, "INV-14")["snapshots_precede_tags"])
        # adversarial: the apply log claims a pre-existing ref that vanished
        ops2 = copy.deepcopy(self.w["ops"])
        ops2["refs_before"]["refs/heads/ghost"] = FAKE_SHA
        r2 = vapplied(self.w, ops=ops2)
        self.assertEqual(status(r2, "INV-14"), "FAIL")
        self.assertTrue(evidence(r2, "INV-14")["refs_deleted"])


# --------------------------------------------------------------------------------------
# 15-17: classification proofs
# --------------------------------------------------------------------------------------

class ClassificationProofs(unittest.TestCase):
    """Evidence-gated dispositions: generated, ambiguous, main-behavior change."""

    def test_15_generated_exclusion_needs_evidence(self) -> None:
        w = pre_world()
        gen = worktree_cand(w["before"], "cosmos-check-gen")
        self.assertEqual(gen["disposition"], C.EPHEMERAL_GENERATED)
        citation = gen["evidence"].get("generator", "")
        self.assertRegex(citation, r"^tools/cosmos_check_runner\.py:\d+$")
        res = vpre(w)
        self.assertEqual(status(res, "INV-15"), "PASS")
        self.assertEqual(evidence(res, "INV-15")["generated_exclusions"], 1)
        # without the generator marker file the exclusion is impossible and the
        # generated worktree falls back to preservation by bias
        w2 = nomarker_world()
        gen2 = worktree_cand(w2["before"], "cosmos-check-gen")
        self.assertEqual(gen2["disposition"], C.NEEDS_PRESERVATION,
                         "generated exclusion requires the generator evidence")
        res2 = vpre(w2)
        self.assertEqual(status(res2, "INV-15"), "PASS")  # zero exclusions
        self.assertEqual(evidence(res2, "INV-15")["generated_exclusions"], 0)
        # adversarial: a citation pointing at a missing generator file
        d = copy.deepcopy(w["before"])
        worktree_cand(d, "cosmos-check-gen")["evidence"]["generator"] = \
            "does/not/exist.py:1"
        r = vpre(w, before=d)
        self.assertEqual(status(r, "INV-15"), "FAIL")
        self.assertTrue(evidence(r, "INV-15")["violations"])

    def test_16_ambiguous_is_preserved(self) -> None:
        w = noorigin_world()
        amb = [x for x in w["before"]["candidates"]
               if x["disposition"] == C.AMBIGUOUS_REQUIRES_PRESERVATION]
        self.assertGreater(len(amb), 0, "no origin => reachability is ambiguous")
        res = vapplied(w, expect_pushed=False)
        self.assertEqual(status(res, "INV-16"), "PASS")
        ev = evidence(res, "INV-16")
        self.assertEqual(ev["ambiguous_candidates"], len(amb))
        self.assertEqual(ev["violations"], [])
        # adversarial: an ambiguous candidate whose claimed target is not what
        # its planned unit tag resolves to (c1 is a real object, pinned by no
        # tag named after main) — a fake sha would only prove git rejects it
        d = copy.deepcopy(w["masked"])
        cand(d, "local_branch:main")["preserve"]["target"] = w["c1"]
        r = vapplied(w, before=d, expect_pushed=False)
        self.assertEqual(status(r, "INV-16"), "FAIL")
        self.assertTrue(evidence(r, "INV-16")["violations"])

    def test_17_no_main_behavior_change(self) -> None:
        w = feat_world()
        res = C.verify(w["repo"], ops=None, base=w["c2"],
                       allowlist=C.DEFAULT_ALLOWLIST)
        self.assertEqual(status(res, "INV-17"), "PASS", evidence(res, "INV-17"))
        ev = evidence(res, "INV-17")
        self.assertTrue(ev["main_unchanged"])
        self.assertEqual(set(ev["diff_files"]), set(C.DEFAULT_ALLOWLIST))
        # adversarial: HEAD changes outside the allowlist
        r2 = C.verify(w["repo"], ops=None, base=w["c2"], allowlist=())
        self.assertEqual(status(r2, "INV-17"), "FAIL")
        self.assertTrue(evidence(r2, "INV-17")["outside_allowlist"])
        # adversarial: main itself moved
        r3 = C.verify(w["repo"], ops=None, base=w["c1"],
                      allowlist=C.DEFAULT_ALLOWLIST)
        self.assertEqual(status(r3, "INV-17"), "FAIL")
        self.assertFalse(evidence(r3, "INV-17")["main_unchanged"])


# --------------------------------------------------------------------------------------
# 18-24: assurance proofs (applied world)
# --------------------------------------------------------------------------------------

class AssuranceProofs(unittest.TestCase):
    """Invariant assurance: refs resolve, zero vulnerable, deterministic, covered."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.w = applied_world()
        cls.res = vapplied(cls.w)
        if cls.res["verdict"] != "PASS":
            raise AssertionError(
                f"applied fixture must verify green: {cls.res['reasons']}")

    def test_18_ref_resolves_to_claimed_object(self) -> None:
        self.assertEqual(status(self.res, "INV-18"), "PASS")
        ev = evidence(self.res, "INV-18")
        self.assertEqual(ev["planned_tags"], 9)
        self.assertEqual(ev["snapshots"], 1)
        self.assertEqual(ev["violations"], [])
        # adversarial: a unit whose claimed target is not what its tag resolves
        # to (c1 is a real object; the doctored target moves the owner tag
        # while the real unit for c3 falls to a candidate whose private tag
        # was never created)
        d = copy.deepcopy(self.w["masked"])
        fc = cand(d, "local_branch:feature-unique")
        fc["preserve"]["target"] = self.w["c1"]
        r = vapplied(self.w, before=d)
        self.assertEqual(status(r, "INV-18"), "FAIL")
        self.assertTrue(evidence(r, "INV-18")["violations"])

    def test_19_vulnerable_after_zero(self) -> None:
        self.assertEqual(status(self.res, "INV-19"), "PASS")
        ev = evidence(self.res, "INV-19")
        self.assertEqual(ev["vulnerable_after"], 0)
        self.assertEqual(ev["vulnerable_candidates_after"], 0)
        # adversarial: one candidate classified vulnerable after apply
        d = copy.deepcopy(self.w["after"])
        cand(d, "local_branch:feature-unique")["disposition"] = C.NEEDS_PRESERVATION
        r = vapplied(self.w, after=d)
        self.assertEqual(status(r, "INV-19"), "FAIL")
        self.assertIn("local_branch:feature-unique",
                      evidence(r, "INV-19")["sample"])

    def test_20_deterministic_rerun(self) -> None:
        self.assertEqual(status(self.res, "INV-20"), "PASS")
        ev = evidence(self.res, "INV-20")
        self.assertTrue(ev["before_identical"])
        self.assertTrue(ev["after_identical"])
        # adversarial: a doctored census snapshot differs from a fresh rescan
        d = copy.deepcopy(self.w["masked"])
        d["counts"]["total"] += 1
        r = vapplied(self.w, before=d)
        self.assertEqual(status(r, "INV-20"), "FAIL")
        self.assertFalse(evidence(r, "INV-20")["before_identical"])

    def test_21_reflog_closure_covered(self) -> None:
        self.assertEqual(status(self.res, "INV-21"), "PASS")
        ev = evidence(self.res, "INV-21")
        self.assertGreaterEqual(ev["closure_commits"], 2)
        self.assertEqual(ev["uncovered_count"], 0)
        self.assertEqual(ev["uncovered"], [])
        # adversarial: reclassifying the reflog-only tips removes their targets
        # from the preservation plan, leaving the closure uncovered
        d = copy.deepcopy(self.w["masked"])
        for x in d["candidates"]:
            if x["kind"] == C.KIND_REFLOG_COMMIT:
                x["disposition"] = C.SAFE_REMOTE_REF
        r = vapplied(self.w, before=d)
        self.assertEqual(status(r, "INV-21"), "FAIL")
        self.assertGreaterEqual(evidence(r, "INV-21")["uncovered_count"], 2)

    def test_22_preservation_tags_reach_remote(self) -> None:
        w = unpushed_world()
        r = vapplied(w, expect_pushed=True)
        self.assertEqual(status(r, "INV-22"), "FAIL")
        self.assertIn("INV-22", r["reasons"])
        self.assertTrue(evidence(r, "INV-22")["missing_on_origin"])
        # the documented bypass is a note, not a silent pass
        r2 = vapplied(w, expect_pushed=False)
        self.assertEqual(status(r2, "INV-22"), "PASS")
        self.assertIn("note", evidence(r2, "INV-22"))
        # on the pushed world every planned tag is on the exact remote
        self.assertEqual(status(self.res, "INV-22"), "PASS")
        ev = evidence(self.res, "INV-22")
        self.assertEqual(ev["preservation_tags"], 10)
        self.assertEqual(ev["missing_on_origin"], [])

    def test_23_preservation_ref_naming_conformance(self) -> None:
        self.assertEqual(status(self.res, "INV-23"), "PASS")
        ev = evidence(self.res, "INV-23")
        self.assertEqual(ev["tags_checked"], 10)
        self.assertEqual(ev["violations"], [])
        # adversarial: a unit tag outside the reserved lc1.7 prefix
        d = copy.deepcopy(self.w["masked"])
        fc = cand(d, "local_branch:feature-unique")
        sha12 = fc["preserve"]["defining_sha"][:12]
        fc["preserve"]["tag"] = f"preserve/lc1.8-branch-feature-unique-{sha12}"
        r = vapplied(self.w, before=d)
        self.assertEqual(status(r, "INV-23"), "FAIL")
        self.assertTrue(evidence(r, "INV-23")["violations"])

    def test_24_disposition_completeness_with_proof(self) -> None:
        self.assertEqual(status(self.res, "INV-24"), "PASS")
        ev = evidence(self.res, "INV-24")
        self.assertEqual(ev["candidates_checked"], TOTAL_CANDIDATES)
        self.assertEqual(ev["violations"], [])
        # adversarial: unknown disposition
        d = copy.deepcopy(self.w["masked"])
        d["candidates"][0]["disposition"] = "NOT_A_DISPOSITION"
        r = vapplied(self.w, before=d)
        self.assertEqual(status(r, "INV-24"), "FAIL")
        self.assertTrue(any("unknown disposition" in v for v in
                            evidence(r, "INV-24")["violations"]))
        # adversarial: a disposition missing its mandatory proof key
        d2 = copy.deepcopy(self.w["masked"])
        c0 = d2["candidates"][0]
        c0["evidence"].pop(C.DISPOSITION_PROOF_KEYS[c0["disposition"]], None)
        r2 = vapplied(self.w, before=d2)
        self.assertEqual(status(r2, "INV-24"), "FAIL")
        self.assertTrue(any("missing proof" in v for v in
                            evidence(r2, "INV-24")["violations"]))
        # adversarial: vulnerable candidate without a preservation plan
        d3 = copy.deepcopy(self.w["masked"])
        c1 = d3["candidates"][0]
        c1["disposition"] = C.NEEDS_PRESERVATION
        c1["preserve"] = None
        r3 = vapplied(self.w, before=d3)
        self.assertEqual(status(r3, "INV-24"), "FAIL")
        self.assertTrue(any("without preservation" in v for v in
                            evidence(r3, "INV-24")["violations"]))


# --------------------------------------------------------------------------------------
# 25-26: committed artifact + non-commit edge
# --------------------------------------------------------------------------------------

class ArtifactAndEdgeProofs(unittest.TestCase):

    @unittest.skipUnless(
        ARTIFACT_PATH.exists(),
        "artifact is generated after focused run 1; the committed artifact is "
        "validated by the ratchet, CI and --verify-artifact")
    def test_25_committed_artifact(self) -> None:
        art = json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(art["schema"], C.SCHEMA_ARTIFACT)
        self.assertEqual(art["work_unit"], "LC1.7")
        # every mandated proof in this suite, by exact name
        names = all_test_names()
        for proof_id, _title, test_name, _inv in C.PROOFS:
            self.assertIn(test_name, names,
                          f"{proof_id} references unknown test {test_name}")
        # proofs and invariants recorded complete and green
        self.assertEqual(set(art["adversarial_tests"]),
                         {p[0] for p in C.PROOFS})
        self.assertTrue(all(t["status"] == "PASS"
                            for t in art["adversarial_tests"].values()))
        self.assertEqual(set(art["invariants"]), set(C.INVARIANT_TITLES))
        self.assertTrue(all(i["status"] == "PASS"
                            for i in art["invariants"].values()))
        # counts and mappings
        counts = art["counts"]
        self.assertEqual(counts["vulnerable_after"], 0)
        self.assertEqual(counts["ambiguous_after"], 0)
        self.assertEqual(art["no_loss_proof"]["unexplained_vulnerable_candidates"], 0)
        self.assertEqual(art["no_loss_proof"]["invariant_failures_after"], 0)
        self.assertEqual(len(art["preservation_mappings"]),
                         counts["vulnerable_candidates_before"])
        # canonical base of this work unit
        self.assertEqual(art["source"]["base"], LC17_BASE)
        self.assertEqual(art["verification"]["verify_verdict"], "PASS")
        self.assertEqual(art["verification"]["verify_reasons"], [])
        self.assertIn("OK", art["verification"]["focused_tests"].get("run1") or "")
        self.assertTrue(art["scope_exclusions"])
        self.assertTrue(any("LC1.8" in s for s in art["scope_exclusions"]))
        deviation = art["preservation_mechanism"]["deviation"].lower()
        self.assertIn("tag", deviation)
        self.assertIn("branches-ignore", deviation)
        # intermediate artifacts (run1 embedded only) are structural-only
        focused = art["verification"]["focused_tests"]
        run2 = focused.get("run2")
        if run2:
            self.assertIn("OK", run2)
            self.assertIs(focused.get("passed"), True)
            # live self-verification only in the authoritative local environment
            # (CI has no apply-ops handoff and no local dirty/worktree state)
            if C.load_ops(REPO) is not None:
                out = C.verify_artifact(REPO)
                self.assertEqual(out["verdict"], "PASS", out["reasons"])

    def test_26_noncommit_tree_preserved(self) -> None:
        w = applied_world()
        cid = f"{C.KIND_NONSTANDARD_REF}:{CODEX_TREE_REF}"
        tree_sha = w["trees"]["c1"]
        self.assertEqual(git(w["repo"], "cat-file", "-t", tree_sha).stdout.strip(),
                         "tree")
        # pre-apply: a non-commit object cannot prove reachability or uniqueness
        # -> preserved by bias (NEEDS), target = the exact object
        pre = cand(w["before"], cid)
        self.assertEqual(pre["disposition"], C.NEEDS_PRESERVATION)
        self.assertEqual(pre["evidence"].get("objecttype"), "tree")
        self.assertIsNone(pre["reach_sha"])
        self.assertEqual(pre["preserve"]["target"], tree_sha)
        # post-apply: covered by a tag that pins the *tree*, not a containing ref
        post = cand(w["after"], cid)
        self.assertEqual(post["disposition"], C.SAFE_DURABLE_PRESERVATION)
        self.assertTrue(post["evidence"].get("preserved_by"))
        # the tag resolves to the tree and reached the exact remote
        unit = next(u for u in C.plan(w["before"])["tags"]
                    if u["target"] == tree_sha)
        self.assertEqual(C._rev_parse(w["repo"], f"refs/tags/{unit['tag']}"),
                         tree_sha)
        remote = {t["ref"]: t["sha"] for t in C._origin_state(w["repo"])["tags"]}
        self.assertEqual(remote.get(f"refs/tags/{unit['tag']}"), tree_sha)


if __name__ == "__main__":
    unittest.main()
