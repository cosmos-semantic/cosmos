"""LC1.26 — focused activation tests for the ide-rules adapter family (16).

Contract: docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md (R4, LC1.26).

    DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK

All fixtures are hermetic (temp HOME/APPDATA/LOCALAPPDATA/XDG + a temp
``COSMOS_IDE_RULES_DETECT_ROOT``); the real machine is never read as evidence
except by the explicitly-labelled read-only real-machine schema test. No test
self-certifies, writes governance ledgers, or runs the check runner.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock as _mock

from tools.adapter_families import ide_rules as fam
from tools.cosmos_project_adapters import ADAPTERS as CENTRAL_ADAPTERS

EXPECTED_MEMBERS = [
    "cursor", "cursor-rules", "windsurf", "windsurf-rules", "github-copilot",
    "zed", "roo-cline", "continue", "kiro", "kilo-code", "amazon-q",
    "antigravity", "antigravity-md", "cline", "trae", "void",
]


def _git_dir() -> str:
    exe = shutil.which("git")
    return str(Path(exe).parent) if exe else ""


@contextlib.contextmanager
def fixture_env(base: Path, *, unknown: bool = False):
    """Hermetic host-environment fixture.

    ``unknown=True`` clears every user-root variable so no primary surface is
    evaluable — the honest path to status ``unknown``.
    """
    (base / "bin").mkdir(parents=True, exist_ok=True)
    (base / "system").mkdir(parents=True, exist_ok=True)
    home = base / "home"
    if not unknown:
        home.mkdir(parents=True, exist_ok=True)
    path = str(base / "bin")
    git_dir = _git_dir()
    if git_dir:
        path = path + os.pathsep + git_dir  # keep git reachable for bind()
    values = {
        "HOME": "" if unknown else str(home),
        "USERPROFILE": "" if unknown else str(home),
        "LOCALAPPDATA": "" if unknown else str(home / "AppData" / "Local"),
        "APPDATA": "" if unknown else str(home / "AppData" / "Roaming"),
        "XDG_CONFIG_HOME": "" if unknown else str(home / ".config"),
        "VSCODE_EXTENSIONS": "",
        fam._DETECT_ROOT_ENV: str(base / "system"),
        "PATH": path,
    }
    with _mock.patch.dict(os.environ, values, clear=False):
        yield home


def install_host_fixture(home: Path, adapter_id: str) -> Path:
    """Create the first strong, env-rooted candidate for ``adapter_id``."""
    for candidate in fam.primary_surfaces(adapter_id):
        if candidate.suffix:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            candidate.write_text("{}", encoding="utf-8")
        else:
            candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    raise AssertionError(f"{adapter_id}: no env-rooted strong surface to fixture")


def remove_host_fixture(home: Path, adapter_id: str) -> None:
    for candidate in fam.primary_surfaces(adapter_id):
        if candidate.suffix:
            if candidate.is_file():
                candidate.unlink()
        elif candidate.exists():
            shutil.rmtree(candidate, ignore_errors=True)
        return


def activation_target(member: str) -> str:
    """D7b — EXPLICIT_P0_02_AUTHORIZED_DELTA: activation writes the central
    production target for every member. The divergent ``.cursorrules`` /
    ``.windsurfrules`` activation branch is retired; ``catalogs/adapters.json``
    itself stays untouched (its divergence remains a deferred finding that
    ``health()`` surfaces as a note)."""
    return CENTRAL_ADAPTERS[member].target


def seed_legacy_catalog_target(root: Path, member: str) -> Path:
    """D7b: establish the divergent catalog artifact directly.

    Activation no longer writes ``.cursorrules``/``.windsurfrules``, but the
    catalog-driven read surfaces (probe/bind/health) still resolve that path
    and a teammate checkout may legitimately carry it.
    """
    assert member in ("cursor", "windsurf"), member
    target = root / fam.catalog_target(member)
    adapter = CENTRAL_ADAPTERS[member]
    env_id = json.loads(
        (root / "cosmos.environment.json").read_text(encoding="utf-8")
    )["environment_id"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        f"{adapter.start_marker}\nlegacy catalog target (D7b)\n{env_id}\n"
        f"{adapter.end_marker}\n",
        encoding="utf-8",
    )
    return target


# Locale-proof host echo: write raw artifact bytes, never print() (a child
# under POSIX C locale / PYTHONIOENCODING=ascii must not be able to fail the
# proof by choking on UTF-8 content — probe() decodes stdout as UTF-8/replace).
BYTES_ECHO = [
    sys.executable, "-c",
    "import sys;sys.stdout.buffer.write(open(sys.argv[1],'rb').read())",
    "{target}",
]


def require_real_host_for_consumption_proof(tc: unittest.TestCase,
                                            member: str) -> dict:
    """LC1.32/G4 seam gate: host-absent ≠ unsupported.

    The consumption-proof seam test skips with a precise reason when the
    member's host family is absent from this machine; when the host IS
    present the strict ``consumed is True`` assertion runs unchanged.
    Detection here is read-only real-machine detect (no fixture claims).
    """
    real = fam.detect(member, fam._REPO_ROOT)
    if real["status"] != "installed":
        tc.skipTest(
            f"host family {member!r} absent on this machine "
            f"(real detect={real['status']}, method={real['method']}) — "
            "host-absent ≠ unsupported; consumption proof requires the "
            "member's host family present (controlled compat env supplies the "
            "echo surface only once the host family exists here)"
        )
    return real


# ---------------------------------------------------------------------------
# Family / catalog / central-registry contract
# ---------------------------------------------------------------------------


class FamilyContractTests(unittest.TestCase):
    def test_family_and_member_list_are_exact(self):
        self.assertEqual(fam.FAMILY, "ide-rules")
        self.assertEqual(fam.ADAPTERS, EXPECTED_MEMBERS)
        self.assertEqual(len(fam.ADAPTERS), 16)

    def test_every_member_is_in_the_readonly_catalog_of_57(self):
        catalog = json.loads(
            (fam._REPO_ROOT / "catalogs" / "adapters.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(catalog["adapters"]), 57, "catalog must stay 57")
        for member in EXPECTED_MEMBERS:
            self.assertIn(member, catalog["adapters"])

    def test_every_member_is_in_the_central_adapter_registry(self):
        for member in EXPECTED_MEMBERS:
            self.assertIn(member, CENTRAL_ADAPTERS)

    def test_probe_surfaces_declared_for_every_member(self):
        for member in EXPECTED_MEMBERS:
            self.assertTrue(fam._PROBE_SURFACE[member].strip(), member)

    def test_production_has_no_fabricated_echo_probes(self):
        # Honest gap: none of the 16 hosts exposes a verified headless echo.
        self.assertEqual(set(fam.ECHO_COMMANDS), set(EXPECTED_MEMBERS))
        self.assertTrue(all(v is None for v in fam.ECHO_COMMANDS.values()))

    def test_module_never_touches_certification_or_ledger(self):
        source = Path(fam.__file__).read_text(encoding="utf-8")
        self.assertNotIn("certify", source)
        self.assertNotIn("ledger.jsonl", source)

    def test_catalog_vs_central_target_divergence_is_exactly_the_legacy_pair(self):
        diverged = {
            m for m in EXPECTED_MEMBERS
            if fam.catalog_target(m) != CENTRAL_ADAPTERS[m].target
        }
        self.assertEqual(diverged, {"cursor", "windsurf"})

    def test_unknown_adapter_id_raises(self):
        with self.assertRaises(KeyError):
            fam.detect("not-a-member", Path("."))
        with self.assertRaises(KeyError):
            fam.activate("not-a-member", Path("."))
        with self.assertRaises(KeyError):
            fam.health("not-a-member", Path("."))


# ---------------------------------------------------------------------------
# DETECT — tri-state, fixture-testable, unknown never supported
# ---------------------------------------------------------------------------


class DetectTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="ide-detect-"))
        self.addCleanup(shutil.rmtree, self.base, True)

    def test_all_16_absent_in_a_clean_fixture(self):
        with fixture_env(self.base) as home:
            for member in EXPECTED_MEMBERS:
                result = fam.detect(member, self.base)
                self.assertEqual(result["status"], "absent", member)
                self.assertTrue(result["method"].startswith("surface-sweep"), member)
                self.assertTrue(result["evidence"]["signals"], member)

    def test_all_16_installed_from_their_own_config_surfaces(self):
        with fixture_env(self.base) as home:
            for member in EXPECTED_MEMBERS:
                install_host_fixture(home, member)
                result = fam.detect(member, self.base)
                self.assertEqual(result["status"], "installed", member)
                self.assertTrue(result["method"].startswith("surface-hit"), member)
                remove_host_fixture(home, member)

    def test_installed_from_extension_dir_and_marketplace_metadata(self):
        with fixture_env(self.base) as home:
            ext_root = home / ".vscode" / "extensions"
            ext_root.mkdir(parents=True)
            (ext_root / "saoudrizwan.claude-dev-9.9.9").mkdir()
            result = fam.detect("cline", self.base)
            self.assertEqual(result["status"], "installed")
            self.assertIn("vscode-ext:cline", result["method"])
            # marketplace metadata path: extensions.json lists the id
            shutil.rmtree(ext_root / "saoudrizwan.claude-dev-9.9.9")
            (ext_root / "extensions.json").write_text(
                json.dumps([{"identifier": {"id": "saoudrizwan.claude-dev"}}]),
                encoding="utf-8",
            )
            self.assertEqual(fam.detect("cline", self.base)["status"], "installed")

    def test_all_16_unknown_when_no_primary_surface_is_evaluable(self):
        with fixture_env(self.base, unknown=True):
            for member in EXPECTED_MEMBERS:
                result = fam.detect(member, self.base)
                self.assertEqual(result["status"], "unknown", member)
                self.assertNotEqual(result["status"], "installed", member)

    def test_residue_only_hit_is_unknown_not_installed(self):
        with fixture_env(self.base) as home:
            residue = home / "AppData" / "Roaming" / "Code" / "User" / "globalStorage" / "github.copilot-chat"
            residue.mkdir(parents=True)
            result = fam.detect("github-copilot", self.base)
            self.assertEqual(result["status"], "unknown")
            self.assertTrue(result["method"].startswith("residue-only"))
            self.assertIn("gap", result["evidence"])

    def test_detect_is_read_only(self):
        with fixture_env(self.base) as home:
            install_host_fixture(home, "zed")
            before = sorted(p.relative_to(self.base) for p in self.base.rglob("*"))
            fam.detect("zed", self.base)
            after = sorted(p.relative_to(self.base) for p in self.base.rglob("*"))
            self.assertEqual(before, after)


# ---------------------------------------------------------------------------
# World fixture for activation/bind/probe/lifecycle/health
# ---------------------------------------------------------------------------


def _make_git_project(root: Path) -> None:
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "LC1.26 Test"],
                   check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@e.invalid"],
                   check=True, timeout=60)
    (root / "README.md").write_text("# fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"],
                   check=True, timeout=60)


class WorldFixtureTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.cosmos15_operator import bootstrap_developer_project

        cls.world_base = Path(tempfile.mkdtemp(prefix="ide-world-"))
        cls.root = cls.world_base / "proj"
        cls.root.mkdir()
        _make_git_project(cls.root)
        bootstrap_developer_project(cls.root, name="LC126 Fixture")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.world_base, ignore_errors=True)

    def setUp(self):
        self.env_base = Path(tempfile.mkdtemp(prefix="ide-env-"))
        self.addCleanup(shutil.rmtree, self.env_base, True)
        # Clean slate: hard-remove every member artifact. Tests deliberately
        # break fixtures (half markers, corrupt JSON) which polite deactivate
        # must refuse to touch, so the fixture world is force-reset here.
        for member in EXPECTED_MEMBERS:
            target = self.root / fam.catalog_target(member)
            if target.is_file():
                target.unlink()


# ---------------------------------------------------------------------------
# ACTIVATE — detected-only, idempotent, non-destructive
# ---------------------------------------------------------------------------


class ActivateTests(WorldFixtureTestCase):
    def test_absent_host_never_activates(self):
        with fixture_env(self.env_base):
            for member in EXPECTED_MEMBERS:
                result = fam.activate(member, self.root)
                self.assertEqual(result["action"], "noop", member)
                self.assertEqual(result["native_paths"], [], member)
                self.assertTrue(result["safe"], member)
                self.assertFalse((self.root / fam.catalog_target(member)).exists(), member)

    def test_unknown_host_never_activates(self):
        with fixture_env(self.env_base, unknown=True):
            result = fam.activate("zed", self.root)
            self.assertEqual(result["action"], "noop")
            self.assertEqual(result["native_paths"], [])
            self.assertFalse((self.root / ".rules").exists())

    def test_detected_hosts_activate_the_production_target(self):
        # D7b: activation writes the central production target for all 16
        # (identical to the catalog for 14; cursor/windsurf retired to the
        # central successor path by the D7b delta).
        with fixture_env(self.env_base) as home:
            for member in EXPECTED_MEMBERS:
                install_host_fixture(home, member)
                result = fam.activate(member, self.root)
                self.assertEqual(result["action"], "installed", member)
                self.assertEqual(result["native_paths"],
                                 [activation_target(member)], member)
                self.assertTrue(result["safe"], member)
                artifact = self.root / activation_target(member)
                self.assertTrue(artifact.is_file(), member)
                self.assertTrue(artifact.read_text(encoding="utf-8").strip(), member)
                remove_host_fixture(home, member)

    def test_legacy_cursor_windsurf_activation_branch_is_retired(self):
        # D7b — EXPLICIT_P0_02_AUTHORIZED_DELTA: the test-only .cursorrules /
        # .windsurfrules activation branch is retired. cursor/windsurf now
        # activate to the central production target; the divergent catalog
        # target is NOT written by activation (the catalog itself is not
        # modified, and health() keeps surfacing the divergence as a note).
        with fixture_env(self.env_base) as home:
            for member, central_rel in (("cursor", ".cursor/rules/cosmos.mdc"),
                                        ("windsurf", ".windsurf/rules/cosmos.md")):
                install_host_fixture(home, member)
                result = fam.activate(member, self.root)
                self.assertEqual(result["native_paths"], [central_rel])
                self.assertEqual(fam.catalog_target(member),  # catalog untouched
                                 ".cursorrules" if member == "cursor"
                                 else ".windsurfrules")
                central = self.root / central_rel
                self.assertTrue(central.is_file(), member)
                marker = CENTRAL_ADAPTERS[member].start_marker
                self.assertIn(marker, central.read_text(encoding="utf-8"), member)
                # the retired legacy target was never created
                self.assertFalse(
                    (self.root / fam.catalog_target(member)).exists(), member)
                remove_host_fixture(home, member)

    def test_reactivation_is_idempotent_and_byte_stable(self):
        with fixture_env(self.env_base) as home:
            for member, target in (("cline", ".clinerules"),
                                   ("continue", ".continuerc.json"),
                                   # D7b: cursor activates to the central target
                                   ("cursor", activation_target("cursor"))):
                install_host_fixture(home, member)
                first = fam.activate(member, self.root)
                self.assertEqual(first["action"], "installed", member)
                # converge (first render may refresh world projection once)
                for _ in range(3):
                    fam.activate(member, self.root)
                path = self.root / target
                before = path.read_bytes()
                again = fam.activate(member, self.root)
                self.assertEqual(again["action"], "noop", member)
                self.assertEqual(path.read_bytes(), before, member)
                remove_host_fixture(home, member)

    def test_foreign_content_survives_activation_and_repair(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            target = self.root / ".clinerules"
            target.write_text("USER OWN RULES LINE\n", encoding="utf-8")
            result = fam.activate("cline", self.root)
            self.assertEqual(result["action"], "installed")
            text = target.read_text(encoding="utf-8")
            self.assertIn("USER OWN RULES LINE", text)
            self.assertIn(CENTRAL_ADAPTERS["cline"].start_marker, text)
            # second run: unchanged world -> noop, foreign line still present
            fam.activate("cline", self.root)
            self.assertIn("USER OWN RULES LINE", target.read_text(encoding="utf-8"))
            remove_host_fixture(home, "cline")

    def test_incomplete_markers_are_refused_not_overwritten(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            target = self.root / ".clinerules"
            broken = CENTRAL_ADAPTERS["cline"].start_marker + "\nhalf a block\n"
            target.write_text(broken, encoding="utf-8")
            result = fam.activate("cline", self.root)
            self.assertEqual(result["action"], "noop")
            self.assertTrue(result["safe"])
            self.assertIn("refused", result["detail"])
            self.assertEqual(target.read_text(encoding="utf-8"), broken)
            remove_host_fixture(home, "cline")

    def test_json_merge_preserves_foreign_keys(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "continue")
            target = self.root / ".continuerc.json"
            target.write_text(
                json.dumps({"name": "MyProj", "custom": 42,
                            "contextProviders": [{"name": "mine"}]}),
                encoding="utf-8",
            )
            result = fam.activate("continue", self.root)
            self.assertEqual(result["action"], "installed")
            payload = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(payload["name"], "MyProj")  # foreign scalar preserved
            self.assertEqual(payload["custom"], 42)
            names = [p["name"] for p in payload["contextProviders"]]
            self.assertIn("mine", names)
            self.assertIn("cosmos-manifest", names)
            remove_host_fixture(home, "continue")

    def test_invalid_json_is_refused_not_clobbered(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "continue")
            target = self.root / ".continuerc.json"
            target.write_text("{not json", encoding="utf-8")
            result = fam.activate("continue", self.root)
            self.assertEqual(result["action"], "noop")
            self.assertTrue(result["safe"])
            self.assertEqual(target.read_text(encoding="utf-8"), "{not json")
            remove_host_fixture(home, "continue")

    def test_activation_without_cosmos_world_writes_nothing(self):
        bare = Path(tempfile.mkdtemp(prefix="ide-bare-"))
        self.addCleanup(shutil.rmtree, bare, True)
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            result = fam.activate("cline", bare)
            self.assertEqual(result["action"], "noop")
            self.assertEqual(result["native_paths"], [])
            self.assertTrue(result["safe"])
            self.assertFalse((bare / ".clinerules").exists())


# ---------------------------------------------------------------------------
# UNINSTALL / RECOVERY (deactivate)
# ---------------------------------------------------------------------------


class DeactivateTests(WorldFixtureTestCase):
    def test_uninstall_removes_block_and_is_idempotent(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            result = fam.deactivate("cline", self.root)
            self.assertEqual(result["action"], "removed")
            self.assertTrue(result["safe"])
            self.assertFalse((self.root / ".clinerules").exists())
            again = fam.deactivate("cline", self.root)
            self.assertEqual(again["action"], "noop")
            self.assertTrue(again["safe"])
            # recovery: activate again works
            recovered = fam.activate("cline", self.root)
            self.assertEqual(recovered["action"], "installed")
            remove_host_fixture(home, "cline")

    def test_uninstall_preserves_foreign_content(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            target = self.root / ".clinerules"
            target.write_text("USER LINE\n" + target.read_text(encoding="utf-8"),
                              encoding="utf-8")
            result = fam.deactivate("cline", self.root)
            self.assertEqual(result["action"], "removed")
            text = target.read_text(encoding="utf-8")
            self.assertIn("USER LINE", text)
            self.assertNotIn(CENTRAL_ADAPTERS["cline"].start_marker, text)
            remove_host_fixture(home, "cline")

    def test_uninstall_refuses_incomplete_markers(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            target = self.root / ".clinerules"
            broken = CENTRAL_ADAPTERS["cline"].start_marker + "\nbroken\n"
            target.write_text(broken, encoding="utf-8")
            result = fam.deactivate("cline", self.root)
            self.assertFalse(result["safe"])
            self.assertEqual(target.read_text(encoding="utf-8"), broken)
            remove_host_fixture(home, "cline")

    def test_uninstall_json_removes_fully_owned_file(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "continue")
            fam.activate("continue", self.root)
            result = fam.deactivate("continue", self.root)
            self.assertEqual(result["action"], "removed")
            target = self.root / ".continuerc.json"
            # fully-ours file is deleted; nothing stale left behind
            self.assertFalse(target.exists())
            remove_host_fixture(home, "continue")

    def test_uninstall_json_keeps_foreign_payload(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "continue")
            target = self.root / ".continuerc.json"
            target.write_text(json.dumps({"name": "MyProj", "custom": 1}),
                              encoding="utf-8")
            fam.activate("continue", self.root)
            result = fam.deactivate("continue", self.root)
            self.assertEqual(result["action"], "removed")
            payload = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(payload["name"], "MyProj")
            self.assertEqual(payload["custom"], 1)
            self.assertFalse(any(str(p.get("name", "")).startswith("cosmos-")
                                 for p in payload.get("contextProviders", [])))
            remove_host_fixture(home, "continue")


# ---------------------------------------------------------------------------
# LIVE PROBE — file existence is not consumption
# ---------------------------------------------------------------------------


class ProbeTests(WorldFixtureTestCase):
    def test_missing_artifact_is_consumed_false_with_gap(self):
        with fixture_env(self.env_base):
            result = fam.probe("cline", self.root)
            self.assertIs(result["consumed"], False)
            self.assertTrue(result["surface"])
            self.assertIn("missing", result["evidence"]["gap"])

    def test_artifact_without_host_is_consumed_false(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            remove_host_fixture(home, "cline")  # host gone, artifact remains
            self.assertEqual(fam.detect("cline", self.root)["status"], "absent")
            result = fam.probe("cline", self.root)
            self.assertIs(result["consumed"], False)
            self.assertIn("not installed", result["evidence"]["gap"])

    def test_artifact_with_detected_host_is_none_with_honest_gap(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            result = fam.probe("cline", self.root)
            self.assertIsNone(result["consumed"])
            self.assertTrue(result["evidence"]["gap"])
            self.assertTrue(result["surface"])
            # structural prerequisite evidence recorded but not claimed as proof
            self.assertTrue(result["evidence"]["artifact"]["markers_complete"])
            remove_host_fixture(home, "cline")

    def test_host_native_echo_proves_consumption(self):
        # LC1.32/G4 seam fix: host-absent ≠ unsupported. Gate on the REAL
        # machine's host family: absent -> skip with precise reason (green on
        # hostless machines); present -> strict consumed-is-True proof below
        # (no weakening of the consumption assertion itself).
        require_real_host_for_consumption_proof(self, "cline")
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            with _mock.patch.dict(fam.ECHO_COMMANDS, {"cline": BYTES_ECHO}):
                result = fam.probe("cline", self.root)
            self.assertIs(result["consumed"], True)
            self.assertIsNone(result["evidence"]["gap"])
            self.assertEqual(result["evidence"]["attempts"][0]["returncode"], 0)
            # proof must actually carry this artifact's binding, not just run
            env_id = json.loads(
                (self.root / "cosmos.environment.json").read_text(encoding="utf-8")
            )["environment_id"]
            self.assertIn(env_id, result["evidence"]["attempts"][0]["stdout_head"])
            remove_host_fixture(home, "cline")

    def test_consumption_proof_gate_skips_with_reason_when_host_absent(self):
        # The seam fix itself, machine-proven: an absent host family must
        # produce a skip-with-reason (not a failure, not a fake pass), and the
        # skip text must carry the precise host-absent reason.
        absent_member = next(
            (m for m in EXPECTED_MEMBERS
             if fam.detect(m, fam._REPO_ROOT)["status"] != "installed"),
            None,
        )
        if absent_member is None:
            self.skipTest("every member host is present on this machine — "
                          "host-absent branch of the gate cannot fire here")
        with self.assertRaises(unittest.SkipTest) as ctx:
            require_real_host_for_consumption_proof(self, absent_member)
        message = str(ctx.exception)
        self.assertIn("absent on this machine", message)
        self.assertIn("host-absent ≠ unsupported", message)

    def test_consumption_proof_gate_passes_strict_when_host_present(self):
        present_member = next(
            (m for m in EXPECTED_MEMBERS
             if fam.detect(m, fam._REPO_ROOT)["status"] == "installed"),
            None,
        )
        if present_member is None:
            self.skipTest("no member host family present on this machine — "
                          "host-absent ≠ unsupported; strict gate runs when a "
                          "host is present")
        real = require_real_host_for_consumption_proof(self, present_member)
        self.assertEqual(real["status"], "installed")

    def test_echo_without_our_binding_is_not_consumption(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            echo = [sys.executable, "-c", "print('hello from host')"]
            with _mock.patch.dict(fam.ECHO_COMMANDS, {"cline": echo}):
                result = fam.probe("cline", self.root)
            self.assertIsNone(result["consumed"])
            self.assertIn("did not echo", result["evidence"]["gap"])
            remove_host_fixture(home, "cline")

    def test_broken_json_artifact_is_consumed_false(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "continue")
            (self.root / ".continuerc.json").write_text("{broken", encoding="utf-8")
            result = fam.probe("continue", self.root)
            self.assertIs(result["consumed"], False)
            self.assertIn("JSON", result["evidence"]["gap"])
            remove_host_fixture(home, "continue")

    def test_incomplete_markers_are_consumed_false(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            (self.root / ".clinerules").write_text(
                CENTRAL_ADAPTERS["cline"].start_marker + "\nhalf\n", encoding="utf-8")
            result = fam.probe("cline", self.root)
            self.assertIs(result["consumed"], False)
            self.assertIn("markers", result["evidence"]["gap"])
            remove_host_fixture(home, "cline")


# ---------------------------------------------------------------------------
# BIND — world/repo/HEAD/plan/wave/work-unit/obligations/decisions/health/freshness
# ---------------------------------------------------------------------------


class BindTests(WorldFixtureTestCase):
    REQUIRED_KEYS = {"world", "repo", "head", "plan", "wave", "work_unit",
                     "obligations", "decisions", "health", "freshness"}

    def test_binding_shape_and_bound_truth(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            unbound = fam.bind("cline", self.root)
            self.assertFalse(unbound["bound"])
            self.assertTrue(self.REQUIRED_KEYS <= set(unbound["binding"]))

            fam.activate("cline", self.root)
            bound = fam.bind("cline", self.root)
            self.assertTrue(bound["bound"])
            binding = bound["binding"]
            self.assertTrue(self.REQUIRED_KEYS <= set(binding))
            self.assertEqual(binding["adapter"], "cline")
            self.assertEqual(binding["family"], "ide-rules")
            self.assertTrue(binding["world"]["present"])
            self.assertTrue(binding["world"]["bound"])
            head = subprocess.run(
                ["git", "-C", str(self.root), "rev-parse", "HEAD"],
                capture_output=True, text=True, timeout=60, check=True,
            ).stdout.strip()
            self.assertEqual(binding["head"], head)
            self.assertIsNotNone(binding["repo"]["branch"])
            obligations = binding["obligations"]
            self.assertIsInstance(obligations, dict)
            if obligations.get("available"):
                self.assertIn("by_state", obligations)
            else:
                # Fixture world has no obligation registry: bind degrades
                # visibly instead of fabricating counts.
                self.assertIn("reason", obligations)
            self.assertIsInstance(binding["decisions"]["records"], int)
            self.assertIsInstance(binding["health"]["regression"], bool)
            self.assertTrue(binding["freshness"]["checked_at"])
            self.assertTrue(binding["freshness"]["artifact_present"])
            remove_host_fixture(home, "cline")

    def test_deactivation_unbinds(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            self.assertTrue(fam.bind("cline", self.root)["bound"])
            fam.deactivate("cline", self.root)
            self.assertFalse(fam.bind("cline", self.root)["bound"])
            remove_host_fixture(home, "cline")

    def test_stale_world_binding_is_detected(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            manifest = self.root / "cosmos.environment.json"
            original = manifest.read_text(encoding="utf-8")
            payload = json.loads(original)
            payload["environment_id"] = "cosmos:environment:fixture:other"
            manifest.write_text(json.dumps(payload), encoding="utf-8")
            try:
                result = fam.bind("cline", self.root)
                self.assertFalse(result["bound"])
                self.assertFalse(result["binding"]["freshness"]["artifact_env_matches"])
                self.assertTrue(fam.health("cline", self.root)["regression"])
                self.assertIn("stale", fam.health("cline", self.root)["detail"])
            finally:
                manifest.write_text(original, encoding="utf-8")
            remove_host_fixture(home, "cline")


# ---------------------------------------------------------------------------
# LIFECYCLE
# ---------------------------------------------------------------------------


class LifecycleTests(WorldFixtureTestCase):
    def test_all_events_return_the_lifecycle_shape(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            for event in ("restart", "upgrade", "rebind", "host_installed"):
                out = fam.lifecycle("cline", self.root, event)
                self.assertEqual(out["event"], event)
                self.assertEqual(out["adapter"], "cline")
                self.assertEqual(out["family"], "ide-rules")
                self.assertIn(out["action"], ("installed", "repaired", "noop", "removed"))
                self.assertIn("bound", out)
                self.assertTrue(out["safe"])
            remove_host_fixture(home, "cline")

    def test_unknown_event_raises(self):
        with fixture_env(self.env_base):
            with self.assertRaises(ValueError):
                fam.lifecycle("cline", self.root, "self-destruct")

    def test_host_installed_activates(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            out = fam.lifecycle("cline", self.root, "host_installed")
            self.assertEqual(out["action"], "installed")
            self.assertTrue((self.root / ".clinerules").is_file())
            self.assertTrue(out["bound"])
            remove_host_fixture(home, "cline")

    def test_host_removed_uninstalls_only_when_host_gone(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            # host still present: refusal
            out = fam.lifecycle("cline", self.root, "host_removed")
            self.assertEqual(out["action"], "noop")
            self.assertIn("refusing", out["detail"])
            self.assertTrue((self.root / ".clinerules").is_file())
            # host truly gone: uninstall
            remove_host_fixture(home, "cline")
            out = fam.lifecycle("cline", self.root, "host_removed")
            self.assertEqual(out["action"], "removed")
            self.assertFalse((self.root / ".clinerules").exists())
            self.assertFalse(out["bound"])

    def test_restart_rechecks_the_live_chain(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            out = fam.lifecycle("cline", self.root, "restart")
            self.assertIn("post-restart recheck", out["detail"])
            self.assertIn("probe consumed=", out["detail"])
            remove_host_fixture(home, "cline")

    def test_rebind_without_artifact_says_so(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            out = fam.lifecycle("cline", self.root, "rebind")
            self.assertEqual(out["action"], "noop")
            self.assertIn("no artifact", out["detail"])
            remove_host_fixture(home, "cline")


# ---------------------------------------------------------------------------
# HEALTH — permanent regression probe
# ---------------------------------------------------------------------------


class HealthTests(WorldFixtureTestCase):
    def test_healthy_activated_member_does_not_regress(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            fam.activate("cline", self.root)
            result = fam.health("cline", self.root)
            self.assertFalse(result["regression"], result["detail"])
            remove_host_fixture(home, "cline")

    def test_detected_but_dormant_is_a_regression(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            result = fam.health("cline", self.root)
            self.assertTrue(result["regression"])
            self.assertIn("dormant", result["detail"])
            remove_host_fixture(home, "cline")

    def test_absent_host_without_artifact_does_not_regress(self):
        with fixture_env(self.env_base):
            for member in EXPECTED_MEMBERS:
                result = fam.health(member, self.root)
                self.assertFalse(result["regression"], f"{member}: {result['detail']}")

    def test_incomplete_markers_are_a_regression(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cline")
            (self.root / ".clinerules").write_text(
                CENTRAL_ADAPTERS["cline"].start_marker + "\nhalf\n", encoding="utf-8")
            result = fam.health("cline", self.root)
            self.assertTrue(result["regression"])
            self.assertIn("incomplete", result["detail"])
            remove_host_fixture(home, "cline")

    def test_corrupt_json_is_a_regression(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "continue")
            (self.root / ".continuerc.json").write_text("nope", encoding="utf-8")
            result = fam.health("continue", self.root)
            self.assertTrue(result["regression"])
            remove_host_fixture(home, "continue")

    def test_legacy_target_divergence_is_surfaced_as_a_note(self):
        with fixture_env(self.env_base) as home:
            install_host_fixture(home, "cursor")
            # D7b: activation writes the central target, so the divergent
            # catalog artifact is seeded directly (a teammate checkout may
            # carry it); health() must still surface the divergence.
            act = fam.activate("cursor", self.root)
            self.assertEqual(act["native_paths"], [activation_target("cursor")])
            seed_legacy_catalog_target(self.root, "cursor")
            result = fam.health("cursor", self.root)
            # divergence must be visible to the coordinator, not silently OK
            self.assertIn("divergence", result["detail"])
            self.assertFalse(result["regression"], result["detail"])
            remove_host_fixture(home, "cursor")

    def test_permanent_regression_probe_covers_all_16(self):
        """Permanent regression probe: every member stays callable and
        schema-valid from every entry point, forever."""
        with fixture_env(self.env_base):
            for member in EXPECTED_MEMBERS:
                det = fam.detect(member, self.root)
                self.assertIn(det["status"], ("installed", "absent", "unknown"))
                self.assertTrue(det["method"])
                self.assertIsInstance(det["evidence"], dict)
                health = fam.health(member, self.root)
                self.assertIsInstance(health["regression"], bool)
                self.assertTrue(health["detail"])
                probe = fam.probe(member, self.root)
                self.assertIn(probe["consumed"], (True, False, None))
                self.assertTrue(probe["surface"])
                bound = fam.bind(member, self.root)
                self.assertIsInstance(bound["bound"], bool)
                self.assertTrue(BindTests.REQUIRED_KEYS <= set(bound["binding"]))


# ---------------------------------------------------------------------------
# FULL CLOSURE CHAIN + ACTUAL HOST CONSUMPTION PROOF (LC1.32/G4, per member)
#
# DETECTION CONTRACT -> DETECTION -> ACTIVATION -> SAFE MERGE -> BINDING ->
# ACTUAL HOST CONSUMPTION PROOF -> LIFECYCLE -> REGRESSION HEALTH.
# Consumption is proven by probe(consumed=True) in the controlled compat
# environment (the real host can't run headlessly here); every receipt is
# labelled with its environment, and the production-side dim6 GAP (no verified
# headless echo surface for any of the 16) stays explicit — never faked,
# never renderer-substituted (render_probe is not used as live proof).
# ---------------------------------------------------------------------------


class ClosureChainTests(WorldFixtureTestCase):
    """One receipt per member: full chain asserted machine-side, then printed
    as RECEIPTS:<json> for the coordinator's evidence capture."""

    def test_per_member_closure_chain_with_consumption_receipts(self):
        # Real-machine status recorded OUTSIDE the fixture env (read-only).
        machine_status = {m: fam.detect(m, fam._REPO_ROOT)["status"]
                          for m in EXPECTED_MEMBERS}
        receipts = []
        for member in EXPECTED_MEMBERS:
            target = fam.catalog_target(member)
            # D7b: activation writes the central production target (for 14/16
            # identical to the catalog); the divergent cursor/windsurf catalog
            # artifact is seeded directly below for the catalog-driven read
            # surfaces (bind/probe/health), which D7b does not retarget.
            act_target = activation_target(member)
            with fixture_env(self.env_base) as home:
                # 1+2. detection contract: env-rooted strong surface exists
                surfaces = fam.primary_surfaces(member)
                self.assertTrue(surfaces, member)
                # 3. detection: fixture host -> installed
                install_host_fixture(home, member)
                det = fam.detect(member, self.root)
                self.assertEqual(det["status"], "installed", member)
                self.assertTrue(det["method"].startswith("surface-hit"), member)
                # 4. activation -> production target
                act = fam.activate(member, self.root)
                self.assertEqual(act["action"], "installed", member)
                self.assertEqual(act["native_paths"], [act_target], member)
                self.assertTrue(act["safe"], member)
                artifact = self.root / act_target
                self.assertTrue(artifact.is_file(), member)
                # 5. safe merge: re-activation converges to byte-stable noop
                for _ in range(3):
                    fam.activate(member, self.root)
                before = artifact.read_bytes()
                again = fam.activate(member, self.root)
                self.assertEqual(again["action"], "noop", member)
                self.assertEqual(artifact.read_bytes(), before, member)
                if target != act_target:
                    seed_legacy_catalog_target(self.root, member)  # D7b
                # 6. binding: bound truth with the full projection
                bd = fam.bind(member, self.root)
                self.assertTrue(bd["bound"], member)
                self.assertTrue(
                    BindTests.REQUIRED_KEYS <= set(bd["binding"]), member)
                # 7. ACTUAL HOST CONSUMPTION PROOF: probe(consumed=True) in the
                #    controlled compat env (real subprocess, real artifact,
                #    env_id must come back in the host echo stdout).
                with _mock.patch.dict(fam.ECHO_COMMANDS, {member: BYTES_ECHO}):
                    pr = fam.probe(member, self.root)
                self.assertIs(pr["consumed"], True,
                              f"{member}: {pr['evidence'].get('gap')}")
                attempt = pr["evidence"]["attempts"][0]
                self.assertEqual(attempt["returncode"], 0, member)
                env_id = json.loads(
                    (self.root / "cosmos.environment.json").read_text(encoding="utf-8")
                )["environment_id"]
                self.assertIn(env_id, attempt["stdout_head"], member)
                # 8. lifecycle: restart recheck keeps the chain live
                lc = fam.lifecycle(member, self.root, "restart")
                self.assertIn("post-restart recheck", lc["detail"], member)
                self.assertTrue(lc["bound"], member)
                # 9. regression health: clean after the whole chain
                hh = fam.health(member, self.root)
                self.assertFalse(hh["regression"],
                                 f"{member}: {hh['detail']}")
                remove_host_fixture(home, member)
            receipts.append({
                "member": member,
                "target": target,
                "activation_target": act_target,
                "detection": det["method"],
                "activation": act["action"],
                "merge": "byte-stable-idempotent-noop",
                "binding": "bound",
                "consumption": {
                    "consumed": True,
                    "environment": "controlled-compat",
                    "attempt": {"argv0": attempt["argv0"],
                                "returncode": attempt["returncode"],
                                "binding_echoed": True},
                },
                "lifecycle": "restart:live",
                "health": "no-regression",
                "machine_status": machine_status[member],
                "production_dim6_gap": (
                    "no verified headless host-echo surface in production "
                    "ECHO_COMMANDS for this member; real-host consumption "
                    "remains an explicit gap until a vendor CLI is verified"
                ),
            })
        self.assertEqual(len(receipts), 16)
        print("RECEIPTS:" + json.dumps(
            {"family": fam.FAMILY, "work_unit": "LC1.26",
             "wave": "LC1", "receipts": receipts},
            sort_keys=True))


# ---------------------------------------------------------------------------
# Read-only real-machine schema check (no fixture claims about this host)
# ---------------------------------------------------------------------------


class RealMachineSchemaTests(unittest.TestCase):
    def test_detect_on_the_real_machine_returns_a_valid_status(self):
        # Deliberately unpatched: exercises real resolution paths read-only.
        root = fam._REPO_ROOT
        for member in EXPECTED_MEMBERS:
            result = fam.detect(member, root)
            self.assertIn(result["status"], ("installed", "absent", "unknown"))
            self.assertIsInstance(result["method"], str)
            self.assertIsInstance(result["evidence"], dict)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
