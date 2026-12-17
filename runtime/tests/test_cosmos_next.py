"""F-013: `cosmos next` dispatches the next backlog item to an agent, one agent per item, and briefs it. Every test works on a temporary
project and a temporary claims folder (COSMOS_NEXT_HOME); the owner's ~/.cosmos is never touched."""

from __future__ import annotations

import json
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_next as nxt
from tools import cosmos_proc as proc

ROOT = Path(__file__).resolve().parents[2]


def _item(item_id: str, kind: str = "feature", status: str = "open") -> dict:
    return {"id": item_id, "kind": kind, "status": status, "title": f"title of {item_id}",
            "now_possible": f"{item_id} is possible", "proof": f"python -m unittest proof_{item_id}"}


def _project(items: list, duties: list | None = None) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="cosmos-next-project-"))
    (folder / "docs").mkdir()
    (folder / "docs" / "backlog.json").write_text(json.dumps({"schema": "cosmos.backlog/1", "items": items}), encoding="utf-8")
    (folder / "docs" / "handover.json").write_text(json.dumps({"schema": "cosmos.handover/1", "duties": duties or []}), encoding="utf-8")
    return folder


class _Isolated(unittest.TestCase):
    def setUp(self) -> None:
        self.claims = Path(tempfile.mkdtemp(prefix="cosmos-next-claims-"))
        self.addCleanup(shutil.rmtree, self.claims, True)
        patcher = mock.patch.dict(os.environ, {nxt.HOME_ENV: str(self.claims)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def project(self, items: list, duties: list | None = None) -> Path:
        folder = _project(items, duties)
        self.addCleanup(shutil.rmtree, folder, True)
        return folder


class OrderTests(_Isolated):
    def test_features_come_before_failures_and_peripherals_only_when_nothing_else_is_open(self) -> None:
        items = [_item("X-001", "failure"), _item("P-001", "peripheral"), _item("F-002"), _item("F-001"),
                 _item("F-003", status="done")]
        self.assertEqual([i["id"] for i in nxt.open_candidates(items)], ["F-002", "F-001", "X-001"])
        only_peripheral = [_item("P-001", "peripheral"), _item("F-003", status="done")]
        self.assertEqual([i["id"] for i in nxt.open_candidates(only_peripheral)], ["P-001"])
        self.assertEqual(nxt.open_candidates([_item("F-003", status="done")]), [])


class ParkedAndOrderTests(_Isolated):
    """F-009: a parked item is never offered, the owner's `order` puts listed open items first, and the peripheral rule
    is unchanged by either."""

    def test_a_parked_item_is_never_offered_even_when_it_comes_first(self) -> None:
        items = [dict(_item("F-001"), parked="mem:8bf09d065a8d088f"), _item("F-002"), _item("X-001", "failure")]
        self.assertEqual([i["id"] for i in nxt.open_candidates(items)], ["F-002", "X-001"])
        self.assertEqual([i["id"] for i in nxt.open_candidates(items, ["F-001"])], ["F-002", "X-001"])
        root = self.project(items)
        self.assertEqual(nxt.claim_next(root, "a", peek=True)["item"]["id"], "F-002")
        self.assertEqual(nxt.generated_current_task(root, "a")["item_id"], "F-002")

    def test_listed_open_items_come_first_in_the_listed_order(self) -> None:
        items = [_item("F-001"), _item("F-002"), _item("F-003"), _item("X-001", "failure")]
        self.assertEqual([i["id"] for i in nxt.open_candidates(items, ["X-001", "F-003"])],
                         ["X-001", "F-003", "F-001", "F-002"])

    def test_listed_ids_that_are_done_parked_or_missing_are_skipped_silently(self) -> None:
        items = [_item("F-001"), _item("F-002", status="done"), dict(_item("F-003"), parked="mem:x"), _item("F-004")]
        self.assertEqual([i["id"] for i in nxt.open_candidates(items, ["F-002", "F-003", "F-999", "F-004"])],
                         ["F-004", "F-001"])
        self.assertEqual([i["id"] for i in nxt.open_candidates(items, ["F-004", "F-004"])], ["F-004", "F-001"])

    def test_the_peripheral_rule_is_unchanged_by_order_and_parking(self) -> None:
        peripheral = _item("P-001", "peripheral")
        self.assertEqual([i["id"] for i in nxt.open_candidates([peripheral, _item("F-001")], ["P-001"])], ["F-001"])
        self.assertEqual([i["id"] for i in nxt.open_candidates([peripheral, _item("F-001", status="done")], ["P-001"])],
                         ["P-001"])
        self.assertEqual(nxt.open_candidates([peripheral, dict(_item("F-001"), parked="mem:x")]), [])

    def test_a_claim_is_never_given_to_a_parked_item(self) -> None:
        root = self.project([dict(_item("F-001"), parked="mem:x"), _item("F-002")])
        self.assertEqual(nxt.claim_next(root, "a")["item"]["id"], "F-002")
        self.assertEqual(nxt.claim_next(root, "a")["status"], "already-yours")
        self.assertEqual(nxt.claim_next(root, "b")["status"], "all-claimed")


class ClaimTests(_Isolated):
    def linked(self, root: Path) -> Path:
        proc.run(["git", "-C", str(root), "init", "-q"], check=True)
        proc.run(["git", "-C", str(root), "add", "docs"], check=True)
        proc.run(["git", "-C", str(root), "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                  "commit", "-qm", "fixture"], check=True)
        linked = root.parent / (root.name + "-linked")
        proc.run(["git", "-C", str(root), "worktree", "add", "--detach", str(linked)], check=True,
                 capture_output=True, text=True)
        self.addCleanup(proc.run, ["git", "-C", str(root), "worktree", "remove", "--force", str(linked)])
        return linked

    def test_linked_worktrees_share_claims_release_and_peek(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        linked = self.linked(root)
        a = nxt.claim_next(root, "a")
        b = nxt.claim_next(linked, "b")
        self.assertEqual((a["item"]["id"], b["item"]["id"]), ("F-001", "F-002"))
        self.assertEqual({c["item"] for c in nxt.live_claims(linked)}, {"F-001", "F-002"})
        self.assertEqual(nxt.claim_next(linked, "a", peek=True)["item"]["id"], "F-001")
        self.assertEqual(nxt.release(linked, "a"), ["F-001"])
        self.assertEqual(nxt.claim_next(root, "c")["item"]["id"], "F-001")

    def test_legacy_duplicate_claims_keep_the_first_owner_and_warn_the_displaced_session(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        linked = self.linked(root)
        with nxt._connect() as conn:
            for folder, session, stamp in ((root, "first", 1000), (linked, "second", 1001)):
                conn.execute("INSERT INTO claims VALUES (?,?,?,?,?)", (str(folder), "F-001", session, stamp, 5000))
        self.assertEqual(nxt.claim_next(linked, "other", peek=True, now=1002)["item"]["id"], "F-002")
        answer = nxt.claim_next(root, "second", now=1002)
        self.assertEqual(answer["item"]["id"], "F-002")
        self.assertEqual(answer["conflicts"], [{"item": "F-001", "owner": "first"}])
        self.assertEqual(nxt.claim_next(linked, "first", now=1002)["item"]["id"], "F-001")

    def test_an_older_worktree_does_not_delete_a_claim_absent_from_its_backlog(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        linked = self.linked(root)
        (linked / "docs" / "backlog.json").write_text(json.dumps({"items": [_item("F-002")]}), encoding="utf-8")
        nxt.claim_next(root, "newer")
        nxt.claim_next(linked, "older")
        self.assertEqual(nxt.claim_next(root, "newer")["status"], "already-yours")

    def test_git_identity_or_alias_failure_refuses_allocation_and_preserves_claims(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        linked = self.linked(root)
        nxt.claim_next(root, "owner")
        before = nxt.claims_db().read_bytes()
        real_run = proc.run
        for failed_command in ("rev-parse", "worktree"):
            with self.subTest(command=failed_command):
                def fail_selected(argv, **kwargs):
                    if failed_command in argv:
                        raise proc.CalledProcessError(1, argv, stderr="fixture Git failure")
                    return real_run(argv, **kwargs)
                with mock.patch.object(nxt.proc, "run", side_effect=fail_selected):
                    with self.assertRaisesRegex(RuntimeError, "retry before claiming"):
                        nxt.claim_next(linked, "other")
                    error = io.StringIO()
                    with contextlib.redirect_stderr(error):
                        self.assertEqual(nxt.main(["--project", str(linked), "--session", "other"]), 1)
                    self.assertIn("retry before claiming", error.getvalue())
                self.assertEqual(nxt.claims_db().read_bytes(), before)
        self.assertEqual(nxt.claim_next(linked, "other")["item"]["id"], "F-002")

    def test_only_committed_canonical_done_can_release_another_worktrees_claim(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        linked = self.linked(root)
        proc.run(["git", "-C", str(root), "update-ref", "refs/heads/main", "HEAD"], check=True)
        nxt.claim_next(root, "owner")
        ledger = linked / "docs" / "backlog.json"
        ledger.write_text(json.dumps({"items": [_item("F-001", status="done"), _item("F-002")]}), encoding="utf-8")
        nxt.claim_next(linked, "other")
        self.assertEqual(nxt.claim_next(root, "owner")["status"], "already-yours", "dirty done has no authority")
        proc.run(["git", "-C", str(linked), "add", "docs/backlog.json"], check=True)
        proc.run(["git", "-C", str(linked), "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                  "commit", "-qm", "feature-only done"], check=True)
        nxt.claim_next(linked, "third")
        self.assertEqual(nxt.claim_next(root, "owner")["status"], "already-yours", "feature commit has no authority")
        # Simulate the gate updating canonical main, without touching its working tree.
        proc.run(["git", "-C", str(root), "update-ref", "refs/remotes/origin/main",
                  proc.run(["git", "-C", str(linked), "rev-parse", "HEAD"], capture_output=True,
                           text=True, check=True).stdout.strip()], check=True)
        nxt.claim_next(linked, "third")
        self.assertNotIn("F-001", [c["item"] for c in nxt.live_claims(root)])
        self.assertNotEqual((nxt.claim_next(root, "fourth").get("item") or {}).get("id"), "F-001")

    def test_two_sessions_get_two_items_and_one_session_keeps_its_own(self) -> None:
        root = self.project([_item("F-001"), _item("F-002"), _item("F-003")])
        a = nxt.claim_next(root, "agent-a")
        b = nxt.claim_next(root, "agent-b")
        self.assertEqual((a["status"], a["item"]["id"]), ("claimed", "F-001"))
        self.assertEqual((b["status"], b["item"]["id"]), ("claimed", "F-002"))
        again = nxt.claim_next(root, "agent-a")
        self.assertEqual((again["status"], again["item"]["id"]), ("already-yours", "F-001"))

    def test_when_every_item_is_claimed_the_next_agent_is_told_who_has_them(self) -> None:
        root = self.project([_item("F-001")])
        nxt.claim_next(root, "agent-a")
        answer = nxt.claim_next(root, "agent-b")
        self.assertEqual(answer["status"], "all-claimed")
        self.assertIsNone(answer["item"])
        self.assertEqual(answer["claims"], [{"item": "F-001", "session": "agent-a"}])

    def test_release_frees_the_item_for_the_next_agent(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        nxt.claim_next(root, "agent-a")
        self.assertEqual(nxt.release(root, "agent-a"), ["F-001"])
        self.assertEqual(nxt.claim_next(root, "agent-b")["item"]["id"], "F-001")

    def test_a_claim_expires_and_a_finished_item_drops_its_claim(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        proc.run(["git", "-C", str(root), "init", "-q"], check=True)
        proc.run(["git", "-C", str(root), "add", "docs"], check=True)
        proc.run(["git", "-C", str(root), "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                  "commit", "-qm", "fixture"], check=True)
        nxt.claim_next(root, "agent-a", ttl_hours=1, now=1000.0)
        self.assertEqual(nxt.claim_next(root, "agent-b", now=1000.0 + 3599)["item"]["id"], "F-002")
        nxt.release(root, "agent-b")
        self.assertEqual(nxt.claim_next(root, "agent-b", now=1000.0 + 3601)["item"]["id"], "F-001")  # a-claim expired
        path = root / "docs" / "backlog.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["items"][0]["status"] = "done"  # the gate marked F-001 done
        path.write_text(json.dumps(data), encoding="utf-8")
        proc.run(["git", "-C", str(root), "add", "docs/backlog.json"], check=True)
        proc.run(["git", "-C", str(root), "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                  "commit", "-qm", "gate bookkeeping fixture"], check=True)
        answer = nxt.claim_next(root, "agent-b", now=1000.0 + 3602)
        self.assertEqual(answer["item"]["id"], "F-002")
        self.assertEqual([c["item"] for c in nxt.live_claims(root, now=1000.0 + 3602)], ["F-002"])  # F-001's claim is gone

    def test_peek_claims_nothing_and_creates_no_database(self) -> None:
        root = self.project([_item("F-001")])
        answer = nxt.claim_next(root, "agent-a", peek=True)
        self.assertEqual((answer["status"], answer["item"]["id"]), ("peek", "F-001"))
        self.assertFalse(nxt.claims_db().exists())
        nxt.claim_next(root, "agent-b")
        self.assertEqual(nxt.claim_next(root, "agent-a", peek=True)["status"], "all-claimed")

    def test_claims_are_per_project(self) -> None:
        one, two = self.project([_item("F-001")]), self.project([_item("F-001")])
        self.assertEqual(nxt.claim_next(one, "a")["status"], "claimed")
        self.assertEqual(nxt.claim_next(two, "b")["status"], "claimed")

    def test_clients_in_linked_worktrees_that_ask_concurrently_get_different_items(self) -> None:
        root = self.project([_item(f"F-{n:03d}") for n in range(1, 9)])
        linked = self.linked(root)
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
        workers = [proc.Popen([sys.executable, "-m", "tools.cosmos", "next", "--project", str(root if n % 2 else linked), "--session", f"client-{n}", "--json"],
                              cwd=str(ROOT), env=env, stdout=proc.PIPE, stderr=proc.PIPE, text=True, stdin=proc.DEVNULL)
                   for n in range(6)]
        got = []
        for worker in workers:
            out, err = worker.communicate(timeout=180)
            self.assertEqual(worker.returncode, 0, err)
            got.append(json.loads(out)["item"]["id"])
        self.assertEqual(len(set(got)), 6, got)


class BriefTests(_Isolated):
    def test_the_brief_has_the_item_the_proof_the_duties_and_the_rules(self) -> None:
        duties = [{"id": "H-01", "duty": "Decide what to build", "taken_over_by": "cosmos next", "backlog": "F-001", "status": "held"},
                  {"id": "H-99", "duty": "Other", "taken_over_by": "x", "backlog": "F-009", "status": "held"}]
        root = self.project([_item("F-001")], duties)
        text = nxt.brief(nxt.first_open_item(root), root)
        for needle in ("F-001", "title of F-001", "F-001 is possible", "python -m unittest proof_F-001", "H-01", "cosmos next",
                       "Never mark an item done", "registered on main"):
            self.assertIn(needle, text)
        self.assertNotIn("H-99", text)

    def test_handed_over_duty_never_appears_in_the_brief(self) -> None:
        duties = [
            {"id": "H-01", "duty": "Decide what to build", "taken_over_by": "cosmos next", "backlog": "F-001", "status": "handed_over"},
            {"id": "H-02", "duty": "Review code", "taken_over_by": "reviewer", "backlog": "F-001", "status": "held"},
        ]
        root = self.project([_item("F-001")], duties)
        text = nxt.brief(nxt.first_open_item(root), root)
        self.assertNotIn("H-01", text)
        self.assertIn("H-02", text)

    def test_the_real_backlog_hands_the_right_duties_to_f013(self) -> None:
        ids = {d["id"] for d in nxt.handover_for("F-013", ROOT)}
        self.assertTrue({"H-01", "H-02", "H-34"} <= ids, ids)

    def test_a_bind_names_the_next_task_for_a_project_with_a_backlog_and_not_for_one_without(self) -> None:
        root = self.project([_item("F-001")])
        line = nxt.pointer(root, "agent-a")
        self.assertIn("F-001", line)
        self.assertIn("cosmos next", line)
        self.assertIsNone(nxt.pointer(Path(tempfile.gettempdir()) / "no-such-project", "agent-a"))

    def test_entry_brief_with_no_backlog_returns_none(self) -> None:
        empty = Path(tempfile.mkdtemp(prefix="cosmos-no-backlog-"))
        self.addCleanup(shutil.rmtree, empty, True)
        self.assertIsNone(nxt.entry_brief(empty))

    def test_entry_brief_with_every_item_claimed_by_other_sessions_returns_none(self) -> None:
        root = self.project([_item("F-001")])
        nxt.claim_next(root, "agent-a")
        self.assertIsNone(nxt.entry_brief(root, "agent-b"))

    def test_entry_brief_with_an_item_already_claimed_by_caller_says_already_claimed_by_you(self) -> None:
        root = self.project([_item("F-001")])
        nxt.claim_next(root, "agent-a")
        text = nxt.entry_brief(root, "agent-a")
        self.assertIsNotNone(text)
        self.assertIn("already claimed by you", text)

    def test_peek_path_in_pointer_and_entry_brief_runs_at_most_one_subprocess(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        proc.run(["git", "-C", str(root), "init", "-q"], check=True)
        proc.run(["git", "-C", str(root), "add", "docs"], check=True)
        proc.run(["git", "-C", str(root), "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                  "commit", "-qm", "fixture"], check=True)

        for fn_name, fn in (("pointer", lambda: nxt.pointer(root, "agent-a")),
                            ("entry_brief", lambda: nxt.entry_brief(root, "agent-a"))):
            with self.subTest(fn=fn_name):
                calls = []
                real_run = proc.run

                def counting_run(argv, **kwargs):
                    calls.append(argv)
                    return real_run(argv, **kwargs)

                with mock.patch.object(nxt.proc, "run", side_effect=counting_run):
                    res = fn()
                    self.assertIsNotNone(res)
                    self.assertIn("F-001", res)
                    self.assertLessEqual(len(calls), 1, f"{fn_name} ran {len(calls)} subprocesses: {calls}")

    def test_entry_brief_never_creates_a_claim(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        text = nxt.entry_brief(root, "agent-a")
        self.assertIsNotNone(text)
        self.assertFalse(nxt.claims_db().exists())
        self.assertEqual(nxt.live_claims(root), [])


class CommandTests(_Isolated):
    def _next(self, root: Path, *args: str):
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
        return proc.run([sys.executable, "-m", "tools.cosmos", "next", "--project", str(root), *args], cwd=str(ROOT), env=env,
                        capture_output=True, text=True, timeout=120, stdin=proc.DEVNULL)

    def test_the_command_claims_prints_the_brief_and_releases(self) -> None:
        root = self.project([_item("F-001"), _item("F-002")])
        first = self._next(root, "--session", "a")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Cosmos next: F-001", first.stdout)
        self.assertIn("Claimed for this session", first.stdout)
        self.assertIn("Cosmos next: F-002", self._next(root, "--session", "b").stdout)
        self.assertIn("Already yours", self._next(root, "--session", "a").stdout)
        self.assertIn("F-001: a", self._next(root, "--claims").stdout)
        self.assertIn("released F-001", self._next(root, "--session", "a", "--release").stdout)

    def test_a_folder_without_a_backlog_says_so(self) -> None:
        empty = Path(tempfile.mkdtemp(prefix="cosmos-next-empty-"))
        self.addCleanup(shutil.rmtree, empty, True)
        done = self._next(empty)
        self.assertEqual(done.returncode, 1)
        self.assertIn("no docs/backlog.json", done.stderr)



class _FakeForge:
    """Fake forge recording statuses, comments and merges, following test_cosmos_gate_recheck."""

    def __init__(self, sha: str, pr: dict):
        self._sha = sha
        self._pr = pr
        self.comments: list[tuple[int, str]] = []
        self.statuses: list[tuple[str, str, str]] = []
        self.merged: list[str] = []

    def repo(self) -> str:
        return "owner/repo"

    def head_sha(self, pr: dict) -> str:
        return pr.get("_sha", self._sha)

    def open_prs(self) -> list[dict]:
        return [self._pr] if self._pr else []

    def set_status(self, sha: str, state: str, text: str, context=None) -> None:
        self.statuses.append((sha, state, text))

    def comment(self, number: int, text: str) -> None:
        self.comments.append((number, text))

    def merge(self, pr: dict, sha: str) -> str:
        self.merged.append(sha)
        return "m" * 40

    def remote_url(self) -> str:
        return "unused"

    def base_sha(self) -> str:
        return "b" * 40

    def open_bookkeeping(self, ids: list[str], number: int, sha: str) -> str:
        return "bookkeeping"

    def push_lesson(self, statement: str, about: list[str], evidence_file: str) -> str:
        return "lesson-sha"


def check_has_pr_and_sha(comment: str, number: int, sha: str) -> bool:
    return f"PR #{number}" in comment and sha[:12] in comment


def check_has_verdict(comment: str, verdict: str) -> bool:
    return f"Verdict: {verdict}" in comment


def check_has_checks_and_statuses(comment: str, checks: list[dict]) -> bool:
    lines = comment.splitlines()
    for c in checks:
        name = c["name"]
        status = c["status"]
        row = next((line for line in lines if line.startswith(f"| {name} ")), None)
        if not row or f"| {status} |" not in row:
            return False
    return True


def check_has_failing_outputs(comment: str, checks: list[dict]) -> bool:
    failing = [c for c in checks if c.get("status") not in ("pass", "skipped", "not-applicable")]
    if not failing:
        return False
    for c in failing:
        tail = c.get("tail", "")
        if not tail or tail not in comment:
            return False
    return True



class EvidenceCommentTests(unittest.TestCase):
    """H-02: prove that for every PR the gate judges, it posts the evidence comment the owner reads."""

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="cosmos-gate-evidence-test-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.gate_home = self.work / "gate"
        self.gate_home.mkdir()
        self.cache = self.work / "cache"

    def test_passing_pr_evidence_comment_posted_with_pr_sha_verdict_and_checks(self) -> None:
        from tools import cosmos_gate as gate

        sha = "a" * 40
        pr = {"number": 201, "labels": [gate.GATE_LABEL], "head_ref": "feature/f-001",
              "title": "Passing PR", "body": "Backlog: F-001\nNow possible: x\nProof: y\n"}
        checks = [
            {"name": "check:unit", "class": "test", "kind": "required", "status": "pass", "seconds": 1.2, "tail": ""},
            {"name": "check:lint", "class": "lint", "kind": "required", "status": "pass", "seconds": 0.5, "tail": ""},
        ]
        eval_result = {
            "schema": gate.SCHEMA_RESULT, "pr": 201, "title": "Passing PR", "sha": sha, "changed": ["docs/x.md"],
            "refused": False, "approved": False, "approval": {}, "owned": None,
            "profile": {"sha256": "0" * 64, "approved": True}, "dry_run": False,
            "ledger": {"agent_held": 2, "total": 10}, "override": None, "verdict": gate.SUCCESS, "reasons": [],
            "checks": checks, "minutes": 0.1,
        }
        forge = _FakeForge(sha, pr)
        env = {"COSMOS_GATE_HOME": str(self.gate_home), "COSMOS_EVENTS_FILE": str(self.work / "events.jsonl")}
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(gate, "evaluate", return_value=eval_result), \
             mock.patch.object(gate.union, "trial_merge", return_value={"state": "clean"}):
            gate.process_pr(forge, {}, pr, 60, self.cache)

        self.assertEqual(len(forge.comments), 1)
        self.assertEqual(forge.comments[0][0], pr["number"])
        comment = forge.comments[0][1]
        self.assertTrue(check_has_pr_and_sha(comment, pr["number"], sha))
        self.assertTrue(check_has_verdict(comment, gate.SUCCESS))
        self.assertTrue(check_has_checks_and_statuses(comment, checks))

    def test_failing_pr_evidence_comment_posted_with_pr_sha_verdict_checks_and_output(self) -> None:
        from tools import cosmos_gate as gate

        sha = "f" * 40
        pr = {"number": 202, "labels": [gate.GATE_LABEL], "head_ref": "feature/f-002",
              "title": "Failing PR", "body": "Backlog: F-002\nNow possible: x\nProof: y\n"}
        fail_tail = "AssertionError: expected True but got False in test_core.py line 42"
        checks = [
            {"name": "check:build", "class": "build", "kind": "required", "status": "pass", "seconds": 0.8, "tail": ""},
            {"name": "check:test", "class": "test", "kind": "required", "status": "fail", "seconds": 2.1, "tail": fail_tail},
        ]
        eval_result = {
            "schema": gate.SCHEMA_RESULT, "pr": 202, "title": "Failing PR", "sha": sha, "changed": ["tools/core.py"],
            "refused": False, "approved": False, "approval": {}, "owned": None,
            "profile": {"sha256": "1" * 64, "approved": True}, "dry_run": False,
            "ledger": {"agent_held": 3, "total": 10}, "override": None, "verdict": gate.FAILURE,
            "reasons": ["check:test failed"], "checks": checks, "minutes": 0.2,
        }
        forge = _FakeForge(sha, pr)
        env = {"COSMOS_GATE_HOME": str(self.gate_home), "COSMOS_EVENTS_FILE": str(self.work / "events.jsonl")}
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(gate, "evaluate", return_value=eval_result):
            gate.process_pr(forge, {}, pr, 60, self.cache)

        self.assertEqual(len(forge.comments), 1)
        self.assertEqual(forge.comments[0][0], pr["number"])
        comment = forge.comments[0][1]
        self.assertTrue(check_has_pr_and_sha(comment, pr["number"], sha))
        self.assertTrue(check_has_verdict(comment, gate.FAILURE))
        self.assertTrue(check_has_checks_and_statuses(comment, checks))
        self.assertTrue(check_has_failing_outputs(comment, checks))

    def test_each_check_fails_if_that_part_is_missing(self) -> None:
        from tools import cosmos_gate as gate

        sha = "f" * 40
        number = 203
        fail_tail = "AssertionError: boom!"
        checks = [
            {"name": "check:a", "class": "test", "kind": "required", "status": "pass", "seconds": 1.0, "tail": ""},
            {"name": "check:b", "class": "test", "kind": "required", "status": "fail", "seconds": 1.5, "tail": fail_tail},
        ]
        res = {
            "schema": gate.SCHEMA_RESULT, "pr": number, "title": "PR", "sha": sha, "changed": ["x.py"],
            "refused": False, "approved": False, "approval": {}, "owned": None,
            "profile": {"sha256": "0" * 64, "approved": True}, "dry_run": False,
            "ledger": {}, "override": None, "verdict": gate.FAILURE, "reasons": ["failed"],
            "checks": checks, "minutes": 0.1,
        }
        comment = gate.evidence_markdown(res)

        # Baseline: all checks pass on complete comment
        self.assertTrue(check_has_pr_and_sha(comment, number, sha))
        self.assertTrue(check_has_verdict(comment, gate.FAILURE))
        self.assertTrue(check_has_checks_and_statuses(comment, checks))
        self.assertTrue(check_has_failing_outputs(comment, checks))

        # Each check fails if that part is missing:
        self.assertFalse(check_has_pr_and_sha(comment.replace(f"PR #{number}", ""), number, sha))
        self.assertFalse(check_has_pr_and_sha(comment.replace(sha[:12], ""), number, sha))
        self.assertFalse(check_has_verdict(comment.replace("Verdict:", "X:"), gate.FAILURE))
        self.assertFalse(check_has_checks_and_statuses(comment.replace("check:a", "other"), checks))
        self.assertFalse(check_has_checks_and_statuses(comment.replace("| pass |", "| failed |"), checks))
        self.assertFalse(check_has_failing_outputs(comment.replace(fail_tail, ""), checks))


class GeneratedTaskDispatchTests(_Isolated):
    """F-013 + X-122: backlog/handover state drives CURRENT.md, SessionStart, UserPromptSubmit, MCP bind, and Stop hook."""

    @staticmethod
    def _git_init_commit(root: Path, msg: str = "seed") -> None:
        for args in (
            ["init", "-q", "-b", "main"],
            ["config", "user.name", "fixture"],
            ["config", "user.email", "fixture@example.invalid"],
            ["add", "-A"],
            ["commit", "-q", "-m", msg],
        ):
            proc.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, timeout=60)

    def test_generated_current_task_returns_none_without_backlog_and_summarizes_counts_with_backlog(self) -> None:
        empty = Path(tempfile.mkdtemp(prefix="cosmos-gen-empty-"))
        self.addCleanup(shutil.rmtree, empty, True)
        self.assertIsNone(nxt.generated_current_task(empty))

        duties = [
            {"id": "H-01", "duty": "Pick next", "taken_over_by": "cosmos next", "backlog": "F-002", "status": "held"},
            {"id": "H-00", "duty": "Done duty", "taken_over_by": "done", "backlog": "F-001", "status": "handed_over"},
        ]
        root = self.project([_item("F-001", status="done"), _item("F-002"), _item("X-001", "failure")], duties)
        gen = nxt.generated_current_task(root, session="agent-a")
        self.assertIsNotNone(gen)
        self.assertTrue(gen["generated"])
        self.assertTrue(gen["declared"])
        self.assertFalse(gen["completed"])
        self.assertEqual(gen["item_id"], "F-002")
        self.assertEqual(gen["source"], "docs/backlog.json")
        self.assertEqual(gen["conflicts"], [])
        self.assertIn("F-002 — title of F-002", gen["objective"])
        self.assertIn("Features 1 done/1 open; Failures 0 fixed/1 open; Duties 1/2 agent-held", gen["objective"])
        self.assertIn("python -m unittest proof_F-002", gen["brief"])
        self.assertFalse(nxt.claims_db().exists())

        nxt.claim_next(root, "other-a")
        nxt.claim_next(root, "other-b")
        claimed = nxt.generated_current_task(root, session="agent-z")
        self.assertEqual(claimed["status"], "all-claimed")
        self.assertTrue(claimed["declared"])
        self.assertIsNone(claimed["item_id"])
        self.assertIn("F-002 (other-a)", claimed["objective"])
        self.assertIn("X-001 (other-b)", claimed["objective"])

        complete_root = self.project([_item("F-001", status="done")])
        done = nxt.generated_current_task(complete_root)
        self.assertFalse(done["declared"])
        self.assertTrue(done["completed"])
        self.assertIsNone(done["item_id"])
        self.assertIn("All backlog items are complete", done["objective"])

    def test_backlog_drives_all_hooks_projection_and_bind_despite_stale_tracker_marker(self) -> None:
        from tools import cosmos_bind
        from tools import cosmos_continuation as cont
        from tools import cosmos_developer_world as world
        from tools import cosmos_session_start as session
        from tools.cosmos15_operator import bootstrap_developer_project

        duties = [{"id": "H-01", "duty": "Pick next", "taken_over_by": "cosmos next", "backlog": "F-002", "status": "held"}]
        root = self.project([_item("F-001", status="done"), _item("F-002"), _item("X-001", "failure")], duties)
        (root / ".gitignore").write_text(".cosmos/\n", encoding="utf-8")
        (root / "cosmos.environment.json").write_text(json.dumps({"environment_id": "cosmos:environment:developer:x122"}), encoding="utf-8")
        tracker = root / "docs" / "plans" / "2026-09-16-ASSURANCE-KERNEL-TRACKER.md"
        tracker.parent.mkdir(parents=True, exist_ok=True)
        tracker.write_text("# Tracker\n\n<!-- cosmos:current-task: FOUR-WAVE PLAN ACTIVE stale marker -->\n", encoding="utf-8")
        self._git_init_commit(root)

        bootstrap_developer_project(root, force=True)
        world_res = world.refresh_project_world(root)
        current_md = (root / world.CURRENT_RELATIVE).read_text(encoding="utf-8")
        self.assertEqual(world_res["current_conflicts"], [])
        self.assertIn("F-002 — title of F-002", current_md)
        self.assertNotIn("FOUR-WAVE PLAN ACTIVE", current_md)

        facts = session.current_task_facts(root)
        self.assertEqual(facts["source"], "docs/backlog.json")
        self.assertEqual(facts["item_id"], "F-002")
        self.assertEqual(facts["conflicts"], [])
        self.assertTrue(facts["generated"])

        start_out = json.loads(session.handle_hook(root, json.dumps({"session_id": "s1", "source": "startup"}), refresh=False))
        start_ctx = start_out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("F-002 — title of F-002", start_ctx)
        self.assertIn("python -m unittest proof_F-002", start_ctx)
        self.assertNotIn("FOUR-WAVE PLAN ACTIVE", start_ctx)

        anchor_line, _ = session.continuity_anchor(root)
        self.assertIn("F-002", anchor_line)
        self.assertNotIn("FOUR-WAVE PLAN ACTIVE", anchor_line)

        bind_text = cosmos_bind.project_text(root)
        self.assertIn("F-002", bind_text)
        self.assertIn("Next task: F-002", bind_text)
        self.assertIn("Rules:", bind_text)
        self.assertNotIn("FOUR-WAVE PLAN ACTIVE", bind_text)

        stop_dec = cont.evaluate(root, {"stop_hook_active": False})
        self.assertFalse(stop_dec["allow"])
        self.assertIn("F-002", stop_dec["reason"])
        self.assertIn("open or update its gate PR", stop_dec["reason"])
        self.assertNotIn("update the tracker", stop_dec["reason"])
        self.assertNotIn("FOUR-WAVE PLAN ACTIVE", stop_dec["reason"])

        # Advance docs/backlog.json (F-002 -> done): every surface moves automatically to X-001.
        backlog_path = root / "docs" / "backlog.json"
        backlog = json.loads(backlog_path.read_text(encoding="utf-8"))
        for entry in backlog["items"]:
            if entry["id"] == "F-002":
                entry["status"] = "done"
        backlog_path.write_text(json.dumps(backlog, indent=2), encoding="utf-8")

        world.refresh_project_world(root)
        self.assertIn("X-001 — title of X-001", (root / world.CURRENT_RELATIVE).read_text(encoding="utf-8"))
        self.assertEqual(session.current_task_facts(root)["item_id"], "X-001")
        self.assertIn("X-001", session.continuity_anchor(root)[0])
        self.assertIn("X-001", cont.evaluate(root, {"stop_hook_active": False})["reason"])

        # Completing all items lets the Stop hook allow stopping.
        for entry in backlog["items"]:
            entry["status"] = "done"
        backlog_path.write_text(json.dumps(backlog, indent=2), encoding="utf-8")
        self.assertTrue(cont.evaluate(root, {"stop_hook_active": False})["allow"])


if __name__ == "__main__":
    unittest.main()
