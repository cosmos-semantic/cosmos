"""LC1.28 — focused activation tests for the Emacs adapter family (worker A4).

Contract under test: the LC1.28 per-member contract from the
Launch-Convergence Master Plan R4 amendment (same as LC1.25):
DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK, only detected
environments activate, unknown is never supported, every member stays
supported/testable when absent, and no worker self-certifies.

Run (focused only, never full-suite discovery)::

    python -m unittest runtime.tests.test_adapter_family_emacs_activation -v

Hermeticity rules honoured here:
* every mutation test uses a throwaway home + project fixture with
  ``HOME``/``USERPROFILE``/``COSMOS_EMACS_HOME`` redirected and ``PATH``
  emptied, so no real Emacs config is ever touched and no real ``emacs``
  executable can be invoked;
* the real-machine test is detection-only and read-only;
* the live ``emacs --batch`` probe test is skipped honestly on hosts that
  have no ``emacs``;
* no test calls certify()/auto_certify() and nothing writes
  governance/obligations/ledger.jsonl.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.adapter_families import emacs as family

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = REPO_ROOT / "catalogs" / "adapters.json"
CATALOG_IDS = ["gptel", "aidermacs", "copilot-el", "chatgpt-shell", "ellama", "org-ai"]


def _snapshot_tree(root: Path) -> dict[str, str]:
    """sha256 of every file under root (fixture integrity comparisons)."""
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=check, capture_output=True, encoding="utf-8", errors="replace", timeout=60,
    )


class FixtureCase(unittest.TestCase):
    """Throwaway home + project; PATH emptied for machine-independence."""

    clear_path = True

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="cosmos-emacs-lc128-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.home = base / "home"
        self.home.mkdir()
        self.root = base / "project"
        self.root.mkdir()
        env = {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "COSMOS_EMACS_HOME": str(self.home),
        }
        if self.clear_path:
            env["PATH"] = ""
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- fixture helpers -------------------------------------------------
    def install_package(self, adapter_id: str, version: str = "1.0.0") -> None:
        package = family._PACKAGES[adapter_id]["package"]
        (self.home / ".emacs.d" / "elpa" / f"{package}-{version}").mkdir(parents=True)

    def init_file(self) -> Path:
        return self.home / ".emacs.d" / "init.el"

    def elisp_file(self, adapter_id: str) -> Path:
        return self.home / ".emacs.d" / "cosmos" / f"{adapter_id}.el"

    def write_init(self, text: str) -> Path:
        path = self.init_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


# ---------------------------------------------------------------------------
# Seam + catalog contract
# ---------------------------------------------------------------------------


class SeamContractTests(unittest.TestCase):
    def test_family_constants(self) -> None:
        self.assertEqual(family.FAMILY, "emacs")
        self.assertEqual(family.ADAPTERS, CATALOG_IDS)
        self.assertEqual(family.WORK_UNIT, "LC1.28")
        self.assertEqual(family.OBLIGATION_ID, "OBL-LAUNCH-LC1.28")

    def test_seam_functions_exist_with_required_names(self) -> None:
        for name in ("detect", "activate", "bind", "probe", "lifecycle", "health"):
            self.assertTrue(callable(getattr(family, name)), name)

    def test_lifecycle_event_set(self) -> None:
        self.assertEqual(set(family.LIFECYCLE_EVENTS),
                         {"restart", "upgrade", "rebind", "host_installed", "host_removed"})

    def test_members_exist_in_catalog_and_catalog_stays_57(self) -> None:
        catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        adapters = catalog["adapters"]
        self.assertEqual(len(adapters), 57, "catalogs/adapters.json count invariant")
        for adapter_id in CATALOG_IDS:
            entry = adapters[adapter_id]
            self.assertEqual(entry["target"], f".{adapter_id}.md", adapter_id)
            self.assertFalse(entry["deprecated"], adapter_id)

    def test_members_registered_in_central_adapter_file(self) -> None:
        from tools.cosmos_project_adapters import ADAPTERS as CENTRAL
        for adapter_id in CATALOG_IDS:
            self.assertIn(adapter_id, CENTRAL)
            self.assertEqual(CENTRAL[adapter_id].target, f".{adapter_id}.md", adapter_id)

    def test_unknown_member_raises_everywhere(self) -> None:
        with self.assertRaises(KeyError):
            family.detect("not-an-emacs-adapter", ".")
        with self.assertRaises(KeyError):
            family.activate("not-an-emacs-adapter", ".")
        with self.assertRaises(KeyError):
            family.probe("not-an-emacs-adapter", ".")
        with self.assertRaises(KeyError):
            family.bind("not-an-emacs-adapter", ".")
        with self.assertRaises(KeyError):
            family.health("not-an-emacs-adapter", ".")
        with self.assertRaises(KeyError):
            family.lifecycle("not-an-emacs-adapter", ".", "restart")

    def test_unknown_lifecycle_event_raises(self) -> None:
        with self.assertRaises(ValueError):
            family.lifecycle("gptel", ".", "self-certify")


# ---------------------------------------------------------------------------
# DETECT
# ---------------------------------------------------------------------------


class DetectTests(FixtureCase):
    def test_absent_on_empty_home_is_deterministic(self) -> None:
        first = family.detect("gptel", self.root)
        second = family.detect("gptel", self.root)
        self.assertEqual(first, second, "detection must be deterministic")
        self.assertEqual(first["status"], "absent")
        self.assertEqual(first["method"], "surfaces-scanned")
        self.assertGreaterEqual(first["evidence"]["surfaces_scanned"], 6)
        self.assertIsNone(first["evidence"]["emacs"])  # PATH emptied

    def test_installed_via_elpa_package_dir(self) -> None:
        self.install_package("gptel", "0.20.1")
        result = family.detect("gptel", self.root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "elpa-package-dir")
        self.assertTrue(result["evidence"]["package_dirs"])

    def test_installed_via_straight_repo(self) -> None:
        (self.home / ".emacs.d" / "straight" / "repos" / "chatgpt-shell").mkdir(parents=True)
        result = family.detect("chatgpt-shell", self.root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "straight-repo")

    def test_installed_via_init_declaration_and_comment_ignored(self) -> None:
        self.write_init(
            ";; (use-package ellama)  <- commented out, not installed\n"
            "(use-package gptel :config (gptel-mode 1))\n"
        )
        self.assertEqual(family.detect("gptel", self.root)["status"], "installed")
        self.assertEqual(family.detect("ellama", self.root)["status"], "absent",
                         "comment-only declarations must not count")

    def test_installed_via_classic_dot_emacs(self) -> None:
        (self.home / ".emacs").write_text("(require 'org-ai)\n", encoding="utf-8")
        result = family.detect("org-ai", self.root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "init-declaration")

    def test_copilot_el_maps_to_copilot_package_name(self) -> None:
        self.install_package("copilot-el", "1.0.0")
        self.assertEqual(family.detect("copilot-el", self.root)["status"], "installed")
        # a package merely *named* copilot-el must not satisfy the mapping
        shutil.rmtree(self.home / ".emacs.d" / "elpa")
        (self.home / ".emacs.d" / "elpa" / "copilot-el-2.0.0").mkdir(parents=True)
        self.assertEqual(family.detect("copilot-el", self.root)["status"], "absent")

    def test_unknown_when_surface_has_unexpected_shape(self) -> None:
        (self.home / ".emacs").mkdir()  # directory where an init file belongs
        result = family.detect("gptel", self.root)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["method"], "incomplete-surface-scan")

    def test_unknown_never_becomes_supported_even_with_positive_elsewhere(self) -> None:
        # a positive beats an unreadable surface only by becoming installed;
        # with no positive, unreadable keeps the verdict at unknown
        (self.home / ".emacs").mkdir()
        result = family.detect("aidermacs", self.root)
        self.assertEqual(result["status"], "unknown")

    def test_detection_is_read_only_on_the_fixture(self) -> None:
        self.install_package("ellama", "0.6.1")
        self.write_init("(require 'ellama)\n")
        before = _snapshot_tree(self.home)
        family.detect("ellama", self.root)
        family.detect("gptel", self.root)
        self.assertEqual(_snapshot_tree(self.home), before)

    def test_every_member_detects_absent_on_empty_home(self) -> None:
        for adapter_id in family.ADAPTERS:
            result = family.detect(adapter_id, self.root)
            self.assertEqual(result["status"], "absent", adapter_id)
            self.assertIn("method", result)
            self.assertIsInstance(result["evidence"], dict)


# ---------------------------------------------------------------------------
# INSTALL / REPAIR
# ---------------------------------------------------------------------------


class ActivateTests(FixtureCase):
    def test_absent_activation_is_pure_noop(self) -> None:
        before = _snapshot_tree(self.home)
        for adapter_id in family.ADAPTERS:
            result = family.activate(adapter_id, self.root)
            self.assertEqual(result["action"], "noop", adapter_id)
            self.assertTrue(result["safe"], adapter_id)
            self.assertEqual(result["native_paths"], [], adapter_id)
            self.assertFalse(result["detail"]["detected"], adapter_id)
        self.assertEqual(_snapshot_tree(self.home), before,
                         "absent members must not create config files")

    def test_unknown_activation_is_pure_noop(self) -> None:
        (self.home / ".emacs").mkdir()  # forces unknown
        before = _snapshot_tree(self.home)
        result = family.activate("gptel", self.root)
        self.assertEqual(result["action"], "noop")
        self.assertEqual(result["detail"]["status"], "unknown")
        self.assertEqual(_snapshot_tree(self.home), before)

    def test_first_activation_installs_block_and_elisp(self) -> None:
        self.install_package("gptel")
        result = family.activate("gptel", self.root)
        self.assertEqual(result["action"], "installed")
        self.assertTrue(result["safe"])
        init_text = self.init_file().read_text(encoding="utf-8")
        self.assertIn(";;; COSMOS-EMACS-START gptel (LC1.28)", init_text)
        self.assertIn(";;; COSMOS-EMACS-END gptel", init_text)
        elisp = self.elisp_file("gptel")
        self.assertIn(str(elisp.as_posix()), init_text.replace("\\", "/"))
        self.assertTrue(elisp.is_file())
        elisp_text = elisp.read_text(encoding="utf-8")
        self.assertIn('cosmos-emacs-work-unit "LC1.28"', elisp_text)
        self.assertIn("cosmos-emacs-probe", elisp_text)
        self.assertIn("(provide 'cosmos-emacs-gptel)", elisp_text)
        self.assertEqual(len(result["native_paths"]), 2)
        # native memory file delegated to the central adapter: a fixture
        # without a Cosmos world manifest must fail loudly, not silently
        memory = result["detail"]["native_memory"]
        self.assertFalse(memory["attached"])
        self.assertIn("FileNotFoundError", memory["error"])

    def test_activation_is_idempotent(self) -> None:
        self.install_package("aidermacs")
        family.activate("aidermacs", self.root)
        before = _snapshot_tree(self.home)
        again = family.activate("aidermacs", self.root)
        self.assertEqual(again["action"], "noop")
        self.assertEqual(again["native_paths"], [])
        self.assertEqual(_snapshot_tree(self.home), before)

    def test_activation_repairs_missing_elisp(self) -> None:
        self.install_package("org-ai")
        family.activate("org-ai", self.root)
        self.elisp_file("org-ai").unlink()
        broken = family.health("org-ai", self.root)
        self.assertTrue(broken["regression"], "dangling activation must be flagged")
        result = family.activate("org-ai", self.root)
        self.assertEqual(result["action"], "repaired")
        self.assertTrue(self.elisp_file("org-ai").is_file())
        healed = family.health("org-ai", self.root)
        self.assertFalse(healed["regression"], healed["detail"])

    def test_activation_preserves_user_content_exactly(self) -> None:
        self.install_package("ellama")
        user_text = "(setq user-name 'keep-me)\n"
        self.write_init(user_text)
        family.activate("ellama", self.root)
        # user appends their own line after our block
        path = self.init_file()
        path.write_text(path.read_text(encoding="utf-8") + "(my-own-tail)\n", encoding="utf-8")
        again = family.activate("ellama", self.root)
        self.assertEqual(again["action"], "noop")
        final = path.read_text(encoding="utf-8")
        self.assertTrue(final.startswith(user_text))
        self.assertTrue(final.endswith("(my-own-tail)\n"))
        self.assertEqual(final.count(";;; COSMOS-EMACS-START ellama"), 1)

    def test_activation_refuses_corrupt_markers_without_destruction(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        path = self.init_file()
        corrupted = path.read_text(encoding="utf-8").replace(";;; COSMOS-EMACS-END gptel\n", "")
        path.write_text(corrupted, encoding="utf-8")
        before = _snapshot_tree(self.home)
        result = family.activate("gptel", self.root)
        self.assertEqual(result["action"], "noop")
        self.assertFalse(result["safe"])
        self.assertIn("corrupt", result["detail"]["reason"])
        self.assertEqual(_snapshot_tree(self.home), before,
                         "marker corruption must never trigger a destructive rewrite")
        health = family.health("gptel", self.root)
        self.assertTrue(health["regression"])
        self.assertTrue(any("marker-corruption" in finding for finding in health["findings"]))


# ---------------------------------------------------------------------------
# LIVE PROBE (hermetic: no emacs executable can be found)
# ---------------------------------------------------------------------------


class ProbeTests(FixtureCase):
    def test_undetected_member_reports_consumed_none(self) -> None:
        for adapter_id in family.ADAPTERS:
            result = family.probe(adapter_id, self.root)
            self.assertIsNone(result["consumed"], adapter_id)
            self.assertEqual(result["surface"], "emacs-batch", adapter_id)
            self.assertIn("not detected", result["evidence"]["reason"], adapter_id)

    def test_detected_but_never_activated_reports_consumed_false(self) -> None:
        self.install_package("gptel")
        result = family.probe("gptel", self.root)
        self.assertIs(result["consumed"], False)
        self.assertIn("activation block missing", result["evidence"]["reason"])

    def test_activated_without_emacs_executable_reports_consumed_none(self) -> None:
        self.install_package("chatgpt-shell")
        family.activate("chatgpt-shell", self.root)
        result = family.probe("chatgpt-shell", self.root)
        self.assertIsNone(result["consumed"],
                          "no host executable means we honestly do not know")
        self.assertIn("emacs executable not found", result["evidence"]["reason"])
        self.assertTrue(result["evidence"]["init_block_present"])
        self.assertTrue(result["evidence"]["elisp_present"])

    def test_activated_with_missing_elisp_reports_consumed_false(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        self.elisp_file("gptel").unlink()
        result = family.probe("gptel", self.root)
        self.assertIs(result["consumed"], False)
        self.assertIn("elisp file missing", result["evidence"]["reason"])

    def test_consumed_gate_verifies_the_marker_not_just_the_exit_code(self) -> None:
        """Gate-logic test with *simulated* child output (clearly not live
        evidence): ``consumed=True`` requires the exact Cosmos binding marker
        AND exit code 0; a clean exit without the marker is not consumption.
        The real host batch probe runs in LiveBatchProbeTests where an
        ``emacs`` executable exists."""
        self.install_package("gptel")
        family.activate("gptel", self.root)

        marker = ("COSMOS-EMACS-BINDING|adapter=gptel|world=none|repo=none"
                  "|head=deadbeef|wave=none|work-unit=LC1.28\n")

        def echoing_run(cmd, timeout):
            return {"cmd": cmd, "returncode": 0, "stdout": marker, "stderr": "", "timeout": False}

        def silent_run(cmd, timeout):
            return {"cmd": cmd, "returncode": 0, "stdout": "unrelated output\n", "stderr": "", "timeout": False}

        def failing_run(cmd, timeout):
            return {"cmd": cmd, "returncode": 3, "stdout": marker, "stderr": "boom", "timeout": False}

        # PATH is empty in this fixture; pretend a host executable exists so
        # the gate (not the availability check) decides the outcome.
        def _probe_with(run_side_effect):
            with mock.patch.object(family.shutil, "which", return_value="emacs"), \
                    mock.patch.object(family, "_run", side_effect=run_side_effect):
                return family.probe("gptel", self.root)

        echoed = _probe_with(echoing_run)
        silent = _probe_with(silent_run)
        failing = _probe_with(failing_run)

        self.assertIs(echoed["consumed"], True)
        self.assertTrue(echoed["evidence"]["marker_found"])
        self.assertIs(silent["consumed"], False)
        self.assertFalse(silent["evidence"]["marker_found"])
        self.assertIs(failing["consumed"], False)


@unittest.skipUnless(shutil.which("emacs"), "no emacs executable on this host (honest skip)")
class LiveBatchProbeTests(FixtureCase):
    """The real host-consumption probe: only runs where emacs exists."""

    clear_path = False  # let probe() find the real emacs

    def test_real_batch_probe_echoes_binding_marker(self) -> None:
        self.install_package("gptel")
        activated = family.activate("gptel", self.root)
        self.assertEqual(activated["action"], "installed")
        result = family.probe("gptel", self.root)
        self.assertIs(result["consumed"], True, result["evidence"])
        self.assertTrue(result["evidence"]["marker_found"])
        self.assertTrue(result["evidence"]["work_unit_echoed"])
        self.assertIn("COSMOS-EMACS-BINDING|adapter=gptel|", result["evidence"]["stdout_tail"])

    def test_every_member_real_host_consumption(self) -> None:
        """Dim-6 closure for all six members: a REAL emacs host must load
        each member's activation file and echo that member's Cosmos binding
        marker — this is the actual-host consumption proof, not a render
        probe.  Skipped only when no emacs executable exists at all
        (host-absent is honest, never a weakening of the assertion)."""
        for adapter_id in family.ADAPTERS:
            with self.subTest(adapter=adapter_id):
                self.install_package(adapter_id)
                activated = family.activate(adapter_id, self.root)
                self.assertEqual(activated["action"], "installed", adapter_id)
                result = family.probe(adapter_id, self.root)
                evidence = result["evidence"]
                self.assertIs(result["consumed"], True,
                              f"{adapter_id}: real host did not consume: {evidence}")
                self.assertEqual(evidence["returncode"], 0, adapter_id)
                self.assertFalse(evidence["timeout"], adapter_id)
                self.assertTrue(evidence["marker_found"], adapter_id)
                self.assertTrue(evidence["work_unit_echoed"], adapter_id)
                self.assertTrue(evidence["block_loads_elisp"], adapter_id)
                self.assertIn(f"COSMOS-EMACS-BINDING|adapter={adapter_id}|",
                              evidence["stdout_tail"], adapter_id)
                self.assertIn(f"work-unit={family.WORK_UNIT}",
                              evidence["stdout_tail"], adapter_id)

    def test_probe_fails_loudly_when_block_does_not_load_elisp(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        # point the managed block at a nonexistent file (drifted activation)
        path = self.init_file()
        text = path.read_text(encoding="utf-8").replace(
            family._block("gptel", self.elisp_file("gptel")),
            ";;; COSMOS-EMACS-START gptel (LC1.28)\n"
            "(load \"/nonexistent/cosmos-gptel.el\" nil t)\n"
            ";;; COSMOS-EMACS-END gptel\n",
        )
        path.write_text(text, encoding="utf-8")
        result = family.probe("gptel", self.root)
        self.assertIs(result["consumed"], False)
        self.assertFalse(result["evidence"]["block_loads_elisp"])


# ---------------------------------------------------------------------------
# BIND
# ---------------------------------------------------------------------------


class BindTests(FixtureCase):
    clear_path = False  # git-backed facts need a real PATH

    def test_binding_shape_on_worldless_fixture(self) -> None:
        result = family.bind("gptel", self.root)
        self.assertFalse(result["bound"], "no Cosmos manifest here")
        binding = result["binding"]
        for key in ("world", "repo", "HEAD", "plan", "wave", "work-unit",
                    "obligations", "decisions", "health", "freshness"):
            self.assertIn(key, binding)
        self.assertEqual(binding["adapter_id"], "gptel")
        self.assertEqual(binding["family"], "emacs")
        self.assertEqual(binding["work-unit"]["id"], "LC1.28")
        self.assertFalse(binding["world"]["bound"])
        self.assertIsNone(binding["HEAD"]["sha"])
        # plan facts come from the checkout that ships this module
        self.assertTrue(binding["plan"]["exists"])
        self.assertTrue(binding["plan"]["declares_work_unit"])
        self.assertFalse(binding["obligations"]["available"])
        self.assertFalse(binding["decisions"]["directive"]["present"])
        self.assertFalse(binding["freshness"]["activated"])
        self.assertIn("regression", binding["health"])

    def test_binding_on_this_checkout_is_read_only(self) -> None:
        ledger = REPO_ROOT / "governance" / "obligations" / "ledger.jsonl"
        before_meta = (ledger.stat().st_size, ledger.stat().st_mtime_ns)
        before_git = _git(REPO_ROOT, "status", "--porcelain=v1", "--untracked-files=all").stdout

        result = family.bind("ellama", REPO_ROOT)
        binding = result["binding"]

        after_meta = (ledger.stat().st_size, ledger.stat().st_mtime_ns)
        after_git = _git(REPO_ROOT, "status", "--porcelain=v1", "--untracked-files=all").stdout
        self.assertEqual(before_meta, after_meta, "bind must never touch the obligation ledger")
        self.assertEqual(before_git, after_git, "bind must not modify the working tree")

        expected_head = _git(REPO_ROOT, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(binding["HEAD"]["sha"], expected_head)
        expected_wave = _current_wave()
        self.assertEqual(binding["wave"]["active"], expected_wave)
        self.assertTrue(binding["plan"]["declares_work_unit"])
        self.assertTrue(binding["obligations"]["available"])
        self.assertTrue(binding["obligations"]["ledger_present"])
        self.assertTrue(binding["decisions"]["directive"]["present"])
        self.assertIsInstance(binding["decisions"]["count"], int)
        self.assertIn("regression", binding["health"])


def _current_wave() -> str | None:
    from tools.cosmos_obligations import active_wave
    try:
        return active_wave(REPO_ROOT)
    except Exception:  # noqa: BLE001 - mirror the module's own degradation
        return None


# ---------------------------------------------------------------------------
# LIFECYCLE
# ---------------------------------------------------------------------------


class LifecycleTests(FixtureCase):
    def test_host_installed_activates_detected_member(self) -> None:
        self.install_package("gptel")
        result = family.lifecycle("gptel", self.root, "host_installed")
        self.assertEqual(result["event"], "host_installed")
        self.assertEqual(result["detected"]["status"], "installed")
        self.assertEqual(result["activation"]["action"], "installed")
        self.assertTrue(self.init_file().is_file())

    def test_host_installed_without_member_is_noop(self) -> None:
        before = _snapshot_tree(self.home)
        result = family.lifecycle("ellama", self.root, "host_installed")
        self.assertEqual(result["activation"]["action"], "noop")
        self.assertEqual(_snapshot_tree(self.home), before)

    def test_host_removed_uninstalls_only_managed_content(self) -> None:
        self.install_package("org-ai")
        user_text = "(setq keep 'me)\n"
        self.write_init(user_text)
        family.activate("org-ai", self.root)
        shutil.rmtree(self.home / ".emacs.d" / "elpa")  # the host/package is gone

        result = family.lifecycle("org-ai", self.root, "host_removed")
        self.assertEqual(result["action"], "uninstalled")
        self.assertTrue(result["safe"])
        final = self.init_file().read_text(encoding="utf-8")
        self.assertEqual(final, user_text, "only our block may be removed")
        self.assertFalse(self.elisp_file("org-ai").exists())
        self.assertFalse(family.health("org-ai", self.root)["regression"])

    def test_host_removed_refuses_while_still_detected(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        result = family.lifecycle("gptel", self.root, "host_removed")
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertIn("still detected", result["detail"]["reason"])
        self.assertTrue(self.init_file().is_file())

    def test_host_removed_refuses_on_unknown(self) -> None:
        (self.home / ".emacs").mkdir()  # unknown
        result = family.lifecycle("gptel", self.root, "host_removed")
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertEqual(result["detected"]["status"], "unknown")

    def test_restart_reprobes_liveness(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        result = family.lifecycle("gptel", self.root, "restart")
        self.assertEqual(result["event"], "restart")
        self.assertIn(result["consumed"], (True, None))
        self.assertEqual(result["probed"]["surface"], "emacs-batch")

    def test_upgrade_repairs_drifted_activation(self) -> None:
        self.install_package("copilot-el")
        family.activate("copilot-el", self.root)
        self.elisp_file("copilot-el").unlink()
        result = family.lifecycle("copilot-el", self.root, "upgrade")
        self.assertEqual(result["detected"]["status"], "installed")
        self.assertEqual(result["activation"]["action"], "repaired")
        self.assertTrue(self.elisp_file("copilot-el").is_file())

    def test_upgrade_on_absent_member_does_not_write(self) -> None:
        before = _snapshot_tree(self.home)
        result = family.lifecycle("aidermacs", self.root, "upgrade")
        self.assertEqual(result["detected"]["status"], "absent")
        self.assertEqual(result["activation"]["action"], "noop")
        self.assertEqual(_snapshot_tree(self.home), before)

    def test_rebind_returns_fresh_binding(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        result = family.lifecycle("gptel", self.root, "rebind")
        self.assertTrue(result["refreshed"])
        self.assertIn("binding", result)
        self.assertEqual(result["binding"]["binding"]["work-unit"]["id"], "LC1.28")


# ---------------------------------------------------------------------------
# HEALTH (permanent regression probe)
# ---------------------------------------------------------------------------


class HealthTests(FixtureCase):
    def test_absent_member_without_activation_is_healthy(self) -> None:
        for adapter_id in family.ADAPTERS:
            health = family.health(adapter_id, self.root)
            self.assertFalse(health["regression"], health["detail"])
            self.assertIn("no regression", health["detail"])
            self.assertIn("catalog=6/6", health["detail"])
            self.assertIn("total=57", health["detail"])

    def test_clean_activated_member_is_healthy(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        health = family.health("gptel", self.root)
        self.assertFalse(health["regression"], health["detail"])
        self.assertEqual(health["findings"], [])

    def test_detected_but_dormant_member_is_a_regression(self) -> None:
        self.install_package("ellama")
        health = family.health("ellama", self.root)
        self.assertTrue(health["regression"])
        self.assertTrue(any("detected-but-not-activated" in f for f in health["findings"]))

    def test_dangling_block_without_elisp_is_a_regression(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        self.elisp_file("gptel").unlink()
        health = family.health("gptel", self.root)
        self.assertTrue(health["regression"])
        self.assertTrue(any("dangling-activation" in f for f in health["findings"]))

    def test_activation_for_undetected_member_is_a_regression(self) -> None:
        self.install_package("aidermacs")
        family.activate("aidermacs", self.root)
        shutil.rmtree(self.home / ".emacs.d" / "elpa")
        health = family.health("aidermacs", self.root)
        self.assertTrue(health["regression"])
        self.assertTrue(any("activation-present-for-undetected-member" in f
                            for f in health["findings"]))

    def test_activation_on_unknown_host_is_a_note_not_a_claim(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        # the package surface disappears AND another surface becomes
        # unreadable -> honest unknown with a lingering activation
        shutil.rmtree(self.home / ".emacs.d" / "elpa")
        (self.home / ".emacs").mkdir()
        self.assertEqual(family.detect("gptel", self.root)["status"], "unknown")
        health = family.health("gptel", self.root)
        self.assertFalse(health["regression"],
                         "unknown must never be asserted as absent (nor as healthy-live)")
        self.assertIn("unknown", health["detail"])
        self.assertIn("activation-present-on-unknown-host", health["detail"])

    def test_missing_elisp_after_detection_reports_dangling(self) -> None:
        self.install_package("org-ai")
        family.activate("org-ai", self.root)
        self.elisp_file("org-ai").unlink()
        health = family.health("org-ai", self.root)
        self.assertTrue(health["regression"])
        self.assertTrue(health["findings"])


# ---------------------------------------------------------------------------
# CONTINUOUS RECHECK across a real HEAD change (git-backed fixture)
# ---------------------------------------------------------------------------


class FreshnessLifecycleTests(FixtureCase):
    clear_path = False  # git-backed HEAD facts need a real PATH

    def setUp(self) -> None:
        super().setUp()
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.name", "LC1.28 Test")
        _git(self.root, "config", "user.email", "lc128@example.invalid")
        (self.root / "file.txt").write_text("one\n", encoding="utf-8")
        _git(self.root, "add", "file.txt")
        _git(self.root, "commit", "-q", "-m", "first")

    def _second_commit(self) -> None:
        (self.root / "file.txt").write_text("two\n", encoding="utf-8")
        _git(self.root, "add", "file.txt")
        _git(self.root, "commit", "-q", "-m", "second")

    def test_stale_binding_is_flagged_then_rebind_heals_it(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)  # records HEAD #1 in the host config
        first_head = _git(self.root, "rev-parse", "HEAD").stdout.strip()

        healthy = family.health("gptel", self.root)
        self.assertFalse(healthy["regression"], healthy["detail"])

        self._second_commit()  # HEAD moves; the host config binding is now stale
        stale = family.health("gptel", self.root)
        self.assertTrue(stale["regression"])
        self.assertTrue(any("stale-binding-snapshot" in f for f in stale["findings"]))

        rebound = family.lifecycle("gptel", self.root, "rebind")
        self.assertTrue(rebound["refreshed"])
        healed = family.health("gptel", self.root)
        self.assertFalse(healed["regression"], healed["detail"])

        elisp_text = self.elisp_file("gptel").read_text(encoding="utf-8")
        self.assertNotIn(first_head, elisp_text)

    def test_bind_freshness_reports_binding_stale(self) -> None:
        self.install_package("gptel")
        family.activate("gptel", self.root)
        fresh = family.bind("gptel", self.root)["binding"]["freshness"]
        self.assertTrue(fresh["activated"])
        self.assertFalse(fresh["binding_stale"])

        self._second_commit()
        stale = family.bind("gptel", self.root)["binding"]["freshness"]
        self.assertTrue(stale["binding_stale"])

        family.lifecycle("gptel", self.root, "rebind")
        healed = family.bind("gptel", self.root)["binding"]["freshness"]
        self.assertFalse(healed["binding_stale"])


# ---------------------------------------------------------------------------
# Real machine: detection only, read only, fully deterministic
# ---------------------------------------------------------------------------


class RealMachineDetectTests(unittest.TestCase):
    """No HOME redirection: this is the actual host, read-only."""

    def test_detection_is_deterministic_and_reports_honest_status(self) -> None:
        for adapter_id in family.ADAPTERS:
            first = family.detect(adapter_id, REPO_ROOT)
            second = family.detect(adapter_id, REPO_ROOT)
            self.assertEqual(first, second, f"{adapter_id}: detection must be deterministic")
            self.assertIn(first["status"], ("installed", "absent", "unknown"), adapter_id)
            self.assertTrue(first["method"], adapter_id)
            self.assertIsInstance(first["evidence"], dict)

    def test_probe_of_undetected_member_is_honestly_none(self) -> None:
        for adapter_id in family.ADAPTERS:
            status = family.detect(adapter_id, REPO_ROOT)["status"]
            result = family.probe(adapter_id, REPO_ROOT)
            self.assertEqual(result["surface"], "emacs-batch", adapter_id)
            if status != "installed":
                self.assertIsNone(result["consumed"],
                                  f"{adapter_id}: undetected members must probe as None")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
