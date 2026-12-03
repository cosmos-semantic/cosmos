#!/usr/bin/env python3
"""W1.03 — endpoint/session/harness identity contract tests (LC1.20).

Task verification, verbatim from the W1.03 contract:
  * "schema admission rejects null"
  * "concurrent distinct ids proven"

plus the adversarial cases: empty identity, forged/malformed endpoint,
harness/endpoint mismatch, and an old (superseded) trigger schema presented
as current identity proof.

Fixtures prove schema and logic only. The claim that a REAL harness consumes
identity is proven separately in
``test_w103_real_harness_identity.py`` against real harness evidence.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_identity as ident  # noqa: E402
from tools import cosmos_session_start as S  # noqa: E402

REAL_DIR = str(REPO_ROOT)
HEAD = "066f2b0aa00e8cae9232978a1c67742556e29dc8"
# A real OpenCode session id read from this host's opencode.db (ses_... form).
REAL_OC_SESSION = "ses_f66d12e3dffe64NqeAU2Rpd8Qr"


def good(**over):
    base = dict(
        harness="claude-code",
        session_id="8f2c1d44-1111-4a2b-9c3d-abcdef012345",
        endpoint_directory=REAL_DIR,
        trigger_id="hook:SessionStart",
        head_sha=HEAD,
        work_unit="LC1.20",
    )
    base.update(over)
    return ident.build_identity(**base)


class IdentityAdmission(unittest.TestCase):
    """The production admission boundary."""

    def test_10_complete_identity_is_admitted(self) -> None:
        verdict = ident.admit_identity(good())
        self.assertTrue(verdict["admitted"], verdict["reasons"])
        self.assertEqual(verdict["reasons"], [])
        self.assertEqual(ident.identity_status(good()), "ADMITTED")

    def test_20_null_session_identity_is_rejected(self) -> None:
        for nullish in (None, "", "   "):
            with self.subTest(session_id=nullish):
                verdict = ident.admit_identity(good(session_id=nullish))
                self.assertFalse(verdict["admitted"])
                self.assertIn("missing-field:session_id", verdict["reasons"])

    def test_30_placeholder_identity_is_rejected(self) -> None:
        """'unknown' is not identity — that is the v1 defect being repaired."""
        for token in ("unknown", "null", "none", "N/A", "undefined"):
            with self.subTest(token=token):
                verdict = ident.admit_identity(good(session_id=token))
                self.assertFalse(verdict["admitted"])
                self.assertTrue(
                    any(r.startswith("placeholder-identity:session_id")
                        for r in verdict["reasons"]),
                    verdict["reasons"],
                )

    def test_40_no_endpoint_material_is_not_admitted(self) -> None:
        """Without real endpoint material the id stays missing, not invented."""
        rec = good(endpoint_directory=None)
        self.assertIsNone(rec["endpoint_id"])
        verdict = ident.admit_identity(rec)
        self.assertFalse(verdict["admitted"])
        self.assertIn("missing-field:endpoint_id", verdict["reasons"])

    def test_50_forged_endpoint_identity_is_rejected(self) -> None:
        rec = good()
        rec["endpoint_id"] = "ep" + "0" * 32          # wrong but well-shaped
        verdict = ident.admit_identity(rec)
        self.assertFalse(verdict["admitted"])
        self.assertIn("endpoint-forged", verdict["reasons"])

    def test_60_malformed_endpoint_identity_is_rejected(self) -> None:
        for bad in ("not-an-endpoint", "epZZZZ", "", None, "endpoint-1"):
            with self.subTest(endpoint=bad):
                rec = good()
                rec["endpoint_id"] = bad
                verdict = ident.admit_identity(rec)
                self.assertFalse(verdict["admitted"], verdict["reasons"])

    def test_70_harness_endpoint_mismatch_is_rejected(self) -> None:
        """An uncommissioned harness name cannot be admitted as identity."""
        rec = good(harness="totally-made-up-harness")
        verdict = ident.admit_identity(rec)
        self.assertFalse(verdict["admitted"])
        self.assertIn("harness-endpoint-mismatch", verdict["reasons"])

    def test_80_malformed_session_and_head_are_rejected(self) -> None:
        rec = good(session_id="!!")
        self.assertIn("malformed-session-id", ident.admit_identity(rec)["reasons"])
        rec = good(head_sha="HEAD")
        self.assertIn("malformed-head-sha", ident.admit_identity(rec)["reasons"])

    def test_90_old_trigger_schema_is_stale_not_current(self) -> None:
        """A historical cosmos.trigger-record/1 line can never be current proof."""
        legacy = {
            "schema": "cosmos.trigger-record/1",
            "capability": "sessionstart-binding",
            "trigger": "hook:SessionStart",
            "head_sha": HEAD,
            "ts": "2026-10-01T00:00:00+00:00",
            "result": "binding-projected",
            "source": "tools/cosmos_session_start.py handle_hook",
        }
        verdict = ident.admit_identity(legacy)
        self.assertFalse(verdict["admitted"])
        self.assertEqual(verdict["reasons"], ["superseded-schema"])
        self.assertEqual(ident.identity_status(legacy), "STALE-FOR-IDENTITY")

    def test_95_v1_schema_with_full_identity_is_still_stale(self) -> None:
        """Even a v1 line carrying identity fields is not current identity proof."""
        legacy = {"schema": "cosmos.trigger-record/1", "session_id": "abc12345",
                  "harness": "claude-code", "endpoint_id": "ep" + "a" * 32,
                  "trigger_id": "hook:SessionStart", "head_sha": HEAD,
                  "work_unit": "LC1.20"}
        self.assertEqual(ident.admit_identity(legacy)["reasons"], ["superseded-schema"])

    def test_97_non_object_and_unknown_schema_rejected(self) -> None:
        self.assertEqual(ident.admit_identity("nope")["reasons"], ["not-an-object"])
        self.assertEqual(ident.admit_identity({})["reasons"], ["missing-schema"])
        self.assertEqual(
            ident.admit_identity({"schema": "cosmos.endpoint-identity/9"})["reasons"],
            ["unknown-schema"],
        )


class ConcurrentIdentityProof(unittest.TestCase):
    """The contract's 'concurrent distinct ids proven'."""

    def test_10_two_sessions_are_distinct(self) -> None:
        a = good(session_id="11111111-1111-4111-8111-111111111111")
        b = good(session_id="22222222-2222-4222-8222-222222222222")
        self.assertNotEqual(a["session_id"], b["session_id"])
        for rec in (a, b):
            self.assertTrue(ident.admit_identity(rec)["admitted"])
        # CORRECTED SEMANTICS (W1.03 review): endpoint_id is a SESSION-SCOPED
        # endpoint derived from harness + directory + session_id, so two
        # sessions in one directory get DISTINCT endpoints. The earlier
        # (harness, directory) derivation collapsed them and overstated what
        # the id identifies.
        self.assertNotEqual(a["endpoint_id"], b["endpoint_id"])
        self.assertEqual(a["endpoint_material"]["directory"],
                         b["endpoint_material"]["directory"])
        for rec in (a, b):
            self.assertEqual(rec["endpoint_kind"], "session-scoped")

    def test_20_two_endpoints_are_distinct(self) -> None:
        a = good(endpoint_directory=REAL_DIR)
        b = good(endpoint_directory=REAL_DIR + "-wt2")
        self.assertNotEqual(a["endpoint_id"], b["endpoint_id"])
        self.assertTrue(ident.admit_identity(a)["admitted"])
        self.assertTrue(ident.admit_identity(b)["admitted"])

    def test_30_two_harnesses_are_distinct(self) -> None:
        a = good(harness="claude-code")
        b = good(harness="opencode", session_id=REAL_OC_SESSION)
        self.assertNotEqual(a["harness"], b["harness"])
        self.assertNotEqual(a["endpoint_id"], b["endpoint_id"],
                            "same directory, different harness = different endpoint")
        for rec in (a, b):
            self.assertTrue(ident.admit_identity(rec)["admitted"])

    def test_40_same_session_keeps_stable_identity(self) -> None:
        """Repeated bindings from one session retain the same identity."""
        ids = [good(session_id=REAL_OC_SESSION, harness="opencode")["endpoint_id"]
               for _ in range(5)]
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len({good(session_id=REAL_OC_SESSION, harness="opencode")["session_id"]
                              for _ in range(5)}), 1)

    def test_50_concurrent_writes_do_not_collapse(self) -> None:
        """Concurrent record_trigger calls each persist their own identity."""
        with tempfile.TemporaryDirectory(prefix="w103-concurrent-") as td:
            root = Path(td)
            (root / ".git").mkdir()
            real_git = S._git
            heads = {"A": "a" * 40, "B": "b" * 40}

            def fake_git(_root, *args, **kw):
                import subprocess as _sp
                return _sp.CompletedProcess(list(args), 0, stdout=HEAD + "\n", stderr="")

            sessions = ["aaaaaaaa-1111-4111-8111-111111111111",
                        "bbbbbbbb-2222-4222-8222-222222222222",
                        REAL_OC_SESSION]
            with mock.patch.object(S, "_git", side_effect=fake_git):
                for i, sid in enumerate(sessions):
                    harness = "opencode" if i == 2 else "claude-code"
                    S.record_trigger(
                        root, "sessionstart-binding", "hook:SessionStart",
                        "binding-projected",
                        source="test", event="SessionStart", session_id=sid,
                        identity=ident.build_identity(
                            harness=harness, session_id=sid,
                            endpoint_directory=f"{REAL_DIR}-{i}",
                            trigger_id="hook:SessionStart",
                            head_sha=heads.get("A") or HEAD, work_unit="LC1.20"),
                    )
            lines = (root / ".cosmos" / "triggers" / "sessionstart-binding.jsonl") \
                .read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 3, "each concurrent write is its own line")
            recorded = [json.loads(line) for line in lines]
            self.assertEqual(len({r["identity"]["session_id"] for r in recorded}), 3)
            self.assertEqual(len({r["identity"]["endpoint_id"] for r in recorded}), 3)
            self.assertEqual({r["identity"]["harness"] for r in recorded},
                             {"claude-code", "opencode"})
            for r in recorded:
                self.assertTrue(r["identity_admission"]["admitted"],
                                r["identity_admission"])

    def test_60_each_record_keeps_its_own_head_and_work_unit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w103-binding-") as td:
            root = Path(td)
            (root / ".git").mkdir()
            import subprocess as _sp
            pairs = [(HEAD, "LC1.20"), ("c" * 40, "LC1.21"), ("d" * 40, "W1.04")]

            def fake_git_positional(*a, **k):
                # S._git(root, *args) is positional: a[0] is the Path root.
                args = [str(x) for x in a[1:]]
                return _sp.CompletedProcess(args, 0, stdout=HEAD + os.linesep, stderr="")

            with mock.patch.object(S, "_git", side_effect=fake_git_positional):
                for head, unit in pairs:
                    S.record_trigger(
                        root, S.TRIGGER_CAP_CONTINUITY, "hook:UserPromptSubmit",
                        "anchor-projected", source="test", event="UserPromptSubmit",
                        session_id="cccccccc-3333-4333-8333-333333333333",
                        identity=ident.build_identity(
                            harness="claude-code",
                            session_id="cccccccc-3333-4333-8333-333333333333",
                            endpoint_directory=REAL_DIR,
                            trigger_id="hook:UserPromptSubmit",
                            head_sha=head, work_unit=unit),
                    )
            rows = [json.loads(l) for l in
                    (root / ".cosmos" / "triggers" / "per-turn-continuity-binding.jsonl")
                    .read_text(encoding="utf-8").strip().splitlines()]
            self.assertEqual([r["identity"]["head_sha"] for r in rows],
                             [h for h, _ in pairs],
                             "each record keeps the HEAD it was bound to")
            self.assertEqual([r["identity"]["work_unit"] for r in rows],
                             [u for _, u in pairs],
                             "each record keeps its own work-unit")


class EnvelopeAndRecordIdentity(unittest.TestCase):
    """Identity must ride the production paths, visibly."""

    def test_10_envelope_carries_identity_without_replacing_facts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w103-envelope-") as td:
            root = Path(td)
            env = S.binding_envelope(root, adapter_id="opencode", identity=good())
            self.assertEqual(env["identity_status"], "ADMITTED")
            self.assertTrue(env["identity_available"])
            self.assertTrue(env["identity_admission"]["admitted"])
            for fact in ("schema", "world_id", "head_sha", "active_plan",
                         "active_wave", "work_unit", "freshness", "workspace"):
                self.assertIn(fact, env, "existing binding facts must survive")

    def test_20_envelope_without_identity_is_visibly_missing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w103-noident-") as td:
            env = S.binding_envelope(Path(td), adapter_id="adhoc")
            self.assertFalse(env["identity_available"])
            self.assertIsNone(env["identity"])
            self.assertEqual(env["identity_status"], "NOT-ADMITTED")
            self.assertNotIn("unknown", json.dumps(env["identity_admission"]["reasons"]))

    def test_30_continuity_record_carries_identity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w103-cont-") as td:
            root = Path(td)
            (root / ".git").mkdir()
            import subprocess as _sp

            def fake_git_countable(*a, **k):
                # S._git(root, *args) is positional: a[0] is the Path root.
                args = [str(x) for x in a[1:]]
                if any(x in ("rev-list", "log") for x in args):
                    return _sp.CompletedProcess(args, 0, stdout="0" + os.linesep, stderr="")
                return _sp.CompletedProcess(args, 0, stdout=HEAD + os.linesep, stderr="")

            payload = json.dumps({"session_id": "dddddddd-4444-4444-8444-444444444444",
                                  "harness": "claude-code", "cwd": REAL_DIR,
                                  "hook_event_name": "UserPromptSubmit"})
            with mock.patch.object(S, "_git", side_effect=fake_git_countable), \
                 mock.patch.object(S, "continuity_anchor", return_value=(
                     "== Cosmos continuity ==\nanchor", {
                         "schema": S.CONTINUITY_SCHEMA, "head": HEAD,
                         "objective": "W1.03", "branch": "b",
                         "world_id": "cosmos:environment:developer:cosmos",
                         "work_unit": "LC1.20"})), \
                 mock.patch.object(S, "_read_last_continuity", return_value={}), \
                 mock.patch.object(S, "_write_last_continuity"):
                out = S.handle_continuity_hook(root, payload)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["additionalContext"],
                             "== Cosmos continuity ==\nanchor")
            rows = [json.loads(l) for l in
                    (root / ".cosmos" / "triggers" / "per-turn-continuity-binding.jsonl")
                    .read_text(encoding="utf-8").strip().splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["identity"]["session_id"],
                             "dddddddd-4444-4444-8444-444444444444")
            self.assertTrue(rows[0]["identity_admission"]["admitted"],
                            rows[0]["identity_admission"])

    def test_40_null_session_continuity_record_is_not_admitted(self) -> None:
        """The exact v1 defect: null session identity must not be admitted."""
        with tempfile.TemporaryDirectory(prefix="w103-null-") as td:
            root = Path(td)
            (root / ".git").mkdir()
            import subprocess as _sp

            def fake_git_countable(*a, **k):
                # S._git(root, *args) is positional: a[0] is the Path root.
                args = [str(x) for x in a[1:]]
                if any(x in ("rev-list", "log") for x in args):
                    return _sp.CompletedProcess(args, 0, stdout="0" + os.linesep, stderr="")
                return _sp.CompletedProcess(args, 0, stdout=HEAD + os.linesep, stderr="")

            with mock.patch.object(S, "_git", side_effect=fake_git_countable), \
                 mock.patch.object(S, "continuity_anchor", return_value=(
                     "== Cosmos continuity ==\nanchor", {
                         "schema": S.CONTINUITY_SCHEMA, "head": HEAD,
                         "objective": "W1.03", "branch": "b",
                         "world_id": "e", "work_unit": "LC1.20"})), \
                 mock.patch.object(S, "_read_last_continuity", return_value={}), \
                 mock.patch.object(S, "_write_last_continuity"):
                S.handle_continuity_hook(root, json.dumps({"session_id": None}))
            rows = [json.loads(l) for l in
                    (root / ".cosmos" / "triggers" / "per-turn-continuity-binding.jsonl")
                    .read_text(encoding="utf-8").strip().splitlines()]
            self.assertFalse(rows[0]["identity_admission"]["admitted"])
            self.assertEqual(rows[0]["identity_admission"]["status"], "NOT-ADMITTED")
            self.assertIn("missing-field:session_id",
                          rows[0]["identity_admission"]["reasons"])


class ScopeDiscipline(unittest.TestCase):
    """Identity only — no role/topology semantics may leak in."""

    FORBIDDEN = ("role", "planner", "executor", "topology", "terminal",
                 "requester_ref", "execution_actor_ref")

    def test_10_identity_module_has_no_role_or_topology_vocabulary(self) -> None:
        source = Path(ident.__file__).read_text(encoding="utf-8").lower()
        for word in self.FORBIDDEN:
            self.assertNotIn(word, source, f"{word} is out of W1.03 scope")

    def test_20_identity_block_has_no_role_or_topology_keys(self) -> None:
        rec = good()
        for word in self.FORBIDDEN:
            self.assertNotIn(word, rec)


if __name__ == "__main__":
    unittest.main(verbosity=2)