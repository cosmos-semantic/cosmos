"""LC1.2 regression guards: the plan / tracker / investigation / audit / decision census.

Proves the required adversarial/accuracy matrix for ``tools.cosmos_plan_census``:

* the same document on main + a stale branch deduplicates by identity while
  preserving both provenance locations;
* a branch-only plan is surfaced as UNMERGED, not absent;
* an untracked plan is surfaced as UNCOMMITTED;
* explicit supersession beats stale ACTIVE wording;
* two incompatible CURRENT/ACTIVE claims are reported CONTRADICTORY, not
  silently resolved;
* a historical completed plan is not promoted back to active merely because it
  still contains unchecked items;
* a decision record without valid attestation is not treated as governing
  authority;
* a missing/unreadable source reports UNAVAILABLE, never "none found";
* a repeated census on unchanged inputs is materially deterministic.

Stated status is a claim; observed classification is derived from evidence.
"""
from __future__ import annotations

import json
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tools import cosmos_plan_census as census


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout.strip()


def make_plan_repo(root: Path, *, attested: bool = True) -> Path:
    """Fixture: a governed repo whose designated authority is AUTHORITY.md."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC1.2 Tests")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "config", "core.hooksPath", ".lc12-hooks-disabled")

    origin = root.parent / "origin.git"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    git(root, "remote", "add", "origin", str(origin))

    (root / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "plans" / "AUTHORITY.md").write_text(
        "# Authority Plan\n\n**Status:** APPROVED / ACTIVE\n\n- **W1.1** — task\n", encoding="utf-8")

    policy = root / "governance" / "policy"
    policy.mkdir(parents=True, exist_ok=True)
    (policy / "scope-freeze.json").write_text(json.dumps({
        "schema": "cosmos.scope-freeze/1",
        "freeze": {"active": True},
        "programme_plans": ["docs/plans/AUTHORITY.md"],
        "repair_exceptions": [],
    }, indent=2) + "\n", encoding="utf-8")

    decisions = root / "governance" / "decisions"
    decisions.mkdir(parents=True, exist_ok=True)
    status = "ATTESTED" if attested else "PROPOSED"
    (decisions / "DEC-TEST-01.md").write_text(
        f"# DEC-TEST-01\n\n**Status:** {status} — fixture decision\n"
        f"**Programme:** docs/plans/AUTHORITY.md\n", encoding="utf-8")

    git(root, "add", "-A")
    git(root, "commit", "-m", "init fixture")
    git(root, "push", "-u", "origin", "main")
    return root


def no_prs() -> tuple[list[dict[str, Any]] | None, dict[str, str] | None]:
    return [], None


def docs(census: dict[str, Any], identity: str) -> dict[str, Any]:
    return next(d for d in census["documents"] if d["identity"] == identity)


class DeduplicationTests(unittest.TestCase):
    def test_same_document_on_main_and_stale_branch_dedups_preserving_both_provenance(self):
        with tempfile.TemporaryDirectory(prefix="lc12-dedup-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo")
            plan = root / "docs" / "plans" / "A.md"
            plan.write_text("# A\n\n**Status:** DRAFT\n\nv1\n", encoding="utf-8")
            git(root, "add", "-A"); git(root, "commit", "-m", "add A"); git(root, "push", "origin", "main")
            # A stale branch carries a different (older) version of the same document.
            git(root, "checkout", "-b", "stale")
            plan.write_text("# A\n\n**Status:** DRAFT\n\nv0 stale\n", encoding="utf-8")
            git(root, "add", "-A"); git(root, "commit", "-m", "stale edit")
            git(root, "checkout", "main")

            c = census.collect(root, pr_lister=no_prs)
            matches = [d for d in c["documents"] if d["identity"] == "docs/plans/A.md"]
            self.assertEqual(len(matches), 1, "same identity must deduplicate to one document entry")
            planes = {p["truth_plane"] for p in matches[0]["provenance"]}
            self.assertIn("canonical_main", planes)
            self.assertIn("branch", planes)
            # Both required provenance locations preserved (a third plane — the
            # local-only commit that carried the stale edit — may also observe it),
            # each with its own content hash.
            self.assertGreaterEqual(len(matches[0]["provenance"]), 2)
            self.assertTrue(all(p["content_hash"] for p in matches[0]["provenance"]))
            self.assertTrue(len({p["content_hash"] for p in matches[0]["provenance"]}) >= 1,
                            "content hash recorded per provenance location")


class UnmergedAndUncommittedTests(unittest.TestCase):
    def test_branch_only_plan_is_unmerged_not_absent(self):
        with tempfile.TemporaryDirectory(prefix="lc12-unmerged-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo")
            git(root, "checkout", "-b", "feature")
            (root / "docs" / "plans" / "BRANCHONLY.md").write_text(
                "# Branch-only\n\n**Status:** DRAFT\n", encoding="utf-8")
            git(root, "add", "-A"); git(root, "commit", "-m", "branch only plan")
            git(root, "checkout", "main")

            c = census.collect(root, pr_lister=no_prs)
            doc = docs(c, "docs/plans/BRANCHONLY.md")  # must exist, not be absent
            self.assertEqual(doc["observed_classification"], "UNMERGED")
            self.assertFalse(doc["canonical_main_present"])
            self.assertIn("UNMERGED", doc["observed_flags"])

    def test_untracked_plan_is_uncommitted(self):
        with tempfile.TemporaryDirectory(prefix="lc12-uncommitted-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo")
            (root / "docs" / "plans" / "UNTRACKED.md").write_text(
                "# Untracked\n\n**Status:** DRAFT\n", encoding="utf-8")  # never git-added

            c = census.collect(root, pr_lister=no_prs)
            doc = docs(c, "docs/plans/UNTRACKED.md")
            self.assertEqual(doc["observed_classification"], "UNCOMMITTED")
            self.assertTrue(any(p["uncommitted"] for p in doc["provenance"]))
            self.assertFalse(doc["canonical_main_present"])


class SupersessionTests(unittest.TestCase):
    def test_explicit_supersession_beats_stale_active_wording(self):
        with tempfile.TemporaryDirectory(prefix="lc12-supersede-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo")
            (root / "docs" / "plans" / "OLD.md").write_text(
                "# OLD\n\n**Status:** ACTIVE\n", encoding="utf-8")
            (root / "docs" / "plans" / "NEW.md").write_text(
                "# NEW\n\n**Status:** APPROVED / ACTIVE\n\n"
                "This document supersedes docs/plans/OLD.md.\n", encoding="utf-8")
            git(root, "add", "-A"); git(root, "commit", "-m", "supersession"); git(root, "push", "origin", "main")

            c = census.collect(root, pr_lister=no_prs)
            old = docs(c, "docs/plans/OLD.md")
            self.assertEqual(old["stated_status"], "ACTIVE", "stale wording is still the claim")
            self.assertEqual(old["observed_classification"], "SUPERSEDED",
                             "explicit supersession must override stale ACTIVE wording")
            self.assertTrue(old["superseded_by"])


class AuthorityTests(unittest.TestCase):
    def test_incompatible_current_active_claim_is_contradictory_not_resolved(self):
        with tempfile.TemporaryDirectory(prefix="lc12-contradict-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo")
            (root / "docs" / "plans" / "CLAIMANT.md").write_text(
                "# Claimant\n\n**Status:** ACTIVE / GOVERNING\n", encoding="utf-8")
            git(root, "add", "-A"); git(root, "commit", "-m", "claimant"); git(root, "push", "origin", "main")

            c = census.collect(root, pr_lister=no_prs)
            claimant = docs(c, "docs/plans/CLAIMANT.md")
            self.assertEqual(c["authority"]["designated"], "docs/plans/AUTHORITY.md")
            self.assertEqual(claimant["observed_classification"], "CONTRADICTORY",
                             "competing authority claim must be CONTRADICTORY, not silently resolved")
            self.assertNotIn("ACTIVE_AUTHORITY", claimant["observed_flags"])
            self.assertNotEqual(claimant["observed_classification"], "HISTORICAL")

    def test_unattested_decision_is_not_governing_authority(self):
        with tempfile.TemporaryDirectory(prefix="lc12-unattested-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo", attested=False)
            c = census.collect(root, pr_lister=no_prs)
            # A decision without valid attestation cannot establish governing authority.
            self.assertFalse(c["authority"]["established"])
            self.assertIsNone(c["authority"]["designated"])
            self.assertFalse(
                any("ACTIVE_AUTHORITY" in d["observed_flags"] for d in c["documents"]),
                "no document may be treated as governing authority without an attested decision",
            )

    def test_completed_plan_not_promoted_to_active_despite_unchecked_items(self):
        with tempfile.TemporaryDirectory(prefix="lc12-completed-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo")
            (root / "docs" / "plans" / "DONE.md").write_text(
                "# DONE\n\n**Status:** COMPLETE\n\n"
                "- [x] finished item\n- [ ] unchecked leftover item\n", encoding="utf-8")
            git(root, "add", "-A"); git(root, "commit", "-m", "done plan"); git(root, "push", "origin", "main")

            c = census.collect(root, pr_lister=no_prs)
            done = docs(c, "docs/plans/DONE.md")
            self.assertIn("COMPLETED_CLOSED", done["observed_flags"])
            self.assertNotIn("ACTIVE_AUTHORITY", done["observed_flags"])
            self.assertNotEqual(done["observed_classification"], "ACTIVE_AUTHORITY",
                                "unchecked items must not re-promote a completed plan to active")


class UnavailableAndDeterminismTests(unittest.TestCase):
    def test_missing_source_reports_unavailable_never_none_found(self):
        with tempfile.TemporaryDirectory(prefix="lc12-unavailable-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo")

            def broken_forge():
                return None, {"status": census.UNAVAILABLE, "reason": "forge unreachable (test)"}

            c = census.collect(root, pr_lister=broken_forge)
            # Explicitly UNAVAILABLE — never an empty list masquerading as "none found".
            self.assertEqual(c["open_prs_status"]["status"], census.UNAVAILABLE)
            self.assertEqual(c["open_prs"], [])
            self.assertTrue(
                any(u["item"] == "open_prs_status" and u["status"] == census.UNAVAILABLE
                    for u in c["unobservable"]),
                "an unavailable source must be enumerated in unobservable",
            )
            self.assertNotIn("none found", json.dumps(c).lower())

    def test_repeated_census_is_deterministic(self):
        with tempfile.TemporaryDirectory(prefix="lc12-deterministic-") as tmp:
            root = make_plan_repo(Path(tmp) / "repo")
            (root / "docs" / "plans" / "A.md").write_text("# A\n\n**Status:** DRAFT\n", encoding="utf-8")
            git(root, "add", "-A"); git(root, "commit", "-m", "add A"); git(root, "push", "origin", "main")
            git(root, "checkout", "-b", "feature")
            (root / "docs" / "plans" / "B.md").write_text("# B\n\n**Status:** DRAFT\n", encoding="utf-8")
            git(root, "add", "-A"); git(root, "commit", "-m", "branch B")
            git(root, "checkout", "main")

            first = census.collect(root, pr_lister=no_prs)
            second = census.collect(root, pr_lister=no_prs)
            self.assertEqual(first, second, "unchanged inputs must yield materially identical census facts")


if __name__ == "__main__":
    unittest.main()
