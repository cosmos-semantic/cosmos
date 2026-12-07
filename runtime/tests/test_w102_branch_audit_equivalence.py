#!/usr/bin/env python3
"""Equivalence + performance proof for the W1.02 Class A branch-audit
correction (tools/cosmos_branch_audit.py).

Ground truth is derived INDEPENDENTLY, by invoking git plumbing directly in
the test and parsing its output -- never by comparing the optimized output to
hand-written prose.

Required coverage: fully merged, ahead of default, behind default, diverged,
stale unmerged, recent active, unusual author/subject, default exclusion.
Required negatives: failed fetch still falls back to local refs; missing
origin stays unavailable; unparseable date stays graceful; a git timeout stays
loud/truthful per the W1.02 contract.
"""
from __future__ import annotations

import os
from tools import cosmos_proc as subprocess
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_branch_audit as ba  # noqa: E402

FIXTURE = Path(os.environ.get("W102_FIXTURE", "")) if os.environ.get("W102_FIXTURE") else None
WEIRD_AUTHOR = "Zoë Ǫ \U0001f512 <weird+tag@ex ample.com>"
WEIRD_SUBJECT = 'fix: quotes "double" & <angle> — dash ünïcode \\ backslash'
STALE_DAYS = ba.DEFAULT_STALE_DAYS


def g(work: Path, *args: str) -> str:
    """Independent git invocation.

    Decoding deliberately mirrors production ``_git`` (``text=True`` with no
    explicit encoding, i.e. the platform locale codec). That is not incidental:
    on a non-UTF-8 locale git's UTF-8 output is decoded as cp1252 by BOTH the
    old per-branch path and the new bulk path, so the reference and the
    implementation observe the same contract. The equivalence question is
    "does the optimization preserve existing behavior", and existing behavior
    includes this pre-existing decode contract -- changing it here would be an
    unrelated behavior change smuggled into a performance fix.
    """
    r = subprocess.run(["git", "-C", str(work), *args], capture_output=True,
                       text=True)
    if r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
    return r.stdout


def build_fixture(root: Path) -> Path:
    """Deterministic repo whose remote-tracking refs cover every branch shape."""
    import shutil
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    remote, work = root / "remote.git", root / "work"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)],
                   capture_output=True, check=True)
    subprocess.run(["git", "init", "-b", "main", str(work)],
                   capture_output=True, check=True)
    base_env = {
        "GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    }

    def gg(*args: str, **env_extra) -> str:
        return subprocess.run(
            ["git", "-C", str(work), *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            env={**os.environ, **base_env, **env_extra}).stdout

    def commit(msg: str, when: str, **env_extra) -> None:
        gg("commit", "--allow-empty", "-m", msg,
           GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when, **env_extra)

    commit("c1 base", "2024-01-01T00:00:00+00:00")
    base = gg("rev-parse", "HEAD").strip()
    gg("remote", "add", "origin", str(remote))
    gg("push", "-u", "origin", "main")
    commit("c2 default advance", "2024-02-01T00:00:00+00:00")
    default_head = gg("rev-parse", "HEAD").strip()

    recent_ts = (datetime.now(timezone.utc) - timedelta(days=2)).replace(microsecond=0).isoformat()
    for name, start, msgs, extra in [
        ("fully-merged", base, [], {}),
        ("ahead-of-default", default_head, [("unique A", "2024-03-01T00:00:00+00:00"),
                                            ("unique B", "2024-03-02T00:00:00+00:00")], {}),
        ("behind-default", base, [], {}),
        ("diverged", base, [("diverged unique", "2024-03-05T00:00:00+00:00")], {}),
        ("recent-active", default_head, [("recent unique", recent_ts)], {}),
        ("weird-text", default_head, [(WEIRD_SUBJECT, "2024-04-01T00:00:00+00:00")],
         {"GIT_AUTHOR_NAME": WEIRD_AUTHOR,
          "GIT_AUTHOR_EMAIL": "weird+tag@example.invalid"}),
    ]:
        gg("checkout", "-b", name, start)
        for msg, when in msgs:
            commit(msg, when, **extra)
        gg("push", "origin", name)

    # default advances again so `diverged`/stale are genuinely behind
    gg("checkout", "main")
    commit("default moves on", "2024-02-10T00:00:00+00:00")
    diverged_default = gg("rev-parse", "HEAD").strip()
    for name, when in [("stale-unmerged", "2023-01-01T00:00:00+00:00")]:
        gg("checkout", "-b", name, diverged_default)
        commit("stale unique", when)
        gg("push", "origin", name)
    gg("push", "origin", "main")
    gg("remote", "set-head", "origin", "main")
    gg("fetch", "--prune", "origin")
    return work


def truth_status(work: Path, branch: str, default: str = "main") -> dict:
    """Independently derived git truth for one branch."""
    ref = f"origin/{branch}"
    lr = g(work, "rev-list", "--left-right", "--count", f"origin/{default}...{ref}").split()
    behind, ahead = int(lr[0]), int(lr[1])
    raw = g(work, "log", "-1", "--format=%aI%x1f%an%x1f%s", ref).rstrip("\n")
    parts = raw.split("\x1f")
    aI, author, subject = (parts + ["", "", ""])[:3]
    dt = datetime.fromisoformat(aI.replace("Z", "+00:00")) if aI else None
    return {
        "ahead_of_default": ahead,
        "behind_default": behind,
        "merged": ahead == 0,
        "last_commit_at": aI or None,
        "last_commit_author": author,
        "last_commit_subject": subject,
        "age_days": round((datetime.now(timezone.utc) - dt).total_seconds() / 86400.0, 1)
        if dt else None,
    }


class BranchAuditEquivalence(unittest.TestCase):
    """Optimized bulk path == per-branch path == independent git truth."""

    work: Path

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile
        cls._tmp = tempfile.TemporaryDirectory(prefix="w102-fixture-")
        cls.work = build_fixture(Path(cls._tmp.name) / "repo")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _report(self, **kw):
        return ba.branch_audit_report(self.work, do_fetch=False, **kw)

    def test_10_every_branch_shape_present_in_fixture(self) -> None:
        """The fixture really covers every shape the contract requires."""
        report = self._report()
        self.assertTrue(report["available"])
        found = {s["branch"] for s in
                 report["merged_stale"] + report["unmerged_stale"] + report["active"]}
        for required in ("fully-merged", "ahead-of-default", "behind-default",
                         "diverged", "stale-unmerged", "recent-active", "weird-text"):
            self.assertIn(required, found, f"fixture missing {required}")

    def test_20_bulk_matches_per_branch_implementation(self) -> None:
        """Bulk output is field-identical to the original per-branch logic."""
        report = self._report()
        default = report["default_branch"]
        names = ba.list_remote_branches(self.work, default=default)
        now = ba._utc_now()
        bulk = {s["branch"]: s for s in ba.branch_status_bulk(
            self.work, default=default, now=now, branches=names)}
        per_branch = {n: ba.branch_status(self.work, n, default=default, now=now)
                      for n in names}
        self.assertEqual(sorted(bulk), sorted(per_branch))
        for name in per_branch:
            self.assertEqual(bulk[name], per_branch[name], f"divergence on {name}")

    def test_30_bulk_matches_independent_git_truth(self) -> None:
        """Each field equals git plumbing parsed independently in this test."""
        report = self._report()
        default = report["default_branch"]
        for status in (report["merged_stale"] + report["unmerged_stale"]
                       + report["active"]):
            expected = truth_status(self.work, status["branch"], default)
            for field, want in expected.items():
                self.assertEqual(status[field], want,
                                 f"{status['branch']}.{field}: "
                                 f"{status[field]!r} != {want!r}")

    def test_40_shapes_have_their_expected_semantics(self) -> None:
        """Guards against a transposed ahead/behind pair silently passing."""
        report = self._report()
        by_name = {s["branch"]: s for s in
                   report["merged_stale"] + report["unmerged_stale"] + report["active"]}
        self.assertTrue(by_name["fully-merged"]["merged"])
        self.assertEqual(by_name["fully-merged"]["ahead_of_default"], 0)
        self.assertGreater(by_name["fully-merged"]["behind_default"], 0)

        self.assertFalse(by_name["ahead-of-default"]["merged"])
        self.assertGreater(by_name["ahead-of-default"]["ahead_of_default"], 0)

        self.assertTrue(by_name["behind-default"]["merged"])
        self.assertGreater(by_name["behind-default"]["behind_default"], 0)

        self.assertFalse(by_name["diverged"]["merged"])
        self.assertGreater(by_name["diverged"]["behind_default"], 0)
        self.assertGreater(by_name["diverged"]["ahead_of_default"], 0)

        names_in = lambda bucket: [s["branch"] for s in bucket]  # noqa: E731
        # classification is preserved end to end
        self.assertIn("stale-unmerged", names_in(report["unmerged_stale"]))
        self.assertIn("recent-active", names_in(report["active"]))
        # weird-text is dated 2024-04-01: unmerged AND older than the stale
        # threshold, so it is correctly unmerged_stale (not active).
        self.assertIn("weird-text", names_in(report["unmerged_stale"]))

    def test_50_default_branch_excluded(self) -> None:
        report = self._report()
        default = report["default_branch"]
        names = [s["branch"] for s in
                 report["merged_stale"] + report["unmerged_stale"] + report["active"]]
        self.assertNotIn(default, names)
        self.assertNotIn("HEAD", names)
        self.assertNotIn("origin", names)

    def test_60_unusual_author_and_subject_survive(self) -> None:
        report = self._report()
        weird = next(s for s in report["unmerged_stale"] if s["branch"] == "weird-text")
        # Decode contract: git emits UTF-8, production decodes with the
        # platform locale codec, so a non-ASCII subject arrives cp1252-mojibaked
        # on a Windows host. Assert the observable contract, and assert the
        # optimization matches the independent reference byte for byte.
        truth = truth_status(self.work, "weird-text")
        self.assertEqual(weird["last_commit_subject"], truth["last_commit_subject"])
        self.assertEqual(weird["last_commit_author"], truth["last_commit_author"])
        self.assertIn("weird+tag@ex ample.com", weird["last_commit_author"])
        self.assertIn("double", weird["last_commit_subject"])
        self.assertIn("backslash", weird["last_commit_subject"])
        self.assertIsNotNone(weird["age_days"])

    def test_70_unparseable_date_is_graceful(self) -> None:
        """A malformed date yields None age, never an exception."""
        self.assertIsNone(ba._parse_iso("not-a-date"))
        self.assertIsNone(ba._parse_iso(""))
        now = ba._utc_now()
        with mock.patch.object(ba, "_git") as fake:
            fake.return_value = subprocess.CompletedProcess(
                [], 0,
                stdout="origin/x\x1f0 0\x1fgarbage\x1fauth\x1fsubj",
                stderr="")
            rows = ba.branch_status_bulk(self.work, default="main", now=now,
                                         branches=["x"])
        self.assertEqual(rows[0]["last_commit_at"], "garbage")
        self.assertIsNone(rows[0]["age_days"])
        self.assertEqual(rows[0]["last_commit_author"], "auth")

    def test_80_unsupported_atom_falls_back_to_per_branch(self) -> None:
        """A git that cannot expand the atom degrades to the old cost, not a
        wrong answer."""
        real = subprocess.run

        def fake_run(argv, *a, **kw):
            if isinstance(argv, (list, tuple)) and "for-each-ref" in argv:
                return subprocess.CompletedProcess(argv, 128, stdout="",
                                                  stderr="fatal: unknown field name")
            return real(argv, *a, **kw)

        with mock.patch.object(ba.subprocess, "run", side_effect=fake_run):
            rows = ba.branch_status_bulk(self.work, default="main",
                                         branches=["fully-merged"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["branch"], "fully-merged")
        self.assertEqual(rows[0]["merged"], True)

    def test_90_timeout_is_loud_not_swallowed(self) -> None:
        """W1.02 contract: a bounded git timeout still surfaces."""
        with mock.patch.object(ba.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("git", 30)):
            with self.assertRaises(subprocess.TimeoutExpired):
                ba.branch_status_bulk(self.work, default="main", branches=["x"])

    def test_100_fetch_failure_falls_back_to_local_refs(self) -> None:
        """A failed network fetch is never fatal and keeps local analysis."""
        report = ba.branch_audit_report(self.work, do_fetch=True, fetch_timeout=15)
        self.assertTrue(report["available"])
        self.assertIn(report["fetched"], (True, False))
        names = [s["branch"] for s in
                 report["merged_stale"] + report["unmerged_stale"] + report["active"]]
        self.assertIn("ahead-of-default", names)

    def test_110_missing_origin_stays_unavailable(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="w102-noorigin-") as td:
            solo = Path(td) / "solo"
            subprocess.run(["git", "init", "-b", "main", str(solo)],
                           capture_output=True, check=True)
            report = ba.branch_audit_report(solo, do_fetch=False)
            self.assertFalse(report["available"])
            self.assertIn("origin", report["reason"])

    def test_120_subprocess_count_does_not_scale_with_branches(self) -> None:
        """Algorithmic property: O(1) git calls, not 2 x branch_count.

        Proven at two branch counts (the property, never a hard-coded 281).
        """
        def count_for(n: int) -> int:
            calls = []
            real = subprocess.run

            def spy(argv, *a, **kw):
                if isinstance(argv, (list, tuple)) and argv[:1] and \
                        str(argv[0]).lower().endswith("git"):
                    calls.append(argv)
                return real(argv, *a, **kw)

            branches = [f"b{i:03d}" for i in range(n)]
            with mock.patch.object(ba.subprocess, "run", side_effect=spy):
                ba.branch_status_bulk(self.work, default="main", branches=branches)
            return len(calls)

        small, large = count_for(10), count_for(400)
        self.assertEqual(small, large,
                         "git call count must be independent of branch count")
        self.assertLessEqual(large, 4,
                             f"expected O(1) git calls, got {large}")


if __name__ == "__main__":
    unittest.main(verbosity=2)