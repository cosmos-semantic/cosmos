from __future__ import annotations

from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path

from tools.cosmos15_operator import bootstrap_developer_project
from tools.cosmos_project_adapters import (
    ADAPTERS,
    DetectionSignature,
    attach_adapter,
    detect_on_this_machine,
    get_adapter,
    harness_catalog_report,
    render_probe,
)


def _make_git_project(root: Path) -> None:
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Cosmos Test"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "cosmos@example.invalid"], check=True, timeout=60)
    (root / "README.md").write_text("# Sample\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True, timeout=60)


class DetectionSignatureTests(unittest.TestCase):
    def test_unknown_kind_is_rejected(self):
        with self.assertRaises(ValueError):
            DetectionSignature("path_exists", "somewhere")

    def test_empty_value_is_rejected(self):
        with self.assertRaises(ValueError):
            DetectionSignature("binary_on_path", "")

    def test_binary_on_path_finds_a_real_executable(self):
        # `python3` (or the running interpreter) must resolve via PATH inside
        # any environment capable of running this test at all.
        import sys
        binary_name = Path(sys.executable).name
        sig = DetectionSignature("binary_on_path", binary_name)
        self.assertTrue(detect_on_this_machine.__module__)  # sanity: module import works
        from tools.cosmos_project_adapters import _check_detection_signature
        self.assertTrue(_check_detection_signature(sig))

    def test_binary_on_path_reports_false_for_a_nonexistent_binary(self):
        from tools.cosmos_project_adapters import _check_detection_signature
        sig = DetectionSignature("binary_on_path", "definitely-not-a-real-binary-xyz123")
        self.assertFalse(_check_detection_signature(sig))


class DetectOnThisMachineTests(unittest.TestCase):
    def test_returns_none_for_an_adapter_with_no_signature(self):
        unresearched = [name for name, adapter in ADAPTERS.items() if adapter.detect is None]
        self.assertTrue(unresearched, "expected at least one honestly-unresearched adapter")
        self.assertIsNone(detect_on_this_machine(unresearched[0]))

    def test_returns_a_real_bool_for_an_adapter_with_a_signature(self):
        researched = [name for name, adapter in ADAPTERS.items() if adapter.detect is not None]
        self.assertTrue(researched, "expected at least one researched detection signature")
        result = detect_on_this_machine(researched[0])
        self.assertIsInstance(result, bool)

    def test_unknown_adapter_name_raises(self):
        with self.assertRaises(KeyError):
            detect_on_this_machine("not-a-real-adapter")

    def test_researched_cli_frameworks_carry_confirmed_signatures(self):
        """crewai/langgraph carry binary_on_path signatures confirmed by install.

        Guards against a regression that drops these back to unresearched. The
        binary names were verified present on PATH after `pip install crewai`
        (console script `crewai`) and `pip install langgraph-cli` (console
        script `langgraph`).
        """
        for adapter_name, binary in (("crewai", "crewai"), ("langgraph", "langgraph")):
            sig = ADAPTERS[adapter_name].detect
            self.assertIsNotNone(sig, f"{adapter_name} should carry a detection signature")
            self.assertEqual(sig.kind, "binary_on_path")
            self.assertEqual(sig.value, binary)


class RenderProbeTests(unittest.TestCase):
    def test_probe_passes_for_a_real_adapter_and_never_touches_the_caller_project(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-probe-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "caller-project"
        root.mkdir()
        _make_git_project(root)
        before = sorted(p.name for p in root.iterdir())

        result = render_probe("claude-code")

        self.assertTrue(result["probe_passed"])
        self.assertIsNone(result["probe_error"])
        # The probe ran against its own throwaway scratch project (already
        # cleaned up by the time this returns), not the caller's project.
        self.assertNotIn(str(root), result["target_file"])
        after = sorted(p.name for p in root.iterdir())
        self.assertEqual(before, after)

    def test_unknown_adapter_name_raises(self):
        with self.assertRaises(KeyError):
            render_probe("not-a-real-adapter")


class HarnessCatalogReportTests(unittest.TestCase):
    def test_report_covers_every_registered_adapter_with_a_computed_ring(self):
        report = harness_catalog_report()
        self.assertEqual(report["total"], len(ADAPTERS))
        self.assertEqual(set(report["adapters"]), set(ADAPTERS))
        for name, entry in report["adapters"].items():
            self.assertIn(entry["ring"], {"verified", "probed", "unverified"})
            self.assertIn(entry["detected_on_this_machine"], (True, False, None))
            adapter = get_adapter(name)
            if adapter.detect is None:
                # An unresearched adapter can never be reported "verified":
                # verification requires a real, checked detection signature.
                self.assertNotEqual(entry["ring"], "verified")

    def test_verified_count_matches_entries_marked_verified(self):
        report = harness_catalog_report()
        actual = sum(1 for entry in report["adapters"].values() if entry["ring"] == "verified")
        self.assertEqual(report["verified_on_this_machine"], actual)

    def test_every_adapter_render_probe_actually_passes(self):
        # This is the real coverage gap P0.4 closes: attach_adapter had zero
        # direct test coverage before this file, across all 57 adapters.
        report = harness_catalog_report()
        failed = {
            name: entry["probe_error"]
            for name, entry in report["adapters"].items()
            if not entry["probe_passed"]
        }
        self.assertEqual(failed, {}, f"adapters failed their render probe: {failed}")


class AttachAdapterStillWorksTests(unittest.TestCase):
    """Confirms the new `detect` field didn't disturb attach_adapter's
    existing render/write contract for a project it's actually attached to."""

    def test_attach_adapter_for_a_detect_bearing_adapter(self):
        temp = tempfile.TemporaryDirectory(prefix="cosmos-attach-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "sample"
        root.mkdir()
        _make_git_project(root)
        bootstrap_developer_project(root, name="Sample")

        result = attach_adapter("claude-code", root)
        self.assertTrue(result["connected"])
        self.assertTrue(Path(result["target_file"]).is_file())


if __name__ == "__main__":
    unittest.main()
