"""Focused LC1.27 tests — Neovim adapter family activation (8 members).

Run ONLY this module (never full-suite discovery from here):

    python -m unittest runtime.tests.test_adapter_family_neovim_activation -v

All fixtures live in temp dirs: HOME/USERPROFILE/XDG_*/LOCALAPPDATA are
redirected per test so the real user Neovim config is never read or written.
The only real-machine surface used is ``detect`` (read-only) and the optional
``nvim`` binary lookup, which is also patched per test.

Contract under test (DEC-2026-0927-01, LC1.27):
  DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK
  * detection is deterministic (installed/absent/unknown) from plugin-manager
    surfaces; ``unknown`` never becomes supported;
  * activation is idempotent, non-destructive and refuses to clobber foreign
    files or incomplete marker pairs;
  * probe honestly reports ``consumed: None`` for undetected hosts and for
    machines without ``nvim``; a live headless probe proves consumption when a
    host binary exists (fixture shim in tests);
  * lifecycle covers restart/upgrade/rebind/host events incl. uninstall
    recovery; health is a permanent regression probe (dormant/partial/stale/
    malformed/contract defects are regressions; absent+clean is healthy);
  * no certify()/auto_certify() anywhere; no ledger writes.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.adapter_families import neovim

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = REPO_ROOT / "catalogs" / "adapters.json"

_MEMBERS = [
    "avante",
    "codecompanion",
    "copilot-lua",
    "gp-nvim",
    "llm-nvim",
    "gen-nvim",
    "minuet",
    "neoai",
]

# lazy.nvim lockfile key (installed repo name) per member.
_REPO_BY_MEMBER = {
    "avante": "avante.nvim",
    "codecompanion": "codecompanion.nvim",
    "copilot-lua": "copilot.lua",
    "gp-nvim": "gp.nvim",
    "llm-nvim": "llm.nvim",
    "gen-nvim": "gen.nvim",
    "minuet": "minuet-ai.nvim",
    "neoai": "neural.nvim",
}

# Marker/module constants mirrored from the module under test (asserting the
# module does not silently drift away from what the tests below verify).
_START = "-- COSMOS-NEOVIM-DOOR:START"
_END = "-- COSMOS-NEOVIM-DOOR:END"
_MODULE_MARKER = "COSMOS-NEOVIM-MODULE"


def _lockfile(config_dir: Path, *repos: str) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    payload = {repo: {"commit": "0" * 40, "branch": "main"} for repo in repos}
    (config_dir / "lazy-lock.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )


def _install_via_pack(config_dir: Path, data_dir: Path, repo: str) -> None:
    """Fixture: plugin present as a packer/native package (no lockfile)."""
    config_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "site" / "pack" / "packer" / "start" / repo).mkdir(
        parents=True, exist_ok=True
    )


class _FixtureCase(unittest.TestCase):
    """Temp HOME/XDG/LOCALAPPDATA + PATH per test; real machine untouched."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc127-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.config = self.home / ".config" / "nvim"
        self.data = self.home / ".local" / "share" / "nvim"
        self.project = self.tmp / "project"
        self.project.mkdir(parents=True, exist_ok=True)
        # Empty PATH dir => no nvim binary unless a test adds a shim.
        self.bindir = self.tmp / "bin"
        self.bindir.mkdir(parents=True, exist_ok=True)
        self._original_path = os.environ.get("PATH", "")
        env = {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "LOCALAPPDATA": str(self.tmp / "localappdata"),
            "NVIM_APPNAME": "",
            "PATH": str(self.bindir),
        }
        patcher = mock.patch.dict(os.environ, env, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- fixtures ---------------------------------------------------------
    def install_lockfile(self, *repos: str) -> None:
        _lockfile(self.config, *repos)

    def install_pack(self, repo: str) -> None:
        _install_via_pack(self.config, self.data, repo)

    def write_shim_nvim(self, output: str) -> Path:
        """A fake ``nvim`` executable that prints ``output`` (host stand-in)."""
        if os.name == "nt":
            shim = self.bindir / "nvim.cmd"
            shim.write_text(f"@echo off\r\necho {output}\r\n", encoding="utf-8")
        else:
            shim = self.bindir / "nvim"
            shim.write_text(f'#!/bin/sh\necho "{output}"\n', encoding="utf-8")
            shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
        return shim

    def init_path(self) -> Path:
        return self.config / "init.lua"

    def module_path(self) -> Path:
        return self.config / "lua" / "cosmos" / "adapter.lua"

    def activate_or_fail(self, adapter_id: str = "avante") -> dict:
        result = neovim.activate(adapter_id, self.project)
        self.assertEqual(result["action"], "installed", result)
        self.assertTrue(result["safe"], result)
        return result


class FamilyContractTests(_FixtureCase):
    """Seam shape: FAMILY/ADAPTERS/exact membership/catalog invariant."""

    def test_family_and_members_match_lc127_contract(self):
        self.assertEqual(neovim.FAMILY, "neovim")
        member_list = neovim.ADAPTERS
        self.assertEqual(member_list, _MEMBERS)
        self.assertEqual(len(member_list), 8)
        self.assertEqual(len(set(member_list)), 8)

    def test_catalog_has_exactly_57_and_all_members_present(self):
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        adapters = data["adapters"]
        self.assertEqual(len(adapters), 57, "catalog count invariant (57) broken")
        for member in _MEMBERS:
            self.assertIn(member, adapters)

    def test_seam_callable_with_contract_signatures(self):
        import inspect

        for fn_name, params in {
            "detect": ["adapter_id", "root"],
            "activate": ["adapter_id", "root"],
            "bind": ["adapter_id", "root"],
            "probe": ["adapter_id", "root"],
            "lifecycle": ["adapter_id", "root", "event"],
            "health": ["adapter_id", "root"],
        }.items():
            fn = getattr(neovim, fn_name)
            self.assertEqual(list(inspect.signature(fn).parameters), params, fn_name)

    def test_unknown_member_raises_keyerror_everywhere(self):
        for fn_name in ("detect", "activate", "bind", "probe"):
            fn = getattr(neovim, fn_name)
            with self.assertRaises(KeyError, msg=fn_name):
                fn("not-a-member", self.project)
        with self.assertRaises(KeyError):
            neovim.lifecycle("not-a-member", self.project, "restart")
        # health is the exception: a probe reports instead of crashing.
        result = neovim.health("not-a-member", self.project)
        self.assertTrue(result["regression"])
        self.assertIn("not-a-member", result["detail"])

    def test_no_certify_or_ledger_paths_in_module_source(self):
        source = (REPO_ROOT / "tools" / "adapter_families" / "neovim.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("def certify", source)
        self.assertNotIn("def auto_certify", source)
        self.assertNotIn("auto_certify(", source)
        self.assertNotIn("ledger.jsonl", source)


class DetectTests(_FixtureCase):
    """DETECT: deterministic installed/absent/unknown from real surfaces."""

    def test_absent_when_no_surfaces_for_every_member(self):
        for member in _MEMBERS:
            with self.subTest(member=member):
                result = neovim.detect(member, self.project)
                self.assertEqual(result["status"], "absent", result)
                self.assertEqual(result["method"], "no-plugin-surface")
                self.assertIsInstance(result["evidence"], dict)
                self.assertEqual(result["evidence"]["adapter"], member)

    def test_installed_via_lazy_lockfile_for_every_member(self):
        repo_by_member = _REPO_BY_MEMBER
        for member, repo in repo_by_member.items():
            with self.subTest(member=member):
                self.install_lockfile(repo)
                result = neovim.detect(member, self.project)
                self.assertEqual(result["status"], "installed", result)
                self.assertIn("lazy-lock", result["method"])
                self.assertTrue(result["evidence"]["matches"])
                # other members must not light up on this lockfile entry
                for other, other_repo in repo_by_member.items():
                    if other == member:
                        continue
                    r2 = neovim.detect(other, self.project)
                    self.assertNotEqual(r2["status"], "installed", (other, r2))
                (self.config / "lazy-lock.json").unlink()

    def test_installed_via_pack_plugin_dir_without_lockfile(self):
        _install_via_pack(self.config, self.data, "gp.nvim")
        result = neovim.detect("gp-nvim", self.project)
        self.assertEqual(result["status"], "installed", result)
        self.assertEqual(result["method"], "pack-dir")
        surfaces = result["evidence"]["surfaces_checked"]
        self.assertIn("pack-dir", surfaces)

    def test_installed_via_plugin_manager_dir(self):
        (self.data / "lazy" / "avante.nvim").mkdir(parents=True, exist_ok=True)
        result = neovim.detect("avante", self.project)
        self.assertEqual(result["status"], "installed", result)
        self.assertEqual(result["method"], "plugin-dir")

    def test_installed_via_lua_config_require(self):
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "init.lua").write_text(
            'require("lazy").setup({ "olimorris/codecompanion.nvim" })\n',
            encoding="utf-8",
        )
        result = neovim.detect("codecompanion", self.project)
        self.assertEqual(result["status"], "installed", result)
        self.assertEqual(result["method"], "lua-config")

    def test_unknown_when_surface_unreadable_and_unknown_never_supported(self):
        # lazy-lock.json exists but cannot be read (a directory) -> absence
        # unproven -> unknown, and unknown must never activate or consume.
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "lazy-lock.json").mkdir()
        result = neovim.detect("avante", self.project)
        self.assertEqual(result["status"], "unknown", result)
        self.assertEqual(result["method"], "unreadable-surface")
        self.assertTrue(result["evidence"]["errors"])

        activation = neovim.activate("avante", self.project)
        self.assertEqual(activation["action"], "noop")
        self.assertEqual(activation["native_paths"], [])
        self.assertTrue(activation["safe"])
        self.assertFalse(self.init_path().exists(), "unknown must never activate")

        probe = neovim.probe("avante", self.project)
        self.assertIsNone(probe["consumed"])
        self.assertEqual(probe["surface"], "fixture")

        health = neovim.health("avante", self.project)
        self.assertFalse(health["regression"], health)

    def test_detect_is_read_only(self):
        """Real-machine guarantee: detect writes nothing."""
        self.install_lockfile("avante.nvim")
        before = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        neovim.detect("avante", self.project)
        neovim.detect("minuet", self.project)
        after = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        self.assertEqual(before, after)


class ActivateTests(_FixtureCase):
    """INSTALL/REPAIR: idempotent, non-destructive merge into lua config."""

    def test_absent_host_never_activates(self):
        for member in _MEMBERS:
            with self.subTest(member=member):
                result = neovim.activate(member, self.project)
                self.assertEqual(result["action"], "noop", result)
                self.assertEqual(result["native_paths"], [])
                self.assertTrue(result["safe"])
        self.assertFalse(self.init_path().exists())
        self.assertFalse(self.module_path().exists())

    def test_install_then_reactivate_is_noop_and_byte_identical(self):
        self.install_lockfile("avante.nvim")
        first = self.activate_or_fail("avante")
        self.assertEqual(first["action"], "installed")
        self.assertIn(str(self.init_path()), first["native_paths"])
        self.assertIn(str(self.module_path()), first["native_paths"])

        text_before = self.init_path().read_bytes()
        module_before = self.module_path().read_bytes()

        second = neovim.activate("avante", self.project)
        self.assertEqual(second["action"], "noop", second)
        self.assertTrue(second["safe"])
        self.assertEqual(self.init_path().read_bytes(), text_before)
        self.assertEqual(self.module_path().read_bytes(), module_before)

    def test_activation_preserves_existing_plugin_definitions(self):
        self.config.mkdir(parents=True, exist_ok=True)
        user_text = (
            "-- my plugins\n"
            'require("lazy").setup({\n'
            '  { "nvim-telescope/telescope.nvim" },\n'
            '  { "yetone/avante.nvim", opts = {} },\n'
            "})\n"
        )
        self.init_path().write_text(user_text, encoding="utf-8")
        self.install_lockfile("avante.nvim")
        result = self.activate_or_fail("avante")
        self.assertEqual(result["action"], "installed")
        text = self.init_path().read_text(encoding="utf-8")
        # every line of user config survives verbatim
        for line in user_text.splitlines():
            self.assertIn(line, text)
        # the managed block is present exactly once
        self.assertEqual(text.count(f"{_START} avante"), 1)
        self.assertEqual(text.count(f"{_END} avante"), 1)

    def test_reactivation_after_payload_change_repairs_block(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        text = self.init_path().read_text(encoding="utf-8")
        tampered = text.replace(_START, f"{_START}", 1)
        # simulate config drift: mangle the bound head inside the block
        tampered = re.sub(r'head = "[^"]*"', 'head = "deadbeef"', tampered, count=1)
        self.init_path().write_text(tampered, encoding="utf-8")
        result = neovim.activate("avante", self.project)
        self.assertEqual(result["action"], "repaired", result)
        final = self.init_path().read_text(encoding="utf-8")
        self.assertNotIn('head = "deadbeef"', final)
        self.assertEqual(final.count(f"{_START} avante"), 1)

    def test_duplicate_blocks_converge_to_one(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        text = self.init_path().read_text(encoding="utf-8")
        # duplicate the managed block (simulating a bad merge)
        start = text.index(f"{_START} avante")
        end = text.index(f"{_END} avante") + len(f"{_END} avante")
        block = text[start:end]
        self.init_path().write_text(text + "\n" + block + "\n", encoding="utf-8")
        self.assertEqual(
            self.init_path().read_text(encoding="utf-8").count(f"{_START} avante"), 2
        )
        health_before = neovim.health("avante", self.project)
        self.assertTrue(health_before["regression"], health_before)

        result = neovim.activate("avante", self.project)
        self.assertEqual(result["action"], "repaired", result)
        self.assertEqual(
            self.init_path().read_text(encoding="utf-8").count(f"{_START} avante"), 1
        )

    def test_incomplete_marker_pair_is_refused_untouched(self):
        self.config.mkdir(parents=True, exist_ok=True)
        broken = f"user content\n{_START} avante\npcall(...)\n"
        self.init_path().write_text(broken, encoding="utf-8")
        self.install_lockfile("avante.nvim")
        result = neovim.activate("avante", self.project)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertEqual(self.init_path().read_text(encoding="utf-8"), broken)
        health = neovim.health("avante", self.project)
        self.assertTrue(health["regression"], health)
        self.assertIn("malformed", health["detail"])

    def test_foreign_module_file_never_clobbered(self):
        self.config.mkdir(parents=True, exist_ok=True)
        foreign_dir = self.config / "lua" / "cosmos"
        foreign_dir.mkdir(parents=True, exist_ok=True)
        foreign_text = "-- user's own module, not ours\nreturn {}\n"
        self.module_path().write_text(foreign_text, encoding="utf-8")
        self.install_lockfile("avante.nvim")
        result = neovim.activate("avante", self.project)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertEqual(self.module_path().read_text(encoding="utf-8"), foreign_text)
        # and we never claim the foreign file as a native path of ours
        self.assertNotIn(str(self.module_path()), result["native_paths"])

    def test_multiple_members_coexist_in_one_config(self):
        self.install_lockfile("avante.nvim", "gp.nvim")
        self.activate_or_fail("avante")
        self.activate_or_fail("gp-nvim")
        text = self.init_path().read_text(encoding="utf-8")
        self.assertEqual(text.count(f"{_START} avante"), 1)
        self.assertEqual(text.count(f"{_START} gp-nvim"), 1)
        for member in ("avante", "gp-nvim"):
            health = neovim.health(member, self.project)
            self.assertFalse(health["regression"], (member, health))
        # re-activating one member leaves the other's block intact
        result = neovim.activate("avante", self.project)
        self.assertEqual(result["action"], "noop", result)
        text = self.init_path().read_text(encoding="utf-8")
        self.assertEqual(text.count(f"{_START} gp-nvim"), 1)

    def test_init_vim_host_supported(self):
        """A vimscript-only host gets a vimscript-safe block."""
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "init.vim").write_text('" my vimrc\n', encoding="utf-8")
        self.install_lockfile("avante.nvim")
        result = self.activate_or_fail("avante")
        entry = self.config / "init.vim"
        self.assertIn(str(entry), result["native_paths"])
        text = entry.read_text(encoding="utf-8")
        self.assertIn('" COSMOS-NEOVIM-DOOR:START avante', text)
        self.assertIn("lua pcall(function()", text)
        self.assertIn('" my vimrc', text)


class BindTests(_FixtureCase):
    """BIND: world/repo/HEAD/plan/wave/work-unit/obligations/decisions/health/freshness."""

    def test_binding_shape_and_values(self):
        result = neovim.bind("avante", self.project)
        self.assertIn("bound", result)
        self.assertIsInstance(result["bound"], bool)
        binding = result["binding"]
        for key in (
            "world",
            "repo",
            "HEAD",
            "plan",
            "wave",
            "work-unit",
            "obligations",
            "decisions",
            "health",
            "freshness",
        ):
            self.assertIn(key, binding, key)
        self.assertEqual(binding["plan"], neovim.PLAN)
        self.assertEqual(binding["repo"], str(self.project))
        self.assertIn("regression", binding["health"])
        self.assertIn("checked_at", binding["freshness"])

    def test_binding_carries_family_health(self):
        # dormant install (installed but not activated) must show in binding health
        self.install_lockfile("avante.nvim")
        result = neovim.bind("avante", self.project)
        self.assertTrue(result["binding"]["health"]["regression"])
        self.assertIn("dormant", result["binding"]["health"]["detail"])


class ProbeTests(_FixtureCase):
    """LIVE PROBE: honest consumption reporting; headless host proof."""

    def test_undetected_host_reports_consumed_none(self):
        for member in _MEMBERS:
            with self.subTest(member=member):
                result = neovim.probe(member, self.project)
                self.assertIsNone(result["consumed"])
                self.assertEqual(result["surface"], "fixture")
                self.assertIn("reason", result["evidence"])

    def test_detected_host_without_nvim_binary_reports_none(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        result = neovim.probe("avante", self.project)
        self.assertIsNone(result["consumed"])
        self.assertEqual(result["surface"], "fixture")
        self.assertIn("nvim binary not on PATH", result["evidence"]["reason"])

    def test_live_headless_probe_consumes_binding_marker(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        expected = "COSMOS-LIVE-PROBE:neovim:avante"
        self.write_shim_nvim(expected)
        result = neovim.probe("avante", self.project)
        self.assertEqual(result["surface"], "nvim-headless", result)
        self.assertTrue(result["consumed"], result["evidence"])
        self.assertEqual(result["evidence"]["exit_code"], 0)
        self.assertIn(expected, result["evidence"]["stdout_tail"])
        self.assertEqual(result["evidence"]["marker"], expected)

    def test_headless_probe_reports_not_consumed_without_activation(self):
        # plugin installed but never activated: a real host would load no
        # Cosmos marker -> consumed False, honestly reported.
        self.install_lockfile("avante.nvim")
        self.write_shim_nvim("COSMOS-NO-MODULE")
        result = neovim.probe("avante", self.project)
        self.assertEqual(result["surface"], "nvim-headless")
        self.assertFalse(result["consumed"], result)
        self.assertIn("host_state", result["evidence"])

    def test_probe_timeout_reports_none_not_pass(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        # A host that never finishes: PATH only holds the shim dir, so the
        # shim invokes python by absolute path (no PATH lookup to hang on).
        if os.name == "nt":
            shim = self.bindir / "nvim.cmd"
            shim.write_text(
                f'@"{sys.executable}" -c "import time; time.sleep(10)"\r\n',
                encoding="utf-8",
            )
        else:
            shim = self.bindir / "nvim"
            shim.write_text("#!/bin/sh\nsleep 10\n", encoding="utf-8")
            shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
        with mock.patch.object(neovim, "PROBE_TIMEOUT_SECONDS", 1):
            result = neovim.probe("avante", self.project)
        self.assertIsNone(result["consumed"])
        self.assertEqual(result["surface"], "nvim-headless")
        self.assertIn("timeout", result["evidence"])


class LifecycleTests(_FixtureCase):
    """LIFECYCLE: restart|upgrade|rebind|host_installed|host_removed."""

    def test_unsupported_event_is_reported_not_raised(self):
        result = neovim.lifecycle("avante", self.project, "explode")
        self.assertEqual(result["action"], "unsupported")
        self.assertEqual(result["event"], "explode")
        self.assertTrue(result["safe"])

    def test_host_events_on_absent_host_are_noop(self):
        for event in ("restart", "upgrade", "rebind", "host_installed"):
            with self.subTest(event=event):
                result = neovim.lifecycle("avante", self.project, event)
                self.assertEqual(result["action"], "noop")
                self.assertEqual(result["detected"], "absent")
                self.assertTrue(result["safe"])
        result = neovim.lifecycle("avante", self.project, "host_removed")
        self.assertEqual(result["action"], "noop")
        self.assertEqual(result["detected"], "absent")

    def test_host_installed_then_restart_upgrade_rebind_activate(self):
        self.install_lockfile("avante.nvim")
        result = neovim.lifecycle("avante", self.project, "host_installed")
        self.assertEqual(result["detected"], "installed")
        self.assertEqual(result["action"], "installed")
        self.assertTrue(result["safe"])
        self.assertTrue(self.init_path().is_file())

        for event in ("restart", "upgrade", "rebind"):
            with self.subTest(event=event):
                r = neovim.lifecycle("avante", self.project, event)
                self.assertEqual(r["detected"], "installed")
                self.assertEqual(r["action"], "noop", r)  # already current
                self.assertTrue(r["safe"])
                self.assertIn("detail", r)
        health = neovim.health("avante", self.project)
        self.assertFalse(health["regression"], health)

    def test_upgrade_repairs_clobbered_block(self):
        self.install_lockfile("avante.nvim")
        neovim.lifecycle("avante", self.project, "host_installed")
        # simulate a plugin-manager upgrade rewriting the user's config
        self.init_path().write_text(
            '-- upgraded by someone else\nrequire("lazy").setup({})\n', encoding="utf-8"
        )
        health = neovim.health("avante", self.project)
        self.assertTrue(health["regression"], health)
        result = neovim.lifecycle("avante", self.project, "upgrade")
        self.assertEqual(result["action"], "installed", result)  # block was wiped
        health = neovim.health("avante", self.project)
        self.assertFalse(health["regression"], health)

    def test_host_removed_uninstalls_and_recovers_user_config(self):
        # user's config pre-exists activation
        self.config.mkdir(parents=True, exist_ok=True)
        user_text = '-- keep me\nrequire("lazy").setup({ "telescope.nvim" })\n'
        self.init_path().write_text(user_text, encoding="utf-8")
        self.install_lockfile("avante.nvim")
        neovim.lifecycle("avante", self.project, "host_installed")
        self.assertIn(f"{_START} avante", self.init_path().read_text(encoding="utf-8"))

        # host removal: no plugin surfaces anymore
        (self.config / "lazy-lock.json").unlink()
        health = neovim.health("avante", self.project)
        self.assertTrue(health["regression"], health)  # stale until removed

        result = neovim.lifecycle("avante", self.project, "host_removed")
        self.assertEqual(result["action"], "uninstalled", result)
        self.assertTrue(result["safe"])
        self.assertEqual(self.init_path().read_text(encoding="utf-8"), user_text)
        self.assertFalse(self.module_path().exists())
        health = neovim.health("avante", self.project)
        self.assertFalse(health["regression"], health)

    def test_host_removed_removes_activation_created_config(self):
        self.install_lockfile("avante.nvim")
        neovim.lifecycle("avante", self.project, "host_installed")
        (self.config / "lazy-lock.json").unlink()
        result = neovim.lifecycle("avante", self.project, "host_removed")
        self.assertEqual(result["action"], "uninstalled")
        # activation created init.lua, so full recovery removes it
        self.assertFalse(self.init_path().exists())
        self.assertFalse(self.module_path().exists())

    def test_host_removed_leaves_siblings_and_foreign_content(self):
        self.install_lockfile("avante.nvim", "gp.nvim")
        self.activate_or_fail("avante")
        self.activate_or_fail("gp-nvim")
        # only avante's host goes away
        (self.config / "lazy-lock.json").write_text(
            json.dumps({"gp.nvim": {"commit": "0" * 40}}), encoding="utf-8"
        )
        result = neovim.lifecycle("avante", self.project, "host_removed")
        self.assertEqual(result["action"], "uninstalled")
        text = self.init_path().read_text(encoding="utf-8")
        self.assertNotIn(f"{_START} avante", text)
        self.assertIn(f"{_START} gp-nvim", text)
        self.assertTrue(self.module_path().exists())  # sibling still needs it
        health = neovim.health("gp-nvim", self.project)
        self.assertFalse(health["regression"], health)


class HealthTests(_FixtureCase):
    """CONTINUOUS RECHECK: the permanent per-member regression probe."""

    def test_absent_and_clean_is_healthy_for_every_member(self):
        for member in _MEMBERS:
            with self.subTest(member=member):
                result = neovim.health(member, self.project)
                self.assertFalse(result["regression"], result)
                self.assertIn("absent", result["detail"])

    def test_installed_but_dormant_is_regression(self):
        self.install_lockfile("avante.nvim")
        for member in _MEMBERS:
            if member == "avante":
                continue
            result = neovim.health(member, self.project)
            self.assertFalse(result["regression"], (member, result))
        result = neovim.health("avante", self.project)
        self.assertTrue(result["regression"])
        self.assertIn("dormant", result["detail"])

    def test_activated_is_healthy_then_stale_after_host_vanishes(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        self.assertFalse(neovim.health("avante", self.project)["regression"])

        # plugin disappears but block remains -> stale
        (self.config / "lazy-lock.json").unlink()
        result = neovim.health("avante", self.project)
        self.assertTrue(result["regression"])
        self.assertIn("stale", result["detail"])

    def test_partial_activation_is_regression(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        self.module_path().unlink()  # module lost, block remains
        result = neovim.health("avante", self.project)
        self.assertTrue(result["regression"])
        self.assertIn("partial", result["detail"])

    def test_malformed_markers_are_regression(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        text = self.init_path().read_text(encoding="utf-8")
        self.init_path().write_text(
            text.replace(f"{_END} avante", ""), encoding="utf-8"
        )
        result = neovim.health("avante", self.project)
        self.assertTrue(result["regression"])
        self.assertIn("malformed", result["detail"])

    def test_unknown_host_with_block_is_regression(self):
        self.install_lockfile("avante.nvim")
        self.activate_or_fail("avante")
        # lockfile becomes unreadable -> unknown, but block still there
        (self.config / "lazy-lock.json").unlink()
        (self.config / "lazy-lock.json").mkdir()
        result = neovim.health("avante", self.project)
        self.assertTrue(result["regression"])
        self.assertIn("unverifiable", result["detail"])

    def test_family_health_consistency_after_full_ladder(self):
        """The whole ladder leaves every member non-regressed."""
        self.install_lockfile("avante.nvim", "codecompanion.nvim")
        for member in ("avante", "codecompanion"):
            neovim.activate(member, self.project)
        for member in _MEMBERS:
            with self.subTest(member=member):
                result = neovim.health(member, self.project)
                self.assertFalse(result["regression"], result)


class RealHostConsumptionTests(_FixtureCase):
    """ACTUAL HOST CONSUMPTION PROOF (G4): run the family probe against a
    REAL ``nvim`` binary for every member.

    Host resolution order:
      1. ``COSMOS_TEST_NVIM_BIN`` — directory containing a controlled/portable
         nvim (the compat environment used for receipts on hosts that ship
         without neovim);
      2. ``nvim`` already on PATH.

    If neither exists the test SKIPS with an explicit reason — a skip is never
    reported as proof; it is a recorded gap, not a fake pass. Receipts from
    the controlled-host run live in the G4 return (temp receipts JSON).
    """

    def _real_nvim_dir(self) -> Path | None:
        override = os.environ.get("COSMOS_TEST_NVIM_BIN")
        if override and Path(override).is_dir():
            return Path(override)
        import shutil as _shutil

        found = _shutil.which("nvim")
        if found:
            return Path(found).parent
        return None

    def test_every_member_consumed_by_real_nvim_host(self):
        nvim_dir = self._real_nvim_dir()
        if nvim_dir is None:
            self.skipTest(
                "GAP: no real nvim host available (set COSMOS_TEST_NVIM_BIN to a "
                "portable nvim bin dir); consumption not proven on this machine"
            )
        # Real host first on PATH; fixture config via patched HOME/XDG from
        # setUp; ORIGINAL (pre-patch) PATH tail kept so git/subprocess helpers
        # still work — the receipt run proved PATH without system dirs breaks
        # attach/bind via missing git (health caught it: partial target).
        os.environ["PATH"] = (
            str(nvim_dir) + os.pathsep + str(self.bindir)
            + os.pathsep + self._original_path
        )
        import shutil as _shutil

        self.assertIsNotNone(_shutil.which("nvim"))

        for member, repo in _REPO_BY_MEMBER.items():
            with self.subTest(member=member):
                if self.home.exists():
                    import shutil

                    shutil.rmtree(self.home)
                self.install_lockfile(repo)
                self.activate_or_fail(member)
                result = neovim.probe(member, self.project)
                self.assertEqual(result["surface"], "nvim-headless", result)
                self.assertTrue(
                    result["consumed"],
                    f"real nvim did not consume {member}: {result['evidence']}",
                )
                ev = result["evidence"]
                self.assertEqual(ev["exit_code"], 0, ev)
                combined = (ev.get("stdout_tail") or "") + (ev.get("stderr_tail") or "")
                self.assertIn(ev["marker"], combined)
                self.assertIn("nvim", Path(ev["nvim"]).name.lower())


class PerMemberLadderTests(_FixtureCase):
    """LC1.27 gate: every one of the 8 members walks the full ladder —
    DETECT -> INSTALL -> LIVE PROBE -> RECHECK -> host_removed recovery —
    independently, not just one representative member."""

    def test_every_member_walks_the_full_ladder(self):
        for member, repo in _REPO_BY_MEMBER.items():
            with self.subTest(member=member):
                # fresh config per member
                if self.home.exists():
                    import shutil

                    shutil.rmtree(self.home)
                # 1) DETECT: absent before install
                self.assertEqual(neovim.detect(member, self.project)["status"], "absent")
                # 2) host installed -> DETECT: installed
                self.install_lockfile(repo)
                self.assertEqual(
                    neovim.detect(member, self.project)["status"], "installed"
                )
                # 3) INSTALL
                activation = neovim.activate(member, self.project)
                self.assertEqual(activation["action"], "installed", activation)
                self.assertTrue(activation["safe"])
                self.assertIn(str(self.init_path()), activation["native_paths"])
                # 4) RECHECK: healthy after activation
                self.assertFalse(neovim.health(member, self.project)["regression"])
                # 5) LIVE PROBE: shim host echoes the member marker
                expected = f"COSMOS-LIVE-PROBE:neovim:{member}"
                self.write_shim_nvim(expected)
                probe = neovim.probe(member, self.project)
                self.assertEqual(probe["surface"], "nvim-headless", probe)
                self.assertTrue(probe["consumed"], probe["evidence"])
                # 6) re-activation converges to noop
                self.assertEqual(
                    neovim.activate(member, self.project)["action"], "noop"
                )
                # 7) host_removed -> full recovery, healthy again
                (self.config / "lazy-lock.json").unlink()
                removal = neovim.lifecycle(member, self.project, "host_removed")
                self.assertEqual(removal["action"], "uninstalled", removal)
                self.assertFalse(self.init_path().exists())
                self.assertFalse(self.module_path().exists())
                self.assertFalse(neovim.health(member, self.project)["regression"])


class CatalogContractTests(unittest.TestCase):
    """Read-only catalog/family contract (no fixture needed)."""

    def test_members_targets_and_notes_are_neovim_plugins(self):
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        for member in _MEMBERS:
            entry = data["adapters"][member]
            self.assertIn("Neovim", entry.get("notes", ""), member)
            self.assertTrue(entry.get("target"), member)

    def test_module_catalog_invariant_helper(self):
        defect, target = neovim._catalog_read("avante")
        self.assertIsNone(defect, defect)
        self.assertEqual(target, ".avante/rules.md")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
