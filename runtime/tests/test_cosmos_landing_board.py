"""Tests for the landing board (tools/cosmos_landing_board.py).

Classification is pure (no network) and tested directly. The GitHub-calling
functions (`fetch_candidates`, `land`, `auto_merge_all`) take injectable
`api`/`paginate` callables so these tests never touch the network or a real
token — matching the project's hermetic-test convention.
"""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from tools import cosmos_landing_board as board

NOW = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)
GOVERNED_GLOBS = ["AGENTS.md", "governance/**", ".github/workflows/**"]
POLICY = board.DEFAULT_POLICY


def _detail(number=1, *, title="feat: thing", draft=False, mergeable_state="clean",
           body="Work-Unit: W1.test\n", updated_hours_ago=1.0, changed_files=2, additions=10, deletions=2,
           html_url=None):
    updated = NOW.timestamp() - updated_hours_ago * 3600
    updated_iso = datetime.fromtimestamp(updated, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"number": number, "title": title, "draft": draft, "mergeable_state": mergeable_state,
            "body": body, "updated_at": updated_iso, "changed_files": changed_files,
            "additions": additions, "deletions": deletions, "html_url": html_url or f"https://x/{number}",
            "head": {"sha": "abc123"}}


def _check(name="cosmos-certification", status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


def _candidate(detail=None, files=None, checks=None):
    return {"detail": detail or _detail(), "files": files if files is not None else ["tools/x.py"],
            "check_runs": checks if checks is not None else [_check()]}


class ClassifyOneTests(unittest.TestCase):
    def test_draft_needs_attention(self):
        result = board.classify_one(_candidate(_detail(draft=True)), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "needs-attention")
        self.assertIn("draft", result["reasons"][0])

    def test_conflict_needs_attention(self):
        result = board.classify_one(_candidate(_detail(mergeable_state="dirty")), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "needs-attention")
        self.assertIn("conflict", result["reasons"][0])

    def test_failing_check_needs_attention(self):
        checks = [_check(), _check(name="test (3.12)", conclusion="failure")]
        result = board.classify_one(_candidate(checks=checks), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "needs-attention")
        self.assertIn("failing", result["reasons"][0])

    def test_pending_check_recent_is_inflight(self):
        checks = [_check(status="in_progress", conclusion=None)]
        result = board.classify_one(_candidate(_detail(updated_hours_ago=0.2), checks=checks), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "in-flight")

    def test_pending_check_stuck_needs_attention(self):
        checks = [_check(status="in_progress", conclusion=None)]
        result = board.classify_one(_candidate(_detail(updated_hours_ago=5), checks=checks), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "needs-attention")
        self.assertIn("still running", result["reasons"][0])

    def test_no_checks_at_all_needs_attention(self):
        result = board.classify_one(_candidate(checks=[]), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "needs-attention")
        self.assertIn("no checks", result["reasons"][0])

    def test_clean_small_no_governed_touch_is_auto_mergeable(self):
        result = board.classify_one(_candidate(), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "merge-candidate")
        self.assertTrue(result["auto_mergeable"], result.get("hold_reasons"))

    def test_governed_path_touch_holds_auto_merge(self):
        result = board.classify_one(_candidate(files=["governance/policy/guard-policy.json"]),
                                    policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "merge-candidate")
        self.assertFalse(result["auto_mergeable"])
        self.assertTrue(any("governed path" in r for r in result["hold_reasons"]))

    def test_oversized_diff_holds_auto_merge(self):
        result = board.classify_one(_candidate(_detail(changed_files=50, additions=2000, deletions=100)),
                                    policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "merge-candidate")
        self.assertFalse(result["auto_mergeable"])
        self.assertTrue(any("size cap" in r for r in result["hold_reasons"]))

    def test_missing_work_unit_holds_auto_merge(self):
        result = board.classify_one(_candidate(_detail(body="no trailer here")), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "merge-candidate")
        self.assertFalse(result["auto_mergeable"])
        self.assertTrue(any("Work-Unit" in r for r in result["hold_reasons"]))

    def test_stale_green_still_a_candidate_but_flagged(self):
        result = board.classify_one(_candidate(_detail(updated_hours_ago=80)), policy=POLICY, globs=GOVERNED_GLOBS, now=NOW)
        self.assertEqual(result["bucket"], "merge-candidate")
        self.assertTrue(any("without landing" in r for r in result["reasons"]))


class PolicyTests(unittest.TestCase):
    def test_repo_slug_parses_https_and_ssh(self):
        import types
        from pathlib import Path

        class FakeResult:
            def __init__(self, url):
                self.stdout = url

        def fake_git(root, *args):
            urls = {"https": "https://github.com/Mbuso-Harvey/Cosmos\n", "ssh": "git@github.com:Mbuso-Harvey/Cosmos.git\n"}
            return FakeResult(urls[root.name])

        board._git = fake_git  # type: ignore[assignment]
        try:
            self.assertEqual(board.repo_slug(Path("https")), "Mbuso-Harvey/Cosmos")
            self.assertEqual(board.repo_slug(Path("ssh")), "Mbuso-Harvey/Cosmos")
        finally:
            import importlib
            importlib.reload(board)

    def test_missing_policy_file_keeps_defaults(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            policy = board.load_policy(Path(tmp))
            self.assertEqual(policy, board.DEFAULT_POLICY)

    def test_policy_override_merges_over_defaults(self):
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "governance" / "policy").mkdir(parents=True)
            (root / board.POLICY_RELATIVE).write_text(json.dumps({
                "schema": board.POLICY_SCHEMA, "stale_hours": 12,
            }), encoding="utf-8")
            policy = board.load_policy(root)
            self.assertEqual(policy["stale_hours"], 12)
            self.assertEqual(policy["auto_merge"]["max_changed_files"], board.DEFAULT_POLICY["auto_merge"]["max_changed_files"])


class FetchCandidatesTests(unittest.TestCase):
    def test_one_pr_failing_to_fetch_does_not_block_the_rest(self):
        def paginate(path, *, token, **kwargs):
            if path.endswith("pulls?state=open"):
                return [{"number": 1}, {"number": 2}]
            if path.endswith("/files"):
                return [{"filename": "tools/x.py"}]
            return []

        def api(path, *, token, method="GET", body=None):
            if "/pulls/1" in path and "/files" not in path:
                raise board.urllib.error.HTTPError(path, 403, "Forbidden", None, None)
            if "/pulls/2" in path and "/files" not in path:
                return _detail(number=2)
            if "/check-runs" in path:
                return {"check_runs": [_check()]}
            return {}

        out = board.fetch_candidates("o/r", token="t", api=api, paginate=paginate)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["detail"]["number"], 2)


class LandTests(unittest.TestCase):
    """`land()` must re-verify LIVE state, not trust the caller's view."""

    def _fake_apis(self, *, detail, files, checks, merge_response=None):
        calls = {"merge": 0}

        def api(path, *, token, method="GET", body=None):
            if path.endswith("/merge"):
                calls["merge"] += 1
                return merge_response if merge_response is not None else {"merged": True, "sha": "deadbeef"}
            if "/check-runs" in path:
                return {"check_runs": checks}
            return detail

        def paginate(path, *, token, **kwargs):
            if path.endswith("/files"):
                return [{"filename": f} for f in files]
            return []

        return api, paginate, calls

    def test_land_merges_when_still_a_clean_candidate(self):
        import tempfile
        from pathlib import Path

        api, paginate, calls = self._fake_apis(detail=_detail(), files=["tools/x.py"], checks=[_check()])
        with tempfile.TemporaryDirectory() as tmp:
            board._git = lambda root, *a: type("R", (), {"stdout": "https://github.com/o/r\n"})()
            outcome = board.land(Path(tmp), 1, token="t", api=api, paginate=paginate)
        self.assertTrue(outcome["merged"])
        self.assertEqual(calls["merge"], 1)

    def test_land_refuses_when_live_state_now_conflicts(self):
        import tempfile
        from pathlib import Path

        api, paginate, calls = self._fake_apis(detail=_detail(mergeable_state="dirty"), files=["tools/x.py"], checks=[_check()])
        with tempfile.TemporaryDirectory() as tmp:
            board._git = lambda root, *a: type("R", (), {"stdout": "https://github.com/o/r\n"})()
            with self.assertRaises(board.LandError):
                board.land(Path(tmp), 1, token="t", api=api, paginate=paginate)
        self.assertEqual(calls["merge"], 0, "must never merge on stale/refused state")

    def test_land_refuses_hold_for_auto_merge_even_if_manually_landable(self):
        import tempfile
        from pathlib import Path

        api, paginate, calls = self._fake_apis(detail=_detail(), files=["governance/policy/guard-policy.json"], checks=[_check()])
        with tempfile.TemporaryDirectory() as tmp:
            board._git = lambda root, *a: type("R", (), {"stdout": "https://github.com/o/r\n"})()
            with self.assertRaises(board.LandError):
                board.land(Path(tmp), 1, token="t", api=api, paginate=paginate, require_auto_mergeable=True)
        self.assertEqual(calls["merge"], 0)


if __name__ == "__main__":
    unittest.main()
