"""LC1.30 activation tests for the cloud coding environments family.

Focused suite for ``tools/adapter_families/cloud_coding.py`` (the six
cloud/remote coding environments: cursor-server, github-codespaces, gitpod,
replit-agent, swe-bench, openhands).

Run with:

    python -m unittest runtime.tests.test_adapter_family_cloud_coding_activation -v

Guarantees exercised here:

* deterministic installed/absent/unknown detection from real config surfaces,
  env indicators, home markers and machine markers - with the family's own
  doorway files excluded from detection (no self-fulfilling detection);
* ``unknown`` can never become supported: activation refuses, health fails
  closed, probe reports ``consumed: None``;
* absent environments are never written to (no unconditional doorway writes);
* activation is idempotent, non-destructive, and honest about refusals;
* binding is read-only (no obligation-ledger writes, no doorway writes);
* the LIVE PROBE reports ``consumed: None`` whenever the cloud host is not
  observably live and receipted - presence is never presented as consumption;
* lifecycle handles host install/remove/restart/upgrade/rebind, and never
  writes for a removed host;
* the permanent regression probe (health) goes red exactly when a member
  cannot be trusted.

No network I/O anywhere; all fixtures are temp directories.
"""
from __future__ import annotations

import hashlib
import json
import os
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tools.adapter_families import cloud_coding as cc
from tools.cosmos15_operator import bootstrap_developer_project
from tools.cosmos_project_adapters import get_adapter

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "catalogs" / "adapters.json"

ENV_EXACT_KEYS = {"CODESPACES", "REPL_ID", "REPL_SLUG"}
ENV_PREFIXES = (
    "CURSOR_",
    "CODESPACES_",
    "GITPOD_",
    "REPLIT_",
    "SWE_BENCH",
    "SWEBENCH",
    "OPENHANDS",
)

# One live env indicator per member: in a controlled environment the host's
# own environment variables are present exactly as a real host sets them.
ENV_CASES = {
    "cursor-server": ("CURSOR_REMOTE", "1"),
    "github-codespaces": ("CODESPACES", "true"),
    "gitpod": ("GITPOD_WORKSPACE_ID", "ws-1"),
    "replit-agent": ("REPL_ID", "repl-1"),
    "swe-bench": ("SWE_BENCH_TASK", "task-1"),
    "openhands": ("OPENHANDS_SESSION", "s-1"),
}

# ---------------------------------------------------------------------------
# G4 recensus: mechanism verification for dim6 (actual host consumption).
# Verified against vendor/ecosystem documentation on 2026-09-28.
#
# PROVEN members: the catalog path itself is a documented host input, so a
# remote-less controlled emulation of that documented consumption is a
# legitimate compatibility environment (never a cloud-side run - the residual
# is always disclosed in the evidence).
#
# GAP members: no documented host reader exists for the doorway path at all;
# emulating one would invent host behavior, which is faking. dim6 stays open
# with the precise reason below (host absence itself is NOT the failure).
# ---------------------------------------------------------------------------

MECHANISM_PROOF: dict[str, dict[str, str]] = {
    "cursor-server": {
        "consumer": "emu-cursor-server/environment-json-config-loader@1",
        "citation": (
            "cursor.com/docs/cloud-agent/setup - 'Configuration in code with "
            "environment.json': commit .cursor/environment.json to the repo; "
            "Cursor cloud/headless environment provisioning reads it as config "
            "(verified 2026-09-28)"
        ),
    },
    "openhands": {
        "consumer": "emu-openhands/instructions-loader@1",
        "citation": (
            "OpenHands custom instructions: 'provide custom instructions to the "
            "agent by creating an .openhands/instructions.md file in the "
            "repository' (OpenHands GitHub Action guides + ecosystem tooling "
            "such as ortus-boxlang/skills; verified 2026-09-28)"
        ),
    },
}

MECHANISM_GAP: dict[str, dict[str, str]] = {
    "github-codespaces": {
        "consumer": "",
        "citation": (
            "docs.github.com devcontainer introduction (verified 2026-09-28): "
            "container creation reads devcontainer.json (or .devcontainer.json) "
            "only - no documented consumer of .devcontainer/cosmos-context.md; "
            "this repo has no devcontainer.json; no local devcontainer CLI or "
            "codespace exists and network use is forbidden for probes. Catalog "
            "mechanism 'reads .devcontainer/ on container creation' is a "
            "truth-drift candidate for LC3.2."
        ),
    },
    "gitpod": {
        "consumer": "",
        "citation": (
            "Gitpod/Ona .gitpod.yml reference (verified 2026-09-28): the "
            "workspace configuration surface is .gitpod.yml + .gitpod.Dockerfile "
            "only - no documented reader of .gitpod/cosmos.md; host tooling "
            "(gp/gitpod CLI) absent locally. Catalog mechanism 'reads .gitpod/ "
            "directory' is a truth-drift candidate for LC3.2."
        ),
    },
    "replit-agent": {
        "consumer": "",
        "citation": (
            "docs.replit.com Agent docs (verified 2026-09-28): the Agent prompt "
            "file is the repository-root replit.md; .replit/agent.md appears "
            "only in third-party usage, never in vendor docs; host absent "
            "locally; additionally the native .replit config FILE occupies the "
            "target parent path. Catalog path is a truth-drift candidate for "
            "LC3.2."
        ),
    },
    "swe-bench": {
        "consumer": "",
        "citation": (
            "SWE-bench v5 CLI (github.com/swe-bench/SWE-bench, verified "
            "2026-09-28): consumes HuggingFace datasets and a dedicated "
            "swe-bench-tasks repo via --task-repo - no documented reader of a "
            ".swe-bench/ directory inside a target repository; the swebench "
            "package is not installed locally. Catalog mechanism 'reads "
            ".swe-bench/' is a truth-drift candidate for LC3.2."
        ),
    },
}


def _strip_indicator_env() -> None:
    for key in list(os.environ):
        if key in ENV_EXACT_KEYS or key.startswith(ENV_PREFIXES):
            os.environ.pop(key, None)


def _make_git_project(root: Path) -> None:
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "LC130 Test"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "lc130@example.invalid"], check=True, timeout=60)
    (root / "README.md").write_text("# LC130 fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True, timeout=60)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "initial"], check=True, timeout=60)


def _all_files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def _write_receipt(fixture_root: Path, adapter_id: str, *, drop: tuple[str, ...] = (), **overrides) -> dict:
    payload = {
        "adapter": adapter_id,
        "root": str(fixture_root),
        "surface": get_adapter(adapter_id).target,
        "source": "host",
        "host": "fixture-host",
        "consumer": "fixture-schema-consumer",
        "consumed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    payload.update(overrides)
    if "doorway_sha256" not in payload:
        doorway = fixture_root / get_adapter(adapter_id).target
        payload["doorway_sha256"] = hashlib.sha256(doorway.read_bytes()).hexdigest()
    for key in drop:
        payload.pop(key, None)
    directory = fixture_root / cc.RECEIPT_DIR
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{adapter_id}.json").write_text(json.dumps(payload), encoding="utf-8")
    return payload


def _controlled_consume(adapter_id: str, root: Path) -> dict:
    """Run the documented consumption of the doorway in a controlled,
    remote-less compatibility environment and emit a consumer-bound receipt.

    Only for members in MECHANISM_PROOF: the vendor/ecosystem-documented read
    of the exact doorway path is replicated locally (no network, no cloud
    host). The consumer performs the real load - it parses/reads the doorway
    through the host's documented config surface and asserts the doorway
    content is actually delivered - then writes a receipt bound to the exact
    bytes it consumed (doorway_sha256) under its own consumer identity.
    """
    spec = MECHANISM_PROOF[adapter_id]
    adapter = get_adapter(adapter_id)
    target = root / adapter.target
    if adapter_id == "cursor-server":
        # Documented: Cursor environment provisioning loads
        # .cursor/environment.json as environment config.
        cfg = json.loads(target.read_text(encoding="utf-8"))
        assert isinstance(cfg, dict), "environment config is not an object"
        assert isinstance(cfg.get("environment_id"), str) and cfg["environment_id"], "config load lost environment_id"
        assert isinstance(cfg.get("brief"), str), "config load lost the Cosmos brief"
        loaded_text = json.dumps(cfg, sort_keys=True)
    elif adapter_id == "openhands":
        # Documented: the agent's custom instructions are loaded from
        # .openhands/instructions.md.
        content = target.read_text(encoding="utf-8")
        assert adapter.start_marker in content and adapter.end_marker in content, (
            "instructions load did not receive the doorway block"
        )
        loaded_text = content
    else:  # pragma: no cover - guarded by MECHANISM_PROOF membership
        raise AssertionError(f"no controlled consumer for {adapter_id}")

    receipt = {
        "adapter": adapter_id,
        "root": str(root),
        "surface": adapter.target,
        "source": "harness",
        "host": spec["consumer"],
        "consumer": spec["consumer"],
        "consumed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "doorway_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "loaded_bytes": len(loaded_text.encode("utf-8")),
        "emulated_host": True,
        "network": False,
        "citation": spec["citation"],
    }
    directory = root / cc.RECEIPT_DIR
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{adapter_id}.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt


class CleanHostMixin:
    """Removes every host indicator so detection starts deterministic.

    Patches: ambient indicator env vars, the home tier (empty temp home),
    and the machine tier (no packages/binaries). Config tier stays real so
    fixtures can express it on disk.
    """

    def setUp(self) -> None:
        super().setUp()
        tmp = tempfile.TemporaryDirectory(prefix="lc130-")
        self.addCleanup(tmp.cleanup)
        self.scratch = Path(tmp.name)
        self.home = self.scratch / "home"
        self.home.mkdir()

        env_patcher = mock.patch.dict(os.environ, {}, clear=False)
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        _strip_indicator_env()

        for name, replacement in (
            ("_home_dir", lambda: self.home),
            ("_machine_indicators", lambda adapter_id: []),
        ):
            patcher = mock.patch.object(cc, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def new_root(self, name: str = "root") -> Path:
        root = self.scratch / name
        root.mkdir(parents=True, exist_ok=True)
        return root

    def bound_root(self, name: str = "world") -> Path:
        root = self.new_root(name)
        _make_git_project(root)
        bootstrap_developer_project(root, name="LC130 Fixture")
        return root

    # config-surface fixtures per member (never our own target file)
    def make_installed(self, root: Path, adapter_id: str) -> None:
        if adapter_id == "cursor-server":
            rules = root / ".cursor" / "rules"
            rules.mkdir(parents=True, exist_ok=True)
            (rules / "always.md").write_text("# cursor rules\n", encoding="utf-8")
        elif adapter_id == "github-codespaces":
            devcontainer = root / ".devcontainer"
            devcontainer.mkdir(parents=True, exist_ok=True)
            (devcontainer / "devcontainer.json").write_text("{}\n", encoding="utf-8")
        elif adapter_id == "gitpod":
            (root / ".gitpod.yml").write_text("tasks:\n  - init: echo hi\n", encoding="utf-8")
        elif adapter_id == "replit-agent":
            (root / "replit.nix").write_text("{ pkgs }: {}\n", encoding="utf-8")
        elif adapter_id == "openhands":
            holder = root / ".openhands"
            holder.mkdir(parents=True, exist_ok=True)
            (holder / "config.json").write_text("{}\n", encoding="utf-8")
        elif adapter_id == "swe-bench":
            # swe-bench has no repo config surface by design; express its
            # detection through the machine tier instead.
            patcher = mock.patch.object(
                cc,
                "_machine_indicators",
                side_effect=lambda aid: ["python:swebench"] if aid == "swe-bench" else [],
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        else:  # pragma: no cover - guards against a new member without a fixture
            raise AssertionError(f"no detection fixture for {adapter_id}")


# ---------------------------------------------------------------------------
# Seam contract + catalog congruence
# ---------------------------------------------------------------------------


class FamilySeamTests(CleanHostMixin, unittest.TestCase):
    def test_family_and_members_are_exact(self) -> None:
        self.assertEqual(cc.FAMILY, "cloud-coding")
        self.assertEqual(
            cc.ADAPTERS,
            ["cursor-server", "github-codespaces", "gitpod", "replit-agent", "swe-bench", "openhands"],
        )
        self.assertEqual(len(set(cc.ADAPTERS)), 6)

    def test_members_exist_in_the_read_only_catalog_and_targets_match(self) -> None:
        catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(catalog["adapters"]), 57, "catalog must stay 57")
        for adapter_id in cc.ADAPTERS:
            self.assertIn(adapter_id, catalog["adapters"])
            self.assertEqual(
                get_adapter(adapter_id).target,
                catalog["adapters"][adapter_id]["target"],
                f"central and catalog target disagree for {adapter_id}",
            )

    def test_detect_shape_is_exact_and_absent_on_a_clean_root(self) -> None:
        root = self.new_root()
        for adapter_id in cc.ADAPTERS:
            result = cc.detect(adapter_id, root)
            self.assertEqual(set(result), {"status", "method", "evidence"})
            self.assertIn(result["status"], {"installed", "absent", "unknown"})
            self.assertIsInstance(result["method"], str)
            self.assertIsInstance(result["evidence"], dict)
            self.assertEqual(
                set(result["evidence"]["tiers"]), {"env", "config", "home", "machine"}
            )

    def test_activate_probe_health_bind_shapes(self) -> None:
        root = self.new_root()
        activation = cc.activate("gitpod", root)
        self.assertTrue({"action", "native_paths", "safe"} <= set(activation))
        self.assertIn(activation["action"], {"installed", "repaired", "noop"})
        probe_result = cc.probe("gitpod", root)
        self.assertTrue({"consumed", "surface", "evidence"} <= set(probe_result))
        self.assertIn(probe_result["consumed"], {True, False, None})
        self.assertIsInstance(probe_result["surface"], str)
        health_result = cc.health("gitpod", root)
        self.assertTrue({"regression", "detail"} <= set(health_result))
        binding_result = cc.bind("gitpod", root)
        self.assertTrue({"bound", "binding"} <= set(binding_result))

    def test_non_member_adapter_ids_raise_key_error(self) -> None:
        root = self.new_root()
        for fn in (cc.detect, cc.activate, cc.probe, cc.health, cc.bind):
            with self.assertRaises(KeyError):
                fn("claude-code", root)
        with self.assertRaises(KeyError):
            cc.lifecycle("claude-code", root, "restart")

    def test_module_never_self_certifies_and_never_touches_the_ledger(self) -> None:
        source = (ROOT / "tools" / "adapter_families" / "cloud_coding.py").read_text(encoding="utf-8")
        for forbidden in (
            "auto_certify(",
            "certify(",
            "governance/obligations/ledger",
            ".sync(",
            ".write_text(",
            ".mkdir(",
            "makedirs",
        ):
            self.assertNotIn(forbidden, source, f"forbidden token in family module: {forbidden}")


# ---------------------------------------------------------------------------
# DETECT
# ---------------------------------------------------------------------------


class DetectTests(CleanHostMixin, unittest.TestCase):
    def test_all_members_absent_on_a_clean_root_and_deterministic(self) -> None:
        root = self.new_root()
        for adapter_id in cc.ADAPTERS:
            first = cc.detect(adapter_id, root)
            second = cc.detect(adapter_id, root)
            self.assertEqual(first, second, f"non-deterministic detection for {adapter_id}")
            self.assertEqual(first["status"], "absent", adapter_id)
            self.assertEqual(first["method"], "none", adapter_id)

    def test_config_surfaces_detect_installed(self) -> None:
        expected_prefix = {
            "cursor-server": "config:",
            "github-codespaces": "config:",
            "gitpod": "config:",
            "replit-agent": "config:",
            "openhands": "config:",
        }
        for adapter_id, prefix in expected_prefix.items():
            with self.subTest(adapter_id=adapter_id):
                root = self.new_root(f"cfg-{adapter_id}")
                self.make_installed(root, adapter_id)
                result = cc.detect(adapter_id, root)
                self.assertEqual(result["status"], "installed", adapter_id)
                self.assertTrue(result["method"].startswith(prefix), result["method"])
                # other members stay absent
                for other in cc.ADAPTERS:
                    if other != adapter_id:
                        self.assertEqual(cc.detect(other, root)["status"], "absent", other)

    def test_env_indicators_detect_installed_and_falsy_values_do_not(self) -> None:
        for adapter_id, (key, value) in ENV_CASES.items():
            with self.subTest(adapter_id=adapter_id):
                root = self.new_root(f"env-{adapter_id}")
                with mock.patch.dict(os.environ, {key: value}):
                    result = cc.detect(adapter_id, root)
                self.assertEqual(result["status"], "installed", adapter_id)
                self.assertEqual(result["method"], f"env:{key}", adapter_id)
        # truthiness: an explicit false value is not an indicator
        root = self.new_root("env-falsy")
        with mock.patch.dict(os.environ, {"CODESPACES": "false"}):
            self.assertEqual(cc.detect("github-codespaces", root)["status"], "absent")

    def test_home_markers_detect_installed(self) -> None:
        (self.home / ".cursor-server").mkdir()
        root = self.new_root()
        result = cc.detect("cursor-server", root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "home:~/.cursor-server")

    def test_machine_markers_detect_installed(self) -> None:
        root = self.new_root()
        with mock.patch.object(
            cc, "_machine_indicators",
            side_effect=lambda aid: ["python:swebench"] if aid == "swe-bench" else [],
        ):
            result = cc.detect("swe-bench", root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "python:swebench")

    def test_own_doorway_files_never_count_as_detection_evidence(self) -> None:
        # Write only each member's own activation target: detection must
        # stay absent (self-fulfilling detection is forbidden).
        for adapter_id in cc.ADAPTERS:
            with self.subTest(adapter_id=adapter_id):
                root = self.new_root(f"self-{adapter_id}")
                target = root / get_adapter(adapter_id).target
                target.parent.mkdir(parents=True, exist_ok=True)
                if get_adapter(adapter_id).style == "json":
                    target.write_text("{}\n", encoding="utf-8")
                else:
                    target.write_text("# doorway\n", encoding="utf-8")
                result = cc.detect(adapter_id, root)
                self.assertEqual(result["status"], "absent", result)

    def test_inspection_failure_with_no_evidence_is_unknown(self) -> None:
        root = self.new_root()
        with mock.patch.object(cc, "_config_indicators", side_effect=OSError("simulated failure")):
            result = cc.detect("gitpod", root)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["method"], "error:config")
        self.assertTrue(any("simulated failure" in e for e in result["evidence"]["errors"]))

    def test_positive_evidence_beats_a_lower_tier_failure(self) -> None:
        root = self.new_root()
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            with mock.patch.object(cc, "_config_indicators", side_effect=OSError("simulated failure")):
                result = cc.detect("gitpod", root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "env:GITPOD_WORKSPACE_ID")


# ---------------------------------------------------------------------------
# INSTALL/REPAIR
# ---------------------------------------------------------------------------


class ActivateTests(CleanHostMixin, unittest.TestCase):
    def test_absent_environment_is_never_written_to(self) -> None:
        root = self.new_root()
        before = _all_files(root)
        for adapter_id in cc.ADAPTERS:
            result = cc.activate(adapter_id, root)
            self.assertEqual(result["action"], "noop", adapter_id)
            self.assertTrue(result["safe"], adapter_id)
            self.assertEqual(result["native_paths"], [], adapter_id)
            self.assertIn("not detected", result["reason"], adapter_id)
        self.assertEqual(_all_files(root), before, "absent environments must not be written to")

    def test_unknown_environment_is_never_written_to(self) -> None:
        root = self.new_root()
        before = _all_files(root)
        with mock.patch.object(cc, "_config_indicators", side_effect=OSError("boom")):
            for adapter_id in cc.ADAPTERS:
                result = cc.activate(adapter_id, root)
                self.assertEqual(result["action"], "noop", adapter_id)
                self.assertTrue(result["safe"], adapter_id)
                self.assertEqual(result["native_paths"], [], adapter_id)
        self.assertEqual(_all_files(root), before)

    def test_detected_but_unbound_world_refuses_without_writes(self) -> None:
        root = self.new_root()
        self.make_installed(root, "gitpod")
        before = _all_files(root)
        result = cc.activate("gitpod", root)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertIn("unbound", result["reason"])
        self.assertEqual(_all_files(root), before)

    def test_activation_creates_doorway_then_is_idempotent(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        first = cc.activate("gitpod", root)
        self.assertEqual(first["action"], "installed")
        self.assertTrue(first["safe"])
        self.assertEqual(first["native_paths"], [".gitpod/cosmos.md"])
        target = root / ".gitpod" / "cosmos.md"
        self.assertTrue(target.is_file())
        text = target.read_text(encoding="utf-8")
        adapter = get_adapter("gitpod")
        self.assertIn(adapter.start_marker, text)
        self.assertIn(adapter.end_marker, text)

        snapshot_after_first = _all_files(root)
        second = cc.activate("gitpod", root)
        self.assertEqual(second["action"], "noop")
        self.assertTrue(second["safe"])
        self.assertEqual(_all_files(root), snapshot_after_first)

    def test_foreign_markdown_content_is_repaired_additively(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        target = root / ".gitpod" / "cosmos.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# my own gitpod notes\n", encoding="utf-8")
        result = cc.activate("gitpod", root)
        self.assertEqual(result["action"], "repaired")
        self.assertTrue(result["safe"])
        text = target.read_text(encoding="utf-8")
        self.assertIn("# my own gitpod notes", text, "existing user content must survive")
        adapter = get_adapter("gitpod")
        self.assertIn(adapter.start_marker, text)

    def test_incomplete_marker_block_is_refused_unchanged(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        target = root / ".gitpod" / "cosmos.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        broken = get_adapter("gitpod").start_marker + "\npartial block\n"
        target.write_text(broken, encoding="utf-8")
        result = cc.activate("gitpod", root)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertIn("incomplete", result["reason"])
        self.assertEqual(target.read_text(encoding="utf-8"), broken, "broken file must stay untouched")
        health_result = cc.health("gitpod", root)
        self.assertTrue(health_result["regression"], "an unrepairable doorway must surface as a regression")

    def test_foreign_json_at_cursor_server_target_is_refused(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "cursor-server")
        target = root / ".cursor" / "environment.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        result = cc.activate("cursor-server", root)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertIn("refusing to overwrite", result["reason"])
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"theme": "dark"})
        health_result = cc.health("cursor-server", root)
        self.assertTrue(health_result["regression"])
        self.assertIn("foreign json", health_result["detail"])

    def test_json_with_cosmos_shape_is_refreshed_in_place(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "cursor-server")
        target = root / ".cursor" / "environment.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"version": "1.0", "environment_id": "cosmos:stale"}), encoding="utf-8")
        result = cc.activate("cursor-server", root)
        self.assertIn(result["action"], {"noop", "repaired"})
        self.assertTrue(result["safe"])
        data = json.loads(target.read_text(encoding="utf-8"))
        manifest = json.loads((root / "cosmos.environment.json").read_text(encoding="utf-8"))
        self.assertEqual(data["environment_id"], manifest["environment_id"])
        self.assertNotIn("stale", data["environment_id"])

    def test_replit_native_config_file_blocks_the_target_parent_path(self) -> None:
        # Honest gap: the catalog target is `.replit/agent.md`, but a real
        # Replit project stores its config in a `.replit` FILE, which cannot
        # coexist with the `.replit/` directory. Activation must refuse
        # without destroying user config, and health must flag it.
        root = self.bound_root()
        (root / ".replit").write_text('entrypoint = "main.py"\n', encoding="utf-8")
        before = (root / ".replit").read_text(encoding="utf-8")
        result = cc.activate("replit-agent", root)
        self.assertEqual(cc.detect("replit-agent", root)["status"], "installed")
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertEqual((root / ".replit").read_text(encoding="utf-8"), before)
        health_result = cc.health("replit-agent", root)
        self.assertTrue(health_result["regression"], "the blocked doorway must surface")
        self.assertIn("missing", health_result["detail"])


# ---------------------------------------------------------------------------
# BIND
# ---------------------------------------------------------------------------


class BindTests(CleanHostMixin, unittest.TestCase):
    REQUIRED_BINDING_KEYS = {
        "world", "repo", "head", "plan", "wave", "work_unit",
        "obligations", "decisions", "health", "freshness",
    }

    def test_bound_world_produces_full_binding(self) -> None:
        root = self.bound_root()
        result = cc.bind("github-codespaces", root)
        self.assertTrue(result["bound"])
        binding = result["binding"]
        self.assertTrue(self.REQUIRED_BINDING_KEYS <= set(binding), set(binding))
        self.assertEqual(binding["work_unit"], "LC1.30")
        self.assertEqual(binding["family"], "cloud-coding")
        self.assertEqual(binding["plan"]["path"], cc.PLAN_PATH)
        self.assertTrue(binding["plan"]["path"].endswith("2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"))
        self.assertEqual(binding["repo"]["root"], str(root))
        self.assertRegex(binding["head"] or "", r"^[0-9a-f]{40}$")
        self.assertTrue(binding["freshness"]["computed_at"].endswith("Z"))
        self.assertFalse(binding["health"]["regression"])

    def test_bind_is_read_only_and_creates_no_files(self) -> None:
        root = self.bound_root()
        before = _all_files(root)
        cc.bind("github-codespaces", root)
        cc.bind("openhands", root)
        self.assertEqual(_all_files(root), before, "bind must never write")
        self.assertFalse(
            (root / "governance" / "obligations" / "ledger.jsonl").exists(),
            "bind must never create or touch the obligation ledger",
        )

    def test_unbound_root_binds_false_without_writes(self) -> None:
        root = self.new_root()
        before = _all_files(root)
        result = cc.bind("gitpod", root)
        self.assertFalse(result["bound"])
        self.assertTrue(self.REQUIRED_BINDING_KEYS <= set(result["binding"]))
        self.assertFalse(result["binding"]["world"]["bound"])
        self.assertEqual(_all_files(root), before)

    def test_binding_is_deterministic_except_for_freshness_timestamp(self) -> None:
        root = self.bound_root()
        first = cc.bind("gitpod", root)["binding"]
        second = cc.bind("gitpod", root)["binding"]
        first["freshness"].pop("computed_at")
        second["freshness"].pop("computed_at")
        self.assertEqual(first, second)


# ---------------------------------------------------------------------------
# LIVE PROBE
# ---------------------------------------------------------------------------


class ProbeTests(CleanHostMixin, unittest.TestCase):
    def test_absent_host_reports_consumed_none(self) -> None:
        root = self.new_root()
        for adapter_id in cc.ADAPTERS:
            result = cc.probe(adapter_id, root)
            self.assertIsNone(result["consumed"], adapter_id)
            self.assertIn("not reachable", result["evidence"]["reason"], adapter_id)

    def test_configured_but_not_running_host_reports_consumed_none(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])
        self.assertIn("presence, not consumption", result["evidence"]["reason"])
        self.assertFalse(result["evidence"]["live"])

    def test_live_host_without_doorway_reports_consumed_false(self) -> None:
        root = self.new_root()
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIs(result["consumed"], False)
        self.assertIn("doorway", result["evidence"]["reason"])

    def test_live_host_with_healthy_doorway_but_no_receipt_reports_none(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"], "presence without a host receipt is not consumption")
        self.assertIn("cannot prove", result["evidence"]["reason"])

    def test_live_host_with_fresh_host_receipt_reports_consumed_true(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        _write_receipt(root, "gitpod")
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIs(result["consumed"], True)
        self.assertTrue(result["evidence"]["receipt"]["valid"])
        self.assertIn("gitpod", result["surface"])

    def test_stale_receipt_fails_closed_to_none(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        stale = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat().replace("+00:00", "Z")
        _write_receipt(root, "gitpod", consumed_at=stale)
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])
        self.assertIn("stale", result["evidence"]["receipt"]["reason"])

    def test_future_receipt_fails_closed_to_none(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        _write_receipt(root, "gitpod", consumed_at=future)
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])
        self.assertIn("future", result["evidence"]["receipt"]["reason"])

    def test_receipt_for_wrong_root_or_adapter_fails_closed(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        other = self.new_root("elsewhere")
        _write_receipt(root, "gitpod", root=str(other))
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])
        self.assertIn("root mismatch", result["evidence"]["receipt"]["reason"])

        _write_receipt(root, "gitpod", adapter="github-codespaces")
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])
        self.assertIn("adapter mismatch", result["evidence"]["receipt"]["reason"])

    def test_receipt_without_host_identity_fails_closed(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        _write_receipt(root, "gitpod", source="handwritten", host="")
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])

    def test_unknown_detection_reports_consumed_none(self) -> None:
        root = self.new_root()
        with mock.patch.object(cc, "_config_indicators", side_effect=OSError("boom")):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])

    def test_receipt_without_sha_binding_fails_closed(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        _write_receipt(root, "gitpod", drop=("doorway_sha256",))
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])
        self.assertIn("doorway_sha256", result["evidence"]["receipt"]["reason"])

    def test_receipt_without_consumer_identity_fails_closed(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        _write_receipt(root, "gitpod", drop=("consumer",))
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            result = cc.probe("gitpod", root)
        self.assertIsNone(result["consumed"])
        self.assertIn("consumer identity", result["evidence"]["receipt"]["reason"])

    def test_doorway_edited_after_consumption_invalidates_receipt(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        _write_receipt(root, "gitpod")
        target = root / ".gitpod" / "cosmos.md"
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            before = cc.probe("gitpod", root)
        self.assertIs(before["consumed"], True)
        # The consumed bytes change after the host consumed them: the receipt
        # must stop attesting the current file content.
        target.write_text(target.read_text(encoding="utf-8") + "\nedited after consumption\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"GITPOD_WORKSPACE_ID": "ws-1"}):
            after = cc.probe("gitpod", root)
        self.assertIsNone(after["consumed"])
        self.assertIn("changed since consumption", after["evidence"]["receipt"]["reason"])


# ---------------------------------------------------------------------------
# G4 dim6: actual-host consumption proof (controlled environment or precise gap)
# ---------------------------------------------------------------------------


class ControlledConsumptionProofTests(CleanHostMixin, unittest.TestCase):
    """LC1.33 fanout G4: close dim6 per member in the appropriate controlled
    compatibility environment - vendor-corroborated mechanisms get a real
    remote-less consumption with a consumer-bound receipt; undocumented
    mechanisms stay honestly unproven (never faked)."""

    def test_proven_members_reach_consumed_true_in_controlled_environment(self) -> None:
        self.assertEqual(set(MECHANISM_PROOF), {"cursor-server", "openhands"})
        for adapter_id in MECHANISM_PROOF:
            with self.subTest(adapter_id=adapter_id):
                root = self.bound_root(f"consume-{adapter_id}")
                self.make_installed(root, adapter_id)
                activation = cc.activate(adapter_id, root)
                if adapter_id == "openhands":
                    # D13 — EXPLICIT_P0_02_AUTHORIZED_DELTA: openhands is a
                    # BR-3 research-disposition member; activation is a
                    # zero-write NOT_ESTABLISHED noop, so its controlled
                    # consumption proof is deferred until the vendor read
                    # surface is researched (K.4.1).
                    self.assertEqual(activation["action"], "noop")
                    self.assertTrue(activation["safe"])
                    deferred = cc.probe(adapter_id, root)
                    self.assertIsNot(deferred["consumed"], True)
                    continue
                self.assertIn(activation["action"], {"installed", "repaired"})
                receipt = _controlled_consume(adapter_id, root)
                key, value = ENV_CASES[adapter_id]
                with mock.patch.dict(os.environ, {key: value}):
                    result = cc.probe(adapter_id, root)
                self.assertIs(
                    result["consumed"], True,
                    f"{adapter_id}: {result['evidence'].get('reason')}",
                )
                self.assertEqual(
                    result["evidence"]["receipt"]["consumer"],
                    MECHANISM_PROOF[adapter_id]["consumer"],
                )
                self.assertEqual(
                    result["evidence"]["receipt"]["doorway_sha256"],
                    receipt["doorway_sha256"],
                )

    def test_gap_members_never_receive_a_fabricated_receipt(self) -> None:
        self.assertEqual(
            set(MECHANISM_GAP),
            {"github-codespaces", "gitpod", "replit-agent", "swe-bench"},
        )
        for adapter_id in MECHANISM_GAP:
            with self.subTest(adapter_id=adapter_id):
                citation = MECHANISM_GAP[adapter_id]["citation"]
                self.assertTrue(citation.strip(), f"{adapter_id} gap needs a precise reason")
                root = self.bound_root(f"gap-{adapter_id}")
                self.make_installed(root, adapter_id)
                activation = cc.activate(adapter_id, root)
                if adapter_id == "swe-bench":
                    # D13 — EXPLICIT_P0_02_AUTHORIZED_DELTA: swe-bench is a
                    # BR-3 research-disposition member; activation is a
                    # zero-write NOT_ESTABLISHED noop.  With no doorway the
                    # probe honestly reports not-activated (never True), and
                    # no consumption receipt is ever fabricated.
                    self.assertEqual(activation["action"], "noop")
                    self.assertTrue(activation["safe"])
                    key, value = ENV_CASES[adapter_id]
                    with mock.patch.dict(os.environ, {key: value}):
                        result = cc.probe(adapter_id, root)
                    self.assertIsNot(result["consumed"], True, adapter_id)
                    receipt_path = root / cc.RECEIPT_DIR / f"{adapter_id}.json"
                    self.assertFalse(
                        receipt_path.exists(),
                        "a consumption receipt must never be fabricated",
                    )
                    continue
                self.assertIn(activation["action"], {"installed", "repaired"})
                # No consumer runs: no documented host reader exists for this
                # doorway path, so consumption stays honestly undetermined.
                key, value = ENV_CASES[adapter_id]
                with mock.patch.dict(os.environ, {key: value}):
                    result = cc.probe(adapter_id, root)
                self.assertIsNone(result["consumed"], adapter_id)
                self.assertIn("cannot prove", result["evidence"]["reason"])
                receipt_path = root / cc.RECEIPT_DIR / f"{adapter_id}.json"
                self.assertFalse(receipt_path.exists(), "a consumption receipt must never be fabricated")


# ---------------------------------------------------------------------------
# LIFECYCLE
# ---------------------------------------------------------------------------


class LifecycleTests(CleanHostMixin, unittest.TestCase):
    def test_unknown_event_is_rejected_without_writes(self) -> None:
        root = self.new_root()
        before = _all_files(root)
        for adapter_id in cc.ADAPTERS:
            result = cc.lifecycle(adapter_id, root, "self-destruct")
            self.assertFalse(result["ok"])
            self.assertIn("unknown lifecycle event", result["error"])
            self.assertEqual(result["adapter"], adapter_id)
        self.assertEqual(_all_files(root), before)

    def test_every_member_handles_every_event(self) -> None:
        root = self.new_root()
        for adapter_id in cc.ADAPTERS:
            for event in cc.LIFECYCLE_EVENTS:
                with self.subTest(adapter_id=adapter_id, event=event):
                    result = cc.lifecycle(adapter_id, root, event)
                    self.assertTrue(result.get("ok"), result)
                    self.assertEqual(result["adapter"], adapter_id)
                    self.assertEqual(result["family"], "cloud-coding")
                    self.assertEqual(result["event"], event)

    def test_host_installed_activates_a_bound_world(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        result = cc.lifecycle("gitpod", root, "host_installed")
        self.assertTrue(result["ok"])
        self.assertEqual(result["detection"]["status"], "installed")
        self.assertEqual(result["activation"]["action"], "installed")
        self.assertTrue(result["bound"])
        self.assertTrue((root / ".gitpod" / "cosmos.md").is_file())

    def test_host_installed_without_detection_writes_nothing(self) -> None:
        root = self.bound_root()
        before = _all_files(root)
        result = cc.lifecycle("gitpod", root, "host_installed")
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "noop")
        self.assertEqual(_all_files(root), before)

    def test_host_removed_never_writes_and_leaves_doorway_in_place(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        target = root / ".gitpod" / "cosmos.md"
        doorway_before = target.read_text(encoding="utf-8")
        (root / ".gitpod.yml").unlink()  # the host config disappears from the repo
        self.assertEqual(cc.detect("gitpod", root)["status"], "absent")

        before = _all_files(root)
        result = cc.lifecycle("gitpod", root, "host_removed")
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "no_write")
        self.assertIn("left in place", result["doorway"])
        self.assertIsNone(result["probe"]["consumed"])
        self.assertEqual(_all_files(root), before, "host_removed must not write anything")
        self.assertEqual(target.read_text(encoding="utf-8"), doorway_before)

    def test_restart_reprobes_and_reports_health(self) -> None:
        root = self.new_root()
        result = cc.lifecycle("swe-bench", root, "restart")
        self.assertTrue(result["ok"])
        self.assertIsNone(result["probe"]["consumed"])
        self.assertFalse(result["health"]["regression"])

    def test_rebind_reprojects_the_world(self) -> None:
        root = self.bound_root()
        result = cc.lifecycle("openhands", root, "rebind")
        self.assertTrue(result["ok"])
        self.assertTrue(result["bound"])
        self.assertEqual(result["binding"]["work_unit"], "LC1.30")

    def test_upgrade_reactivates_idempotently(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "github-codespaces")
        first = cc.lifecycle("github-codespaces", root, "upgrade")
        self.assertEqual(first["activation"]["action"], "installed")
        second = cc.lifecycle("github-codespaces", root, "upgrade")
        self.assertEqual(second["activation"]["action"], "noop")
        self.assertTrue(second["activation"]["safe"])


# ---------------------------------------------------------------------------
# CONTINUOUS RECHECK (permanent regression probe)
# ---------------------------------------------------------------------------


class HealthTests(CleanHostMixin, unittest.TestCase):
    def test_absent_members_are_supported_not_regressions(self) -> None:
        root = self.new_root()
        for adapter_id in cc.ADAPTERS:
            result = cc.health(adapter_id, root)
            self.assertFalse(result["regression"], adapter_id)
            self.assertIn("supported", result["detail"], adapter_id)

    def test_unknown_detection_fails_closed_as_regression(self) -> None:
        root = self.new_root()
        with mock.patch.object(cc, "_config_indicators", side_effect=OSError("boom")):
            for adapter_id in cc.ADAPTERS:
                result = cc.health(adapter_id, root)
                self.assertTrue(result["regression"], adapter_id)
                self.assertIn("indeterminate", result["detail"], adapter_id)

    def test_installed_but_unbound_world_is_pending_not_a_regression(self) -> None:
        root = self.new_root()
        self.make_installed(root, "gitpod")
        result = cc.health("gitpod", root)
        self.assertFalse(result["regression"])
        self.assertIn("unbound", result["detail"])

    def test_installed_bound_missing_doorway_is_a_regression(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        result = cc.health("gitpod", root)
        self.assertTrue(result["regression"])
        self.assertIn("missing", result["detail"])
        self.assertIn(".gitpod/cosmos.md", result["detail"])

    def test_installed_bound_healthy_doorway_is_not_a_regression(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "gitpod")
        cc.activate("gitpod", root)
        result = cc.health("gitpod", root)
        self.assertFalse(result["regression"])
        self.assertIn("doorway healthy", result["detail"])
        self.assertIn("probe consumed=None", result["detail"])

    def test_health_is_deterministic(self) -> None:
        root = self.bound_root()
        self.make_installed(root, "github-codespaces")
        cc.activate("github-codespaces", root)
        self.assertEqual(cc.health("github-codespaces", root), cc.health("github-codespaces", root))


# ---------------------------------------------------------------------------
# Real machine: detect only, read-only, deterministic
# ---------------------------------------------------------------------------


class RealMachineDetectTests(unittest.TestCase):
    def test_detect_on_this_repository_is_read_only_and_deterministic(self) -> None:
        top_before = sorted(p.name for p in ROOT.iterdir())
        for adapter_id in cc.ADAPTERS:
            first = cc.detect(adapter_id, ROOT)
            second = cc.detect(adapter_id, ROOT)
            self.assertEqual(first, second, f"non-deterministic real-machine detection for {adapter_id}")
            self.assertIn(first["status"], {"installed", "absent", "unknown"}, adapter_id)
            self.assertIsInstance(first["method"], str)
            self.assertNotEqual(first["method"], "", adapter_id)
        top_after = sorted(p.name for p in ROOT.iterdir())
        self.assertEqual(top_before, top_after, "real-machine detect must write nothing")

    def test_real_machine_activation_refuses_without_writes(self) -> None:
        # dim8 honesty: this worktree carries no Cosmos manifest, so even the
        # genuinely-detected members (cursor-server via the repo .cursor/ dir,
        # openhands via ~/.openhands) must refuse activation - no
        # unconditional doorway writes on a real machine, ever.
        if (ROOT / "cosmos.environment.json").is_file():
            self.skipTest("worktree now carries a Cosmos manifest; the refusal path no longer applies")
        top_before = sorted(p.name for p in ROOT.iterdir())
        for adapter_id in cc.ADAPTERS:
            result = cc.activate(adapter_id, ROOT)
            self.assertEqual(result["action"], "noop", adapter_id)
            self.assertTrue(result["safe"], adapter_id)
            self.assertEqual(result["native_paths"], [], adapter_id)
            self.assertTrue(
                "unbound" in result["reason"]
                or "not detected" in result["reason"]
                or "read surface not established" in result["reason"],
                f"{adapter_id}: {result['reason']}",
            )
        top_after = sorted(p.name for p in ROOT.iterdir())
        self.assertEqual(top_before, top_after, "real-machine activate must write nothing")


if __name__ == "__main__":
    unittest.main()
