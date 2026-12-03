"""LC1.25 focused activation tests for the core/CLI adapter family.

Covers the full customer installation model for the ten ``core-cli``
adapters — DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK —
against hermetic fixtures in temp directories:

  * deterministic detection (installed/absent/unknown, ``unknown`` never
    promoted, app/extension/cloud members not binary-only);
  * activation gating (absent/unknown hosts produce zero filesystem writes);
  * safe idempotent doorway merge, half-marker repair, user-content safety;
  * safe config merges (aider ``.aider.conf.yml``, opencode ``opencode.json``);
  * real host-consumption probes (True / False / None-with-gap) and their
    state records;
  * binding (world/repo/HEAD/plan/wave/work-unit/obligations/decisions/
    health/freshness) with and without a Cosmos manifest;
  * lifecycle events incl. host_installed auto-trigger and host_removed
    withdrawal with user-content preservation;
  * health as a permanent regression probe (host change, contract drift,
    doorway loss/drift, HEAD drift, stale binding).

Every fixture lives in a temp directory; the only reads of the real machine
are read-only ``detect`` calls (test_real_machine_detection).
"""
from __future__ import annotations

import contextlib
import inspect
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.adapter_families import core_cli  # noqa: E402


# ---------------------------------------------------------------------------
# Fake host scripts
# ---------------------------------------------------------------------------


def _version_only(version: str) -> str:
    return (
        "import sys\n"
        "args = sys.argv[1:]\n"
        f"if args[:1] == ['--version']:\n"
        f"    print({version!r})\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n"
    )


def _version_fail() -> str:
    return (
        "import sys\n"
        "if sys.argv[1:2] == ['--version']:\n"
        "    sys.stderr.write('boom\\n')\n"
        "    sys.exit(1)\n"
        "sys.exit(0)\n"
    )


def _codex(mode: str) -> str:
    """mode: both | agents-only | fail"""
    return (
        "import json, sys, pathlib\n"
        "args = sys.argv[1:]\n"
        "if args[:1] == ['--version']:\n"
        "    print('codex-cli 0.999.0-fixture')\n"
        "    sys.exit(0)\n"
        "if args[:2] == ['debug', 'prompt-input']:\n"
        f"    mode = {mode!r}\n"
        "    if mode == 'fail':\n"
        "        sys.stderr.write('context renderer unavailable\\n')\n"
        "        sys.exit(3)\n"
        "    names = ('AGENTS.md',) if mode == 'agents-only' else ('AGENTS.md', 'CODEX.md')\n"
        "    for name in names:\n"
        "        path = pathlib.Path(name)\n"
        "        if path.is_file():\n"
        "            sys.stdout.write(path.read_text(encoding='utf-8'))\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n"
    )


def _aider(mode: str = "ok") -> str:
    return (
        "import sys, pathlib\n"
        "args = sys.argv[1:]\n"
        "if args[:1] == ['--version']:\n"
        "    print('aider 0.999.0-fixture')\n"
        "    sys.exit(0)\n"
        "if args[:1] == ['--show-prompts']:\n"
        f"    mode = {mode!r}\n"
        "    if mode == 'fail':\n"
        "        sys.stderr.write('no model configured\\n')\n"
        "        sys.exit(2)\n"
        "    path = pathlib.Path('CONVENTIONS.md')\n"
        "    if path.is_file():\n"
        "        print('Added CONVENTIONS.md to the chat (read-only).')\n"
        "        print('SYSTEM Respect and use existing conventions.')\n"
        "        print('USER ' + path.read_text(encoding='utf-8'))\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n"
    )


def _opencode(mode: str = "ok") -> str:
    return (
        "import json, sys, pathlib\n"
        "args = sys.argv[1:]\n"
        "if args[:1] == ['--version']:\n"
        "    print('opencode v0.999.0-fixture')\n"
        "    sys.exit(0)\n"
        "if args[:2] == ['debug', 'config']:\n"
        f"    mode = {mode!r}\n"
        "    if mode == 'fail':\n"
        "        sys.stderr.write('config resolver crashed\\n')\n"
        "        sys.exit(4)\n"
        "    docs = []\n"
        "    path = pathlib.Path('opencode.json')\n"
        "    if path.is_file():\n"
        "        docs.append({'type': 'document', 'path': str(path.resolve()),\n"
        "                     'info': json.loads(path.read_text(encoding='utf-8'))})\n"
        "    print(json.dumps(docs))\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n"
    )


def _gemini(mode: str) -> str:
    """Fake Gemini CLI emitting MemoryDiscovery debug events (stderr)."""
    return (
        "import os, sys\n"
        "args = sys.argv[1:]\n"
        "if args[:1] == ['--version']:\n"
        "    print('0.61.0-fixture')\n"
        "    sys.exit(0)\n"
        f"mode = {mode!r}\n"
        "path = os.path.join(os.getcwd(), 'GEMINI.md')\n"
        "try:\n"
        "    size = os.path.getsize(path)\n"
        "except OSError:\n"
        "    size = -1\n"
        "if mode == 'event':\n"
        "    raw = open(path, 'rb').read()\n"
        "    text = raw.decode('utf-8')\n"
        "    js_len = sum(2 if ord(c) > 0xFFFF else 1 for c in text)\n"
        "    sys.stderr.write(\n"
        "        '[DEBUG] [MemoryDiscovery] Successfully read and processed '\n"
        "        'imports: %s (Length: %d)\\n' % (path.replace(chr(92), '/'), js_len)\n"
        "    )\n"
        "elif mode == 'wrong-path':\n"
        "    sys.stderr.write(\n"
        "        '[DEBUG] [MemoryDiscovery] Successfully read and processed '\n"
        "        'imports: C:/somewhere/else/GEMINI.md (Length: 9)\\n'\n"
        "    )\n"
        "sys.exit(1)  # model auth failures are irrelevant to the load event\n"
    )


def _editor_cli(extensions: list[str]) -> str:    return (
        "import sys\n"
        "if '--list-extensions' in sys.argv[1:]:\n"
        f"    print('\\n'.join({extensions!r}))\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n"
    )


def _amp(version_output: str) -> str:
    return (
        "import sys\n"
        "if sys.argv[1:2] == ['--version']:\n"
        f"    print({version_output!r})\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n"
    )


# Per-member fake host installation (name -> script).
def _member_fakes(member: str) -> list[tuple[str, str]]:
    return {
        "claude-code": [("claude", _version_only("2.1.278-fixture (Claude Code)"))],
        "codex-cli": [("codex", _codex("both"))],
        "opencode": [("opencode", _opencode())],
        "gemini-cli": [("gemini", _version_only("0.1.0-fixture"))],
        "gemini-styleguide": [("code", _editor_cli(["google.gemini-codeassist"]))],
        "aider": [("aider", _aider())],
        "goose": [("goose", _version_only("1.0.0-fixture"))],
        "amp": [("amp", _amp("amp 1.2.3-fixture (sourcegraph)"))],
        "devin": [("devin", _version_only("0.5.0-fixture"))],
        "agents-md": [("codex", _codex("agents-only"))],
    }[member]


class HermeticBase(unittest.TestCase):
    """Temp project root + PATH/HOME pinned to the fixture, restored after."""

    ENV_KEYS = (
        "PATH",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "DEVIN_API_KEY",
        "DEVIN_API_TOKEN",
    )

    def setUp(self) -> None:
        super().setUp()
        self._saved_env = {key: os.environ.get(key) for key in self.ENV_KEYS}
        self.addCleanup(self._restore_env)
        self._tmp = tempfile.TemporaryDirectory(prefix="cosmos-lc125-a1-")
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.bin = base / "bin"
        self.bin.mkdir(parents=True)
        self.home = base / "home"
        (self.home / ".vscode" / "extensions").mkdir(parents=True)
        self.root = base / "project"
        self.root.mkdir()

        # Hermetic PATH: fixture fakes + just enough host plumbing (git, cmd).
        entries = [str(self.bin)]
        git = shutil.which("git")
        if git:
            entries.append(str(Path(git).parent))
        comspec = os.environ.get("COMSPEC") or r"C:\Windows\System32\cmd.exe"
        entries.append(str(Path(comspec).parent))
        os.environ["PATH"] = os.pathsep.join(entries)
        os.environ["HOME"] = str(self.home)
        os.environ["USERPROFILE"] = str(self.home)
        os.environ["APPDATA"] = str(self.home / "AppData" / "Roaming")
        os.environ["LOCALAPPDATA"] = str(self.home / "AppData" / "Local")
        os.environ.pop("DEVIN_API_KEY", None)
        os.environ.pop("DEVIN_API_TOKEN", None)

    def _restore_env(self) -> None:
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    # -- fixture helpers ---------------------------------------------------

    def make_fake(self, name: str, script: str) -> Path:
        py = self.bin / f"__cosmosfake_{name}.py"
        py.write_text(script, encoding="utf-8")
        if os.name == "nt":
            cmd = self.bin / f"{name}.cmd"
            cmd.write_text(
                f'@echo off\r\n"{sys.executable}" "%~dp0__cosmosfake_{name}.py" %*\r\n',
                encoding="utf-8",
            )
            return cmd
        sh = self.bin / name
        sh.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/__cosmosfake_{name}.py" "$@"\n',
            encoding="utf-8",
        )
        sh.chmod(0o755)
        return sh

    def install_host(self, member: str) -> list[Path]:
        return [self.make_fake(name, script) for name, script in _member_fakes(member)]

    def remove_host(self, member: str) -> None:
        for name, _ in _member_fakes(member):
            for candidate in (
                self.bin / f"{name}.cmd",
                self.bin / name,
                self.bin / f"__cosmosfake_{name}.py",
            ):
                if candidate.exists():
                    candidate.unlink()

    def fresh_root(self, name: str) -> Path:
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def snapshot(self, path: Path) -> list[str]:
        return sorted(
            str(p.relative_to(path)) for p in path.rglob("*")
        )

    def git_root(self, name: str = "gitproj") -> Path:
        path = self.fresh_root(name)
        subprocess.run(["git", "-C", str(path), "init", "-q"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(path), "config", "user.name", "LC1.25 Test"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(path), "config", "user.email", "lc125@example.invalid"], check=True, timeout=60)
        (path / "README.md").write_text("# fixture\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(path), "add", "README.md"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "initial"], check=True, timeout=60)
        return path

    def commit_more(self, path: Path) -> str:
        (path / "extra.txt").write_text("more\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(path), "add", "extra.txt"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(path), "commit", "-q", "-m", "second"], check=True, timeout=60)
        sha = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, timeout=60,
        ).stdout.strip()
        return sha

    def read_state(self, path: Path) -> dict:
        state_path = path / core_cli.STATE_REL
        self.assertTrue(state_path.is_file(), f"state file missing at {state_path}")
        return json.loads(state_path.read_text(encoding="utf-8"))

    def markers_ok(self, path: Path, member: str) -> bool:
        spec = core_cli.MEMBERS[member]
        text = path.read_text(encoding="utf-8")
        return (
            spec.start_marker in text
            and spec.end_marker in text
            and core_cli._extract_block(text, spec) is not None
        )


# ---------------------------------------------------------------------------
# Family contract / catalog
# ---------------------------------------------------------------------------


class FamilyContractTests(unittest.TestCase):
    def test_family_and_members_match_lc125_contract(self):
        self.assertEqual(core_cli.FAMILY, "core-cli")
        self.assertEqual(
            core_cli.ADAPTERS,
            [
                "claude-code",
                "agents-md",
                "codex-cli",
                "opencode",
                "gemini-cli",
                "gemini-styleguide",
                "aider",
                "goose",
                "amp",
                "devin",
            ],
        )
        self.assertEqual(len(core_cli.ADAPTERS), 10)

    def test_catalog_still_has_57_entries_and_targets_match(self):
        catalog = json.loads(
            (REPO_ROOT / "catalogs" / "adapters.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(catalog["adapters"]), 57)
        for member in core_cli.ADAPTERS:
            entry = catalog["adapters"][member]
            spec = core_cli.MEMBERS[member]
            self.assertEqual(entry["target"], spec.native_path, member)
            self.assertEqual(entry["label"], spec.label, member)

    def test_marker_namespaces_match_legacy_registry(self):
        from tools.cosmos_project_adapters import ADAPTERS as LEGACY

        for member in core_cli.ADAPTERS:
            self.assertEqual(
                core_cli.MEMBERS[member].marker_namespace,
                LEGACY[member].marker_namespace,
                member,
            )

    def test_seam_signatures(self):
        two_arg = ["adapter_id", "root"]
        for fn in (core_cli.detect, core_cli.activate, core_cli.bind, core_cli.probe, core_cli.health):
            self.assertEqual(list(inspect.signature(fn).parameters), two_arg, fn.__name__)
        self.assertEqual(
            list(inspect.signature(core_cli.lifecycle).parameters),
            ["adapter_id", "root", "event"],
        )

    def test_unknown_member_and_event_fail_closed(self):
        with self.assertRaises(KeyError):
            core_cli.detect("not-a-member", Path(tempfile.gettempdir()))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                core_cli.lifecycle("claude-code", Path(tmp), "bogus-event")


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


class DetectTests(HermeticBase):
    def test_every_member_is_absent_with_no_hosts_and_empty_extension_dirs(self):
        for member in core_cli.ADAPTERS:
            with self.subTest(member=member):
                result = core_cli.detect(member, self.root)
                self.assertEqual(result["status"], "absent")
                self.assertIsInstance(result["method"], str)
                self.assertTrue(result["method"])
                self.assertIsInstance(result["evidence"], dict)

    def test_cli_member_installed_via_binary_on_path(self):
        self.install_host("claude-code")
        result = core_cli.detect("claude-code", self.root)
        self.assertEqual(result["status"], "installed")
        self.assertIn("version", result["evidence"])
        self.assertIn("fingerprint", result["evidence"])

    def test_unknown_when_version_identity_fails(self):
        self.make_fake("claude", _version_fail())
        result = core_cli.detect("claude-code", self.root)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("identity", result["method"])

    def test_unknown_when_strict_identity_mismatches_amp(self):
        self.make_fake("amp", _amp("othertool 3.0.0"))
        result = core_cli.detect("amp", self.root)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["method"], "binary-identity-mismatch")

    def test_installed_when_amp_identity_matches(self):
        self.install_host("amp")
        result = core_cli.detect("amp", self.root)
        self.assertEqual(result["status"], "installed")

    def test_agents_md_reflects_consumer_presence(self):
        self.assertEqual(core_cli.detect("agents-md", self.root)["status"], "absent")
        self.install_host("agents-md")  # fake codex consumer
        result = core_cli.detect("agents-md", self.root)
        self.assertEqual(result["status"], "installed")
        self.assertIn("codex", result["evidence"]["consumers_found"])
        self.assertIn("continue", result["evidence"]["binaryless_consumers_not_machine_checkable"])

    def test_styleguide_is_extension_not_binary(self):
        self.make_fake("code", _editor_cli(["ms-python.python", "google.gemini-codeassist"]))
        result = core_cli.detect("gemini-styleguide", self.root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "editor-extension-inventory")
        self.assertTrue(
            any("gemini" in match for match in result["evidence"]["matches"])
        )

    def test_styleguide_absent_when_editor_enumerated_without_extension(self):
        self.make_fake("code", _editor_cli(["ms-python.python"]))
        result = core_cli.detect("gemini-styleguide", self.root)
        self.assertEqual(result["status"], "absent")

    def test_styleguide_unknown_when_no_editor_surface_enumerable(self):
        # no editor CLI on PATH and no extension root in the fixture home
        shutil.rmtree(self.home / ".vscode")
        result = core_cli.detect("gemini-styleguide", self.root)
        self.assertEqual(result["status"], "unknown")

    def test_devin_multi_surface_detection(self):
        # binary-only would be wrong for a cloud agent; a local footprint counts
        self.install_host("devin")
        result = core_cli.detect("devin", self.root)
        self.assertEqual(result["status"], "installed")
        self.assertTrue(result["evidence"]["signals"])

        self.remove_host("devin")
        os.environ["DEVIN_API_KEY"] = "fixture-key"
        try:
            result = core_cli.detect("devin", self.root)
            self.assertEqual(result["status"], "installed")
            self.assertTrue(
                any("DEVIN_API_KEY" in signal for signal in result["evidence"]["signals"])
            )
        finally:
            os.environ.pop("DEVIN_API_KEY", None)

    def test_detection_verdicts_are_deterministic(self):
        first = core_cli.detect("goose", self.root)
        second = core_cli.detect("goose", self.root)
        self.assertEqual(first, second)


# ---------------------------------------------------------------------------
# Activation
# ---------------------------------------------------------------------------


class ActivateTests(HermeticBase):
    def test_absent_hosts_produce_zero_writes(self):
        before = self.snapshot(self.root)
        for member in core_cli.ADAPTERS:
            with self.subTest(member=member):
                result = core_cli.activate(member, self.root)
                self.assertEqual(result["action"], "noop")
                self.assertEqual(result["native_paths"], [])
                self.assertTrue(result["safe"])
                self.assertIn("not detected", result["reason"])
        self.assertEqual(self.snapshot(self.root), before)
        self.assertEqual(before, [])

    def test_unknown_host_never_activates(self):
        self.make_fake("amp", _amp("othertool 3.0.0"))
        before = self.snapshot(self.root)
        result = core_cli.activate("amp", self.root)
        self.assertEqual(result["action"], "noop")
        self.assertEqual(result["native_paths"], [])
        self.assertEqual(result["detection"]["status"], "unknown")
        self.assertEqual(self.snapshot(self.root), before)

    def test_installed_hosts_get_doorways_and_state(self):
        for member in core_cli.ADAPTERS:
            with self.subTest(member=member):
                root = self.fresh_root(f"install-{member.replace('-', '_')}")
                self.install_host(member)
                result = core_cli.activate(member, root)
                self.assertEqual(result["action"], "installed", result.get("reasons"))
                self.assertTrue(result["safe"], result.get("reasons"))
                spec = core_cli.MEMBERS[member]
                target = root / spec.native_path
                self.assertTrue(target.is_file())
                self.assertTrue(self.markers_ok(target, member))
                state = self.read_state(root)
                recorded = state["members"][member]
                self.assertEqual(recorded["status"], "activated")
                self.assertEqual(recorded["detection"]["status"], "installed")
                self.assertEqual(recorded["contract"]["native_path"], spec.native_path)
                self.remove_host(member)

    def test_second_activation_is_a_byte_stable_noop(self):
        self.install_host("claude-code")
        target = self.root / "CLAUDE.local.md"
        core_cli.activate("claude-code", self.root)
        first = target.read_bytes()
        result = core_cli.activate("claude-code", self.root)
        self.assertEqual(result["action"], "noop")
        self.assertEqual(target.read_bytes(), first)

    def test_existing_user_content_is_preserved(self):
        self.install_host("claude-code")
        target = self.root / "CLAUDE.local.md"
        target.write_text("MY OWN LOCAL NOTES - keep me\n", encoding="utf-8")
        result = core_cli.activate("claude-code", self.root)
        self.assertEqual(result["action"], "installed")
        text = target.read_text(encoding="utf-8")
        self.assertIn("MY OWN LOCAL NOTES - keep me", text)
        self.assertTrue(self.markers_ok(target, "claude-code"))
        # block appended after user content, user content untouched
        self.assertLess(text.index("MY OWN LOCAL NOTES"), text.index("COSMOS-CLAUDE-DOOR:START"))

    def test_half_written_markers_are_repaired(self):
        self.install_host("claude-code")
        target = self.root / "CLAUDE.local.md"
        target.write_text(
            "user content stays\n"
            "<!-- COSMOS-CLAUDE-DOOR:START -->\n"
            "cosmos half block\n",
            encoding="utf-8",
        )
        result = core_cli.activate("claude-code", self.root)
        self.assertEqual(result["action"], "repaired")
        text = target.read_text(encoding="utf-8")
        self.assertIn("user content stays", text)
        self.assertTrue(self.markers_ok(target, "claude-code"))
        self.assertEqual(text.count("COSMOS-CLAUDE-DOOR:START"), 1)
        self.assertEqual(text.count("COSMOS-CLAUDE-DOOR:END"), 1)
        # conservative repair: only the orphaned MARKER line is removed —
        # text around it is treated as user content and never destroyed
        self.assertIn("cosmos half block", text)

    def test_aider_config_merge_creates_and_idempotes(self):
        self.install_host("aider")
        result = core_cli.activate("aider", self.root)
        self.assertTrue(result["safe"])
        conf = self.root / ".aider.conf.yml"
        self.assertIn(".aider.conf.yml", result["native_paths"])
        self.assertEqual(conf.read_text(encoding="utf-8"), "read:\n  - CONVENTIONS.md\n")
        second = core_cli.activate("aider", self.root)
        self.assertEqual(second["action"], "noop")
        self.assertEqual(conf.read_text(encoding="utf-8"), "read:\n  - CONVENTIONS.md\n")

    def test_aider_config_merge_preserves_existing_user_config(self):
        self.install_host("aider")
        conf = self.root / ".aider.conf.yml"
        conf.write_text(
            "# my aider settings\n"
            "model: gpt-4-fixture\n"
            "read:\n"
            "  - OTHER.md\n",
            encoding="utf-8",
        )
        result = core_cli.activate("aider", self.root)
        self.assertTrue(result["safe"])
        text = conf.read_text(encoding="utf-8")
        self.assertIn("# my aider settings", text)
        self.assertIn("model: gpt-4-fixture", text)
        self.assertIn("- OTHER.md", text)
        self.assertIn("- CONVENTIONS.md", text)

    def test_aider_unparseable_config_is_left_untouched(self):
        self.install_host("aider")
        conf = self.root / ".aider.conf.yml"
        original = "read: [unclosed\n  bad: :\n"
        conf.write_text(original, encoding="utf-8")
        result = core_cli.activate("aider", self.root)
        self.assertFalse(result["safe"])
        self.assertEqual(conf.read_text(encoding="utf-8"), original)
        self.assertIn("left untouched", json.dumps(result["config"]))

    def test_opencode_config_merge_creates_and_idempotes(self):
        self.install_host("opencode")
        result = core_cli.activate("opencode", self.root)
        self.assertTrue(result["safe"])
        config = self.root / "opencode.json"
        payload = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(payload["instructions"], ["OPENCODE.md"])
        second = core_cli.activate("opencode", self.root)
        self.assertEqual(second["action"], "noop")
        self.assertEqual(
            json.loads(config.read_text(encoding="utf-8"))["instructions"], ["OPENCODE.md"]
        )

    def test_opencode_config_merge_preserves_user_keys(self):
        self.install_host("opencode")
        config = self.root / "opencode.json"
        config.write_text(
            json.dumps({"model": "fixture/model", "theme": "dark"}) + "\n",
            encoding="utf-8",
        )
        result = core_cli.activate("opencode", self.root)
        self.assertTrue(result["safe"])
        payload = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(payload["model"], "fixture/model")
        self.assertEqual(payload["theme"], "dark")
        self.assertIn("OPENCODE.md", payload["instructions"])

    def test_opencode_jsonc_is_never_rewritten(self):
        self.install_host("opencode")
        config = self.root / "opencode.json"
        original = '{\n  // user comment must survive\n  "model": "fixture/model"\n}\n'
        config.write_text(original, encoding="utf-8")
        result = core_cli.activate("opencode", self.root)
        self.assertFalse(result["safe"])
        self.assertEqual(config.read_text(encoding="utf-8"), original)
        self.assertIn("left untouched", result["config"]["detail"])

    def test_activation_record_keeps_full_detection_evidence(self):
        self.install_host("claude-code")
        core_cli.activate("claude-code", self.root)
        state = self.read_state(self.root)
        detection = state["members"]["claude-code"]["detection"]
        self.assertEqual(detection["status"], "installed")
        self.assertIn("fingerprint", detection["evidence"])


# ---------------------------------------------------------------------------
# Binding
# ---------------------------------------------------------------------------


class BindTests(HermeticBase):
    def test_bind_without_manifest_is_honest_and_unbound(self):
        root = self.git_root()
        result = core_cli.bind("claude-code", root)
        self.assertFalse(result["bound"])
        binding = result["binding"]
        for key in (
            "world", "repo", "head", "plan", "wave", "work_unit",
            "obligations", "decisions", "health", "freshness",
        ):
            self.assertIn(key, binding, key)
        self.assertFalse(binding["world"]["bound"])
        self.assertIn("no cosmos.environment.json", binding["world"]["reason"])
        self.assertTrue(binding["repo"]["root"])
        self.assertEqual(len(binding["head"]["sha"]), 40)
        self.assertEqual(binding["work_unit"]["id"], "LC1.25")
        self.assertEqual(binding["wave"]["active"], None)
        self.assertFalse(binding["obligations"]["available"])
        self.assertEqual(binding["freshness"]["ttl_seconds"], core_cli.BINDING_TTL_SECONDS)
        self.assertFalse(binding["freshness"]["stale"])

    def test_bind_requires_an_activation(self):
        root = self.git_root()
        result = core_cli.bind("claude-code", root)
        self.assertFalse(result["bound"])  # never activated -> never bound

    def test_manifest_root_activates_binds_and_records_everything(self):
        from tools.cosmos15_operator import bootstrap_developer_project

        root = self.fresh_root("world")
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "LC1.25"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "lc125@example.invalid"], check=True, timeout=60)
        (root / "README.md").write_text("# fixture\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=60)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True, timeout=60)
        bootstrap_developer_project(root, name="LC125 Probe")
        plan = root / core_cli.PLAN_REL
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text("# LC plan fixture\n", encoding="utf-8")

        self.install_host("claude-code")
        activation = core_cli.activate("claude-code", root)
        self.assertEqual(activation["action"], "installed")
        doorway = root / "CLAUDE.local.md"
        text = doorway.read_text(encoding="utf-8")
        self.assertIn("@cosmos.environment.json", text)
        self.assertIn("# Cosmos world doorway", text)
        # idempotent against the legacy renderer's generated-at timestamps
        before = doorway.read_bytes()
        again = core_cli.activate("claude-code", root)
        self.assertEqual(again["action"], "noop")
        self.assertEqual(doorway.read_bytes(), before)

        result = core_cli.bind("claude-code", root)
        self.assertTrue(result["bound"], result)
        binding = result["binding"]
        self.assertTrue(binding["world"]["bound"])
        self.assertTrue(binding["world"]["environment"].startswith("cosmos:environment:"))
        self.assertEqual(binding["plan"]["path"], core_cli.PLAN_REL)
        self.assertEqual(len(binding["plan"]["sha256"]), 64)
        self.assertEqual(binding["work_unit"]["id"], "LC1.25")
        self.assertIn("available", binding["obligations"])
        self.assertIn("decisions", binding)
        self.assertTrue(binding["health"]["doorway_ok"])

        state = self.read_state(root)
        self.assertTrue(state["members"]["claude-code"]["bound"])
        self.assertEqual(
            state["members"]["claude-code"]["binding"]["freshness"]["ttl_seconds"],
            core_cli.BINDING_TTL_SECONDS,
        )

        # freshness is re-stamped on every bind
        core_cli.bind("claude-code", root)
        state = self.read_state(root)
        self.assertFalse(state["members"]["claude-code"]["binding"]["freshness"]["stale"])


# ---------------------------------------------------------------------------
# Live probes
# ---------------------------------------------------------------------------


class ProbeTests(HermeticBase):
    def test_undetected_host_probes_as_unknown_not_consumed(self):
        result = core_cli.probe("codex-cli", self.root)
        self.assertIsNone(result["consumed"])
        self.assertEqual(result["surface"], "not-detected")
        self.assertIn("absent", result["evidence"]["gap"])

    def test_codex_probe_true_when_host_consumes_its_target(self):
        self.install_host("codex-cli")
        core_cli.activate("codex-cli", self.root)
        result = core_cli.probe("codex-cli", self.root)
        self.assertTrue(result["consumed"])
        self.assertIn("prompt-input", result["surface"])
        self.assertEqual(result["evidence"]["run"]["rc"], 0)
        self.assertTrue(result["evidence"]["token_found_in_model_visible_prompt"])

    def test_codex_probe_false_is_proven_not_fabricated(self):
        # codex only ever renders AGENTS.md; CODEX.md absence must surface as False
        self.make_fake("codex", _codex("agents-only"))
        core_cli.activate("codex-cli", self.root)
        core_cli.activate("agents-md", self.root)
        result = core_cli.probe("codex-cli", self.root)
        self.assertFalse(result["consumed"])
        self.assertEqual(result["evidence"]["run"]["rc"], 0)
        self.assertFalse(result["evidence"]["token_found_in_model_visible_prompt"])
        # ... while the actually-consumed AGENTS.md doorway IS found (cross-surface)
        self.assertTrue(result["evidence"]["cross_surface"]["agents_md_token_found"])

    def test_agents_md_probe_true_through_real_consumer_surface(self):
        self.install_host("agents-md")  # fake codex (agents-only)
        core_cli.activate("agents-md", self.root)
        result = core_cli.probe("agents-md", self.root)
        self.assertTrue(result["consumed"])
        self.assertIn("prompt-input", result["surface"])

    def test_aider_probe_true_and_failure_is_none_with_gap(self):
        self.install_host("aider")
        core_cli.activate("aider", self.root)
        result = core_cli.probe("aider", self.root)
        self.assertTrue(result["consumed"])
        self.assertTrue(result["evidence"]["added_to_chat_line_present"])

        self.remove_host("aider")
        self.make_fake("aider", _aider("fail"))
        failed = core_cli.probe("aider", self.root)
        self.assertIsNone(failed["consumed"])
        self.assertIn("did not complete", failed["evidence"]["gap"])

    def test_opencode_probe_requires_content_not_just_a_config_pointer(self):
        self.install_host("opencode")
        core_cli.activate("opencode", self.root)
        with mock.patch.object(
            core_cli, "_opencode_db_path", lambda: self.root / "no-state.db"
        ):
            result = core_cli.probe("opencode", self.root)
            # pointer resolves, but no instruction blob proves content load
            self.assertIsNone(result["consumed"])
            self.assertTrue(result["evidence"]["config_pointer_resolved"])
            self.assertIn("is not consumption", result["evidence"]["gap"])

            # config removed by the user -> honest None with gap, never True
            (self.root / "opencode.json").unlink()
            missing = core_cli.probe("opencode", self.root)
        self.assertIsNone(missing["consumed"])
        self.assertIn("does not reference OPENCODE.md", missing["evidence"]["gap"])
        self.assertFalse(missing["evidence"]["config_pointer_resolved"])

    def test_opencode_probe_true_from_instruction_blob_content(self):
        import sqlite3

        self.install_host("opencode")
        core_cli.activate("opencode", self.root)
        doorway = self.root / "OPENCODE.md"
        token = core_cli._doorway_body_token(core_cli.MEMBERS["opencode"], self.root)
        self.assertTrue(token)
        db = self.root / "state" / "opencode.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(db)
        con.execute("create table instruction_blob (hash text, value text)")
        con.execute(
            "insert into instruction_blob values (?, ?)",
            ("abc123", f"<blob>{doorway.read_text(encoding='utf-8')}</blob>"),
        )
        con.commit()
        con.close()
        with mock.patch.object(core_cli, "_opencode_db_path", lambda: db):
            result = core_cli.probe("opencode", self.root)
        self.assertTrue(result["consumed"])
        self.assertIn("instruction_blob", result["surface"])
        self.assertEqual(result["evidence"]["blob"]["blob_hash"], "abc123")
        self.assertIn(token, result["evidence"]["token"])

    def test_members_without_a_consumption_surface_report_none(self):
        for member in (
            "gemini-styleguide", "goose", "amp", "devin",
        ):
            with self.subTest(member=member):
                root = self.fresh_root(f"probe-{member.replace('-', '_')}")
                self.install_host(member)
                core_cli.activate(member, root)
                result = core_cli.probe(member, root)
                self.assertIsNone(result["consumed"])
                self.assertEqual(result["surface"], "none")
                self.assertTrue(result["evidence"]["gap"])
                # doorway existence is recorded but explicitly NOT consumption
                self.assertTrue(result["evidence"]["doorway_present"])
                self.assertTrue(result["evidence"]["doorway_existence_is_not_consumption"])
                self.assertIn("receipt", result)
                self.remove_host(member)

    def test_claude_probe_is_none_without_a_new_session_transcript(self):
        self.install_host("claude-code")
        core_cli.activate("claude-code", self.root)
        result = core_cli.probe("claude-code", self.root)
        self.assertIsNone(result["consumed"])
        self.assertIn("no new session transcript", result["evidence"]["gap"])
        self.assertTrue(result["evidence"]["doorway_existence_is_not_consumption"])

    def _write_claude_transcript(self, root: Path, *, content: str) -> Path:
        slug = core_cli._claude_slug(root)
        projects = self.home / ".claude" / "projects" / slug
        projects.mkdir(parents=True, exist_ok=True)
        session = projects / "fixture-session.jsonl"
        session.write_text(content + "\n", encoding="utf-8")
        return session

    def test_claude_probe_true_from_host_recorded_transcript_attachment(self):
        self.install_host("claude-code")
        core_cli.activate("claude-code", self.root)
        doorway = self.root / "CLAUDE.local.md"
        token = core_cli._doorway_body_token(
            core_cli.MEMBERS["claude-code"], self.root
        )
        self.assertTrue(token)
        body = doorway.read_text(encoding="utf-8")
        self._write_claude_transcript(
            self.root,
            content=json.dumps(
                {
                    "type": "attachment",
                    "attachment": {
                        "type": "instructions",
                        "files": [
                            {"path": str(doorway), "type": "Local", "content": body}
                        ],
                    },
                }
            ),
        )
        result = core_cli.probe("claude-code", self.root)
        self.assertTrue(result["consumed"])
        self.assertIn("transcript", result["surface"])
        self.assertTrue(result["evidence"]["attachment"]["token_found"])

    def test_claude_probe_false_when_host_session_omits_the_doorway(self):
        self.install_host("claude-code")
        core_cli.activate("claude-code", self.root)
        self._write_claude_transcript(
            self.root, content=json.dumps({"type": "summary", "summary": "nothing"})
        )
        result = core_cli.probe("claude-code", self.root)
        self.assertFalse(result["consumed"])
        self.assertIn("not consumed", result["evidence"]["gap"])

    def test_gemini_probe_true_from_host_recorded_load_event(self):
        self.make_fake("gemini", _gemini("event"))
        core_cli.activate("gemini-cli", self.root)
        result = core_cli.probe("gemini-cli", self.root)
        self.assertTrue(result["consumed"])
        self.assertIn("MemoryDiscovery", result["surface"])
        event = result["evidence"]["event"]
        door = self.root / "GEMINI.md"
        raw = door.read_bytes()
        raw_text = raw.decode("utf-8")
        js_len = sum(2 if ord(ch) > 0xFFFF else 1 for ch in raw_text)
        self.assertIn(event["length"], {len(raw), js_len})
        self.assertIn("content-length match", result["evidence"]["proof"])

    def test_gemini_probe_false_when_host_reads_a_different_memory_file(self):
        self.make_fake("gemini", _gemini("wrong-path"))
        core_cli.activate("gemini-cli", self.root)
        result = core_cli.probe("gemini-cli", self.root)
        self.assertFalse(result["consumed"])
        self.assertIn("not consumed", result["evidence"]["gap"])
        self.assertTrue(result["evidence"]["events"])

    def test_gemini_probe_none_when_no_load_event_is_emitted(self):
        self.install_host("gemini-cli")  # version-only fake: no debug output
        core_cli.activate("gemini-cli", self.root)
        result = core_cli.probe("gemini-cli", self.root)
        self.assertIsNone(result["consumed"])
        self.assertIn("no MemoryDiscovery read event", result["evidence"]["gap"])

    def test_agents_md_activation_reaches_render_fixed_point(self):
        # regression guard: the doorway conditions on AGENTS.md existing, so
        # activation must re-render after its own first write — otherwise
        # health() reports permanent "stale doorway" (found by LC1.32
        # receipt run).
        self.install_host("agents-md")
        core_cli.activate("agents-md", self.root)
        core_cli.bind("agents-md", self.root)
        health = core_cli.health("agents-md", self.root)
        self.assertFalse(health["regression"], health["detail"])
        self.assertIn("doorway content matches current render", health["detail"])
        self.assertEqual(
            core_cli.activate("agents-md", self.root)["action"], "noop"
        )

    def test_probe_result_is_persisted_for_continuous_recheck(self):
        self.install_host("codex-cli")
        core_cli.activate("codex-cli", self.root)
        core_cli.probe("codex-cli", self.root)
        state = self.read_state(self.root)
        record = state["members"]["codex-cli"]["last_probe"]
        self.assertTrue(record["consumed"])
        self.assertIn("probed_at", record)
        self.assertEqual(record["detection"]["status"], "installed")

    def test_every_probe_emits_a_verifiable_consumption_receipt(self):
        # undetected host -> gap receipt, still verifiable against its evidence
        result = core_cli.probe("claude-code", self.root)
        receipt = result["receipt"]
        self.assertEqual(receipt["schema"], "cosmos.adapter-consumption-receipt/1")
        self.assertEqual(receipt["family"], "core-cli")
        self.assertEqual(receipt["work_unit"], "LC1.25")
        self.assertEqual(receipt["adapter"], "claude-code")
        self.assertIsNone(receipt["consumed"])
        self.assertTrue(receipt["gap"])
        self.assertEqual(
            receipt["evidence_digest"], core_cli._fingerprint(result["evidence"])
        )
        self.assertIn("never sufficient", receipt["note"])

    def test_consumed_true_receipt_carries_host_and_doorway_digests(self):
        self.make_fake("codex", _codex("both"))
        core_cli.activate("codex-cli", self.root)
        result = core_cli.probe("codex-cli", self.root)
        self.assertTrue(result["consumed"])
        receipt = result["receipt"]
        self.assertTrue(receipt["consumed"])
        self.assertIsNone(receipt["gap"])
        self.assertTrue(receipt["host"]["binary"])
        self.assertEqual(len(receipt["doorway"]["sha256"]), 64)
        self.assertEqual(
            receipt["evidence_digest"], core_cli._fingerprint(result["evidence"])
        )
        state = self.read_state(self.root)
        member = state["members"]["codex-cli"]
        self.assertEqual(member["consumption_receipt"]["evidence_digest"],
                         receipt["evidence_digest"])
        self.assertEqual(len(member["consumption_receipts"]), 1)

    def test_probe_never_runs_without_a_doorway(self):
        self.install_host("codex-cli")
        result = core_cli.probe("codex-cli", self.root)
        self.assertIsNone(result["consumed"])
        self.assertEqual(result["surface"], "not-activated")


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


class LifecycleTests(HermeticBase):
    def test_host_installed_auto_triggers_activation(self):
        first = core_cli.lifecycle("claude-code", self.root, "host_installed")
        self.assertFalse(first["activated"])
        self.assertFalse((self.root / "CLAUDE.local.md").exists())

        self.install_host("claude-code")
        second = core_cli.lifecycle("claude-code", self.root, "host_installed")
        self.assertTrue(second["activated"])
        self.assertTrue(second["auto_triggered"])
        self.assertEqual(second["activation"]["action"], "installed")
        self.assertTrue((self.root / "CLAUDE.local.md").is_file())

    def test_host_removed_withdraws_doorway_and_config(self):
        self.install_host("aider")
        self.install_host("opencode")
        core_cli.activate("aider", self.root)
        core_cli.activate("opencode", self.root)
        self.assertTrue((self.root / "CONVENTIONS.md").is_file())
        self.assertTrue((self.root / ".aider.conf.yml").is_file())
        self.assertTrue((self.root / "opencode.json").is_file())

        self.remove_host("aider")
        self.remove_host("opencode")
        result = core_cli.lifecycle("aider", self.root, "host_removed")
        self.assertTrue(result["withdrawn"])
        self.assertFalse((self.root / "CONVENTIONS.md").exists())
        self.assertFalse((self.root / ".aider.conf.yml").exists())  # created by us, now empty

        result = core_cli.lifecycle("opencode", self.root, "host_removed")
        self.assertTrue(result["withdrawn"])
        self.assertFalse((self.root / "OPENCODE.md").exists())
        self.assertFalse((self.root / "opencode.json").exists())

        state = self.read_state(self.root)
        self.assertEqual(state["members"]["aider"]["status"], "withdrawn")
        bind = core_cli.bind("aider", self.root)
        self.assertFalse(bind["bound"])

    def test_host_removed_keeps_user_content(self):
        self.install_host("claude-code")
        target = self.root / "CLAUDE.local.md"
        target.write_text("precious user notes\n", encoding="utf-8")
        core_cli.activate("claude-code", self.root)

        self.remove_host("claude-code")
        result = core_cli.lifecycle("claude-code", self.root, "host_removed")
        self.assertTrue(result["withdrawn"])
        text = target.read_text(encoding="utf-8")
        self.assertIn("precious user notes", text)
        self.assertNotIn("COSMOS-CLAUDE-DOOR:START", text)

    def test_host_removed_keeps_doorway_while_host_present(self):
        self.install_host("claude-code")
        core_cli.activate("claude-code", self.root)
        result = core_cli.lifecycle("claude-code", self.root, "host_removed")
        self.assertFalse(result["withdrawn"])
        self.assertTrue((self.root / "CLAUDE.local.md").is_file())

    def test_restart_refreshes_the_binding_snapshot(self):
        root = self.git_root()
        self.install_host("claude-code")
        core_cli.activate("claude-code", root)
        sha = self.commit_more(root)
        result = core_cli.lifecycle("claude-code", root, "restart")
        self.assertTrue(result["ok"])
        state = self.read_state(root)
        self.assertEqual(
            state["members"]["claude-code"]["binding"]["head"]["sha"], sha
        )

    def test_upgrade_invalidates_stale_probe_certification(self):
        self.install_host("claude-code")
        core_cli.activate("claude-code", self.root)
        core_cli.probe("claude-code", self.root)  # records a last_probe
        self.make_fake("claude", _version_only("2.9.9-fixture (Claude Code)"))

        result = core_cli.lifecycle("claude-code", self.root, "upgrade")
        self.assertTrue(result["ok"])
        self.assertTrue(result["host_changed"])
        state = self.read_state(self.root)
        last_probe = state["members"]["claude-code"]["last_probe"]
        self.assertTrue(last_probe["stale"])
        self.assertIn("host upgraded", last_probe["stale_reason"])

    def test_rebind_heals_head_drift(self):
        root = self.git_root()
        self.install_host("claude-code")
        core_cli.activate("claude-code", root)
        core_cli.bind("claude-code", root)
        healthy = core_cli.health("claude-code", root)
        self.assertFalse(healthy["regression"], healthy["detail"])

        self.commit_more(root)
        drifted = core_cli.health("claude-code", root)
        self.assertTrue(drifted["regression"])
        self.assertIn("HEAD drift", drifted["detail"])

        rebound = core_cli.lifecycle("claude-code", root, "rebind")
        self.assertTrue(rebound["ok"])
        healed = core_cli.health("claude-code", root)
        self.assertFalse(healed["regression"], healed["detail"])


# ---------------------------------------------------------------------------
# Health (permanent regression probe)
# ---------------------------------------------------------------------------


class HealthTests(HermeticBase):
    def _activate_clean(self, member: str = "claude-code", *, git: bool = False) -> Path:
        root = self.git_root() if git else self.root
        self.install_host(member)
        core_cli.activate(member, root)
        core_cli.bind(member, root)
        return root

    def test_never_activated_is_not_a_regression(self):
        result = core_cli.health("claude-code", self.root)
        self.assertFalse(result["regression"])
        self.assertIn("not activated", result["detail"])

    def test_clean_activation_reports_no_regression(self):
        root = self._activate_clean()
        result = core_cli.health("claude-code", root)
        self.assertFalse(result["regression"], result["detail"])
        self.assertIn("host identity unchanged", result["detail"])

    def test_deleted_doorway_is_a_regression(self):
        root = self._activate_clean()
        (root / "CLAUDE.local.md").unlink()
        result = core_cli.health("claude-code", root)
        self.assertTrue(result["regression"])
        self.assertIn("missing", result["detail"])

    def test_stale_binding_is_a_regression_and_rebind_heals_it(self):
        root = self._activate_clean()
        state_path = root / core_cli.STATE_REL
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["members"]["claude-code"]["binding"]["freshness"]["collected_at"] = (
            "2020-01-01T00:00:00.000000Z"
        )
        state_path.write_text(json.dumps(state), encoding="utf-8")
        stale = core_cli.health("claude-code", root)
        self.assertTrue(stale["regression"])
        self.assertIn("binding stale", stale["detail"])

        core_cli.bind("claude-code", root)
        healed = core_cli.health("claude-code", root)
        self.assertFalse(healed["regression"], healed["detail"])

    def test_host_removal_invalidates_certification(self):
        root = self._activate_clean()
        self.remove_host("claude-code")
        result = core_cli.health("claude-code", root)
        self.assertTrue(result["regression"])
        self.assertIn("host changed", result["detail"])

    def test_host_upgrade_invalidates_certification(self):
        root = self._activate_clean()
        self.make_fake("claude", _version_only("3.0.0-fixture (Claude Code)"))
        result = core_cli.health("claude-code", root)
        self.assertTrue(result["regression"])
        self.assertIn("identity/version changed", result["detail"])

    def test_contract_drift_invalidates_certification(self):
        root = self._activate_clean()
        state_path = root / core_cli.STATE_REL
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["members"]["claude-code"]["contract"]["native_path"] = "LEGACY.md"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        result = core_cli.health("claude-code", root)
        self.assertTrue(result["regression"])
        self.assertIn("drifted", result["detail"])

    def test_doorway_content_drift_is_a_regression(self):
        root = self._activate_clean()
        target = root / "CLAUDE.local.md"
        text = target.read_text(encoding="utf-8")
        corrupted = text.replace("COSMOS-CLAUDE-DOOR:END -->", "")
        target.write_text(corrupted, encoding="utf-8")
        result = core_cli.health("claude-code", root)
        self.assertTrue(result["regression"])
        self.assertIn("markers", result["detail"])


# ---------------------------------------------------------------------------
# Read-only real-machine evidence (allowed by the LC1.25 contract)
# ---------------------------------------------------------------------------


class RealMachineDetectionTests(unittest.TestCase):
    """Read-only detection against this machine: schema evidence only."""

    def test_detect_returns_honest_verdicts_for_all_members(self):
        valid = {"installed", "absent", "unknown"}
        forbidden = {"supported", "active", "live", "certified", "verified"}
        for member in core_cli.ADAPTERS:
            with self.subTest(member=member):
                result = core_cli.detect(member, REPO_ROOT)
                self.assertIn(result["status"], valid)
                self.assertNotIn(result["status"], forbidden)
                self.assertIsInstance(result["method"], str)
                self.assertTrue(result["method"])
                self.assertIsInstance(result["evidence"], dict)




# ---------------------------------------------------------------------------
# Contract-hardening edge coverage (adversarial paths: detector exceptions,
# invalid verdict quarantine, probe races, contract drift without activation).
# Merged from the independent review pass; uses mocked host runners so it
# never executes a real host binary.
# ---------------------------------------------------------------------------

_ORIG_RUN = core_cli._run

FAKE_BIN_ROOT = "C:/cosmos-fake-hosts"


def _run_result(args, *, rc=0, stdout="", stderr="", error=None):
    return {
        "command": list(args),
        "cwd": None,
        "rc": rc,
        "stdout": stdout,
        "stderr": stderr,
        "elapsed": 0.001,
        "error": error,
    }


class FakeHost:
    """A fake CLI host: ``which`` resolves one binary, ``_run`` intercepts
    its invocations (version + registered probe outputs) and delegates every
    other command (git, etc.) to the real runner."""

    def __init__(self, binary, *, version="cosmos-fake-host 9.9.9",
                 version_rc=0, outputs=None):
        self.binary = binary
        self.path = f"{FAKE_BIN_ROOT}/{binary}"
        self.version = version
        self.version_rc = version_rc
        self.outputs = dict(outputs or {})

    def which(self, name):
        return self.path if name == self.binary else None

    def run(self, args, *, cwd=None, timeout=30):
        if str(args[0]) == self.path:
            rest = tuple(str(a) for a in args[1:])
            if rest == ("--version",):
                return _run_result(args, rc=self.version_rc,
                                   stdout="" if self.version_rc else self.version,
                                   stderr="" if self.version_rc == 0 else "version failed")
            if rest in self.outputs:
                rc, out = self.outputs[rest]
                return _run_result(args, rc=rc, stdout=out)
            return _run_result(args, rc=1, stderr="fake host: unsupported command")
        return _ORIG_RUN(args, cwd=cwd, timeout=timeout)


@contextlib.contextmanager
def host_installed(host):
    with mock.patch.object(core_cli, "_which", host.which), \
            mock.patch.object(core_cli, "_known_install_paths", lambda names: []), \
            mock.patch.object(core_cli, "_run", host.run):
        yield host


@contextlib.contextmanager
def host_absent():
    with mock.patch.object(core_cli, "_which", lambda name: None), \
            mock.patch.object(core_cli, "_known_install_paths", lambda names: []):
        yield


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], check=True,
        capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout.strip()


def init_repo(root: Path) -> None:
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "cosmos-test@example.invalid")
    git(root, "config", "user.name", "Cosmos LC1.25 Tests")
    git(root, "config", "commit.gpgsign", "false")
    (root / "seed.txt").write_text("seed\n", encoding="utf-8")
    git(root, "add", "seed.txt")
    git(root, "commit", "-m", "seed")


def read_state(root: Path) -> dict:
    path = root / core_cli.STATE_REL
    assert path.is_file(), f"state file missing at {path}"
    return json.loads(path.read_text(encoding="utf-8"))


class RootCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="lc125-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


# ---------------------------------------------------------------------------
# Seam contract
# ---------------------------------------------------------------------------


class CoreCliSeamContractTests(RootCase):
    def test_family_and_member_list_are_exactly_the_lc125_contract(self):
        self.assertEqual(core_cli.FAMILY, "core-cli")
        self.assertEqual(core_cli.WORK_UNIT, "LC1.25")
        self.assertEqual(
            core_cli.PLAN_REL,
            "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md",
        )
        self.assertEqual(
            core_cli.ADAPTERS,
            [
                "claude-code",
                "agents-md",
                "codex-cli",
                "opencode",
                "gemini-cli",
                "gemini-styleguide",
                "aider",
                "goose",
                "amp",
                "devin",
            ],
        )
        self.assertEqual(set(core_cli.MEMBERS), set(core_cli.ADAPTERS))
        self.assertEqual(sorted(core_cli.LIFECYCLE_EVENTS), sorted(
            ["restart", "upgrade", "rebind", "host_installed", "host_removed"],
        ))

    def test_adapter_id_list_is_a_copy_not_the_live_list(self):
        ids = core_cli.adapter_id_list()
        self.assertEqual(ids, core_cli.ADAPTERS)
        self.assertIsNot(ids, core_cli.ADAPTERS)
        ids.append("phantom")
        self.assertEqual(core_cli.adapter_id_list(), core_cli.ADAPTERS)

    def test_every_member_target_matches_the_catalog(self):
        for adapter_id in core_cli.ADAPTERS:
            with self.subTest(adapter=adapter_id):
                check = core_cli._contract_check(core_cli.MEMBERS[adapter_id])
                self.assertEqual(check["problems"], [])

    def test_plan_document_is_present_at_the_repo_root(self):
        plan = core_cli._REPO_ROOT / core_cli.PLAN_REL
        self.assertTrue(plan.is_file(), f"master plan missing at {plan}")

    def test_unknown_adapter_rejected_by_every_seam_function(self):
        for call in (
            lambda: core_cli.detect("no-such-adapter", self.root),
            lambda: core_cli.activate("no-such-adapter", self.root),
            lambda: core_cli.bind("no-such-adapter", self.root),
            lambda: core_cli.probe("no-such-adapter", self.root),
            lambda: core_cli.lifecycle("no-such-adapter", self.root, "restart"),
            lambda: core_cli.health("no-such-adapter", self.root),
        ):
            with self.assertRaises(KeyError):
                call()


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


class CoreCliDetectionTests(RootCase):
    def test_absent_binary_is_deterministically_absent(self):
        with host_absent():
            out = core_cli.detect("claude-code", self.root)
        self.assertEqual(out["status"], "absent")
        self.assertEqual(out["method"], "binary-on-path+known-install-dirs")
        self.assertIsNone(out["evidence"]["found"])
        self.assertTrue(out["evidence"]["known_dirs_checked"])

    def test_healthy_identity_proves_installed_with_fingerprint(self):
        with host_installed(FakeHost("claude")):
            out = core_cli.detect("claude-code", self.root)
        self.assertEqual(out["status"], "installed")
        self.assertEqual(out["method"], "binary-on-path+version-identity")
        self.assertEqual(len(out["evidence"]["fingerprint"]), 64)

    def test_failing_identity_run_is_unknown_never_installed_or_absent(self):
        with host_installed(FakeHost("claude", version_rc=1)):
            out = core_cli.detect("claude-code", self.root)
        self.assertEqual(out["status"], "unknown")
        self.assertEqual(out["method"], "binary-identity-unverified")

    def test_collision_prone_amp_requires_strict_identity(self):
        with host_installed(FakeHost("amp", version="unrelated-tool 1.0")):
            mismatch = core_cli.detect("amp", self.root)
        self.assertEqual(mismatch["status"], "unknown")
        self.assertEqual(mismatch["method"], "binary-identity-mismatch")
        self.assertIn("expected_identity", mismatch["evidence"])

        with host_installed(FakeHost("amp", version="amp 2.0 (sourcegraph)")):
            match = core_cli.detect("amp", self.root)
        self.assertEqual(match["status"], "installed")

    def test_detection_exception_degrades_to_unknown_with_error_evidence(self):
        with mock.patch.object(
            core_cli, "_which",
            lambda name: f"{FAKE_BIN_ROOT}/claude" if name == "claude" else None,
        ), mock.patch.object(core_cli, "_run", side_effect=RuntimeError("boom")):
            out = core_cli.detect("claude-code", self.root)
        self.assertEqual(out["status"], "unknown")
        self.assertEqual(out["method"], "detection-error")
        self.assertIn("RuntimeError", out["evidence"]["error"])

    def test_invalid_detector_verdict_is_quarantined_as_unknown(self):
        bad = core_cli.MemberSpec(
            adapter_id="claude-code",
            label="Claude Code",
            native_path="CLAUDE.local.md",
            marker_namespace="CLAUDE",
            kind="cli",
            detect=lambda root: {"status": "banana"},
            probe=lambda root, det: {"consumed": None},
        )
        with mock.patch.dict(core_cli.MEMBERS, {"claude-code": bad}):
            out = core_cli.detect("claude-code", self.root)
        self.assertEqual(out["status"], "unknown")
        self.assertEqual(out["method"], "detection-invalid-verdict")

    def test_agents_md_reports_consumer_scan_not_a_binary_guess(self):
        with host_installed(FakeHost("codex")):
            out = core_cli.detect("agents-md", self.root)
        self.assertEqual(out["status"], "installed")
        self.assertIn("codex", out["evidence"]["consumers_found"])
        self.assertIn("continue", out["evidence"]["binaryless_consumers_not_machine_checkable"])

        with host_absent():
            absent = core_cli.detect("agents-md", self.root)
        self.assertEqual(absent["status"], "absent")
        self.assertEqual(absent["evidence"]["consumers_found"], [])

    def test_gemini_styleguide_never_binary_only(self):
        # installed: real extension surface enumerated via editor CLI
        with mock.patch.object(
            core_cli, "_list_editor_extensions",
            lambda: (["gemini.codeassist"], {"cli": "code", "path": "x", "count": 1}),
        ), mock.patch.object(core_cli, "_scan_extension_dirs", lambda subs: ([], 0)):
            out = core_cli.detect("gemini-styleguide", self.root)
        self.assertEqual(out["status"], "installed")
        self.assertEqual(out["method"], "editor-extension-inventory")
        self.assertTrue(any("gemini.codeassist" in m for m in out["evidence"]["matches"]))

        # absent: an enumerable surface with zero matches
        with mock.patch.object(
            core_cli, "_list_editor_extensions", lambda: ([], {"cli": "code", "count": 0}),
        ), mock.patch.object(core_cli, "_scan_extension_dirs", lambda subs: ([], 0)):
            out = core_cli.detect("gemini-styleguide", self.root)
        self.assertEqual(out["status"], "absent")

        # unknown: nothing could be enumerated at all
        with mock.patch.object(
            core_cli, "_list_editor_extensions", lambda: (None, {"cli": None}),
        ), mock.patch.object(core_cli, "_scan_extension_dirs", lambda subs: ([], 0)):
            out = core_cli.detect("gemini-styleguide", self.root)
        self.assertEqual(out["status"], "unknown")
        self.assertIn("no editor surface", out["evidence"]["reason"])

    def test_devin_cloud_agent_verdicts_from_real_local_surfaces(self):
        empty_home = self.root / "home"
        empty_home.mkdir()

        def no_surfaces():
            return (None, {"cli": None, "reason": "no editor CLI on PATH"})

        with mock.patch.object(core_cli, "_home", lambda: empty_home), \
                mock.patch.object(core_cli, "_list_editor_extensions", no_surfaces), \
                mock.patch.object(core_cli, "_scan_extension_dirs", lambda subs: ([], 0)), \
                mock.patch.object(core_cli, "_which", lambda name: None), \
                mock.patch.dict(os.environ):
            os.environ.pop("DEVIN_API_KEY", None)
            os.environ.pop("DEVIN_API_TOKEN", None)
            out = core_cli.detect("devin", self.root)
        self.assertEqual(out["status"], "unknown")
        self.assertIn("no local surface", out["evidence"]["reason"])

        with mock.patch.object(core_cli, "_home", lambda: empty_home), \
                mock.patch.object(core_cli, "_list_editor_extensions", no_surfaces), \
                mock.patch.object(core_cli, "_scan_extension_dirs", lambda subs: ([], 0)), \
                mock.patch.object(core_cli, "_which", lambda name: None), \
                mock.patch.dict(os.environ, {"DEVIN_API_KEY": "dk-test"}):
            out = core_cli.detect("devin", self.root)
        self.assertEqual(out["status"], "installed")
        self.assertIn("credential-env:DEVIN_API_KEY", out["evidence"]["signals"])

        with mock.patch.object(core_cli, "_home", lambda: empty_home), \
                mock.patch.object(
                    core_cli, "_list_editor_extensions",
                    lambda: ([], {"cli": "code", "count": 0}),
                ), \
                mock.patch.object(core_cli, "_scan_extension_dirs", lambda subs: ([], 0)), \
                mock.patch.object(core_cli, "_which", lambda name: None), \
                mock.patch.dict(os.environ):
            os.environ.pop("DEVIN_API_KEY", None)
            os.environ.pop("DEVIN_API_TOKEN", None)
            out = core_cli.detect("devin", self.root)
        self.assertEqual(out["status"], "absent")
        self.assertGreater(out["evidence"]["surfaces_enumerated"], 0)


# ---------------------------------------------------------------------------
# Activation
# ---------------------------------------------------------------------------


class CoreCliActivationTests(RootCase):
    def test_absent_host_writes_nothing_at_all(self):
        with host_absent():
            out = core_cli.activate("claude-code", self.root)
        self.assertEqual(out["action"], "noop")
        self.assertEqual(out["native_paths"], [])
        self.assertTrue(out["safe"])
        self.assertFalse((self.root / "CLAUDE.local.md").exists())
        self.assertFalse((self.root / core_cli.STATE_REL).exists())

    def test_unknown_host_writes_nothing_at_all(self):
        with mock.patch.object(
            core_cli, "_list_editor_extensions", lambda: (None, {"cli": None}),
        ), mock.patch.object(core_cli, "_scan_extension_dirs", lambda subs: ([], 0)):
            det = core_cli.detect("gemini-styleguide", self.root)
            out = core_cli.activate("gemini-styleguide", self.root)
        self.assertEqual(det["status"], "unknown")
        self.assertEqual(out["action"], "noop")
        self.assertFalse((self.root / ".gemini" / "styleguide.md").exists())
        self.assertFalse((self.root / core_cli.STATE_REL).exists())

    def test_installed_host_activates_and_records_state(self):
        with host_installed(FakeHost("claude")):
            out = core_cli.activate("claude-code", self.root)
        self.assertEqual(out["action"], "installed")
        self.assertTrue(out["safe"])
        self.assertIn("CLAUDE.local.md", out["native_paths"])

        doorway = self.root / "CLAUDE.local.md"
        text = doorway.read_text(encoding="utf-8")
        spec = core_cli.MEMBERS["claude-code"]
        self.assertIn(spec.start_marker, text)
        self.assertIn(spec.end_marker, text)

        state = read_state(self.root)
        member = state["members"]["claude-code"]
        self.assertEqual(member["status"], "activated")
        self.assertEqual(member["contract"]["work_unit"], "LC1.25")
        self.assertEqual(member["contract"]["family"], "core-cli")
        self.assertTrue(member["doorway"]["markers_ok"])
        self.assertEqual(member["detection"]["status"], "installed")

    def test_activation_is_idempotent(self):
        with host_installed(FakeHost("claude")):
            first = core_cli.activate("claude-code", self.root)
            doorway = self.root / "CLAUDE.local.md"
            first_bytes = doorway.read_bytes()
            second = core_cli.activate("claude-code", self.root)
            second_bytes = doorway.read_bytes()
        self.assertEqual(first["action"], "installed")
        self.assertEqual(second["action"], "noop")
        self.assertEqual(first_bytes, second_bytes)
        text = second_bytes.decode("utf-8")
        self.assertEqual(text.count(core_cli.MEMBERS["claude-code"].start_marker), 1)
        self.assertEqual(text.count(core_cli.MEMBERS["claude-code"].end_marker), 1)

    def test_existing_user_content_is_preserved_verbatim(self):
        doorway = self.root / "CLAUDE.local.md"
        doorway.write_text("# My local notes\n\nkeep me exactly\n", encoding="utf-8")
        with host_installed(FakeHost("claude")):
            out = core_cli.activate("claude-code", self.root)
            core_cli.activate("claude-code", self.root)
        text = doorway.read_text(encoding="utf-8")
        self.assertIn("# My local notes", text)
        self.assertIn("keep me exactly", text)
        spec = core_cli.MEMBERS["claude-code"]
        self.assertEqual(text.count(spec.start_marker), 1)
        self.assertEqual(out["action"], "installed")

    def test_half_written_marker_block_is_repaired_not_crashed(self):
        doorway = self.root / "CLAUDE.local.md"
        doorway.write_text(
            "# notes\n"
            + core_cli.MEMBERS["claude-code"].start_marker
            + "\npartial garbage from an interrupted write\n",
            encoding="utf-8",
        )
        with host_installed(FakeHost("claude")):
            out = core_cli.activate("claude-code", self.root)
        self.assertEqual(out["action"], "repaired")
        self.assertTrue(out["safe"])
        text = doorway.read_text(encoding="utf-8")
        spec = core_cli.MEMBERS["claude-code"]
        self.assertIn("# notes", text)
        self.assertIn("partial garbage from an interrupted write", text)
        self.assertEqual(text.count(spec.start_marker), 1)
        self.assertEqual(text.count(spec.end_marker), 1)
        self.assertIsNotNone(core_cli._extract_block(text, spec))

    def test_aider_config_merge_keeps_user_entries_and_is_idempotent(self):
        conf = self.root / ".aider.conf.yml"
        conf.write_text("read:\n  - USER.md\n", encoding="utf-8")
        with host_installed(FakeHost("aider")):
            out = core_cli.activate("aider", self.root)
            merged = conf.read_bytes()
            again = core_cli.activate("aider", self.root)
            stable = conf.read_bytes()
        self.assertEqual(out["action"], "installed")
        self.assertIn("USER.md", merged.decode("utf-8"))
        self.assertIn("CONVENTIONS.md", merged.decode("utf-8"))
        self.assertEqual(merged, stable)
        self.assertTrue((self.root / "CONVENTIONS.md").is_file())
        self.assertEqual(again["config"]["changed"], False)
        self.assertIn("already lists", again["config"]["detail"])

    def test_opencode_config_merge_preserves_user_keys_and_is_idempotent(self):
        cfg = self.root / "opencode.json"
        cfg.write_text(json.dumps({"model": "my-model"}), encoding="utf-8")
        with host_installed(FakeHost("opencode")):
            out = core_cli.activate("opencode", self.root)
            data = json.loads(cfg.read_text(encoding="utf-8"))
            merged_bytes = cfg.read_bytes()
            again = core_cli.activate("opencode", self.root)
            stable_bytes = cfg.read_bytes()
        self.assertEqual(out["action"], "installed")
        self.assertEqual(data["model"], "my-model")
        self.assertEqual(data["instructions"], ["OPENCODE.md"])
        self.assertEqual(merged_bytes, stable_bytes)
        self.assertEqual(again["config"]["changed"], False)

    def test_unparseable_opencode_config_is_left_byte_for_byte_untouched(self):
        cfg = self.root / "opencode.json"
        original = "// JSONC comment\n{ \"model\": \"m\", }\n"
        cfg.write_text(original, encoding="utf-8")
        with host_installed(FakeHost("opencode")):
            out = core_cli.activate("opencode", self.root)
        self.assertEqual(cfg.read_text(encoding="utf-8"), original)
        self.assertFalse(out["config"]["ok"])
        self.assertIn("left untouched", out["config"]["detail"])
        self.assertFalse(out["config"]["changed"])
        # the doorway itself still activated and nothing was destroyed
        self.assertTrue((self.root / "OPENCODE.md").is_file())
        self.assertEqual(read_state(self.root)["members"]["opencode"]["status"], "activated")

    def test_invalid_lifecycle_event_is_rejected(self):
        with self.assertRaises(ValueError):
            core_cli.lifecycle("claude-code", self.root, "self-destruct")


# ---------------------------------------------------------------------------
# Probe (live host consumption)
# ---------------------------------------------------------------------------


class CoreCliProbeTests(RootCase):
    def test_undetected_host_never_probes_and_says_so(self):
        with host_absent():
            out = core_cli.probe("claude-code", self.root)
        self.assertIsNone(out["consumed"])
        self.assertEqual(out["surface"], "not-detected")
        self.assertIn("cannot consume", out["evidence"]["gap"])

    def test_doorway_existence_is_not_consumption(self):
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            out = core_cli.probe("claude-code", self.root)
        # doorway exists, but Claude Code exposes no offline consumption
        # surface: the probe must say None with an explicit gap.
        self.assertIsNone(out["consumed"])
        self.assertTrue(out["evidence"]["doorway_present"])
        self.assertTrue(out["evidence"]["doorway_existence_is_not_consumption"])

    def test_codex_probe_proves_real_model_visible_consumption(self):
        spec = core_cli.MEMBERS["codex-cli"]
        host = FakeHost(
            "codex",
            outputs={("debug", "prompt-input"): (0, f"context:\n{spec.start_marker}\n")},
        )
        with host_installed(host):
            core_cli.activate("codex-cli", self.root)
            out = core_cli.probe("codex-cli", self.root)
        self.assertTrue(out["consumed"])
        self.assertIn("model-visible prompt", out["surface"])
        self.assertTrue(out["evidence"]["token_found_in_model_visible_prompt"])

    def test_codex_probe_reports_false_when_host_does_not_consume(self):
        host = FakeHost("codex", outputs={("debug", "prompt-input"): (0, "no cosmos here")})
        with host_installed(host):
            core_cli.activate("codex-cli", self.root)
            doorway = (self.root / "CODEX.md").is_file()
            out = core_cli.probe("codex-cli", self.root)
        self.assertTrue(doorway, "doorway must exist for this test to be meaningful")
        self.assertIs(out["consumed"], False)
        self.assertFalse(out["evidence"]["token_found_in_model_visible_prompt"])

    def test_codex_probe_run_failure_is_none_not_a_guess(self):
        host = FakeHost("codex", outputs={("debug", "prompt-input"): (1, "")})
        with host_installed(host):
            core_cli.activate("codex-cli", self.root)
            out = core_cli.probe("codex-cli", self.root)
        self.assertIsNone(out["consumed"])
        self.assertIn("not observable", out["evidence"]["gap"])

    def test_probe_downgrades_true_when_doorway_vanishes_mid_race(self):
        spec = core_cli.MEMBERS["codex-cli"]
        host = FakeHost(
            "codex",
            outputs={("debug", "prompt-input"): (0, f"{spec.start_marker}\n")},
        )
        with host_installed(host):
            core_cli.activate("codex-cli", self.root)
            with mock.patch.object(
                core_cli, "_doorway_ok", side_effect=[True, False]
            ):
                out = core_cli.probe("codex-cli", self.root)
        self.assertIsNone(out["consumed"])
        self.assertIn("doorway vanished", out["evidence"]["gap"])

    def test_opencode_probe_config_resolution_alone_is_not_consumption(self):
        host = FakeHost("opencode")
        with host_installed(host), mock.patch.object(
            core_cli, "_opencode_db_path", lambda: self.root / "no-state.db"
        ):
            core_cli.activate("opencode", self.root)
            cfg_path = str((self.root / "opencode.json").resolve())
            host.outputs[("debug", "config")] = (
                0,
                json.dumps([{"path": cfg_path,
                             "info": {"instructions": ["OPENCODE.md"]}}]),
            )
            out = core_cli.probe("opencode", self.root)
        # resolved pointer + no content blob -> None with explicit gap
        self.assertIsNone(out["consumed"])
        self.assertTrue(out["evidence"]["config_pointer_resolved"])
        self.assertIn("is not consumption", out["evidence"]["gap"])
        self.assertIn("receipt", out)

    def test_opencode_probe_gap_when_config_not_resolved(self):
        host = FakeHost("opencode")
        with host_installed(host), mock.patch.object(
            core_cli, "_opencode_db_path", lambda: self.root / "no-state.db"
        ):
            core_cli.activate("opencode", self.root)
            host.outputs[("debug", "config")] = (0, "[]")
            out = core_cli.probe("opencode", self.root)
        self.assertIsNone(out["consumed"])
        self.assertIn("does not reference OPENCODE.md", out["evidence"]["gap"])

    def test_aider_probe_reads_the_real_prompt_dump(self):
        spec = core_cli.MEMBERS["aider"]
        host = FakeHost(
            "aider",
            outputs={("--show-prompts",): (0, f"system:\n{spec.start_marker}\n")},
        )
        with host_installed(host):
            core_cli.activate("aider", self.root)
            out = core_cli.probe("aider", self.root)
        self.assertTrue(out["consumed"])
        self.assertIn("system prompt dump", out["surface"])

    def test_agents_md_probe_via_real_consumer_surface(self):
        spec = core_cli.MEMBERS["agents-md"]
        host = FakeHost(
            "codex",
            outputs={("debug", "prompt-input"): (0, f"{spec.start_marker}\n")},
        )
        with host_installed(host):
            core_cli.activate("agents-md", self.root)
            out = core_cli.probe("agents-md", self.root)
        self.assertTrue(out["consumed"])
        self.assertIn("model-visible prompt", out["surface"])
        self.assertTrue((self.root / "AGENTS.md").is_file())

    def test_probe_records_last_probe_in_state(self):
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            core_cli.probe("claude-code", self.root)
            member = read_state(self.root)["members"]["claude-code"]
        self.assertIsNotNone(member["last_probe"])
        self.assertIn("probed_at", member["last_probe"])


# ---------------------------------------------------------------------------
# Bind
# ---------------------------------------------------------------------------


class CoreCliBindTests(RootCase):
    def test_unbound_root_reports_value_or_reason_for_every_fact(self):
        out = core_cli.bind("claude-code", self.root)
        self.assertFalse(out["bound"])
        facts = out["binding"]
        self.assertFalse(facts["health"]["state_ok"])
        self.assertFalse(facts["health"]["doorway_ok"])
        self.assertIn("reason", facts["world"])
        self.assertTrue(facts["repo"].get("root") or facts["repo"].get("reason"))
        self.assertTrue(facts["head"].get("sha") or facts["head"].get("reason"))
        self.assertIsNone(facts["plan"]["path"])
        self.assertIn("reason", facts["plan"])
        self.assertEqual(facts["work_unit"]["id"], "LC1.25")
        self.assertEqual(facts["freshness"]["ttl_seconds"], core_cli.BINDING_TTL_SECONDS)
        self.assertFalse(facts["freshness"]["stale"])

    def test_activation_alone_is_not_binding_without_a_world(self):
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            out = core_cli.bind("claude-code", self.root)
            member = read_state(self.root)["members"]["claude-code"]
        self.assertFalse(out["bound"])  # no cosmos.environment.json at root
        self.assertTrue(out["binding"]["health"]["doorway_ok"])
        self.assertTrue(out["binding"]["health"]["state_ok"])
        self.assertFalse(member["bound"])
        self.assertIn("binding", member)

    def test_bound_requires_world_doorway_and_state_together(self):
        import tools.cosmos_session_start as css

        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            (self.root / "cosmos.environment.json").write_text(
                "{}\n", encoding="utf-8"
            )
            world = {
                "bound": True,
                "environment": "cosmos:environment:developer:test",
                "stale": False,
                "head": "deadbeef",
            }
            with mock.patch.object(css, "world_facts", return_value=dict(world)):
                out = core_cli.bind("claude-code", self.root)
            self.assertTrue(out["bound"])

            # world unbound -> still not bound, even with doorway + state OK
            world["bound"] = False
            with mock.patch.object(css, "world_facts", return_value=dict(world)):
                still = core_cli.bind("claude-code", self.root)
            self.assertFalse(still["bound"])

            # doorway destroyed -> not bound, even with a bound world
            (self.root / "CLAUDE.local.md").unlink()
            world["bound"] = True
            with mock.patch.object(css, "world_facts", return_value=dict(world)):
                gone = core_cli.bind("claude-code", self.root)
            self.assertFalse(gone["bound"])
            self.assertFalse(gone["binding"]["health"]["doorway_ok"])


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


class CoreCliLifecycleTests(RootCase):
    def test_host_installed_without_host_does_not_activate(self):
        with host_absent():
            out = core_cli.lifecycle("claude-code", self.root, "host_installed")
        self.assertFalse(out["activated"])
        self.assertIn("not installed", out["reason"])
        self.assertFalse((self.root / "CLAUDE.local.md").exists())
        self.assertFalse((self.root / core_cli.STATE_REL).exists())

    def test_host_installed_auto_activates_a_newly_detected_host(self):
        with host_installed(FakeHost("claude")):
            out = core_cli.lifecycle("claude-code", self.root, "host_installed")
        self.assertTrue(out["activated"])
        self.assertTrue(out["auto_triggered"])
        self.assertEqual(out["activation"]["action"], "installed")
        self.assertTrue((self.root / "CLAUDE.local.md").is_file())

    def test_host_removed_keeps_doorway_while_host_still_present(self):
        with host_installed(FakeHost("claude")):
            core_cli.lifecycle("claude-code", self.root, "host_installed")
            out = core_cli.lifecycle("claude-code", self.root, "host_removed")
        self.assertFalse(out["withdrawn"])
        self.assertIn("still detected", out["reason"])
        self.assertTrue((self.root / "CLAUDE.local.md").is_file())

    def test_host_removed_withdraws_safely_and_keeps_user_content(self):
        doorway = self.root / "CLAUDE.local.md"
        doorway.write_text("# user notes\n", encoding="utf-8")
        with host_installed(FakeHost("claude")):
            core_cli.lifecycle("claude-code", self.root, "host_installed")
        with host_absent():
            out = core_cli.lifecycle("claude-code", self.root, "host_removed")
        self.assertTrue(out["withdrawn"])
        text = doorway.read_text(encoding="utf-8")
        self.assertIn("# user notes", text)
        self.assertNotIn(core_cli.MEMBERS["claude-code"].start_marker, text)
        member = read_state(self.root)["members"]["claude-code"]
        self.assertEqual(member["status"], "withdrawn")
        self.assertFalse(member["bound"])
        self.assertIsNone(member["last_probe"])

    def test_restart_refreshes_binding_without_invalidating_probe(self):
        with host_installed(FakeHost("claude")):
            core_cli.lifecycle("claude-code", self.root, "host_installed")
            out = core_cli.lifecycle("claude-code", self.root, "restart")
        self.assertTrue(out["ok"])
        self.assertTrue(out["binding_refreshed"])
        self.assertFalse(out["probe_invalidated_by_host_change"])
        self.assertTrue(out["doorway"]["present"])
        self.assertTrue(out["doorway"]["markers_ok"])

    def test_upgrade_invalidates_certification_when_host_fingerprint_changes(self):
        host = FakeHost("claude")
        with host_installed(host):
            core_cli.activate("claude-code", self.root)
            core_cli.probe("claude-code", self.root)  # certification evidence
            host.version = "cosmos-fake-host 9.9.10"  # the host upgrades
            out = core_cli.lifecycle("claude-code", self.root, "upgrade")
        self.assertTrue(out["ok"])
        self.assertTrue(out["host_changed"])
        self.assertNotEqual(out["previous_fingerprint"], out["current_fingerprint"])
        self.assertTrue(out["probe_invalidated"])
        member = read_state(self.root)["members"]["claude-code"]
        self.assertTrue(member["last_probe"]["stale"])
        self.assertIn("host upgraded", member["last_probe"]["stale_reason"])

    def test_rebind_reactivates_a_present_installed_host(self):
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            out = core_cli.lifecycle("claude-code", self.root, "rebind")
        self.assertTrue(out["ok"])
        self.assertIn("activation", out)
        self.assertIn(out["activation"]["action"], {"installed", "noop", "repaired"})


# ---------------------------------------------------------------------------
# Health (permanent regression probe)
# ---------------------------------------------------------------------------


class CoreCliHealthTests(RootCase):
    def test_never_activated_members_do_not_regress_on_any_root(self):
        for adapter_id in core_cli.ADAPTERS:
            with self.subTest(adapter=adapter_id):
                out = core_cli.health(adapter_id, self.root)
                self.assertFalse(out["regression"], out["detail"])
                self.assertIn("not activated", out["detail"])

    def test_clean_activation_reports_no_regression(self):
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            core_cli.bind("claude-code", self.root)
            out = core_cli.health("claude-code", self.root)
        self.assertFalse(out["regression"], out["detail"])
        self.assertIn("doorway content matches current render", out["detail"])
        self.assertIn("host identity unchanged", out["detail"])

    def test_missing_doorway_after_activation_is_a_regression(self):
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            core_cli.bind("claude-code", self.root)
            (self.root / "CLAUDE.local.md").unlink()
            out = core_cli.health("claude-code", self.root)
        self.assertTrue(out["regression"])
        self.assertIn("activated doorway file is missing", out["detail"])

    def test_host_disappearance_invalidates_stale_certification(self):
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            core_cli.bind("claude-code", self.root)
        with host_absent():
            out = core_cli.health("claude-code", self.root)
        self.assertTrue(out["regression"])
        self.assertIn("host changed", out["detail"])
        self.assertIn("certification stale", out["detail"])

    def test_contract_drift_is_a_regression_even_without_activation(self):
        with mock.patch.object(core_cli, "ADAPTERS", [*core_cli.ADAPTERS, "phantom"]):
            out = core_cli.health("claude-code", self.root)
        self.assertTrue(out["regression"])
        self.assertIn("drifted", out["detail"])

    def test_stale_binding_requires_rebind(self):
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            core_cli.bind("claude-code", self.root)
        state_path = self.root / core_cli.STATE_REL
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["members"]["claude-code"]["binding"]["freshness"]["collected_at"] = (
            "2020-01-01T00:00:00.000000Z"
        )
        state_path.write_text(json.dumps(state), encoding="utf-8")
        out = core_cli.health("claude-code", self.root)
        self.assertTrue(out["regression"])
        self.assertIn("binding stale", out["detail"])
        self.assertIn("rebind required", out["detail"])

    def test_head_drift_invalidates_binding(self):
        init_repo(self.root)
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            core_cli.bind("claude-code", self.root)
            head_before = git(self.root, "rev-parse", "HEAD")
            git(self.root, "commit", "--allow-empty", "-m", "advance")
            head_after = git(self.root, "rev-parse", "HEAD")
            self.assertNotEqual(head_before, head_after)
            out = core_cli.health("claude-code", self.root)
        self.assertTrue(out["regression"])
        self.assertIn("HEAD drift", out["detail"])

    def test_half_written_doorway_is_a_regression(self):
        spec = core_cli.MEMBERS["claude-code"]
        with host_installed(FakeHost("claude")):
            core_cli.activate("claude-code", self.root)
            core_cli.bind("claude-code", self.root)
            doorway = self.root / "CLAUDE.local.md"
            doorway.write_text(
                doorway.read_text(encoding="utf-8").replace(spec.end_marker, ""),
                encoding="utf-8",
            )
            out = core_cli.health("claude-code", self.root)
        self.assertTrue(out["regression"])
        self.assertIn("markers missing or half-written", out["detail"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
