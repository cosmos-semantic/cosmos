"""Tests for the branch audit tool (tools/cosmos_branch_audit.py), Wave 1's
answer to "what is on the remote that main does not have, and how old is
it?" -- the literal unmerged-branches risk this program exists to close.

`classify()` is pure and tested directly. Everything that reads real git
state (`branch_status`, `list_remote_branches`, `branch_audit_report`) is
exercised against a real throwaway bare "origin" + working clone, matching
this project's hermetic-test convention of using real git rather than
mocking it.
"""
from __future__ import annotations

from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_branch_audit as audit


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, f"git {args} failed: {result.stderr}"
    return result


def _commit(cwd: Path, message: str, *, filename: str = "file.txt", content: str = "x",
            iso_date: str | None = None) -> None:
    (cwd / filename).write_text(content, encoding="utf-8")
    _run("add", filename, cwd=cwd)
    import os
    env = os.environ.copy()
    if iso_date:
        # Always pass an explicit UTC offset. A bare "YYYY-MM-DDTHH:MM:SS"
        # is ambiguous -- git's own interpretation of a missing offset is
        # not guaranteed identical across versions/environments, so a
        # hermetic test must never rely on it (this was the actual root
        # cause of a real, CI-reproducible failure on one git version).
        stamped = iso_date if ("+" in iso_date or iso_date.endswith("Z")) else f"{iso_date}+00:00"
        env["GIT_AUTHOR_DATE"] = stamped
        env["GIT_COMMITTER_DATE"] = stamped
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=str(cwd), capture_output=True,
                    text=True, timeout=30, env=env, check=True)


class ClassifyTests(unittest.TestCase):
    def test_merged_branch_is_merged_stale(self):
        status = {"merged": True, "age_days": 400}
        self.assertEqual(audit.classify(status, stale_days=14), "merged_stale")

    def test_unmerged_old_branch_is_unmerged_stale(self):
        status = {"merged": False, "age_days": 30}
        self.assertEqual(audit.classify(status, stale_days=14), "unmerged_stale")

    def test_unmerged_recent_branch_is_active(self):
        status = {"merged": False, "age_days": 1}
        self.assertEqual(audit.classify(status, stale_days=14), "active")

    def test_unknown_age_is_never_flagged_stale(self):
        status = {"merged": False, "age_days": None}
        self.assertEqual(audit.classify(status, stale_days=14), "active")


class ParseGitIsoDateTests(unittest.TestCase):
    """Regression coverage for a real, CI-reproduced bug: git's strict-ISO
    %aI represents a UTC offset as a trailing "Z" on some git versions
    (observed: git 2.55) and as "+00:00" on others (observed: git 2.43) for
    the exact same commit. Python's datetime.fromisoformat only accepts "Z"
    from 3.11 onward, so on 3.10 a "Z"-suffixed date silently failed to
    parse, age_days fell back to None, and a genuinely years-old unmerged
    branch was misclassified as "active" -- CI caught this on the 3.10
    matrix leg three times before the actual data (not a guess) pinned it
    down via diagnostic output."""

    def test_z_suffix_parses(self):
        parsed = audit._parse_git_iso_date("2020-01-01T00:00:00Z")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.year, 2020)

    def test_explicit_offset_parses(self):
        parsed = audit._parse_git_iso_date("2020-01-01T00:00:00+00:00")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.year, 2020)

    def test_z_suffix_and_explicit_offset_agree(self):
        self.assertEqual(
            audit._parse_git_iso_date("2020-01-01T00:00:00Z"),
            audit._parse_git_iso_date("2020-01-01T00:00:00+00:00"),
        )

    def test_non_utc_offset_with_z_elsewhere_in_string_is_unaffected(self):
        # A naive "Z" -> "+00:00" replace must not corrupt a non-UTC offset;
        # there is no "Z" in a "-05:00"-style string to begin with, but this
        # guards the replacement stays a suffix normalization, not a blind
        # string mutation, should the format ever gain a "Z" elsewhere.
        parsed = audit._parse_git_iso_date("2020-01-01T00:00:00-05:00")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.utcoffset().total_seconds(), -5 * 3600)

    def test_garbage_returns_none_not_raise(self):
        self.assertIsNone(audit._parse_git_iso_date("not-a-date"))


class RealGitRepoTests(unittest.TestCase):
    """Builds a real bare 'origin' and a working clone, so audit logic is
    proven against actual git plumbing rather than a mocked shape."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cosmos-branch-audit-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.bare = root / "origin.git"
        self.clone = root / "clone"
        _run("init", "-q", "--bare", str(self.bare), cwd=root)

        _run("clone", "-q", str(self.bare), str(self.clone), cwd=root)
        _run("config", "user.name", "Cosmos Test", cwd=self.clone)
        _run("config", "user.email", "cosmos@example.invalid", cwd=self.clone)
        _commit(self.clone, "initial", iso_date="2026-09-01T00:00:00")
        _run("branch", "-M", "main", cwd=self.clone)
        _run("push", "-q", "-u", "origin", "main", cwd=self.clone)

    def make_branch(self, name: str, *, from_ref: str = "main", commit_iso: str, unique: bool = True) -> None:
        _run("checkout", "-q", "-b", name, from_ref, cwd=self.clone)
        if unique:
            safe_name = name.replace("/", "-")
            _commit(self.clone, f"work on {name}", filename=f"{safe_name}.txt", content=name, iso_date=commit_iso)
        _run("push", "-q", "-u", "origin", name, cwd=self.clone)
        _run("checkout", "-q", "main", cwd=self.clone)

    def test_no_git_repo_is_unavailable(self):
        empty = Path(self.temp.name) / "not-a-repo"
        empty.mkdir()
        report = audit.branch_audit_report(empty)
        self.assertFalse(report["available"])
        self.assertIn("not a git repository", report["reason"])

    def test_git_repo_without_origin_is_unavailable(self):
        lone = Path(self.temp.name) / "lone"
        lone.mkdir()
        _run("init", "-q", cwd=lone)
        report = audit.branch_audit_report(lone, do_fetch=False)
        self.assertFalse(report["available"])
        self.assertIn("no 'origin' remote", report["reason"])

    def test_default_branch_is_detected(self):
        self.assertEqual(audit.default_branch(self.clone), "main")

    def test_merged_branch_is_reported_merged_stale(self):
        # A branch merged back into main via a fast-forward push has no
        # unique commits ahead of main -- 'merged'.
        _run("checkout", "-q", "-b", "feature/merged", "main", cwd=self.clone)
        _run("push", "-q", "-u", "origin", "feature/merged", cwd=self.clone)
        _run("checkout", "-q", "main", cwd=self.clone)

        report = audit.branch_audit_report(self.clone, do_fetch=False, stale_days=14)
        self.assertTrue(report["available"])
        names = {b["branch"] for b in report["merged_stale"]}
        self.assertIn("feature/merged", names)

    def test_unmerged_old_branch_is_reported_unmerged_stale(self):
        old_iso = "2020-01-01T00:00:00"
        self.make_branch("feature/old-unmerged", commit_iso=old_iso)

        # Diagnostic ahead of the assertions: this environment has shown a
        # CI-only, non-locally-reproducible discrepancy here (see git blame /
        # the PR this landed in). Surface the raw git date and the tool's own
        # computed status unconditionally so a future CI-only failure carries
        # the evidence needed to root-cause it, instead of a bare mismatch.
        raw_log = _run("log", "-1", "--format=%aI|%ai|%ad", "origin/feature/old-unmerged", cwd=self.clone).stdout
        raw_status = audit.branch_status(self.clone, "feature/old-unmerged", default="main")
        print(f"\n[diagnostic] git log raw dates (aI|ai|ad): {raw_log!r}")
        print(f"[diagnostic] branch_status(): {raw_status!r}")

        report = audit.branch_audit_report(self.clone, do_fetch=False, stale_days=14)
        self.assertTrue(report["available"])
        all_buckets = {
            b["branch"]: (bucket_name, b)
            for bucket_name in ("merged_stale", "unmerged_stale", "active")
            for b in report[bucket_name]
        }
        self.assertIn("feature/old-unmerged", all_buckets,
                       f"branch missing from every bucket entirely; full report: {report!r}")
        actual_bucket, entry = all_buckets["feature/old-unmerged"]
        self.assertEqual(actual_bucket, "unmerged_stale",
                          f"landed in {actual_bucket!r} instead; entry={entry!r}; raw git date={raw_log!r}")
        self.assertEqual(entry["merged"], False)
        self.assertGreater(entry["age_days"], 14)
        self.assertEqual(entry["ahead_of_default"], 1)

    def test_unmerged_recent_branch_is_active(self):
        import datetime
        recent_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        self.make_branch("feature/recent", commit_iso=recent_iso)

        report = audit.branch_audit_report(self.clone, do_fetch=False, stale_days=14)
        names = {b["branch"] for b in report["active"]}
        self.assertIn("feature/recent", names)

    def test_never_mutates_any_branch(self):
        old_iso = "2020-01-01T00:00:00"
        self.make_branch("feature/should-be-untouched", commit_iso=old_iso)
        before = _run("rev-parse", "origin/feature/should-be-untouched", cwd=self.clone).stdout.strip()

        audit.branch_audit_report(self.clone, do_fetch=False, stale_days=14)

        after = _run("rev-parse", "origin/feature/should-be-untouched", cwd=self.clone).stdout.strip()
        self.assertEqual(before, after)
        # The branch must still exist on the remote -- audit never deletes.
        remote_branches = _run("branch", "-r", "--format=%(refname:short)", cwd=self.clone).stdout
        self.assertIn("origin/feature/should-be-untouched", remote_branches)

    def test_render_summary_mentions_counts(self):
        old_iso = "2020-01-01T00:00:00"
        self.make_branch("feature/old-unmerged", commit_iso=old_iso)
        report = audit.branch_audit_report(self.clone, do_fetch=False, stale_days=14)
        summary = audit.render_summary(report)
        self.assertIn("unmerged and stale", summary)
        self.assertIn("feature/old-unmerged", summary)

    def test_render_summary_handles_unavailable(self):
        summary = audit.render_summary({"available": False, "reason": "no 'origin' remote configured"})
        self.assertIn("unavailable", summary)


if __name__ == "__main__":
    unittest.main()
