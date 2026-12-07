#!/usr/bin/env python3
"""W1.03 — REAL harness identity evidence (not fixtures).

The W1.03 contract is explicit: "fixtures prove schema/logic only. Any claim
that a real harness consumes identity must use real harness evidence."

This module reads the actual commissioned OpenCode surface on this host and
proves that the identity Cosmos records is the harness's own, not invented.
It SKIPS (never fakes) when the harness is not installed.
"""
from __future__ import annotations

import json
import os
import sqlite3
from tools import cosmos_proc as subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_identity as ident  # noqa: E402

def _db_candidates() -> tuple[Path, ...]:
    override = os.environ.get("COSMOS_OPENCODE_DB")
    candidates = [Path(override)] if override else []
    candidates.extend((
        Path.home() / ".local/share/opencode/opencode.db",
        Path.home() / "AppData/Local/opencode/opencode.db",
    ))
    return tuple(candidates)


DB_CANDIDATES = _db_candidates()


def _db() -> Path | None:
    for p in DB_CANDIDATES:
        if p.is_file():
            return p
    return None


class RealOpenCodeIdentity(unittest.TestCase):
    """Real harness session ids, read from OpenCode's own database."""

    def setUp(self) -> None:
        self.db = _db()
        if self.db is None:
            self.skipTest("OpenCode database not present on this host")

    def _sessions(self) -> list[tuple[str, str, str]]:
        con = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True)
        try:
            cur = con.cursor()
            cur.execute("SELECT id, directory, slug FROM session ORDER BY time_created")
            return [(r[0], r[1] or "", r[2] or "") for r in cur.fetchall()]
        finally:
            con.close()

    def test_10_real_harness_owns_real_session_ids(self) -> None:
        rows = self._sessions()
        if not rows:
            self.skipTest("no OpenCode sessions recorded on this host yet")
        for sid, directory, slug in rows:
            with self.subTest(session=sid):
                self.assertTrue(sid.startswith("ses_"),
                                "real OpenCode session ids carry the ses_ prefix")
                self.assertTrue(len(sid) >= 10)

    def test_20_real_session_id_is_admitted_unchanged(self) -> None:
        """A real id must be admitted verbatim — no rewriting, no reformat."""
        rows = self._sessions()
        if not rows:
            self.skipTest("no OpenCode sessions recorded on this host yet")
        sid, directory, _slug = rows[0]
        rec = ident.build_identity(
            harness="opencode",
            session_id=sid,
            endpoint_directory=directory or str(REPO_ROOT),
            trigger_id="opencode:session.context",
            head_sha="0" * 40,
            work_unit="LC1.20",
        )
        self.assertEqual(rec["session_id"], sid, "identity must be the harness's own id")
        verdict = ident.admit_identity(rec)
        self.assertTrue(verdict["admitted"], verdict["reasons"])

    def test_30_two_real_sessions_are_distinct_under_our_contract(self) -> None:
        rows = self._sessions()
        if len(rows) < 2:
            self.skipTest("fewer than two real OpenCode sessions on this host")
        ids = [r[0] for r in rows[:2]]
        self.assertEqual(len(set(ids)), 2, "distinct real sessions must stay distinct")


class RealPluginPayload(unittest.TestCase):
    """The shipped plugin must not send session_id: null, and must forward
    the harness session id verbatim."""

    PLUGIN = REPO_ROOT / "tools" / "cosmos_opencode_push.js"

    def test_10_plugin_no_longer_emits_null_session(self) -> None:
        source = self.PLUGIN.read_text(encoding="utf-8")
        self.assertNotIn("session_id: null", source,
                         "the W1.03 defect (session_id: null) must be gone")
        self.assertNotIn('"session_id": null', source)

    def test_20_plugin_forwards_harness_session_id(self) -> None:
        source = self.PLUGIN.read_text(encoding="utf-8")
        self.assertIn("sessionID", source)
        self.assertRegex(source, r"session_id:\s*sessionID",
                         "the plugin must assign the harness session id verbatim")
        # No fabricated identity. Scoped to the payload construction, because
        # Date.now() legitimately governs the 30s refresh cache elsewhere.
        payload_block = source.split('hook_event_name: "UserPromptSubmit"')[1].split("BIND_TIMEOUT_MS")[0]
        for forbidden in ("Math.random", "Date.now", "process.pid",
                          "crypto.randomUUID", "toISOString"):
            self.assertNotIn(forbidden, payload_block,
                             f"{forbidden} would fabricate identity")

    def test_30_plugin_declares_its_harness_id(self) -> None:
        source = self.PLUGIN.read_text(encoding="utf-8")
        self.assertIn('harness: "opencode"', source)


class RealContinuityIdentityEndToEnd(unittest.TestCase):
    """Drive the REAL continuity entry point with a REAL harness-shaped payload."""

    def test_10_real_session_payload_is_admitted(self) -> None:
        db = _db()
        if db is None:
            self.skipTest("OpenCode database not present on this host")
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            cur = con.cursor()
            cur.execute("SELECT id, directory FROM session ORDER BY time_created")
            rows = [(r[0], r[1] or "") for r in cur.fetchall()]
        finally:
            con.close()
        if not rows:
            self.skipTest("no real OpenCode session available on this host")
        sid, directory = rows[0]
        rec = ident.build_identity(
            harness="opencode", session_id=sid,
            endpoint_directory=directory or str(REPO_ROOT),
            trigger_id="opencode:session.context",
            head_sha=subprocess.run(
                ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
                capture_output=True, text=True).stdout.strip().lower() or None,
            work_unit="LC1.20")
        self.assertTrue(ident.admit_identity(rec)["admitted"], ident.admit_identity(rec))


if __name__ == "__main__":
    unittest.main(verbosity=2)