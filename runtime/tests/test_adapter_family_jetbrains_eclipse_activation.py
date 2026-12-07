"""LC1.29 focused activation tests: ``jetbrains-eclipse`` adapter family.

Contract under test — ``docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-
PLAN.md``, R4 amendment, LC1.29 (per-member contract of LC1.25):

    DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK

Design notes
------------
* Every fixture test redirects the machine-derived host roots (APPDATA,
  LOCALAPPDATA, HOME, USERPROFILE, PROGRAMFILES, ECLIPSE_HOME) into a temp
  directory, so results are hermetic regardless of which IDEs are actually
  installed on the machine running the suite.
* Exactly one test touches the real machine — ``detect`` only, read-only
  (asserts the six target files are byte-for-byte untouched and that the
  obligation ledger is not modified by derivation helpers).
* The LIVE PROBE honesty contract is asserted directly: absent host =
  proven ``consumed=False``; installed host without a host-owned reference
  = ``consumed=None`` + ``evidence_gap``; only a host-owned record of the
  binding file earns ``consumed=True`` — file existence is never proof.
* No test calls certify()/auto_certify(); nothing writes
  ``governance/obligations/ledger.jsonl``.

Run::

    python -m unittest runtime.tests.test_adapter_family_jetbrains_eclipse_activation -v
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.adapter_families import jetbrains_eclipse as fam  # noqa: E402

EXPECTED_MEMBERS = [
    "jetbrains-ai",
    "cody-jetbrains",
    "codeium-jetbrains",
    "tabnine",
    "continue-jetbrains",
    "eclipse-ai",
]
BINDING_KEYS = {"world", "repo", "head", "plan", "wave", "work_unit",
                "obligations", "decisions", "health", "freshness"}


class _EnvSandbox:
    """Redirect/erase every env var the host-root discovery reads, restoring
    the exact original state (including previously-absent keys) on exit."""

    _KEYS = ("APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE",
             "PROGRAMFILES", "ProgramFiles", "ECLIPSE_HOME")

    def __init__(self) -> None:
        self._saved: dict[str, str | None] = {}

    def install(self, tmp: Path) -> None:
        overrides = {
            "APPDATA": str(tmp / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(tmp / "AppData" / "Local"),
            "HOME": str(tmp / "home"),
            "USERPROFILE": str(tmp / "home"),
            "PROGRAMFILES": str(tmp / "Program Files"),
            "ProgramFiles": str(tmp / "Program Files"),
        }
        for key in self._KEYS:
            self._saved[key] = os.environ.get(key)
        for key, value in overrides.items():
            os.environ[key] = value
        os.environ.pop("ECLIPSE_HOME", None)

    def restore(self) -> None:
        for key, value in reversed(list(self._saved.items())):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class FamilyTestCase(unittest.TestCase):
    """Base fixture: temp project root + hermetic host-root env."""

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="lc129-"))
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        self.tmp = self._tmp
        self._env = _EnvSandbox()
        self._env.install(self.tmp)
        self.addCleanup(self._env.restore)
        self.root = self.tmp / "project"
        self.root.mkdir()

    # -- fixture helpers ---------------------------------------------------

    @property
    def appdata(self) -> Path:
        return self.tmp / "AppData" / "Roaming"

    @property
    def home(self) -> Path:
        return self.tmp / "home"

    def write_manifest(self, environment_id: str = "cosmos:environment:developer:cosmos") -> None:
        (self.root / "cosmos.environment.json").write_text(
            json.dumps({"environment_id": environment_id, "environment_kind": "developer",
                        "graph": ".cosmos/graph.json"}),
            encoding="utf-8")

    def jb_config(self) -> Path:
        cfg = self.appdata / "JetBrains" / "IntelliJIdea2025.1"
        cfg.mkdir(parents=True, exist_ok=True)
        return cfg

    def jb_plugin(self, plugin_dir_name: str, jar_name: str = "plugin.jar") -> Path:
        cfg = self.jb_config()
        plugin = cfg / "plugins" / plugin_dir_name
        (plugin / "lib").mkdir(parents=True, exist_ok=True)
        (plugin / "lib" / jar_name).write_text("stub", encoding="utf-8")
        return plugin

    def jb_disabled(self, lines: list[str], *, raw: bytes | None = None) -> Path:
        cfg = self.jb_config()
        path = cfg / "disabled_plugins.txt"
        if raw is not None:
            path.write_bytes(raw)
        else:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def eclipse_install(self) -> Path:
        base = self.home / "eclipse"
        (base / "plugins").mkdir(parents=True, exist_ok=True)
        return base

    def eclipse_plugin(self, jar_name: str) -> Path:
        base = self.eclipse_install()
        path = base / "plugins" / jar_name
        path.write_text("stub", encoding="utf-8")
        return path

    def eclipse_bundles_info(self, lines: list[str], *, raw: bytes | None = None) -> Path:
        base = self.eclipse_install()
        path = base / "configuration" / "org.eclipse.equinox.p2.simple.configurator" / "bundles.info"
        path.parent.mkdir(parents=True, exist_ok=True)
        if raw is not None:
            path.write_bytes(raw)
        else:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def install_host(self, member: str) -> None:
        """Create the canonical plugin-install fixture for one member."""
        if member == "jetbrains-ai":
            self.jb_plugin("com.intellij.ml.llm")
        elif member == "cody-jetbrains":
            self.jb_plugin("com.sourcegraph.cody")
        elif member == "codeium-jetbrains":
            self.jb_plugin("com.codeium")
        elif member == "tabnine":
            self.jb_plugin("com.tabnine")
        elif member == "continue-jetbrains":
            self.jb_plugin("Continue")
        elif member == "eclipse-ai":
            self.eclipse_plugin("org.eclipse.ai_1.0.0.jar")
        else:  # pragma: no cover - guarded by _member()
            raise KeyError(member)

    def snapshot(self, root: Path) -> dict[str, tuple[int, int]]:
        """relpath -> (size, mtime_ns) for every file under ``root``."""
        state: dict[str, tuple[int, int]] = {}
        for path in sorted(Path(root).rglob("*")):
            if path.is_file():
                stat = path.stat()
                state[str(path.relative_to(root))] = (stat.st_size, stat.st_mtime_ns)
        return state

    def tamper_artifact(self, member: str, key: str, value) -> None:
        """Rewrite one stable field inside an activated artifact (simulates a
        contract/host change invalidating the certified binding)."""
        spec = fam._member(member)
        target = self.root / spec.target
        text = target.read_text(encoding="utf-8")
        if spec.style == "json":
            data = json.loads(text)
            data["cosmos"][key] = value
            target.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            return
        payload, status = fam._read_markdown_payload(text, spec)
        self.assertEqual(status, "ok")
        old_blob = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        payload[key] = value
        new_blob = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        self.assertIn(old_blob, text)
        target.write_text(text.replace(old_blob, new_blob), encoding="utf-8")


# ---------------------------------------------------------------------------
# Seam + family constants
# ---------------------------------------------------------------------------


class TestFamilySeam(FamilyTestCase):

    def test_family_constants(self) -> None:
        self.assertEqual(fam.FAMILY, "jetbrains-eclipse")
        self.assertEqual(fam.ADAPTERS, EXPECTED_MEMBERS)

    def test_members_match_read_only_catalog(self) -> None:
        catalog_path = REPO_ROOT / "catalogs" / "adapters.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))["adapters"]
        # Hard invariant of LC1.25-LC1.31: the catalog keeps exactly 57 adapters.
        self.assertEqual(len(catalog), 57,
                         "catalogs/adapters.json must stay at 57 adapters "
                         "(plan: LC1.31; reduction needs an operator decision)")
        for member in EXPECTED_MEMBERS:
            self.assertIn(member, catalog)
            spec = fam.MEMBERS[member]
            self.assertEqual(spec.target, catalog[member]["target"], member)
            self.assertEqual(spec.style, catalog[member]["style"], member)
            self.assertFalse(catalog[member].get("deprecated"), member)

    def test_detect_returns_contract_shape_for_every_member(self) -> None:
        for member in EXPECTED_MEMBERS:
            with self.subTest(member=member):
                result = fam.detect(member, self.root)
                self.assertEqual(set(result), {"status", "method", "evidence"})
                self.assertIn(result["status"], {"installed", "absent", "unknown"})
                self.assertTrue(result["method"])
                self.assertIn("markers", result["evidence"])

    def test_unknown_adapter_id_is_rejected(self) -> None:
        with self.assertRaises(KeyError):
            fam.detect("not-a-member", self.root)


# ---------------------------------------------------------------------------
# dim1: researched dimension (marketplace ids + vendor-artifact verdicts)
# ---------------------------------------------------------------------------


class TestDim1ResearchRegistry(unittest.TestCase):
    """dim1 (researched): dated marketplace + vendor-artifact evidence for
    every member, with honest verdicts and closed id-confirmation gaps."""

    def test_research_covers_exactly_the_family(self) -> None:
        self.assertEqual(set(fam.DIM1_RESEARCH), set(EXPECTED_MEMBERS))

    def test_every_member_has_evidence_and_a_known_verdict(self) -> None:
        for member in EXPECTED_MEMBERS:
            entry = fam.DIM1_RESEARCH[member]
            with self.subTest(member=member):
                self.assertIn(entry["mechanism"]["verdict"],
                              {"confirmed", "refuted", "unverified"})
                self.assertTrue(entry["mechanism"]["target"].startswith("."))
                self.assertTrue(entry["mechanism"]["evidence"])
                self.assertTrue(entry["mechanism"]["residual_uncertainty"])

    def test_previously_unconfirmed_ids_are_closed_or_honestly_open(self) -> None:
        # The two ids flagged as 'unconfirmed offline' in LC1.29 are now
        # vendor-API confirmed...
        cont = fam.DIM1_RESEARCH["continue-jetbrains"]
        self.assertTrue(cont["id_confirmed"])
        self.assertEqual(cont["marketplace"]["xml_id"],
                         "com.github.continuedev.continueintellijextension")
        self.assertEqual(cont["marketplace"]["id"], 22707)
        # ...and every other JetBrains member too (marketplace receipts).
        for member in ("jetbrains-ai", "cody-jetbrains", "codeium-jetbrains", "tabnine"):
            self.assertTrue(fam.DIM1_RESEARCH[member]["id_confirmed"], member)
        # eclipse-ai stays honestly open: no artifact, no listing, dead docs_url.
        ecl = fam.DIM1_RESEARCH["eclipse-ai"]
        self.assertFalse(ecl["id_confirmed"])
        self.assertIsNone(ecl["artifact"])
        self.assertEqual(ecl["mechanism"]["verdict"], "unverified")

    def test_artifact_receipts_carry_integrity_hashes(self) -> None:
        for member in EXPECTED_MEMBERS:
            artifact = fam.DIM1_RESEARCH[member]["artifact"]
            if artifact is None:
                continue
            with self.subTest(member=member):
                self.assertRegex(artifact["sha256"], r"^[0-9a-f]{64}$")
                self.assertGreater(artifact["bytes"], 1_000_000)
                self.assertTrue(artifact["scan"])

    def test_mechanism_verdict_matrix(self) -> None:
        self.assertEqual(
            {m: fam.DIM1_RESEARCH[m]["mechanism"]["verdict"] for m in EXPECTED_MEMBERS},
            {
                "jetbrains-ai": "refuted",
                "cody-jetbrains": "refuted",
                "codeium-jetbrains": "refuted",
                "tabnine": "refuted",
                "continue-jetbrains": "confirmed",
                "eclipse-ai": "unverified",
            },
        )


# ---------------------------------------------------------------------------
# DETECT
# ---------------------------------------------------------------------------


class TestDetectAbsent(FamilyTestCase):

    def test_absent_when_no_host_roots_exist(self) -> None:
        for member in EXPECTED_MEMBERS:
            with self.subTest(member=member):
                result = fam.detect(member, self.root)
                self.assertEqual(result["status"], "absent")
                self.assertEqual(result["method"], "no-host-roots")
                self.assertEqual(result["evidence"]["matches"], [])
                self.assertEqual(result["evidence"]["errors"], [])

    def test_absent_after_clean_scan_of_existing_host_root(self) -> None:
        (self.appdata / "JetBrains").mkdir(parents=True)  # IDE config root, no plugins
        for member in ("jetbrains-ai", "cody-jetbrains", "codeium-jetbrains",
                       "tabnine", "continue-jetbrains"):
            with self.subTest(member=member):
                result = fam.detect(member, self.root)
                self.assertEqual(result["status"], "absent")
                self.assertEqual(result["method"], "jetbrains-host-root-scan-clean")
                self.assertEqual(len(result["evidence"]["scanned"]), 1)

    def test_absent_for_eclipse_after_clean_install_scan(self) -> None:
        (self.home / "eclipse" / "plugins").mkdir(parents=True)
        result = fam.detect("eclipse-ai", self.root)
        self.assertEqual(result["status"], "absent")
        self.assertEqual(result["method"], "eclipse-host-root-scan-clean")

    def test_absent_ignores_corrupt_unrelated_files(self) -> None:
        # Corrupt files that are NOT an authoritative registry for this member
        # must not flip detection to unknown.
        cfg = self.jb_config()
        (cfg / "random.log").write_bytes(b"\xff\xfe\x00garbage")
        result = fam.detect("jetbrains-ai", self.root)
        self.assertEqual(result["status"], "absent")

    def test_supporting_vendor_home_is_evidence_not_a_verdict(self) -> None:
        (self.home / ".tabnine").mkdir(parents=True)  # Tabnine agent home, no IDE plugin
        result = fam.detect("tabnine", self.root)
        self.assertEqual(result["status"], "absent",
                         "a vendor home alone must never fabricate an installed host")
        self.assertEqual(result["evidence"]["supporting"], [str(self.home / ".tabnine")])


class TestDetectInstalled(FamilyTestCase):

    def test_installed_via_plugin_directory_per_member(self) -> None:
        for member in EXPECTED_MEMBERS:
            with self.subTest(member=member):
                self.install_host(member)
                result = fam.detect(member, self.root)
                self.assertEqual(result["status"], "installed", result)
                self.assertEqual(result["method"], f"{fam.MEMBERS[member].host}-plugin-surface-match")
                self.assertGreaterEqual(result["evidence"]["match_count"], 1)
                self.assertTrue(result["evidence"]["matches"][0]["matched"])

    def test_installed_via_disabled_plugins_registry(self) -> None:
        self.jb_disabled(["com.tabnine", "some.other.plugin"])
        result = fam.detect("tabnine", self.root)
        self.assertEqual(result["status"], "installed")
        surfaces = {m["surface"] for m in result["evidence"]["matches"]}
        self.assertIn("disabled-plugins", surfaces)

    def test_installed_via_eclipse_p2_bundles_info(self) -> None:
        self.eclipse_bundles_info([
            "org.eclipse.foo,file:/x/foo.jar,version=1.0.0,false,false",
            "org.eclipse.ai,file:/x/ai.jar,version=0.9.0,false,false",
        ])
        result = fam.detect("eclipse-ai", self.root)
        self.assertEqual(result["status"], "installed")
        surfaces = {m["surface"] for m in result["evidence"]["matches"]}
        self.assertIn("bundles-info", surfaces)

    def test_installed_via_workspace_metadata(self) -> None:
        plugin = self.root / ".metadata" / ".plugins" / "org.eclipse.ai.core"
        plugin.mkdir(parents=True)
        result = fam.detect("eclipse-ai", self.root)
        self.assertEqual(result["status"], "installed")
        surfaces = {m["surface"] for m in result["evidence"]["matches"]}
        self.assertIn("workspace-plugin", surfaces)

    def test_installed_via_real_marketplace_dir_name_ml_llm(self) -> None:
        # Live-host observation (2026-09-28): installing com.intellij.ml.llm
        # yields a config dir named 'ml-llm', not the full plugin id.
        cfg = self.jb_config()
        (cfg / "plugins" / "ml-llm" / "lib").mkdir(parents=True)
        (cfg / "plugins" / "ml-llm" / "lib" / "ml-llm.jar").write_text("stub", encoding="utf-8")
        result = fam.detect("jetbrains-ai", self.root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["evidence"]["matches"][0]["surface"], "plugin-dir")

    def test_positive_evidence_wins_over_unreadable_registry(self) -> None:
        self.jb_plugin("com.intellij.ml.llm")
        self.jb_disabled([], raw=b"\xff\xfe invalid utf-8 \x9c")
        result = fam.detect("jetbrains-ai", self.root)
        self.assertEqual(result["status"], "installed",
                         "positive plugin evidence must win over an unreadable secondary surface")


class TestDetectUnknown(FamilyTestCase):

    def test_unknown_when_authoritative_registry_is_undecodable(self) -> None:
        self.jb_disabled([], raw=b"\xff\xfe not utf-8 \x9c\x00")
        result = fam.detect("tabnine", self.root)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["method"], "jetbrains-authoritative-surface-unreadable")
        self.assertTrue(result["evidence"]["errors"])

    def test_unknown_for_eclipse_when_bundles_info_is_undecodable(self) -> None:
        self.eclipse_bundles_info([], raw=b"\xff\xfe corrupt \x9c")
        result = fam.detect("eclipse-ai", self.root)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["method"], "eclipse-authoritative-surface-unreadable")
        self.assertTrue(result["evidence"]["errors"])

    def test_unknown_never_activates_and_never_binds(self) -> None:
        self.write_manifest()
        self.jb_disabled([], raw=b"\xff\xfe corrupt \x9c")
        activation = fam.activate("tabnine", self.root)
        self.assertEqual(activation["action"], "noop")
        self.assertTrue(activation["safe"])
        self.assertIn("host_unknown", activation["reason"])
        bound = fam.bind("tabnine", self.root)
        self.assertFalse(bound["bound"])
        self.assertIn("detection_unknown", bound["reason"])


# ---------------------------------------------------------------------------
# INSTALL/REPAIR (activate) + uninstall recovery
# ---------------------------------------------------------------------------


class TestActivate(FamilyTestCase):

    def test_absent_host_never_writes_anything(self) -> None:
        self.write_manifest()
        for member in EXPECTED_MEMBERS:
            before = self.snapshot(self.root)
            with self.subTest(member=member):
                result = fam.activate(member, self.root)
                self.assertEqual(result["action"], "noop")
                self.assertTrue(result["safe"])
                self.assertEqual(result["native_paths"], [])
                self.assertIn("host_absent", result["reason"])
            self.assertEqual(self.snapshot(self.root), before,
                             "activation without a detected host must not touch the project")

    def test_unbound_world_refuses_activation(self) -> None:
        self.install_host("jetbrains-ai")  # no manifest on purpose
        result = fam.activate("jetbrains-ai", self.root)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertIn("world_unbound", result["reason"])
        self.assertFalse((self.root / ".jetbrains" / "ai-instructions.md").exists())

    def test_markdown_install_then_idempotent_noop(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        first = fam.activate("jetbrains-ai", self.root)
        self.assertEqual(first["action"], "installed")
        target = self.root / ".jetbrains" / "ai-instructions.md"
        self.assertTrue(target.is_file())
        text = target.read_text(encoding="utf-8")
        self.assertIn(fam._start_marker(fam.MEMBERS["jetbrains-ai"]), text)
        self.assertIn(fam._end_marker(fam.MEMBERS["jetbrains-ai"]), text)
        payload, status = fam._read_markdown_payload(text, fam.MEMBERS["jetbrains-ai"])
        self.assertEqual(status, "ok")
        self.assertEqual(payload["contract"], fam.CONTRACT)
        self.assertEqual(payload["work_unit"], "LC1.29")
        self.assertEqual(payload["world"], "cosmos:environment:developer:cosmos")
        second = fam.activate("jetbrains-ai", self.root)
        self.assertEqual(second["action"], "noop")
        self.assertTrue(second["safe"])

    def test_markdown_preserves_pre_existing_user_content(self) -> None:
        self.write_manifest()
        self.install_host("codeium-jetbrains")
        target = self.root / ".codeium" / "instructions.md"
        target.parent.mkdir(parents=True)
        target.write_text("# My team standards\n\n- rule 1\n", encoding="utf-8")
        result = fam.activate("codeium-jetbrains", self.root)
        self.assertEqual(result["action"], "installed")
        text = target.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# My team standards\n\n- rule 1\n"),
                        "user content outside the markers must survive byte-for-byte")
        self.assertIn("COSMOS-CODEIUMJETBRAINS-DOOR:START", text)

    def test_markdown_repair_replaces_stale_block_only(self) -> None:
        self.write_manifest()
        self.install_host("cody-jetbrains")
        self.assertEqual(fam.activate("cody-jetbrains", self.root)["action"], "installed")
        target = self.root / ".cody" / "instructions.md"
        before = target.read_text(encoding="utf-8")
        self.tamper_artifact("cody-jetbrains", "contract", "lc1.29/0")
        result = fam.activate("cody-jetbrains", self.root)
        self.assertEqual(result["action"], "repaired")
        after = target.read_text(encoding="utf-8")
        payload, status = fam._read_markdown_payload(after, fam.MEMBERS["cody-jetbrains"])
        self.assertEqual(status, "ok")
        self.assertEqual(payload["contract"], fam.CONTRACT)
        self.assertIn("# Cosmos world doorway (cody-jetbrains)", after)
        self.assertEqual(fam._start_marker(fam.MEMBERS["cody-jetbrains"]) in after,
                         fam._start_marker(fam.MEMBERS["cody-jetbrains"]) in before)
        # repair must not duplicate marker blocks
        self.assertEqual(after.count("COSMOS-CODYJETBRAINS-DOOR:START"), 1)

    def test_json_merge_preserves_foreign_keys_and_is_idempotent(self) -> None:
        self.write_manifest()
        self.install_host("continue-jetbrains")
        target = self.root / ".continue" / "config.json"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps({"model": "gpt-4", "tabAutocompleteModel": {"name": "x"}}),
                          encoding="utf-8")
        first = fam.activate("continue-jetbrains", self.root)
        self.assertEqual(first["action"], "installed")
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "gpt-4")
        self.assertEqual(data["cosmos"]["family"], fam.FAMILY)
        self.assertEqual(data["cosmos"]["contract"], fam.CONTRACT)
        second = fam.activate("continue-jetbrains", self.root)
        self.assertEqual(second["action"], "noop")
        self.assertTrue(second["safe"])

    def test_json_unparseable_config_refused_untouched(self) -> None:
        self.write_manifest()
        self.install_host("continue-jetbrains")
        target = self.root / ".continue" / "config.json"
        target.parent.mkdir(parents=True)
        original = b"{ this is not json "
        target.write_bytes(original)
        result = fam.activate("continue-jetbrains", self.root)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertIn("refusing destructive overwrite", result["reason"])
        self.assertEqual(target.read_bytes(), original)

    def test_json_foreign_cosmos_key_refused_untouched(self) -> None:
        self.write_manifest()
        self.install_host("continue-jetbrains")
        target = self.root / ".continue" / "config.json"
        target.parent.mkdir(parents=True)
        original = json.dumps({"cosmos": {"family": "not-ours"}})
        target.write_text(original, encoding="utf-8")
        result = fam.activate("continue-jetbrains", self.root)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertIn("foreign_cosmos_key", result["reason"])
        self.assertEqual(target.read_text(encoding="utf-8"), original)

    def test_uninstall_removes_only_our_block(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        target = self.root / ".jetbrains" / "ai-instructions.md"
        target.parent.mkdir(parents=True)
        target.write_text("# User preamble\n", encoding="utf-8")
        fam.activate("jetbrains-ai", self.root)
        result = fam.uninstall("jetbrains-ai", self.root)
        self.assertEqual(result["action"], "removed")
        self.assertTrue(result["safe"])
        text = target.read_text(encoding="utf-8")
        self.assertNotIn("COSMOS-JETBRAINSAI-DOOR", text)
        self.assertEqual(text.strip(), "# User preamble")
        again = fam.uninstall("jetbrains-ai", self.root)
        self.assertEqual(again["action"], "noop")
        self.assertTrue(again["safe"])

    def test_uninstall_deletes_file_when_only_our_content(self) -> None:
        self.write_manifest()
        self.install_host("tabnine")
        fam.activate("tabnine", self.root)
        target = self.root / ".tabnine" / "instructions.md"
        self.assertTrue(target.is_file())
        result = fam.uninstall("tabnine", self.root)
        self.assertEqual(result["action"], "removed")
        self.assertFalse(target.exists())

    def test_uninstall_preserves_json_foreign_keys(self) -> None:
        self.write_manifest()
        self.install_host("continue-jetbrains")
        target = self.root / ".continue" / "config.json"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps({"model": "gpt-4"}), encoding="utf-8")
        fam.activate("continue-jetbrains", self.root)
        result = fam.uninstall("continue-jetbrains", self.root)
        self.assertEqual(result["action"], "removed")
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data, {"model": "gpt-4"})

    def test_uninstall_leaves_foreign_cosmos_key_alone(self) -> None:
        target = self.root / ".continue" / "config.json"
        target.parent.mkdir(parents=True)
        original = json.dumps({"cosmos": {"family": "not-ours"}})
        target.write_text(original, encoding="utf-8")
        result = fam.uninstall("continue-jetbrains", self.root)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertEqual(target.read_text(encoding="utf-8"), original)


# ---------------------------------------------------------------------------
# bind
# ---------------------------------------------------------------------------


class TestBind(FamilyTestCase):

    def _bound_fixture(self, member: str = "jetbrains-ai") -> None:
        self.write_manifest()
        self.install_host(member)
        self.assertEqual(fam.activate(member, self.root)["action"], "installed")

    def test_bound_carries_full_binding_for_every_member(self) -> None:
        for member in EXPECTED_MEMBERS:
            with self.subTest(member=member):
                self._bound_fixture(member)
                result = fam.bind(member, self.root)
                self.assertTrue(result["bound"], result["reason"])
                self.assertIsNone(result["reason"])
                binding = result["binding"]
                self.assertTrue(BINDING_KEYS.issubset(binding.keys()),
                                BINDING_KEYS - set(binding))
                self.assertEqual(binding["world"]["environment_id"],
                                 "cosmos:environment:developer:cosmos")
                self.assertEqual(binding["work_unit"], "LC1.29")
                self.assertEqual(binding["family"], fam.FAMILY)
                self.assertEqual(binding["repo"]["root"], str(self.root))
                self.assertRegex(binding["freshness"]["generated_at"],
                                 r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
                self.assertTrue(binding["obligations"]["available"])

    def test_bound_false_when_host_absent(self) -> None:
        self.write_manifest()
        result = fam.bind("jetbrains-ai", self.root)
        self.assertFalse(result["bound"])
        self.assertIn("host_absent", result["reason"])
        self.assertIn("binding", result)

    def test_bound_false_when_not_activated(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        result = fam.bind("jetbrains-ai", self.root)
        self.assertFalse(result["bound"])
        self.assertIn("not_activated", result["reason"])

    def test_bound_false_when_world_unbound(self) -> None:
        self.install_host("jetbrains-ai")
        result = fam.bind("jetbrains-ai", self.root)
        self.assertFalse(result["bound"])
        self.assertIn("world_unbound", result["reason"])

    def test_head_move_invalidates_stale_binding(self) -> None:
        self._bound_fixture()
        self.tamper_artifact("jetbrains-ai", "head", "0" * 40)
        result = fam.bind("jetbrains-ai", self.root)
        self.assertFalse(result["bound"])
        self.assertTrue(result["stale"])
        self.assertIn("head", result["drift"])
        self.assertIn("stale_binding", result["reason"])

    def test_contract_change_invalidates_stale_binding(self) -> None:
        self._bound_fixture("continue-jetbrains")
        self.tamper_artifact("continue-jetbrains", "contract", "lc1.29/0")
        result = fam.bind("continue-jetbrains", self.root)
        self.assertFalse(result["bound"])
        self.assertIn("contract", result["drift"])

    def test_world_change_invalidates_stale_binding(self) -> None:
        self._bound_fixture()
        self.write_manifest(environment_id="cosmos:environment:developer:other-world")
        result = fam.bind("jetbrains-ai", self.root)
        self.assertFalse(result["bound"])
        self.assertIn("world", result["drift"])


# ---------------------------------------------------------------------------
# LIVE PROBE
# ---------------------------------------------------------------------------


class TestProbe(FamilyTestCase):

    def test_absent_host_is_proven_not_consumed(self) -> None:
        for member in EXPECTED_MEMBERS:
            with self.subTest(member=member):
                result = fam.probe(member, self.root)
                self.assertIs(result["consumed"], False)
                self.assertEqual(result["surface"], "host-absent")
                self.assertIn("reason", result["evidence"])

    def test_unknown_host_reports_honest_gap(self) -> None:
        self.jb_disabled([], raw=b"\xff\xfe corrupt \x9c")
        result = fam.probe("tabnine", self.root)
        self.assertIsNone(result["consumed"])
        self.assertIn("evidence_gap", result["evidence"])

    def test_installed_without_consumption_surface_reports_honest_gap(self) -> None:
        self.write_manifest()
        self.install_host("continue-jetbrains")
        fam.activate("continue-jetbrains", self.root)  # artifact exists...
        result = fam.probe("continue-jetbrains", self.root)
        self.assertIsNone(result["consumed"],
                          "file existence must never be presented as consumption proof")
        self.assertEqual(result["surface"], "host-reference-scan")
        self.assertIn("evidence_gap", result["evidence"])
        self.assertIn("consumption", result["evidence"]["evidence_gap"])

    def test_installed_markdown_member_reports_honest_gap(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        fam.activate("jetbrains-ai", self.root)
        result = fam.probe("jetbrains-ai", self.root)
        self.assertIsNone(result["consumed"])
        self.assertIn("evidence_gap", result["evidence"])

    def test_host_owned_reference_proves_consumption(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        fam.activate("jetbrains-ai", self.root)
        cfg = self.jb_config()
        (cfg / "options").mkdir(exist_ok=True)
        (cfg / "options" / "ai-log.txt").write_text(
            'loaded instructions from "' + str(self.root / ".jetbrains" / "ai-instructions.md")
            + '" at startup\n', encoding="utf-8")
        result = fam.probe("jetbrains-ai", self.root)
        self.assertIs(result["consumed"], True)
        self.assertEqual(result["surface"], "host-reference")
        refs = result["evidence"]["references"]
        self.assertTrue(refs)
        self.assertIn("ai-log.txt", refs[0]["path"])
        self.assertEqual(refs[0]["line"], 1)

    def test_basename_indexing_is_evidence_but_never_consumption(self) -> None:
        # Real-host observation (2026-09-28): the IDE's file indexer logs
        # basenames only ("Scheduling indexing of ai-instructions.md").
        # That proves the host handled the file but is NOT the adapter's
        # auto-load mechanism consuming it — the probe must record it as
        # evidence and keep consumed=None.
        self.write_manifest()
        self.install_host("jetbrains-ai")
        fam.activate("jetbrains-ai", self.root)
        cfg = self.jb_config()
        (cfg / "system" / "log").mkdir(parents=True, exist_ok=True)
        (cfg / "system" / "log" / "idea.log").write_text(
            "INFO - Scheduling indexing of ai-instructions.md (id=42)\n", encoding="utf-8")
        result = fam.probe("jetbrains-ai", self.root)
        self.assertIsNone(result["consumed"],
                          "generic file indexing must never be presented as consumption")
        indexed = result["evidence"].get("indexed_references", [])
        self.assertTrue(indexed)
        self.assertEqual(indexed[0]["matched"], "ai-instructions.md")
        self.assertIn("indexing", result["evidence"]["evidence_gap"])

    def test_generic_config_json_basename_is_not_used_as_signal(self) -> None:
        self.write_manifest()
        self.install_host("continue-jetbrains")
        fam.activate("continue-jetbrains", self.root)
        cfg = self.jb_config()
        (cfg / "system" / "log").mkdir(parents=True, exist_ok=True)
        (cfg / "system" / "log" / "idea.log").write_text(
            "INFO - loaded some config.json\n", encoding="utf-8")
        result = fam.probe("continue-jetbrains", self.root)
        self.assertIsNone(result["consumed"])
        self.assertNotIn("indexed_references", result["evidence"],
                         "'config.json' is too generic to count as signal")

    def test_eclipse_workspace_reference_proves_consumption(self) -> None:
        self.write_manifest()
        self.install_host("eclipse-ai")
        fam.activate("eclipse-ai", self.root)
        meta = self.root / ".metadata" / ".plugins" / "org.eclipse.ai.core"
        meta.mkdir(parents=True)
        (meta / "state.log").write_text("read .eclipse/ai-conventions.md\n", encoding="utf-8")
        result = fam.probe("eclipse-ai", self.root)
        self.assertIs(result["consumed"], True)


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------


class TestLifecycle(FamilyTestCase):

    def test_unknown_event_raises(self) -> None:
        with self.assertRaises(ValueError):
            fam.lifecycle("jetbrains-ai", self.root, "self-destruct")

    def _bound(self, member: str = "jetbrains-ai") -> None:
        self.write_manifest()
        self.install_host(member)
        fam.activate(member, self.root)

    def test_restart_resumes_fresh_binding(self) -> None:
        self._bound()
        result = fam.lifecycle("jetbrains-ai", self.root, "restart")
        self.assertTrue(result["resumed"])
        self.assertTrue(result["bound"])
        self.assertEqual(result["action"], "none")

    def test_restart_surfaces_stale_binding_for_rebind(self) -> None:
        self._bound()
        self.tamper_artifact("jetbrains-ai", "head", "1" * 40)
        result = fam.lifecycle("jetbrains-ai", self.root, "restart")
        self.assertFalse(result["resumed"])
        self.assertEqual(result["action"], "rebind")

    def test_upgrade_invalidates_stale_certification(self) -> None:
        self._bound("continue-jetbrains")
        self.tamper_artifact("continue-jetbrains", "contract", "lc1.29/0")
        result = fam.lifecycle("continue-jetbrains", self.root, "upgrade")
        self.assertTrue(result["invalidated"])
        self.assertTrue(result["requires_rebind"])
        self.assertIn("contract", result["drift"])

    def test_upgrade_keeps_fresh_binding_valid(self) -> None:
        self._bound()
        result = fam.lifecycle("jetbrains-ai", self.root, "upgrade")
        self.assertFalse(result["invalidated"])
        self.assertFalse(result["requires_rebind"])

    def test_rebind_repairs_drift(self) -> None:
        self._bound()
        self.tamper_artifact("jetbrains-ai", "wave", "LC9")
        stale = fam.bind("jetbrains-ai", self.root)
        self.assertFalse(stale["bound"])
        result = fam.lifecycle("jetbrains-ai", self.root, "rebind")
        self.assertTrue(result["bound"])
        self.assertFalse(result["stale"])
        self.assertEqual(result["drift"], [])
        self.assertEqual(result["action"], "repaired")

    def test_host_installed_event_activates_newly_detected_host(self) -> None:
        self.write_manifest()
        absent = fam.lifecycle("tabnine", self.root, "host_installed")
        self.assertFalse(absent["activated"])
        self.assertIn("host_absent", absent["reason"])
        self.install_host("tabnine")
        present = fam.lifecycle("tabnine", self.root, "host_installed")
        self.assertTrue(present["activated"])
        self.assertTrue(present["bound"])

    def test_host_removed_withdraws_and_reports_recovery(self) -> None:
        self._bound()
        shutil.rmtree(self.appdata / "JetBrains")
        result = fam.lifecycle("jetbrains-ai", self.root, "host_removed")
        self.assertFalse(result["bound"])
        self.assertTrue(result["withdrawn"])
        self.assertTrue(result["residue"])
        self.assertEqual(result["recovery"]["action"], "uninstall")
        health = fam.health("jetbrains-ai", self.root)
        self.assertTrue(health["regression"])
        self.assertIn("residue", health["detail"])
        recovery = fam.uninstall("jetbrains-ai", self.root)
        self.assertEqual(recovery["action"], "removed")
        clean = fam.health("jetbrains-ai", self.root)
        self.assertFalse(clean["regression"])


# ---------------------------------------------------------------------------
# health (permanent regression probe)
# ---------------------------------------------------------------------------


class TestHealth(FamilyTestCase):

    def test_absent_host_is_healthy_dormant_target(self) -> None:
        for member in EXPECTED_MEMBERS:
            with self.subTest(member=member):
                result = fam.health(member, self.root)
                self.assertFalse(result["regression"])
                self.assertIn("supported, tested target", result["detail"])

    def test_absent_host_with_residue_is_regression(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        fam.activate("jetbrains-ai", self.root)
        shutil.rmtree(self.appdata / "JetBrains")
        result = fam.health("jetbrains-ai", self.root)
        self.assertTrue(result["regression"])
        self.assertIn("residue", result["detail"])

    def test_installed_but_dormant_is_regression(self) -> None:
        self.write_manifest()
        self.install_host("codeium-jetbrains")
        result = fam.health("codeium-jetbrains", self.root)
        self.assertTrue(result["regression"])
        self.assertIn("dormant", result["detail"])

    def test_installed_and_live_is_healthy(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        fam.activate("jetbrains-ai", self.root)
        result = fam.health("jetbrains-ai", self.root)
        self.assertFalse(result["regression"])
        self.assertIn("live:", result["detail"])

    def test_contract_change_is_regression(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        fam.activate("jetbrains-ai", self.root)
        self.tamper_artifact("jetbrains-ai", "contract", "lc1.29/0")
        result = fam.health("jetbrains-ai", self.root)
        self.assertTrue(result["regression"])
        self.assertIn("stale", result["detail"])

    def test_corrupt_artifact_is_regression(self) -> None:
        self.write_manifest()
        self.install_host("jetbrains-ai")
        fam.activate("jetbrains-ai", self.root)
        target = self.root / ".jetbrains" / "ai-instructions.md"
        text = target.read_text(encoding="utf-8")
        # destroy the payload fence, keep the markers
        target.write_text(text.replace("```cosmos-binding\n", "").replace("\n```", ""),
                          encoding="utf-8")
        result = fam.health("jetbrains-ai", self.root)
        self.assertTrue(result["regression"])
        self.assertIn("corrupt", result["detail"])

    def test_unknown_detection_is_regression(self) -> None:
        self.write_manifest()
        self.jb_disabled([], raw=b"\xff\xfe corrupt \x9c")
        result = fam.health("tabnine", self.root)
        self.assertTrue(result["regression"])
        self.assertIn("unknown", result["detail"])

    def test_live_host_with_unbound_world_is_regression(self) -> None:
        self.install_host("tabnine")
        result = fam.health("tabnine", self.root)
        self.assertTrue(result["regression"])
        self.assertIn("world_unbound", result["detail"])


# ---------------------------------------------------------------------------
# Real machine: detect only, strictly read-only
# ---------------------------------------------------------------------------


class TestRealMachineDetectReadOnly(unittest.TestCase):
    """The single real-machine test: detect() only, never activate/bind on the
    live checkout, and the six catalog targets plus the obligation ledger stay
    byte-for-byte untouched."""

    TARGETS = [fam.MEMBERS[m].target for m in EXPECTED_MEMBERS]
    LEDGER = REPO_ROOT / "governance" / "obligations" / "ledger.jsonl"

    def _file_state(self, paths: list[Path]) -> dict[str, tuple[int, int] | None]:
        state = {}
        for path in paths:
            if path.is_file():
                stat = path.stat()
                state[str(path)] = (stat.st_size, stat.st_mtime_ns)
            else:
                state[str(path)] = None
        return state

    def test_detect_is_read_only_on_this_machine(self) -> None:
        paths = [REPO_ROOT / t for t in self.TARGETS] + [self.LEDGER]
        before = self._file_state(paths)
        for member in EXPECTED_MEMBERS:
            with self.subTest(member=member):
                result = fam.detect(member, REPO_ROOT)
                self.assertIn(result["status"], {"installed", "absent", "unknown"})
                self.assertTrue(result["method"])
        self.assertEqual(self._file_state(paths), before,
                         "real-machine detect must not create, modify or delete "
                         "adapter targets or the obligation ledger")

    def test_detect_unknown_on_real_machine_never_claims_installed_without_evidence(self) -> None:
        for member in EXPECTED_MEMBERS:
            with self.subTest(member=member):
                result = fam.detect(member, REPO_ROOT)
                if result["status"] == "installed":
                    self.assertGreaterEqual(result["evidence"]["match_count"], 1)
                else:
                    self.assertEqual(result["evidence"]["match_count"], 0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
