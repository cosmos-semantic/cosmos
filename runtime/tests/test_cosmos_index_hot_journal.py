"""Regression (H1): a write killed before it committed leaves a hot journal next to the retrieval index. A read-only
open cannot roll it back, so every later bind failed with "attempt to write a readonly database" and fell back to
name matching. The read path must recover the journal; a genuinely corrupt file must still be reported as unreadable,
and a degraded bind must say so in its text."""
from __future__ import annotations

import os
import shutil
import sqlite3
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools import cosmos_bind
from tools.cosmos_retrieval import index


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, timeout=120)


class HotJournalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-hot-journal-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.root.mkdir()
        _git(self.root, "init", "-q")
        (self.root / "auth.py").write_text("def alpha_session():\n    return 'token'\n", encoding="utf-8")
        _git(self.root, "add", ".")
        _git(self.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "seed")
        index.build_index(self.root)
        self.db = index.index_path_for(self.root)
        self.before = self._count()

    def _count(self) -> int:
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        finally:
            conn.close()

    def _leave_hot_journal(self) -> None:
        """What a killed build leaves behind: changed pages written to the database file, and the rollback journal
        still present because the transaction never committed."""
        backup = Path(tempfile.mkdtemp(prefix="cosmos-hot-backup-"))
        self.addCleanup(shutil.rmtree, backup, True)
        live = sqlite3.connect(str(self.db), isolation_level=None)
        live.execute("PRAGMA cache_size=2")
        live.execute("BEGIN IMMEDIATE")
        live.execute("DELETE FROM files")
        live.execute("CREATE TABLE killed_build AS SELECT randomblob(900) AS b FROM "
                     "(WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM r WHERE x<4000) SELECT x FROM r)")
        shutil.copy2(self.db, backup / self.db.name)
        shutil.copy2(str(self.db) + "-journal", backup / (self.db.name + "-journal"))
        live.execute("ROLLBACK")  # the live connection lets go; the copies are the killed process's state
        live.close()
        shutil.copy2(backup / self.db.name, self.db)
        shutil.copy2(backup / (self.db.name + "-journal"), str(self.db) + "-journal")
        self.assertTrue(Path(str(self.db) + "-journal").is_file())

    def test_the_reproduction_fails_without_recovery(self):
        self._leave_hot_journal()
        conn = sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True)
        with self.assertRaises(sqlite3.OperationalError) as caught:
            conn.execute("SELECT COUNT(*) FROM files").fetchone()
        self.assertIn("readonly", str(caught.exception))
        conn.close()

    def test_a_read_only_open_recovers_the_hot_journal(self):
        self._leave_hot_journal()
        conn = index._connect_ro(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0], self.before)
        finally:
            conn.close()
        self.assertFalse(Path(str(self.db) + "-journal").exists())

    def test_status_and_search_work_after_the_crash(self):
        self._leave_hot_journal()
        report = index.status(self.root)
        self.assertFalse(report.get("unreadable"), report.get("unreadable_reason"))
        self.assertEqual(report["indexed_files"], self.before)
        results = index.search(self.root, "alpha session", limit=3)
        self.assertTrue(results.get("results"))

    def test_bind_reports_the_index_as_usable_after_the_crash(self):
        self._leave_hot_journal()
        result = cosmos_bind.ensure_index(self.root)
        self.assertNotEqual(result["action"], "unreadable", result)
        self.assertIn(result["action"], ("current", "refreshed"))

    def test_a_corrupt_file_is_still_reported_unreadable_and_the_bind_text_says_so(self):
        self.db.write_bytes(b"this is not a sqlite database" * 200)
        report = index.status(self.root)
        self.assertTrue(report.get("unreadable"))
        result = cosmos_bind.ensure_index(self.root)
        self.assertEqual(result["action"], "unreadable")
        line = cosmos_bind._index_line(result, self.root, None) or ""
        self.assertIn("Content matching is off", line)
        self.assertIn("unreadable", line)
        text = cosmos_bind._bind_text("cosmos:environment:x", None, "fix login", [], 0, "success", line)
        self.assertTrue(text.splitlines()[1].startswith("DEGRADED BIND: Content matching is off"), text)


if __name__ == "__main__":
    unittest.main()
