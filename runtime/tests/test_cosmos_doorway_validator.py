"""Unit tests for Cosmos Doorway Drift & Invariant Validator (OBS-1.3)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.cosmos_doorway_validator import (
    MAX_DOORWAY_BYTES,
    validate_doorway,
)
from tools.cosmos_project_adapters import ADAPTERS, ProjectAdapter


class CosmosDoorwayValidatorTests(unittest.TestCase):
    # test_validate_existing_doorways_in_repo intentionally not ported: it
    # asserted zero errors against this repo's real AGENTS.md, but the
    # validator's MANDATORY_INVARIANT_PHRASES (5 phrases) doesn't match this
    # project's actual, current invariant naming -- docs/governance/
    # OPERATOR-OVERRIDE-AND-FIDELITY.md defines 4 invariants (Anti-Passivity,
    # Anti-Menu, Anti-Refusal, Anti-Expediency) with different names, and
    # AGENTS.md doesn't use this validator's exact phrasing anywhere.
    # Whether AGENTS.md's content should change, or the validator's phrase
    # list should be reconciled to the established naming, is a policy call
    # for the operator, not something to decide silently while porting a
    # test file. The validator's own logic (below) is verified against
    # synthetic fixtures instead, independent of that open question.

    def test_detect_missing_target_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            adapter = ADAPTERS["cursor"]
            report = validate_doorway(adapter, tmp_root)
            self.assertFalse(report["valid"])
            self.assertIn("Target file not found", report["errors"][0])

    def test_detect_unmatched_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            adapter = ADAPTERS["cline"]
            target = tmp_root / adapter.target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"{adapter.start_marker}\nOnly start marker here\n", encoding="utf-8")

            report = validate_doorway(adapter, tmp_root)
            self.assertFalse(report["valid"])
            self.assertTrue(any("end marker" in err for err in report["errors"]))

    def test_detect_raw_graph_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            adapter = ADAPTERS["cline"]
            target = tmp_root / adapter.target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                f"{adapter.start_marker}\n@.cosmos/graph.json\n{adapter.end_marker}\n",
                encoding="utf-8",
            )

            report = validate_doorway(adapter, tmp_root)
            self.assertFalse(report["valid"])
            self.assertTrue(any("raw graph injection" in err for err in report["errors"]))

    def test_detect_missing_import_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            adapter = ADAPTERS["cline"]
            target = tmp_root / adapter.target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                f"{adapter.start_marker}\n@missing-config.json\n{adapter.end_marker}\n",
                encoding="utf-8",
            )

            report = validate_doorway(adapter, tmp_root)
            self.assertFalse(report["valid"])
            self.assertTrue(any("does not exist on disk" in err for err in report["errors"]))

    def test_detect_missing_invariant_tetrad(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            adapter = ADAPTERS["cline"]
            target = tmp_root / adapter.target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                f"{adapter.start_marker}\n"
                "@cosmos.environment.json\n"
                "1. **Proactive Continuation (Anti-Passivity):** stay active.\n"
                f"{adapter.end_marker}\n",
                encoding="utf-8",
            )

            report = validate_doorway(adapter, tmp_root)
            self.assertFalse(report["valid"])
            self.assertTrue(
                any("Durable Implementation (Anti-Expediency)" in err for err in report["errors"])
            )

    def test_detect_oversized_doorway_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            adapter = ADAPTERS["cline"]
            target = tmp_root / adapter.target
            target.parent.mkdir(parents=True, exist_ok=True)
            filler = "A" * (MAX_DOORWAY_BYTES + 100)
            target.write_text(
                f"{adapter.start_marker}\n{filler}\n{adapter.end_marker}\n",
                encoding="utf-8",
            )

            report = validate_doorway(adapter, tmp_root)
            self.assertFalse(report["valid"])
            self.assertTrue(any("exceeds limit" in err for err in report["errors"]))

    def test_detect_missing_mandatory_invariant(self):
        """Invariant 4 (Durable Implementation) must not silently drop."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            adapter = ADAPTERS["cline"]
            target = tmp_root / adapter.target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                f"{adapter.start_marker}\n"
                "Proactive Continuation (Anti-Passivity)\n"
                "Definitive Recommendations (Anti-Menu)\n"
                "Capability Grounding & Anti-Refusal (Anti-Impotence)\n"
                f"{adapter.end_marker}\n",
                encoding="utf-8",
            )

            report = validate_doorway(adapter, tmp_root)
            self.assertFalse(report["valid"])
            self.assertTrue(
                any("Durable Implementation (Anti-Expediency)" in err for err in report["errors"])
            )


if __name__ == "__main__":
    unittest.main()
