"""X-018: docs/TIERS.md says Shipped / Planned only where docs/backlog.json agrees, and mentions every feature item."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROW = re.compile(r"^\|.*\|\s*(Shipped|Planned|Not tracked)\s*\|\s*([^|]+?)\s*\|\s*$")


class TiersDocMatchesBacklog(unittest.TestCase):
    def setUp(self) -> None:
        backlog = json.loads((ROOT / "docs" / "backlog.json").read_text(encoding="utf-8"))
        self.items = {item["id"]: item for item in backlog["items"]}
        self.text = (ROOT / "docs" / "TIERS.md").read_text(encoding="utf-8")

    def test_shipped_rows_are_done_and_planned_rows_are_open(self) -> None:
        checked = 0
        for line in self.text.splitlines():
            match = ROW.match(line)
            if not match:
                continue
            status, ref = match.group(1), match.group(2)
            ids = re.findall(r"\b[FXP]-\d{3}\b", ref)
            if status == "Not tracked":
                self.assertFalse(ids, f"'Not tracked' row names a backlog item: {line}")
                continue
            self.assertTrue(ids, f"{status} row names no backlog item: {line}")
            for item_id in ids:
                self.assertIn(item_id, self.items, line)
                want = "done" if status == "Shipped" else "open"
                self.assertEqual(self.items[item_id]["status"], want, f"{item_id} is not {want}: {line}")
                checked += 1
        self.assertGreater(checked, 5)

    def test_every_feature_item_is_mentioned(self) -> None:
        for item_id, item in self.items.items():
            if item["kind"] == "feature":
                self.assertIn(item_id, self.text, f"{item_id} is not on docs/TIERS.md")

    def test_cites_its_two_sources_and_the_open_licence_decision(self) -> None:
        self.assertIn("COSMOS-1.6-P7.04-PACKAGING-MATRIX.md", self.text)
        self.assertIn("section 7", self.text)
        self.assertIn("P-003", self.text)
        self.assertIn(self.items["P-003"]["status"], ("open", "done"))
        self.assertIn("DEC-2026-1203-01", self.text)
        self.assertTrue((ROOT / "docs" / "decisions" / "DEC-2026-1203-01-team-cloud-licence.md").is_file())


if __name__ == "__main__":
    unittest.main()
