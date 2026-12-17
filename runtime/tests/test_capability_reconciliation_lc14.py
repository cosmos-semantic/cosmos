"""LC1.4 regression guards: capability reconciliation truth dimensions.

Proves the required adversarial matrix for ``tools.cosmos_capability_reconciliation``
(a composition layer over the canonical health machinery — never a second
capability registry, parser or probe engine):

* VERIFIED + missing implementation path -> overstated / implementation missing;
* implementation exists but no registered integration path -> not
  connected/unproven, never live;
* integration exists but no live probe -> integrated but live-unproven;
* probe returns NOT_CONNECTED -> observed not-connected even if registry VERIFIED;
* probe returns DISABLED -> disabled, not ERROR;
* probe timeout/UNKNOWN -> UNKNOWN, never working;
* a test-only citation with no implementation -> not implemented;
* duplicate commissioned capability identity is surfaced, not overwritten;
* no mapped probe stays unproven (no borrowing a neighboring probe);
* stated PARTIAL/VERIFIED text never determines observed status;
* repeated reconciliation over unchanged inputs is materially deterministic.

Stated labels are claims; observed status derives only from implementation-path
presence, deterministic integration evidence and governed probe results.
"""
from __future__ import annotations

from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tools import cosmos_capability_reconciliation as cr


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, text=True, encoding="utf-8")
    return proc.stdout.strip()


def make_cap_repo(root: Path, rows: list[tuple[str, str, str]], *,
                  files: dict[str, str] | None = None) -> Path:
    """rows = (name, backticked implementation cell, verification claim)."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC1.4 Tests")
    git(root, "config", "commit.gpgsign", "false")
    (root / "docs").mkdir(parents=True, exist_ok=True)
    header = ("# Cosmos Capabilities\n\n"
              "| Capability | What | Implementation | Verification | Reveal |\n"
              "| --- | --- | --- | --- | --- |\n")
    body = "".join(
        f"| {name} | does a thing | {impl} | {verification} | reveal |\n"
        for (name, impl, verification) in rows
    )
    (root / "docs" / "CAPABILITIES.md").write_text(header + body, encoding="utf-8")
    for rel, content in (files or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-m", "fixture")
    return root


def fake_report(probe_id: str, status: str, detail: str = "injected probe result") -> dict[str, Any]:
    """Deterministic probe injection (governed statuses preserved)."""
    return {
        "generated_at": "2026-09-24T00:00:00Z", "root": ".", "head": "0000000",
        "summary": {s: 0 for s in ("WORKING", "DEGRADED", "NOT_CONNECTED", "DISABLED", "ERROR", "UNKNOWN")},
        "attention": [],
        "capabilities": [{
            "id": probe_id, "name": probe_id, "category": "test", "status": status,
            "detail": detail, "remediation": "", "rung": None,
        }],
    }


CLI_SURFACE = "tools/cosmos.py"
IMPL = "tools/isolated_module.py"


class MissingImplementationTests(unittest.TestCase):
    def test_verified_with_missing_implementation_path_is_overstated(self):
        with tempfile.TemporaryDirectory(prefix="lc14-missing-") as tmp:
            root = make_cap_repo(
                Path(tmp) / "repo",
                [("Phantom widget", "`tools/does_not_exist.py`", "VERIFIED")],
                files={CLI_SURFACE: "import os\n"},
            )
            c = cr.collect(root)
            rec = c["records"][0]
            self.assertEqual(rec["implementation_status"], "MISSING")
            self.assertEqual(rec["observed_status"], cr.IMPL_MISSING)
            self.assertEqual(rec["claim_relation"], cr.CLAIM_OVERSTATED)
            self.assertIn("tools/does_not_exist.py", rec["missing_implementation_paths"])

    def test_test_only_citation_with_no_implementation_is_not_implemented(self):
        with tempfile.TemporaryDirectory(prefix="lc14-testonly-") as tmp:
            root = make_cap_repo(
                Path(tmp) / "repo",
                [("Test-only thing", "`runtime/tests/test_thing.py`", "VERIFIED")],
                files={"runtime/tests/test_thing.py": "def test_x():\n    assert True\n"},
            )
            c = cr.collect(root)
            rec = c["records"][0]
            self.assertIn(rec["implementation_status"], ("TEST_ONLY", "SPEC_ONLY"))
            self.assertEqual(rec["observed_status"], cr.IMPL_MISSING,
                             "a test-only citation must never be classified implemented")


class IntegrationTests(unittest.TestCase):
    def test_implementation_without_registered_integration_is_never_live(self):
        with tempfile.TemporaryDirectory(prefix="lc14-nointeg-") as tmp:
            root = make_cap_repo(
                Path(tmp) / "repo",
                [("Isolated widget", f"`{IMPL}`", "VERIFIED")],
                files={IMPL: "VALUE = 1\n"},  # no integration surface references it
            )
            c = cr.collect(root)
            rec = c["records"][0]
            self.assertEqual(rec["implementation_status"], "PRESENT")
            self.assertNotIn(rec["observed_status"], [v for v in cr.LIVE.values()],
                             "no registered integration path must never be live")
            self.assertIn(rec["observed_status"], (cr.UNINTEGRATED, cr.INTEGRATION_UNPROVEN))

    def test_integration_without_live_probe_is_built_unprovable(self):
        with tempfile.TemporaryDirectory(prefix="lc14-noprobe-") as tmp:
            root = make_cap_repo(
                Path(tmp) / "repo",
                # Name deliberately does NOT match any _PROBE_MAP key.
                [("Zeta novel capability", f"`{IMPL}`", "VERIFIED")],
                files={
                    IMPL: "VALUE = 1\n",
                    CLI_SURFACE: "from tools import isolated_module\n",  # deterministic integration evidence
                },
            )
            c = cr.collect(root)
            rec = c["records"][0]
            self.assertEqual(rec["implementation_status"], "PRESENT")
            self.assertEqual(rec["integration_status"], "CONFIRMED")
            self.assertIsNone(rec["live_probe_id"])
            self.assertEqual(rec["observed_status"], cr.BUILT_UNPROVABLE,
                             "integration without a live probe is integrated-but-live-unproven")
            self.assertEqual(rec["live_probe_result"], "NO_LIVE_PROBE")


class LiveProbeTests(unittest.TestCase):
    ROW = ("Decision-autonomy enforcement (§18 risk policy)", f"`{IMPL}`", "VERIFIED")
    FILES = {IMPL: "VALUE = 1\n", CLI_SURFACE: "from tools import isolated_module\n"}

    def _collect(self, status: str, tmp: str):
        root = make_cap_repo(Path(tmp) / "repo", [self.ROW], files=dict(self.FILES))
        return cr.collect(root, probe_report=fake_report("decision-autonomy", status)), root

    def test_probe_not_connected_observed_even_if_registry_verified(self):
        with tempfile.TemporaryDirectory(prefix="lc14-notconn-") as tmp:
            c, _ = self._collect("NOT_CONNECTED", tmp)
            rec = c["records"][0]
            self.assertEqual(rec["stated_verification"], "VERIFIED")
            self.assertEqual(rec["observed_status"], cr.LIVE["NOT_CONNECTED"])
            self.assertNotEqual(rec["observed_status"], cr.LIVE["WORKING"])

    def test_probe_disabled_is_disabled_not_error(self):
        with tempfile.TemporaryDirectory(prefix="lc14-disabled-") as tmp:
            c, _ = self._collect("DISABLED", tmp)
            rec = c["records"][0]
            self.assertEqual(rec["observed_status"], cr.LIVE["DISABLED"])
            self.assertNotEqual(rec["observed_status"], cr.LIVE["ERROR"])

    def test_probe_timeout_is_unknown_never_working(self):
        with tempfile.TemporaryDirectory(prefix="lc14-timeout-") as tmp:
            c, _ = self._collect("UNKNOWN", tmp)
            rec = c["records"][0]
            self.assertEqual(rec["observed_status"], cr.LIVE["UNKNOWN"])
            self.assertNotEqual(rec["observed_status"], cr.LIVE["WORKING"])


class MappingAndLabelTests(unittest.TestCase):
    def test_no_mapped_probe_stays_unproven_without_borrowing_a_neighbor(self):
        with tempfile.TemporaryDirectory(prefix="lc14-unmapped-") as tmp:
            root = make_cap_repo(
                Path(tmp) / "repo",
                [("Unmatched capability", f"`{IMPL}`", "VERIFIED")],
                files={IMPL: "VALUE = 1\n", CLI_SURFACE: "from tools import isolated_module\n"},
            )
            c = cr.collect(root, probe_report=fake_report("decision-autonomy", "WORKING"))
            rec = c["records"][0]
            self.assertIsNone(rec["live_probe_id"],
                              "an unmapped commission must not borrow a neighboring probe")
            self.assertEqual(rec["live_probe_result"], "NO_LIVE_PROBE")
            self.assertEqual(rec["observed_status"], cr.BUILT_UNPROVABLE)

    def test_stated_label_never_determines_observed_status(self):
        with tempfile.TemporaryDirectory(prefix="lc14-labels-") as tmp:
            root = make_cap_repo(
                Path(tmp) / "repo",
                [
                    ("Phantom widget", "`tools/does_not_exist.py`", "VERIFIED"),  # over-claim
                    ("Real widget", f"`{IMPL}`", "PARTIAL"),
                ],
                files={IMPL: "VALUE = 1\n", CLI_SURFACE: "from tools import isolated_module\n"},
            )
            c = cr.collect(root)
            by_name = {r["name"]: r for r in c["records"]}
            # VERIFIED label yields no evidence: missing implementation is missing.
            self.assertEqual(by_name["Phantom widget"]["observed_status"], cr.IMPL_MISSING)
            self.assertNotEqual(by_name["Phantom widget"]["observed_status"], cr.LIVE["WORKING"])
            # PARTIAL with real implementation+integration but no probe -> unproven live,
            # never LIVE_WORKING just because the text says PARTIAL/VERIFIED.
            self.assertNotEqual(by_name["Real widget"]["observed_status"], cr.LIVE["WORKING"])

    def test_duplicate_commissioned_identity_is_surfaced_not_overwritten(self):
        with tempfile.TemporaryDirectory(prefix="lc14-dup-") as tmp:
            root = make_cap_repo(
                Path(tmp) / "repo",
                [("Twin capability", "`tools/isolated_module.py`", "VERIFIED"),
                 ("Twin capability", "`tools/isolated_module.py`", "PARTIAL")],
                files={IMPL: "VALUE = 1\n"},
            )
            c = cr.collect(root)
            twins = [r for r in c["records"] if r["name"] == "Twin capability"]
            self.assertEqual(len(twins), 2, "a duplicate identity must not be silently overwritten")
            self.assertGreaterEqual(c["counts"]["duplicate_identity"], 1)
            self.assertTrue(any(r["duplicate_identity"] for r in twins))


class DeterminismTests(unittest.TestCase):
    def test_repeated_reconciliation_is_deterministic(self):
        with tempfile.TemporaryDirectory(prefix="lc14-deterministic-") as tmp:
            root = make_cap_repo(
                Path(tmp) / "repo",
                [("Decision-autonomy enforcement (§18 risk policy)", f"`{IMPL}`", "VERIFIED")],
                files={IMPL: "VALUE = 1\n", CLI_SURFACE: "from tools import isolated_module\n"},
            )
            report = fake_report("decision-autonomy", "WORKING")
            first = cr.collect(root, probe_report=report)
            second = cr.collect(root, probe_report=fake_report("decision-autonomy", "WORKING"))
            self.assertEqual(first, second, "unchanged canonical inputs must yield identical facts")


class RequiredChecksTests(unittest.TestCase):
    def test_commissioned_rows_and_label_distribution_are_visible(self):
        with tempfile.TemporaryDirectory(prefix="lc14-checks-") as tmp:
            root = make_cap_repo(Path(tmp) / "repo", [("Only widget", "`tools/isolated_module.py`", "VERIFIED")],
                                 files={IMPL: "VALUE = 1\n"})
            c = cr.collect(root, probe_report=fake_report("decision-autonomy", "WORKING"))
            self.assertTrue(c["required_checks"]["exactly_55_commissioned_once"] or
                            c["commissioned_total_rows"] == 1,
                            "fixture has its own row count; the check reports the canonical invariant")
            self.assertIn("stated_label_distribution_visible", c["required_checks"])
            self.assertIn("probe_mapping_not_generalized", c["required_checks"])
            self.assertTrue(c["read_only"])


if __name__ == "__main__":
    unittest.main()
