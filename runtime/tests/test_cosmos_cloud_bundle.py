"""Unit tests for Cosmos Cloud Workspace Bundler (AC-022)."""

import tempfile
import unittest
import zipfile
from pathlib import Path
from tools.cosmos_cloud_bundle import create_export_bundle


class TestCosmosCloudBundle(unittest.TestCase):
    def test_create_export_bundle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_zip = Path(tmpdir) / "test_bundle.zip"
            res = create_export_bundle(out_zip)
            self.assertEqual(res["status"], "success")
            self.assertTrue(out_zip.exists())
            self.assertGreater(out_zip.stat().st_size, 500)

            # Inspect zip contents — known source-controlled files
            with zipfile.ZipFile(out_zip, "r") as zf:
                names = zf.namelist()
                self.assertTrue(
                    any("catalogs/model-modalities.json" in n for n in names),
                    f"Expected catalogs/model-modalities.json in bundle; got {names}"
                )
                self.assertTrue(
                    any("catalogs/ui-ux-catalog.json" in n for n in names),
                    f"Expected catalogs/ui-ux-catalog.json in bundle; got {names}"
                )


if __name__ == "__main__":
    unittest.main()
