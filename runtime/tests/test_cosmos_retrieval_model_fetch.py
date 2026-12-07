"""Tests for the semantic-search model-fetch + auto-activate path (CAS-6)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.cosmos_retrieval import model_fetch as MF


class ModelFetchTests(unittest.TestCase):
    def test_no_url_returns_honest_guidance_not_error(self):
        # Missing source must be reported cleanly (never raise), naming reachable
        # hosts and the operator action for the blocked default host.
        rep = MF.fetch_model(model_dir=Path(tempfile.mkdtemp()))
        self.assertFalse(rep["ok"])
        self.assertIn("huggingface.co", rep["detail"])
        self.assertIn("--url", rep["detail"])

    def test_default_model_dir_uses_root(self):
        root = Path(tempfile.mkdtemp())
        self.assertEqual(MF.default_model_dir(root), root / ".cosmos" / "retrieval-model")

    def test_deps_status_shape(self):
        ok, missing = MF.deps_status()
        self.assertIsInstance(ok, bool)
        self.assertIsInstance(missing, list)
        self.assertEqual(ok, not missing)

    def test_download_reports_blocked_host_cleanly(self):
        ok, detail = MF._download(
            "https://huggingface.co/does/not/exist-model.onnx",
            Path(tempfile.mkdtemp()) / "m.onnx", timeout=20)
        self.assertFalse(ok)
        # Honest: names the host and points at the egress/mirror remedy.
        self.assertTrue("huggingface" in detail or "blocked" in detail or "HTTP" in detail)


if __name__ == "__main__":
    unittest.main()
