"""W1.03 review round 2 — production consumption identity tests.

Covers the live SessionStart and SubagentStart CONSUMPTION paths, endpoint-semantics
admission, and the real-host OpenCode proof. The real-host proof in
``RealHostOpenCodeProof`` deliberately does NOT skip: it is cited as
certification evidence, so an absent opencode.db must fail, not be skipped.
"""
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
from tools import cosmos_session_start as S  # noqa: E402

REAL_DIR = str(REPO_ROOT)
HEAD_SHA = "becad4cac547df0ef467e1f8ece2ccb7746b1e9d"


def fake_git(*a, **k):
    """S._git(root, *args) is positional: a[0] is the Path root."""
    import subprocess as _sp
    args = [str(x) for x in a[1:]]
    if any(x in ("rev-list", "log") for x in args):
        return _sp.CompletedProcess(args, 0, stdout="0" + os.linesep, stderr="")
    return _sp.CompletedProcess(args, 0, stdout=HEAD_SHA + os.linesep, stderr="")
SESSION = "3f7c1e9a-52b8-4c6d-9f01-77a2b3c4d5e6"
DB = Path(os.environ.get("COSMOS_OPENCODE_DB", Path.home() / ".local/share/opencode/opencode.db"))


def git(root: Path, *args: str):
    import subprocess as _sp
    return _sp.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def identity_rows(root: Path, capability: str) -> list[dict]:
    path = root / ".cosmos" / "triggers" / f"{capability}.jsonl"
    if not path.is_file():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").strip().splitlines()]


def temp_repo() -> tuple[tempfile.TemporaryDirectory, Path]:
    """A throwaway git repo so hook paths write outside the live .cosmos."""
    import subprocess as _sp
    td = tempfile.TemporaryDirectory(prefix="w103r2-")
    root = Path(td.name)
    _sp.run(["git", "init", "-b", "main", str(root)], capture_output=True)
    (root / ".git").mkdir(exist_ok=True)
    return td, root


def real_world(root: Path) -> dict:
    """Facts a hook would read from the real repo, pinned deterministically."""
    return {"world": {"head": HEAD_SHA, "environment": "cosmos:environment:developer:cosmos",
                      "stale": False, "bound": True},
            "task": {"objective": "W1.03", "source": "plan", "conflicts": []},
            "tree": {"branch": "launch", "uncommitted": 0, "unpushed": 0},
            "enforcement": {"governed": True}}


def good(**over):
    base = dict(harness="claude-code", session_id=SESSION, endpoint_directory=REAL_DIR,
                trigger_id="hook:SessionStart", head_sha="a" * 40, work_unit="LC1.20")
    base.update(over)
    return ident.build_identity(**base)


class SessionStartConsumption(unittest.TestCase):
    """A: the live SessionStart path must produce admissible identity."""

    def test_10_realistic_payload_yields_admitted_durable_record(self) -> None:
        td, root = temp_repo()
        self.addCleanup(td.cleanup)
        payload = json.dumps({
            "session_id": SESSION, "source": "startup", "model": "claude-opus",
            "transcript_path": str(REPO_ROOT / ".claude" / "projects" / "x" / f"{SESSION}.jsonl"),
            "cwd": REAL_DIR, "hook_event_name": "SessionStart"})
        before = len(identity_rows(root, S.TRIGGER_CAP_SESSION_START))
        with mock.patch.object(S, "_git", side_effect=fake_git), \
             mock.patch.object(S, "envelope_work_unit", return_value="LC1.20"):
            S.handle_hook(root, payload, refresh=False)
        rows = identity_rows(root, S.TRIGGER_CAP_SESSION_START)
        self.assertGreater(len(rows), before, "handle_hook must append a firing record")
        rec = rows[-1]
        self.assertTrue(rec["identity_admission"]["admitted"],
                        f"SessionStart identity must be admissible: {rec['identity_admission']}")
        self.assertEqual(rec["identity_admission"]["status"], "ADMITTED")

    def test_20_exact_head_work_unit_harness_session_endpoint(self) -> None:
        td, root = temp_repo()
        self.addCleanup(td.cleanup)
        payload = json.dumps({"session_id": SESSION, "source": "startup",
                              "transcript_path": f"C:/x/{SESSION}.jsonl", "cwd": REAL_DIR,
                              "hook_event_name": "SessionStart"})
        with mock.patch.object(S, "_git", side_effect=fake_git),              mock.patch.object(S, "envelope_work_unit", return_value="LC1.20"):
            S.handle_hook(root, payload, refresh=False)
        rows = identity_rows(root, S.TRIGGER_CAP_SESSION_START)
        rec = [r for r in rows if r["identity"].get("session_id") == SESSION]
        self.assertTrue(rec, "the realistic SessionStart record must be present")
        i = rec[-1]["identity"]
        head = HEAD_SHA
        self.assertEqual(i["head_sha"], head)
        self.assertEqual(len(i["head_sha"]), 40, "identity binds the FULL commit id")
        self.assertEqual(i["work_unit"], "LC1.20")
        self.assertEqual(i["harness"], "claude-code")
        self.assertEqual(i["session_id"], SESSION)
        self.assertEqual(i["endpoint_id"],
                         ident.derive_endpoint_id("claude-code", REAL_DIR, SESSION))
        self.assertEqual(i["endpoint_kind"], "session-scoped")
        # world_id carries whatever world_facts() actually reports; it must be
        # the same value the binding observed, never a remembered constant.
        self.assertEqual(i["world_id"], S.world_facts(root).get("environment"))

    def test_30_missing_session_is_not_admitted(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w103r2-ss-") as td:
            root = Path(td)
            (root / ".git").mkdir()
            with mock.patch.object(S, "_git", side_effect=lambda *a, **k: __import__(
                    "subprocess").CompletedProcess([str(x) for x in a[1:]], 0,
                                                   stdout="b" * 40 + os.linesep, stderr="")), \
                 mock.patch.object(S, "collect", return_value={
                     "world": {"head": "b" * 40, "environment": "w", "stale": False, "bound": True},
                     "task": {"objective": "W1.03", "source": "plan", "conflicts": []},
                     "tree": {"branch": "b", "uncommitted": 0, "unpushed": 0},
                     "enforcement": {"governed": True}}):
                S.handle_hook(root, json.dumps({"cwd": REAL_DIR}), refresh=False)
            rec = identity_rows(root, S.TRIGGER_CAP_SESSION_START)[-1]
        self.assertFalse(rec["identity_admission"]["admitted"])
        self.assertIn("missing-field:session_id", rec["identity_admission"]["reasons"])

    def test_40_null_session_is_not_admitted(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w103r2-null-") as td:
            root = Path(td)
            (root / ".git").mkdir()
            with mock.patch.object(S, "_git", side_effect=lambda *a, **k: __import__(
                    "subprocess").CompletedProcess([str(x) for x in a[1:]], 0,
                                                   stdout="b" * 40 + os.linesep, stderr="")), \
                 mock.patch.object(S, "collect", return_value={
                     "world": {"head": "b" * 40, "environment": "w", "stale": False, "bound": True},
                     "task": {"objective": "W1.03", "source": "plan", "conflicts": []},
                     "tree": {"branch": "b", "uncommitted": 0, "unpushed": 0},
                     "enforcement": {"governed": True}}):
                S.handle_hook(root, json.dumps({"session_id": None, "cwd": REAL_DIR}),
                              refresh=False)
            rec = identity_rows(root, S.TRIGGER_CAP_SESSION_START)[-1]
        self.assertFalse(rec["identity_admission"]["admitted"])

    def test_50_missing_endpoint_material_is_not_admitted(self) -> None:
        """No cwd/transcript_path -> no endpoint -> not admitted, never faked."""
        with tempfile.TemporaryDirectory(prefix="w103r2-noep-") as td:
            root = Path(td)
            (root / ".git").mkdir()
            with mock.patch.object(S, "_git", side_effect=lambda *a, **k: __import__(
                    "subprocess").CompletedProcess([str(x) for x in a[1:]], 0,
                                                   stdout="b" * 40 + os.linesep, stderr="")), \
                 mock.patch.object(S, "collect", return_value={
                     "world": {"head": "b" * 40, "environment": "w", "stale": False, "bound": True},
                     "task": {"objective": "W1.03", "source": "plan", "conflicts": []},
                     "tree": {"branch": "b", "uncommitted": 0, "unpushed": 0},
                     "enforcement": {"governed": True}}):
                S.handle_hook(root, json.dumps({"session_id": SESSION}), refresh=False)
            rec = identity_rows(root, S.TRIGGER_CAP_SESSION_START)[-1]
        self.assertFalse(rec["identity_admission"]["admitted"])
        self.assertIsNone(rec["identity"]["endpoint_id"])
        self.assertIn("missing-field:endpoint_id", rec["identity_admission"]["reasons"])


class SubagentConsumption(unittest.TestCase):
    """B: the CONSUMED envelope must itself be ADMITTED."""

    def _run(self, payload: dict) -> tuple[dict, dict]:
        """Drive handle_subagent_hook and capture the envelope the subagent got."""
        captured: dict = {}
        real_bind = S.bind

        def spy(adapter_id, root, **kw):
            projection = real_bind(adapter_id, root, **kw)
            captured["envelope"] = projection["envelope"]
            return projection

        td, root = temp_repo()
        self.addCleanup(td.cleanup)
        with mock.patch.object(S, "bind", side_effect=spy),              mock.patch.object(S, "_git", side_effect=fake_git),              mock.patch.object(S, "envelope_work_unit", return_value="LC1.20"):
            S.handle_subagent_hook(root, json.dumps(payload))
        rows = identity_rows(root, S.TRIGGER_CAP_SUBAGENT_BIND)
        return captured["envelope"], rows[-1]

    def test_10_consumed_envelope_is_admitted(self) -> None:
        env, rec = self._run({"session_id": SESSION, "agent_type": "general",
                              "agent_id": "ag_01HXYZ", "cwd": REAL_DIR,
                              "hook_event_name": "SubagentStart"})
        self.assertEqual(env["identity_status"], "ADMITTED",
                         "the envelope the subagent CONSUMED must be admitted")
        self.assertTrue(env["identity_admission"]["admitted"])
        self.assertTrue(rec["identity_admission"]["admitted"])

    def test_20_consumed_envelope_identity_matches_persisted_record(self) -> None:
        env, rec = self._run({"session_id": SESSION, "agent_type": "general",
                              "agent_id": "ag_01HXYZ2", "cwd": REAL_DIR,
                              "hook_event_name": "SubagentStart"})
        for field in ("harness", "session_id", "endpoint_id", "endpoint_kind",
                      "head_sha", "work_unit", "world_id"):
            with self.subTest(field=field):
                self.assertEqual(env["identity"][field], rec["identity"][field],
                                 "consumed envelope and persisted record must agree")

    def test_30_missing_subagent_identity_is_not_admitted(self) -> None:
        env, rec = self._run({"agent_type": "general", "agent_id": "ag_none",
                              "cwd": REAL_DIR, "hook_event_name": "SubagentStart"})
        self.assertEqual(env["identity_status"], "NOT-ADMITTED")
        self.assertFalse(rec["identity_admission"]["admitted"])
        self.assertIn("missing-field:session_id", rec["identity_admission"]["reasons"])

    def test_40_no_post_hoc_enrichment_is_needed(self) -> None:
        """The persisted identity must equal the one the envelope consumed —
        structurally, because build happens before bind."""
        env, rec = self._run({"session_id": SESSION, "agent_type": "general",
                              "agent_id": "ag_nohoc", "cwd": REAL_DIR,
                              "hook_event_name": "SubagentStart"})
        self.assertEqual(env["identity"], rec["identity"],
                         "identical objects: no post-hoc enrichment")


class EndpointSemanticsAdmission(unittest.TestCase):
    """C: endpoint_kind and derivation provenance are enforced."""

    def test_10_endpoint_kind_required(self) -> None:
        rec = good()
        self.assertEqual(rec["endpoint_kind"], "session-scoped")
        self.assertTrue(ident.admit_identity(rec)["admitted"])
        for bad in (None, "", "unknown"):
            with self.subTest(kind=bad):
                v = ident.admit_identity({**rec, "endpoint_kind": bad})
                self.assertFalse(v["admitted"])
                self.assertIn("missing-field:endpoint_kind", v["reasons"])

    def test_20_stronger_false_labels_rejected(self) -> None:
        rec = good()
        for claim in ("process-instance", "connection", "process", "connection-instance"):
            with self.subTest(claim=claim):
                v = ident.admit_identity({**rec, "endpoint_kind": claim})
                self.assertFalse(v["admitted"])
                self.assertIn("endpoint-kind-not-session-scoped", v["reasons"])

    def test_30_material_session_mismatch_rejected(self) -> None:
        rec = good()
        bad = dict(rec)
        bad["endpoint_material"] = dict(rec["endpoint_material"], session_id="ses_OTHER")
        v = ident.admit_identity(bad)
        self.assertFalse(v["admitted"])
        self.assertIn("endpoint-material-session-mismatch", v["reasons"])

    def test_40_forged_endpoint_still_rejected(self) -> None:
        v = ident.admit_identity({**good(), "endpoint_id": "ep" + "0" * 32})
        self.assertIn("endpoint-forged", v["reasons"])
        v = ident.admit_identity({**good(), "endpoint_id": "not-an-endpoint"})
        self.assertFalse(v["admitted"])


class McpRemainsUnadmitted(unittest.TestCase):
    """D: MCP identity coverage is W1.05's, not silently solved here."""

    def test_10_binding_without_identity_is_not_admitted(self) -> None:
        out = B.binding(root=REPO_ROOT)
        self.assertFalse(out["identity_available"])
        self.assertEqual(out["identity_status"], "NOT-ADMITTED")
        self.assertEqual(out["identity_admission"]["reasons"], ["no-identity-supplied"])


class CertificationSuiteIntegrity(unittest.TestCase):
    """The real-host proof must stay a no-skip host suite, never a CI test."""

    CERT = REPO_ROOT / "runtime" / "certification" / "test_certify_opencode_identity.py"

    def test_10_certification_suite_exists(self) -> None:
        self.assertTrue(self.CERT.is_file(), self.CERT)

    def test_20_it_is_outside_ci_discovery(self) -> None:
        """CI runs `unittest discover -s runtime/tests`; the proof must not be there."""
        self.assertNotIn("tests", self.CERT.relative_to(REPO_ROOT).parts[:2],
                         "the host proof must stay outside runtime/tests")

    def test_30_it_cannot_silently_become_a_skipping_test(self) -> None:
        src = self.CERT.read_text(encoding="utf-8")
        self.assertNotIn("skipTest", src,
                         "certification evidence must fail, not skip, when the host lacks opencode.db")
        self.assertIn("RealHostOpenCodeProof", src,
                      "sanity: this is the no-skip real-host proof")


if __name__ == "__main__":
    unittest.main(verbosity=2)
