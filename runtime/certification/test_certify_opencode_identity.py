"""HOST CERTIFICATION EVIDENCE — real OpenCode identity on this machine.

Deliberately NOT under runtime/tests: the CI workflows run
`unittest discover -s runtime/tests`, and a CI runner has no
~/.local/share/opencode/opencode.db. A skippable in-CI test would prove
nothing, and a failing in-CI test would be a false regression, so this suite
lives outside CI discovery and is executed explicitly on the host that has the
real harness.

It does NOT skip. An absent opencode.db FAILS here, because this suite is only
cited as certification evidence when it actually ran.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import cosmos_identity as ident  # noqa: E402

REAL_DIR = os.environ.get("COSMOS_REAL_DIR", str(REPO_ROOT))
HEAD_SHA = "266283a9ebff91d01ed0a82bde7eb2215c0099be"
DB = Path(os.environ.get("COSMOS_OPENCODE_DB", Path.home() / ".local/share/opencode/opencode.db"))


class RealHostOpenCodeProof(unittest.TestCase):
    """CERTIFICATION EVIDENCE — no skipping.

    A test that can skip cannot prove a real-host claim, so an absent
    opencode.db fails here rather than skipping.
    """

    def test_10_database_is_present(self) -> None:
        self.assertTrue(DB.is_file(),
                        f"certification evidence requires the real host database at {DB}")

    def test_20_two_real_sessions_distinct_and_stable(self) -> None:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            cur = con.cursor()
            cur.execute("SELECT id, directory FROM session ORDER BY time_created")
            rows = [(r[0], r[1] or REAL_DIR) for r in cur.fetchall()]
        finally:
            con.close()
        self.assertGreaterEqual(len(rows), 2,
                                "certification evidence requires >=2 real sessions")
        recs = [ident.build_identity(harness="opencode", session_id=sid,
                                     endpoint_directory=d, trigger_id="opencode:session.context",
                                     head_sha="0" * 40, work_unit="LC1.20") for sid, d in rows]
        for r in recs:
            self.assertTrue(ident.admit_identity(r)["admitted"], r)
        self.assertEqual(len({r["endpoint_id"] for r in recs}), len(recs),
                         "distinct real sessions must have distinct endpoints")
        first = rows[0]
        again = ident.build_identity(harness="opencode", session_id=first[0],
                                     endpoint_directory=first[1],
                                     trigger_id="opencode:session.context",
                                     head_sha="0" * 40, work_unit="LC1.20")
        self.assertEqual(again["endpoint_id"], recs[0]["endpoint_id"],
                         "endpoint identity must be stable for one real session")


if __name__ == "__main__":
    unittest.main(verbosity=2)