"""W1.03 review correction — tests for A (admission bypass) and B (endpoint semantics)."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_binding as B  # noqa: E402
from tools import cosmos_identity as ident  # noqa: E402

HEAD = "d5ae08405a0b048d79e8151f48764a40ce77ee6d"
DIR = str(REPO_ROOT)


def good(**over):
    base = dict(harness="claude-code", session_id="aaaa1111-2222-4333-8444-555566667777",
                endpoint_directory=DIR, trigger_id="hook:SessionStart",
                head_sha=HEAD, work_unit="LC1.20")
    base.update(over)
    return ident.build_identity(**base)


def forged():
    """Well-formed endpoint id that does not match its own material."""
    rec = good()
    rec["endpoint_id"] = "ep" + "f" * 32
    return rec


class AAdmissionBypass(unittest.TestCase):
    """Every binding() return path must use the real admission boundary."""

    def test_10_no_project_path_forged_identity_not_admitted(self) -> None:
        """REVIEW A.1: no-project path must not call a forged dict ADMITTED."""
        with mock.patch.object(B, "find_project_root", return_value=None):
            out = B.binding(identity=forged())
        self.assertFalse(out["bound"])
        self.assertIsNone(out["project_root"])
        self.assertEqual(out["identity_status"], "NOT-ADMITTED")
        self.assertFalse(out["identity_admission"]["admitted"])
        self.assertIn("endpoint-forged", out["identity_admission"]["reasons"])
        self.assertIn("identity_admission", out, "reasons must be exposed here too")

    def test_20_collection_error_path_forged_identity_not_admitted(self) -> None:
        """REVIEW A.2: a failing collect() must not promote a forged dict."""
        import tools.cosmos_session_start as S
        with tempfile.TemporaryDirectory(prefix="w103rev-err-") as td:
            root = Path(td)
            with mock.patch.object(S, "collect", side_effect=RuntimeError("boom")):
                out = B.binding(root=root, identity=forged())
        self.assertFalse(out["bound"])
        self.assertEqual(out["identity_status"], "NOT-ADMITTED")
        self.assertIn("endpoint-forged", out["identity_admission"]["reasons"])

    def test_30_healthy_path_and_degraded_paths_agree(self) -> None:
        """Same identity must get the same verdict regardless of World health."""
        import tools.cosmos_session_start as S
        with tempfile.TemporaryDirectory(prefix="w103rev-ok-") as td:
            root = Path(td)
            facts = {"world": {"bound": True, "head": HEAD, "environment": "e", "stale": False},
                     "task": {"objective": "W1.03", "source": "plan", "conflicts": []},
                     "tree": {"branch": "b", "uncommitted": 0, "unpushed": 0},
                     "obligations": {"available": False}, "decisions": {}, "enforcement": {}}
            with mock.patch.object(S, "collect", return_value=facts), \
                 mock.patch.object(S, "render", return_value="ok"):
                healthy = B.binding(root=root, identity=good())
            with mock.patch.object(S, "collect", side_effect=RuntimeError("boom")):
                degraded = B.binding(root=root, identity=good())
            with mock.patch.object(B, "find_project_root", return_value=None):
                noproj = B.binding(root=Path("C:/nope"), identity=good())
        self.assertEqual(healthy["identity_status"], "ADMITTED")
        self.assertEqual(degraded["identity_status"], "ADMITTED")
        self.assertEqual(noproj["identity_status"], "ADMITTED")
        self.assertEqual(healthy["identity_admission"], degraded["identity_admission"])
        self.assertEqual(healthy["identity_admission"], noproj["identity_admission"])

    def test_40_no_identity_is_not_admitted_everywhere(self) -> None:
        import tools.cosmos_session_start as S
        with tempfile.TemporaryDirectory(prefix="w103rev-none-") as td:
            root = Path(td)
            facts = {"world": {"bound": True, "head": HEAD, "environment": "e", "stale": False},
                     "task": {}, "tree": {}, "obligations": {"available": False},
                     "decisions": {}, "enforcement": {}}
            with mock.patch.object(S, "collect", return_value=facts), \
                 mock.patch.object(S, "render", return_value="ok"):
                healthy = B.binding(root=root)
            with mock.patch.object(S, "collect", side_effect=RuntimeError("boom")):
                degraded = B.binding(root=root)
            with mock.patch.object(B, "find_project_root", return_value=None):
                noproj = B.binding(root=Path("C:/nope"))
        for label, out in (("healthy", healthy), ("degraded", degraded), ("noproj", noproj)):
            with self.subTest(path=label):
                self.assertFalse(out["identity_available"])
                self.assertEqual(out["identity_status"], "NOT-ADMITTED")
                self.assertEqual(out["identity_admission"]["reasons"],
                                 ["no-identity-supplied"])

    def test_50_superseded_schema_never_admitted_on_any_path(self) -> None:
        import tools.cosmos_session_start as S
        legacy = {"schema": "cosmos.trigger-record/1", "session_id": "x" * 10}
        with mock.patch.object(B, "find_project_root", return_value=None):
            noproj = B.binding(root=Path("C:/nope"), identity=legacy)
        with tempfile.TemporaryDirectory(prefix="w103rev-legacy-") as td:
            with mock.patch.object(S, "collect", side_effect=RuntimeError("boom")):
                degraded = B.binding(root=Path(td), identity=legacy)
        for out in (noproj, degraded):
            self.assertEqual(out["identity_status"], "STALE-FOR-IDENTITY")
            self.assertEqual(out["identity_admission"]["reasons"], ["superseded-schema"])


class BEndpointSemantics(unittest.TestCase):
    """endpoint_id must truthfully be a session-scoped endpoint."""

    def test_10_kind_is_declared(self) -> None:
        self.assertEqual(ident.ENDPOINT_KIND, "session-scoped")
        rec = good()
        self.assertEqual(rec["endpoint_kind"], "session-scoped")
        self.assertIn("NOT a process", rec["endpoint_material"]["identifies"])

    def test_20_two_sessions_same_directory_are_distinct(self) -> None:
        """The W1.02 defect: same directory must NOT collapse sessions."""
        a = good(session_id="aaaa1111-2222-4333-8444-555566667777")
        b = good(session_id="bbbb2222-3333-4444-8555-666677778888")
        self.assertNotEqual(a["endpoint_id"], b["endpoint_id"])
        for rec in (a, b):
            self.assertTrue(ident.admit_identity(rec)["admitted"])
        self.assertEqual({r["endpoint_material"]["directory"] for r in (a, b)}, {DIR})

    def test_30_stable_within_session(self) -> None:
        ids = {good()["endpoint_id"] for _ in range(5)}
        self.assertEqual(len(ids), 1)

    def test_40_forgery_still_detected(self) -> None:
        self.assertIn("endpoint-forged", ident.admit_identity(forged())["reasons"])

    def test_50_session_swap_invalidates_endpoint(self) -> None:
        rec = dict(good(), session_id="cccccccc-1111-4222-8333-444455556666")
        reasons = ident.admit_identity(rec)["reasons"]
        # Round 2 checks the derivation provenance BEFORE recomputing, so the
        # precise reason is the material/session disagreement (which is also
        # what makes the recorded provenance non-misleading).
        self.assertIn("endpoint-material-session-mismatch", reasons)
        self.assertFalse(ident.admit_identity(rec)["admitted"])

    def test_60_no_session_means_no_endpoint(self) -> None:
        rec = good(session_id=None)
        self.assertIsNone(rec["endpoint_id"])
        self.assertIsNone(rec["endpoint_kind"])
        reasons = ident.admit_identity(rec)["reasons"]
        self.assertIn("missing-field:endpoint_id", reasons)
        self.assertIn("missing-field:session_id", reasons)

    def test_70_concepts_remain_separately_visible(self) -> None:
        rec = good()
        for field in ("harness", "session_id", "endpoint_id", "endpoint_kind",
                      "trigger_id", "head_sha", "work_unit"):
            self.assertIn(field, rec)
        self.assertNotEqual(rec["harness"], rec["session_id"])
        self.assertNotEqual(rec["session_id"], rec["endpoint_id"])

    def test_80_no_role_or_topology_semantics(self) -> None:
        for word in ("role", "planner", "executor", "topology", "terminal",
                     "requester_ref", "execution_actor_ref"):
            self.assertNotIn(word, Path(ident.__file__).read_text(encoding="utf-8").lower())


class BRealHarnessEndpointProof(unittest.TestCase):
    """Real OpenCode sessions: distinct endpoints, stable per session."""

    DB = Path(os.environ.get("COSMOS_OPENCODE_DB", Path.home() / ".local/share/opencode/opencode.db"))

    def setUp(self) -> None:
        if not self.DB.is_file():
            self.skipTest("OpenCode database not present")
        con = sqlite3.connect(f"file:{self.DB}?mode=ro", uri=True)
        try:
            cur = con.cursor()
            cur.execute("SELECT id, directory FROM session ORDER BY time_created")
            self.rows = [(r[0], r[1] or DIR) for r in cur.fetchall()]
        finally:
            con.close()

    def test_10_real_sessions_get_distinct_admitted_endpoints(self) -> None:
        if len(self.rows) < 2:
            self.skipTest("fewer than two real sessions on this host")
        recs = [ident.build_identity(harness="opencode", session_id=sid,
                                     endpoint_directory=d, trigger_id="opencode:session.context",
                                     head_sha="0" * 40, work_unit="LC1.20")
                for sid, d in self.rows]
        self.assertEqual(len({r["endpoint_id"] for r in recs}), len(recs))
        for r in recs:
            self.assertTrue(ident.admit_identity(r)["admitted"], r)

    def test_20_same_directory_still_yields_distinct_endpoints(self) -> None:
        """The exact scenario the review raised, on real data."""
        if len(self.rows) < 2:
            self.skipTest("fewer than two real sessions on this host")
        by_dir: dict[str, list[str]] = {}
        for sid, d in self.rows:
            by_dir.setdefault(d, []).append(sid)
        shared = [d for d, ids in by_dir.items() if len(ids) >= 2]
        if not shared:
            self.skipTest("no shared-directory session pair on this host")
        d = shared[0]
        recs = [ident.build_identity(harness="opencode", session_id=sid, endpoint_directory=d,
                                     trigger_id="opencode:session.context",
                                     head_sha="0" * 40, work_unit="LC1.20")
                for sid in by_dir[d][:2]]
        self.assertEqual(len({r["endpoint_material"]["directory"] for r in recs}), 1)
        self.assertEqual(len({r["endpoint_id"] for r in recs}), 2,
                         "same directory must not collapse distinct sessions")


if __name__ == "__main__":
    unittest.main(verbosity=2)