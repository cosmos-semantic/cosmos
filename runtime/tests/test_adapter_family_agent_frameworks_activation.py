"""LC1.31 — activation tests for the ``agent-frameworks`` adapter family.

Focused suite for work-unit LC1.31 (R4 "Live Means Live"): proves the
family contract for ``autogpt``, ``crewai``, ``langgraph``, ``metagpt`` and
``chatdev`` end to end on temp fixtures —

* deterministic detection (installed / absent / unknown), ``unknown`` never
  supported, no circular detection of this family's own artifacts;
* idempotent, non-destructive activation (safe merge, user content
  preserved, incomplete blocks refused, uninstall/recovery);
* a *live* probe: the host's own documented MCP loader, run in a clean
  subprocess, must list ``cosmos_*`` tools from the real Cosmos MCP stdio
  server before ``consumed=True``; absent hosts report ``consumed=None``
  honestly; installed hosts with no documented consumption path report
  ``consumed=False`` + ``honest_gap`` (never assumed-live);
* binding, lifecycle events and the permanent regression probe.

Rules honoured here: temp fixtures only, no network, no full-suite
discovery, no certification APIs, no obligation-ledger writes.  The
real-machine member of the suite calls ``detect`` read-only.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.adapter_families import agent_frameworks as af  # noqa: E402
from tools.cosmos_project_adapters import _build_probe_project, get_adapter  # noqa: E402


def _no_ambient(names):  # noqa: ANN001 - matches af._ambient_distributions
    """Deterministic ambient pin: pretend nothing is pip-installed."""
    return {}


# ---------------------------------------------------------------------------
# Fixture: minimal stdio MCP client faithful to the Cosmos server's
# newline-delimited JSON-RPC protocol.  This plays the part of the host
# framework's MCP client (real crewai / langchain-mcp-adapters are not
# installable offline); the probe code under test resolves and drives it
# through the host's documented API shape.
# ---------------------------------------------------------------------------

_MINI_MCP_CLIENT = textwrap.dedent(
    """\
    import json
    from tools import cosmos_proc as subprocess

    class _Tool:
        def __init__(self, payload):
            self.name = payload.get("name")
            self.description = payload.get("description", "")

    def list_tools(command, args, env=None):
        proc = subprocess.Popen(
            [command] + list(args),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            def send(obj):
                proc.stdin.write(json.dumps(obj) + "\\n")
                proc.stdin.flush()

            send({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "cosmos-a7-fixture", "version": "0"},
                },
            })
            json.loads(proc.stdout.readline())
            send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            response = json.loads(proc.stdout.readline())
            return [_Tool(t) for t in response["result"]["tools"]]
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                pass
    """
)

_CREWAI_TOOLS_MODULE = textwrap.dedent(
    """\
    import os

    """
) + _MINI_MCP_CLIENT + textwrap.dedent(
    """

    class MCPServerAdapter:
        \"\"\"Fixture stand-in for crewai_tools.MCPServerAdapter (documented:
        context manager over mcp.StdioServerParameters yielding tools).\"\"\"

        def __init__(self, server_params, connect_timeout=30):
            self.params = server_params
            self.timeout = connect_timeout

        def __enter__(self):
            env = self.params.env if self.params.env is not None else dict(os.environ)
            if os.environ.get("A7_FIXTURE_EMPTY_TOOLS") == "1":
                return []
            return list_tools(self.params.command, self.params.args or [], env)

        def __exit__(self, *exc):
            return False
    """
)

_MCP_PARAMS_MODULE = textwrap.dedent(
    """\
    class StdioServerParameters:
        \"\"\"Fixture stand-in for mcp.StdioServerParameters (documented kwargs).\"\"\"

        def __init__(self, command, args=None, env=None):
            self.command = command
            self.args = list(args or [])
            self.env = env
    """
)

_LANGCHAIN_MCP_CLIENT_MODULE = textwrap.dedent(
    """\
    import asyncio

    """
) + _MINI_MCP_CLIENT + textwrap.dedent(
    """

    class MultiServerMCPClient:
        \"\"\"Fixture stand-in for langchain_mcp_adapters.client.
        .MultiServerMCPClient(connections).get_tools() — documented shape.\"\"\"

        def __init__(self, connections=None, **kwargs):
            self.connections = connections or {}

        async def get_tools(self, *, server_name=None):
            conn = self.connections[server_name or "cosmos"]
            return await asyncio.to_thread(
                list_tools, conn["command"], conn.get("args") or [], dict(__import__("os").environ)
            )
    """
)


def _write_dist(site_packages: Path, dist_name: str, version: str = "1.0.0") -> None:
    dist_info = site_packages / f"{dist_name.replace('-', '_')}-{version}.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {dist_name}\nVersion: {version}\n",
        encoding="utf-8",
    )


def _site_packages(root: Path) -> Path:
    sp = root / ".venv" / "Lib" / "site-packages"
    sp.mkdir(parents=True, exist_ok=True)
    return sp


class FamilySeamTests(unittest.TestCase):
    """Contract surface + read-only machine detection (no world needed)."""

    def test_family_seam_constants(self):
        self.assertEqual(af.FAMILY, "agent-frameworks")
        self.assertEqual(
            af.ADAPTERS, ["autogpt", "crewai", "langgraph", "metagpt", "chatdev"]
        )
        self.assertEqual(tuple(af.MEMBERS), tuple(af.ADAPTERS))
        self.assertEqual(af.WORK_UNIT, "LC1.31")
        for fn in (af.detect, af.activate, af.bind, af.probe, af.lifecycle, af.health):
            self.assertTrue(callable(fn), fn)

    def test_members_are_catalog_ids_and_catalog_stays_57(self):
        catalog = json.loads((_REPO_ROOT / "catalogs" / "adapters.json").read_text(encoding="utf-8"))
        self.assertEqual(len(catalog["adapters"]), 57)
        for adapter_id in af.ADAPTERS:
            self.assertIn(adapter_id, catalog["adapters"])
            # the doorway target in the catalog must be the target we write
            self.assertEqual(
                catalog["adapters"][adapter_id]["target"],
                get_adapter(adapter_id).target,
            )

    def test_unknown_adapter_id_raises_everywhere(self):
        root = Path(tempfile.gettempdir())
        for fn in (af.detect, af.activate, af.uninstall, af.bind, af.probe, af.health):
            with self.assertRaises(KeyError):
                fn("not-a-member", root)
        with self.assertRaises(ValueError):
            af.lifecycle("crewai", root, "not-an-event")

    def test_source_never_self_certifies_or_touches_ledger(self):
        source = (_REPO_ROOT / "tools" / "adapter_families" / "agent_frameworks.py").read_text(
            encoding="utf-8"
        )
        forbidden = ("auto_certify", "certify(", "governance/obligations/ledger.jsonl")
        for symbol in forbidden:
            self.assertNotIn(symbol, source, f"forbidden symbol {symbol!r}")

    def test_detect_on_this_machine_is_read_only_and_valid(self):
        root = _REPO_ROOT  # real ambient interpreter: read-only detect only
        before = sorted(p.name for p in root.iterdir())
        results = {}
        for adapter_id in af.ADAPTERS:
            result = af.detect(adapter_id, root)
            self.assertIn(result["status"], {"installed", "absent", "unknown"})
            self.assertIsInstance(result["method"], str)
            self.assertTrue(result["method"])
            self.assertIn("signals", result["evidence"])
            results[adapter_id] = result["status"]
        after = sorted(p.name for p in root.iterdir())
        self.assertEqual(before, after, "detect must not create or remove anything")


class _WorldFixture(unittest.TestCase):
    """Shared helper: a real Cosmos world copied from one template build."""

    @classmethod
    def setUpClass(cls):
        cls._class_tmp = tempfile.TemporaryDirectory(prefix="a7-template-")
        cls.template = Path(cls._class_tmp.name) / "template"
        cls.template.mkdir(parents=True)
        _build_probe_project(cls.template)

    @classmethod
    def tearDownClass(cls):
        cls._class_tmp.cleanup()

    def setUp(self):
        super().setUp()
        self._ambient_original = af._ambient_distributions
        af._ambient_distributions = _no_ambient
        self.addCleanup(setattr, af, "_ambient_distributions", self._ambient_original)

    def new_project(self) -> Path:
        dest = Path(tempfile.mkdtemp(prefix="a7-world-")) / "proj"
        shutil.copytree(self.template, dest)
        self.addCleanup(shutil.rmtree, dest, ignore_errors=True)
        return dest

    def installed_host(self, root: Path, member: str = "crewai", **modules) -> Path:
        """Materialise a deterministic site-packages fixture for ``member``."""
        sp = _site_packages(root)
        spec = af.MEMBERS[member]
        _write_dist(sp, spec.dist_names[0], "1.2.3")
        for module_name, body in modules.items():
            module_dir = sp / module_name
            module_dir.mkdir(parents=True, exist_ok=True)
            (module_dir / "__init__.py").write_text(body, encoding="utf-8")
        return sp

    def seed_integration(self, root: Path, member: str = "crewai") -> tuple[Path, Path]:
        """D13 seed: establish the doorway + registration fixture directly.

        P0-02 makes BR-3 activation dormant (EXPLICIT_P0_02_AUTHORIZED_DELTA /
        R6 D.13), so ``activate()`` no longer writes these files.  Tests that
        exercise the *bind / health / probe* logic which merely *reads* the
        integration build the fixture themselves, preserving that coverage
        independently of activation (R6 D.3: nothing discarded reflexively).
        Returns ``(doorway_path, registration_path)``.
        """
        adapter = get_adapter(member)
        target = root / adapter.target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            f"{adapter.start_marker}\nSeeded Cosmos doorway for {member}.\n"
            f"{adapter.end_marker}\n",
            encoding="utf-8",
        )
        detection = af.detect(member, root)
        reg_path = af.registration_path(member, root)
        reg_path.parent.mkdir(parents=True, exist_ok=True)
        payload = af._build_registration(member, root, detection, None)
        reg_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return target, reg_path


class DetectionTests(_WorldFixture):
    def test_detect_absent_is_deterministic(self):
        root = Path(tempfile.mkdtemp(prefix="a7-absent-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        first = af.detect("crewai", root)
        second = af.detect("crewai", root)
        self.assertEqual(first["status"], "absent")
        self.assertEqual(first["method"], "none")
        self.assertEqual(first, second)

    def test_detect_declaration_only_is_unknown_and_never_supported(self):
        root = Path(tempfile.mkdtemp(prefix="a7-declared-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "requirements.txt").write_text("crewai==0.99.0\n", encoding="utf-8")
        result = af.detect("crewai", root)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["method"], "lockfile")
        # unknown never activates, never probes as consumed, never regresses
        activation = af.activate("crewai", root)
        self.assertEqual(activation["action"], "noop")
        self.assertEqual(activation["native_paths"], [])
        self.assertTrue(activation["safe"])
        self.assertIsNone(af.probe("crewai", root)["consumed"])
        self.assertFalse(af.health("crewai", root)["regression"])

    def test_detect_installed_from_site_packages(self):
        root = Path(tempfile.mkdtemp(prefix="a7-sp-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.installed_host(root, "crewai")
        result = af.detect("crewai", root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "site-packages")
        self.assertEqual(result["evidence"]["host_version"], "1.2.3")

    def test_detect_installed_from_project_config_marker(self):
        root = Path(tempfile.mkdtemp(prefix="a7-cfg-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "langgraph.json").write_text(
            json.dumps({"dependencies": ["."], "graphs": {"agent": "./agent.py:graph"}}),
            encoding="utf-8",
        )
        result = af.detect("langgraph", root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "project-config")

    def test_detect_installed_from_ambient_interpreter(self):
        root = Path(tempfile.mkdtemp(prefix="a7-amb-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        with patch.object(af, "_ambient_distributions", lambda names: {"metagpt": "9.9.9"}):
            result = af.detect("metagpt", root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "importlib.metadata")
        self.assertEqual(result["evidence"]["host_version"], "9.9.9")

    def test_detect_never_treats_own_artifacts_as_host_evidence(self):
        """Circular detection would make activation self-certifying."""
        root = Path(tempfile.mkdtemp(prefix="a7-circ-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        doorway = root / ".crewai" / "agent-context.md"
        doorway.parent.mkdir(parents=True)
        doorway.write_text(
            "<!-- COSMOS-CREWAI-DOOR:START -->\nbody\n<!-- COSMOS-CREWAI-DOOR:END -->\n",
            encoding="utf-8",
        )
        reg_dir = root / af.REGISTRATION_DIR
        reg_dir.mkdir(parents=True)
        (reg_dir / "crewai.json").write_text('{"schema": "%s"}' % af.INTEGRATION_SCHEMA, encoding="utf-8")
        result = af.detect("crewai", root)
        self.assertEqual(result["status"], "absent")

    def test_detect_module_dir_in_site_packages_counts_as_installed(self):
        root = Path(tempfile.mkdtemp(prefix="a7-mod-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        sp = _site_packages(root)
        pkg = sp / "chatdev"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        result = af.detect("chatdev", root)
        self.assertEqual(result["status"], "installed")
        self.assertEqual(result["method"], "site-packages")


class ActivationTests(_WorldFixture):
    def test_activate_requires_detected_host(self):
        root = self.new_project()  # world present, host absent
        activation = af.activate("autogpt", root)
        self.assertEqual(activation["action"], "noop")
        self.assertEqual(activation["native_paths"], [])
        self.assertTrue(activation["safe"])
        self.assertIn("absent", activation["reason"])

    def test_activate_requires_world(self):
        # D13 — EXPLICIT_P0_02_AUTHORIZED_DELTA: a detected BR-3 host no
        # longer loads the World at all (research disposition, zero write),
        # so the legacy "manifest missing" reason is replaced by the
        # canonical read-surface-not-established disposition.
        root = Path(tempfile.mkdtemp(prefix="a7-noworld-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.installed_host(root, "crewai")
        activation = af.activate("crewai", root)
        self.assertEqual(activation["action"], "noop")
        self.assertIn("read surface not established", activation["reason"].lower())

    def test_activate_install_then_idempotent_replay(self):
        # D13 — EXPLICIT_P0_02_AUTHORIZED_DELTA: BR-3 activation is a
        # zero-write NOT_ESTABLISHED noop, so there is no install step and
        # nothing to replay; a detected host never yields a doorway file.
        root = self.new_project()
        self.installed_host(root, "crewai", crewai_tools=_CREWAI_TOOLS_MODULE, mcp=_MCP_PARAMS_MODULE)
        doorway = root / get_adapter("crewai").target
        registration = af.registration_path("crewai", root)
        first = af.activate("crewai", root)
        self.assertEqual(first["action"], "noop")
        self.assertFalse(first["native_paths"])
        self.assertFalse(doorway.exists())
        self.assertFalse(registration.exists())
        second = af.activate("crewai", root)
        self.assertEqual(second["action"], "noop")
        self.assertEqual(second, first)  # stable zero-write disposition

    def test_activate_preserves_user_content_around_block(self):
        # D13: BR-3 activation writes nothing, so pre-existing user content
        # is preserved verbatim and no Cosmos block is ever appended.
        root = self.new_project()
        self.installed_host(root, "crewai")
        doorway = root / get_adapter("crewai").target
        doorway.parent.mkdir(parents=True, exist_ok=True)
        user_text = "# My hand-written crew notes\n\nDo not lose me.\n"
        doorway.write_text(user_text, encoding="utf-8")
        activation = af.activate("crewai", root)
        self.assertEqual(activation["action"], "noop")
        text = doorway.read_text(encoding="utf-8")
        self.assertEqual(text, user_text)  # untouched: no block written
        self.assertNotIn("COSMOS-CREWAI-DOOR:START", text)

    def test_activate_registration_safe_merge_keeps_foreign_keys(self):
        # D13: BR-3 activation never touches the registration record, so
        # foreign keys the operator added by hand are never rewritten.
        root = self.new_project()
        self.installed_host(root, "crewai")
        self.seed_integration(root, "crewai")  # establish registration (D13 seed)
        reg_path = af.registration_path("crewai", root)
        seeded = json.loads(reg_path.read_text(encoding="utf-8"))
        seeded["user_key"] = "keep-me"
        reg_path.write_text(json.dumps(seeded, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        activation = af.activate("crewai", root)
        self.assertEqual(activation["action"], "noop")
        merged = json.loads(reg_path.read_text(encoding="utf-8"))
        self.assertEqual(merged["user_key"], "keep-me")
        self.assertEqual(merged["schema"], af.INTEGRATION_SCHEMA)

    def test_activate_repairs_tampered_block_but_keeps_user_prefix(self):
        # D13: BR-3 activation is a no-op, so a tampered doorway block is NOT
        # repaired by activation (read-surface remediation is deferred).
        root = self.new_project()
        self.installed_host(root, "crewai")
        doorway, _reg = self.seed_integration(root, "crewai")
        adapter = get_adapter("crewai")
        original = doorway.read_text(encoding="utf-8")
        start, end = adapter.start_marker, adapter.end_marker
        head, rest = original.split(start, 1)
        _body, tail = rest.split(end, 1)
        doorway.write_text(head + start + "\nEVIL overwrite of the managed block\n" + end + tail, encoding="utf-8")
        result = af.activate("crewai", root)
        self.assertEqual(result["action"], "noop")
        text = doorway.read_text(encoding="utf-8")
        self.assertIn("EVIL overwrite", text)  # dormant: not repaired
        self.assertIn(start, text)
        self.assertIn(end, text)

    def test_activate_refuses_incomplete_block_without_clobbering(self):
        # D13: BR-3 activation never opens the file at all, so an incomplete
        # block is left exactly as-is (no refusal needed — no write is
        # attempted); the file is never clobbered.
        root = self.new_project()
        self.installed_host(root, "crewai")
        doorway = root / get_adapter("crewai").target
        doorway.parent.mkdir(parents=True, exist_ok=True)
        broken = "user content\n<!-- COSMOS-CREWAI-DOOR:START -->\nno end marker\n"
        doorway.write_text(broken, encoding="utf-8")
        result = af.activate("crewai", root)
        self.assertEqual(result["action"], "noop")
        self.assertTrue(result["safe"])
        self.assertEqual(doorway.read_text(encoding="utf-8"), broken, "must never clobber a broken file")

    def test_uninstall_and_recovery_cycle(self):
        # D13: uninstall still removes an established integration (it is not
        # an activation path), but the recovery step is activation — now a
        # dormant BR-3 noop that does NOT rewrite the files.
        root = self.new_project()
        self.installed_host(root, "crewai")
        doorway, registration = self.seed_integration(root, "crewai")

        removal = af.uninstall("crewai", root)
        self.assertEqual(removal["action"], "uninstalled")
        self.assertTrue(removal["safe"])
        self.assertFalse(registration.exists())
        self.assertFalse(doorway.exists())  # block was the whole file -> removed

        recovery = af.activate("crewai", root)
        self.assertEqual(recovery["action"], "noop")  # D13: recovery dormant
        self.assertFalse(doorway.exists())
        self.assertFalse(registration.exists())


class BindingAndHealthTests(_WorldFixture):
    def test_bind_requires_world_and_integration(self):
        root = self.new_project()
        before = af.bind("crewai", root)
        self.assertFalse(before["bound"])
        for key in (
            "world", "repo", "head", "plan", "wave", "work_unit",
            "obligations", "decisions", "health", "freshness",
        ):
            self.assertIn(key, before["binding"])
        self.assertEqual(before["binding"]["work_unit"], "LC1.31")
        self.assertEqual(before["binding"]["plan"]["document"], af.PLAN_DOCUMENT)

        self.installed_host(root, "crewai")
        self.seed_integration(root, "crewai")  # D13: establish integration directly
        after = af.bind("crewai", root)
        self.assertTrue(after["bound"])
        self.assertTrue(after["binding"]["integration"]["doorway_present"])
        self.assertTrue(after["binding"]["integration"]["registration_present"])

    def test_health_regression_probe(self):
        root = self.new_project()
        self.installed_host(root, "crewai")
        doorway, registration = self.seed_integration(root, "crewai")  # D13 seed

        healthy = af.health("crewai", root)
        self.assertFalse(healthy["regression"], healthy["detail"])

        registration.unlink()
        broken = af.health("crewai", root)
        self.assertTrue(broken["regression"])
        self.assertIn("registration record missing", broken["detail"])

        self.seed_integration(root, "crewai")  # D13: restore (activation is dormant)
        self.assertFalse(af.health("crewai", root)["regression"])

        text = doorway.read_text(encoding="utf-8")
        doorway.write_text(
            text.replace(get_adapter("crewai").end_marker, ""), encoding="utf-8"
        )
        corrupted = af.health("crewai", root)
        self.assertTrue(corrupted["regression"])
        self.assertIn("incomplete Cosmos block", corrupted["detail"])

    def test_health_absent_host_never_reports_regression(self):
        root = self.new_project()  # world, no host
        state = af.health("autogpt", root)
        self.assertFalse(state["regression"])
        self.assertIn("absent", state["detail"])


class LifecycleTests(_WorldFixture):
    def test_lifecycle_host_installed_then_host_removed(self):
        root = self.new_project()
        af._ambient_distributions = _no_ambient

        install_event = af.lifecycle("crewai", root, "host_installed")
        self.assertEqual(install_event["result"], "noop")  # host absent

        self.installed_host(root, "crewai")
        install_event = af.lifecycle("crewai", root, "host_installed")
        # D13 — EXPLICIT_P0_02_AUTHORIZED_DELTA: activation is a dormant
        # BR-3 noop, so the install event reports noop, not activated.
        self.assertEqual(install_event["result"], "noop")
        self.assertEqual(install_event["activation"]["action"], "noop")

        # Establish an integration fixture so host_removed has something to
        # uninstall (D13: activation is dormant, so we seed directly).
        self.seed_integration(root, "crewai")

        # host still present -> removal refused
        still = af.lifecycle("crewai", root, "host_removed")
        self.assertEqual(still["result"], "noop")
        self.assertIn("still installed", still["reason"])

        # host really leaves -> integration removed, safe
        shutil.rmtree(root / ".venv")
        removed = af.lifecycle("crewai", root, "host_removed")
        self.assertEqual(removed["result"], "uninstalled")
        self.assertTrue(removed["removal"]["safe"])
        self.assertFalse(af.registration_path("crewai", root).exists())

    def test_lifecycle_rebind_restart_upgrade(self):
        root = self.new_project()
        self.installed_host(root, "crewai", crewai_tools=_CREWAI_TOOLS_MODULE, mcp=_MCP_PARAMS_MODULE)
        self.seed_integration(root, "crewai")  # D13: establish integration directly

        rebind = af.lifecycle("crewai", root, "rebind")
        self.assertEqual(rebind["result"], "rebound")
        self.assertTrue(rebind["binding"]["bound"])

        restart = af.lifecycle("crewai", root, "restart")
        self.assertEqual(restart["result"], "verified")
        self.assertFalse(restart["health"]["regression"])

        unchanged = af.lifecycle("crewai", root, "upgrade")
        self.assertEqual(unchanged["result"], "unchanged")
        self.assertEqual(unchanged["previous_version"], "1.2.3")
        self.assertEqual(unchanged["current_version"], "1.2.3")

        # a real version bump is detected (D13: activation is dormant, so it
        # does not refresh the registration record).
        sp = _site_packages(root)
        for dist_info in sp.glob("crewai-*.dist-info"):
            shutil.rmtree(dist_info)
        _write_dist(sp, "crewai", "2.0.0")
        upgraded = af.lifecycle("crewai", root, "upgrade")
        self.assertEqual(upgraded["result"], "upgraded")
        self.assertEqual(upgraded["previous_version"], "1.2.3")
        self.assertEqual(upgraded["current_version"], "2.0.0")
        self.assertEqual(upgraded["activation"]["action"], "noop")  # D13: dormant
        registration = json.loads(
            af.registration_path("crewai", root).read_text(encoding="utf-8")
        )
        self.assertEqual(registration["host"]["host_version"], "1.2.3")  # not refreshed (dormant)


class LiveProbeTests(_WorldFixture):
    def test_probe_absent_reports_none_for_every_member(self):
        root = Path(tempfile.mkdtemp(prefix="a7-probe-absent-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for member in af.ADAPTERS:
            result = af.probe(member, root)
            self.assertIsNone(result["consumed"], member)
            self.assertIn("consumption is undefined", result["evidence"]["reason"])
            self.assertTrue(result["surface"])

    def test_probe_unknown_reports_none(self):
        root = Path(tempfile.mkdtemp(prefix="a7-probe-unknown-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "pyproject.toml").write_text(
            '[project]\ndependencies = ["crewai"]\n', encoding="utf-8"
        )
        result = af.probe("crewai", root)
        self.assertIsNone(result["consumed"])
        self.assertEqual(result["evidence"]["status"], "unknown")

    def test_probe_live_crewai_end_to_end(self):
        root = self.new_project()
        self.installed_host(
            root, "crewai",
            crewai_tools=_CREWAI_TOOLS_MODULE, mcp=_MCP_PARAMS_MODULE,
        )
        self.seed_integration(root, "crewai")  # D13: establish registration directly
        result = af.probe("crewai", root)
        self.assertTrue(result["consumed"], result["evidence"])
        evidence = result["evidence"]
        self.assertTrue(evidence["report"]["cosmos_tools"])
        self.assertIn("cosmos_query", evidence["report"]["tool_names"])
        self.assertEqual(evidence["loader"]["module"], "crewai_tools")
        self.assertIn("doc_source", evidence["loader"])
        self.assertIn("MCPServerAdapter", evidence["reason"])
        self.assertEqual(
            evidence["doorway"]["path"], str(root / ".crewai" / "agent-context.md")
        )

    def test_probe_live_langgraph_end_to_end(self):
        root = self.new_project()
        self.installed_host(root, "langgraph")
        # the documented loader lives in the langchain-mcp-adapters package
        sp = _site_packages(root)
        lma = sp / "langchain_mcp_adapters"
        lma.mkdir(parents=True, exist_ok=True)
        (lma / "__init__.py").write_text("", encoding="utf-8")
        (lma / "client.py").write_text(_LANGCHAIN_MCP_CLIENT_MODULE, encoding="utf-8")
        self.seed_integration(root, "langgraph")  # D13: establish registration directly
        result = af.probe("langgraph", root)
        self.assertTrue(result["consumed"], result["evidence"])
        self.assertTrue(result["evidence"]["report"]["cosmos_tools"])
        self.assertEqual(result["evidence"]["loader"]["module"], "langchain_mcp_adapters.client")

    def test_probe_dormant_when_documented_loader_missing(self):
        root = self.new_project()
        self.installed_host(root, "crewai")  # dist present, crewai_tools absent
        self.seed_integration(root, "crewai")  # D13: establish registration directly
        result = af.probe("crewai", root)
        self.assertFalse(result["consumed"])
        self.assertIn("import_failed", result["evidence"]["report"]["error"])

    def test_probe_false_when_loader_lists_no_cosmos_tools(self):
        root = self.new_project()
        self.installed_host(root, "crewai", crewai_tools=_CREWAI_TOOLS_MODULE, mcp=_MCP_PARAMS_MODULE)
        self.seed_integration(root, "crewai")  # D13: establish registration directly
        with patch.dict("os.environ", {"A7_FIXTURE_EMPTY_TOOLS": "1"}):
            result = af.probe("crewai", root)
        self.assertFalse(result["consumed"])
        self.assertIn("dormant", result["evidence"]["reason"])
        self.assertEqual(result["evidence"]["report"].get("cosmos_tools"), [])

    def test_probe_no_documented_loader_is_honest_false(self):
        for member in ("autogpt", "metagpt", "chatdev"):
            with self.subTest(member=member):
                root = self.new_project()
                self.installed_host(root, member)
                self.seed_integration(root, member)  # D13: establish registration directly
                result = af.probe(member, root)
                self.assertFalse(result["consumed"])
                self.assertTrue(result["evidence"]["honest_gap"])
                self.assertIsNone(result["evidence"]["documented_loader"])
                self.assertIn("cannot be honestly observed", result["evidence"]["reason"])

    def test_probe_installed_but_not_activated_is_false(self):
        root = self.new_project()
        self.installed_host(root, "crewai", crewai_tools=_CREWAI_TOOLS_MODULE, mcp=_MCP_PARAMS_MODULE)
        result = af.probe("crewai", root)
        self.assertFalse(result["consumed"])
        self.assertIn("not_activated", result["evidence"]["reason"])


# ---------------------------------------------------------------------------
# G4 — actual-host consumption proof (dim 6) in a prepared compatibility
# environment.
#
# These tests NEVER touch the network and never install anything: they run
# only when an operator has prepared an isolated venv containing the real
# framework loader out-of-band, e.g.
#
#     python -m venv %TEMP%/a7-lg-venv
#     %TEMP%/a7-lg-venv/Scripts/python.exe -m pip install langgraph langchain-mcp-adapters
#     set COSMOS_A7_COMPAT_LANGGRAPH_ROOT=%TEMP%/a7-lg-venv
#     python -m unittest runtime.tests.test_adapter_family_agent_frameworks_activation -v
#
# Without the env var the receipt test skips with the precise reason (the
# suite stays green offline); with it, the REAL documented loader runs under
# the venv's own interpreter and must complete an MCP handshake with the
# live local Cosmos MCP stdio server before consumed=True.
# ---------------------------------------------------------------------------

_COMPAT_ENV_VARS = {
    "langgraph": "COSMOS_A7_COMPAT_LANGGRAPH_ROOT",
    "crewai": "COSMOS_A7_COMPAT_CREWAI_ROOT",
}


def _prepared_compat_venv(member: str) -> tuple[Path | None, str | None]:
    var = _COMPAT_ENV_VARS[member]
    raw = os.environ.get(var, "").strip()
    if not raw:
        return None, (
            f"{var} not set — no prepared real-package venv; this suite never "
            "installs or downloads anything (offline by design)"
        )
    root = Path(raw)
    if not (root / "pyvenv.cfg").is_file():
        return None, f"{raw} is not a Python venv (pyvenv.cfg missing)"
    return root, None


def _link_or_copy(src: Path, dst: Path) -> None:
    """Expose ``src`` at ``dst`` without duplicating a large venv.

    Preference order: directory junction (Windows, no privileges), symlink,
    full copy.  The prepared venv itself is never modified.
    """
    if dst.exists() or dst.is_symlink():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            import _winapi

            _winapi.CreateJunction(str(src), str(dst))
            return
        except Exception:
            pass
    try:
        os.symlink(src, dst, target_is_directory=True)
        return
    except Exception:
        pass
    shutil.copytree(src, dst)


def _remove_link(dst: Path) -> None:
    """Remove only the junction/symlink (never the prepared venv's contents)."""
    try:
        if hasattr(os.path, "isjunction") and os.path.isjunction(dst):
            dst.rmdir()
            return
        if dst.is_symlink():
            dst.unlink()
            return
    except OSError:
        pass


class RealHostConsumptionTests(_WorldFixture):
    """Dim-6 receipts: real documented loader ⇄ live local Cosmos MCP server."""

    def _compat_project(self, member: str) -> tuple[Path, Path]:
        venv, reason = _prepared_compat_venv(member)
        if venv is None:
            self.skipTest(f"real-host receipt not available: {reason}")
        project = self.new_project()  # registers the rmtree cleanup first
        link = project / ".venv"
        _link_or_copy(venv, link)
        self.addCleanup(_remove_link, link)  # LIFO: removes the link before rmtree
        # Keep the (potentially huge) host venv out of every git/tree walk
        # (build_brief runs `git status`; git for Windows follows junctions,
        # so an unexcluded ~1 GB venv would stall activation for minutes).
        exclude = project / ".git" / "info" / "exclude"
        if exclude.parent.is_dir():
            current = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
            if ".venv/" not in current:
                with open(exclude, "a", encoding="utf-8") as handle:
                    handle.write("\n# A7 G4: prepared host venv (junction link)\n.venv/\n")
        return project, venv

    def _assert_live_consumption(self, member: str, project: Path) -> dict:
        detection = af.detect(member, project)
        self.assertEqual(detection["status"], "installed", detection)
        self.assertEqual(
            detection["method"], "site-packages",
            "the receipt host must be the prepared venv, not the ambient interpreter",
        )
        activation = af.activate(member, project)
        self.assertIn(activation["action"], ("installed", "repaired", "noop"))

        result = af.probe(member, project)
        evidence = result["evidence"]
        self.assertTrue(result["consumed"], evidence)
        report = evidence["report"]

        # receipt 1: the REAL loader package ran (file + distribution version)
        loader_file = report["loader"].get("file")
        self.assertTrue(loader_file and Path(loader_file).is_file(), report)
        self.assertIn(str(project / ".venv"), str(loader_file), report)
        self.assertTrue(report["loader"].get("dist_version"), report)

        # receipt 2: it ran under the prepared venv's own interpreter
        self.assertTrue(
            str(evidence["executable"]).startswith(str(project / ".venv")),
            evidence.get("executable"),
        )
        self.assertIn(".venv", report["python"]["executable"], report)

        # receipt 3: the live handshake returned the Cosmos MCP tool list
        self.assertTrue(report["cosmos_tools"], report)
        self.assertIn("cosmos_query", report["tool_names"], report)
        self.assertEqual(evidence["venv_root"], str(project / ".venv"))
        self.assertNotIn("Traceback", evidence["stderr_tail"], evidence["stderr_tail"])

        # closure chain around the receipt: binding (bound = world + artifacts),
        # continuous recheck (no regression), and the restart lifecycle event.
        binding = af.bind(member, project)
        self.assertTrue(binding["bound"], binding)
        for key in ("world", "repo", "head", "plan", "wave", "work_unit",
                    "obligations", "decisions", "health", "freshness"):
            self.assertIn(key, binding["binding"])
        self.assertFalse(af.health(member, project)["regression"])
        restart = af.lifecycle(member, project, "restart")
        self.assertEqual(restart["result"], "verified", restart)
        return evidence

    def test_real_langchain_mcp_client_consumes_live_cosmos_mcp(self):
        project, _venv = self._compat_project("langgraph")
        evidence = self._assert_live_consumption("langgraph", project)
        loader_receipt = evidence["report"]["loader"]
        self.assertEqual(evidence["loader"]["module"], "langchain_mcp_adapters.client")
        self.assertTrue(loader_receipt.get("dist_version"), loader_receipt)
        self.assertIn("langchain_mcp_adapters", loader_receipt.get("file") or "")

    def test_real_crewai_adapter_consumes_live_cosmos_mcp(self):
        project, _venv = self._compat_project("crewai")
        evidence = self._assert_live_consumption("crewai", project)
        loader_receipt = evidence["report"]["loader"]
        self.assertEqual(evidence["loader"]["module"], "crewai_tools")
        self.assertIn("crewai_tools", loader_receipt.get("file") or "")


if __name__ == "__main__":  # pragma: no cover - direct execution guard
    unittest.main()
