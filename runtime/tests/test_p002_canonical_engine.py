"""P0-02 gate: the single canonical activation engine (R6 D.1/D.2 + K.2/K.4).

Stage-1 proofs that hold as soon as the engine core lands and remain true
after every later stage:

  * literal ``_MEMBER_BRIDGE`` 57-row binding (47/3/7, no overlap/unassigned).
  * ``activate_adapter`` is THE one engine; detection runs before any world
    load; absent/unknown is a zero-write noop that needs no manifest/graph/
    brief; BR-3 members are a zero-write NOT_ESTABLISHED noop even when
    detection is forced ``installed``.
  * canonical truth table for the reachable paths.
"""

from __future__ import annotations

import hashlib
import importlib
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import tools.cosmos_project_adapters as cpa
from tools.cosmos_project_adapters import (
    _BRIDGE_COUNTS,
    _FAMILY_MODULES,
    _MEMBER_BRIDGE,
    _TOTAL_MEMBERS,
    ADAPTERS,
)


BR3_MEMBERS = sorted(
    m for m, (b, _fk) in _MEMBER_BRIDGE.items() if b == "BR-3"
)


def _tree_files(root: Path) -> set[str]:
    return {
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file()
    }


def _tree_fingerprint(root: Path) -> dict[str, str]:
    """Hash every file under *root* — catches create, modify AND delete."""
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def _seed_files(root: Path) -> None:
    """Seed existing files so the provenance check detects modifications too."""
    (root / "keep.txt").write_text("do not touch", encoding="utf-8")
    (root / "sub").mkdir(exist_ok=True)
    (root / "sub" / "data.json").write_text('{"a": 1}\n', encoding="utf-8")


class CanonicalEngineTests(unittest.TestCase):
    """Unittest conversion of the deterministic P0-02 canonical engine gate."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="p002-canonical-")
        self.addCleanup(self._tmp.cleanup)
        self.scratch = Path(self._tmp.name)
        patcher = mock.patch.object(cpa, "_project_root", lambda p: Path(p))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _force_detect(self, family_key: str, status: str) -> None:
        mod = importlib.import_module(_FAMILY_MODULES[family_key])
        patcher = mock.patch.object(
            mod,
            "detect",
            lambda name, root: {"status": status, "method": "forced", "evidence": {}},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # -----------------------------------------------------------------------
    # Literal 57-row binding
    # -----------------------------------------------------------------------

    def test_bridge_counts_are_47_3_7_total_57(self) -> None:
        counts = Counter(b for b, _fk in _MEMBER_BRIDGE.values())
        self.assertEqual(counts["BR-1"], _BRIDGE_COUNTS["BR-1"])
        self.assertEqual(counts["BR-1"], 47)
        self.assertEqual(counts["BR-2"], _BRIDGE_COUNTS["BR-2"])
        self.assertEqual(counts["BR-2"], 3)
        self.assertEqual(counts["BR-3"], _BRIDGE_COUNTS["BR-3"])
        self.assertEqual(counts["BR-3"], 7)
        self.assertEqual(len(_MEMBER_BRIDGE), _TOTAL_MEMBERS)
        self.assertEqual(len(_MEMBER_BRIDGE), 57)

    def test_bridge_covers_every_family_member_and_nothing_else(self) -> None:
        fam_members: set[str] = set()
        for key, path in _FAMILY_MODULES.items():
            mod = importlib.import_module(path)
            members = set(mod.ADAPTERS)
            # every family member is bound, with that family's key
            for m in members:
                self.assertIn(m, _MEMBER_BRIDGE, f"{m} unassigned in _MEMBER_BRIDGE")
                self.assertEqual(_MEMBER_BRIDGE[m][1], key, f"{m} wrong family key")
            fam_members |= members
        bridge_members = set(_MEMBER_BRIDGE)
        self.assertEqual(fam_members, bridge_members)  # no overlap, no unassigned

    def test_bridge_exactly_matches_central_adapters(self) -> None:
        self.assertEqual(set(_MEMBER_BRIDGE), set(ADAPTERS))

    def test_gemini_cli_target_is_exactly_gemini_md(self) -> None:
        self.assertEqual(ADAPTERS["gemini-cli"].target, "GEMINI.md")

    def test_br2_members_are_the_three_documented(self) -> None:
        br2 = {m for m, (b, _fk) in _MEMBER_BRIDGE.items() if b == "BR-2"}
        self.assertEqual(br2, {"cursor-server", "continue", "continue-jetbrains"})

    def test_br3_members_are_the_seven_documented(self) -> None:
        self.assertEqual(
            BR3_MEMBERS,
            [
                "autogpt",
                "chatdev",
                "crewai",
                "langgraph",
                "metagpt",
                "openhands",
                "swe-bench",
            ],
        )

    # -----------------------------------------------------------------------
    # Detection-before-world-load + absent/unknown zero-write noop
    # -----------------------------------------------------------------------

    def test_absent_member_is_zero_write_noop_without_world_load(self) -> None:
        calls = {"world": 0}
        real = cpa.load_environment_pack
        with mock.patch.object(
            cpa,
            "load_environment_pack",
            lambda p: (calls.__setitem__("world", calls["world"] + 1), real(p))[1],
        ):
            self._force_detect("agent_frameworks", "absent")
            before = _tree_files(self.scratch)
            result = cpa.activate_adapter("crewai", self.scratch)
        self.assertEqual(result["action"], "noop")
        self.assertIs(result["connected"], False)
        self.assertIs(result["changed"], False)
        self.assertIs(result["safe"], True)
        self.assertEqual(result["reason_code"], "host_not_detected")
        self.assertEqual(calls["world"], 0)  # detection gated before any world load
        self.assertEqual(_tree_files(self.scratch), before)  # zero filesystem mutation

    def test_unknown_member_is_zero_write_noop(self) -> None:
        self._force_detect("agent_frameworks", "unknown")
        result = cpa.activate_adapter("crewai", self.scratch)
        self.assertEqual(result["action"], "noop")
        self.assertEqual(result["reason_code"], "host_not_detected")
        self.assertIs(result["connected"], False)

    def test_detection_runs_before_world_load(self) -> None:
        order: list[str] = []
        real = cpa.load_environment_pack
        mod = importlib.import_module(_FAMILY_MODULES["agent_frameworks"])
        with mock.patch.object(
            cpa,
            "load_environment_pack",
            lambda p: (order.append("world"), real(p))[1],
        ), mock.patch.object(
            mod,
            "detect",
            lambda n, r: (order.append("detect"), {"status": "absent", "method": "m", "evidence": {}})[1],
        ):
            cpa.activate_adapter("crewai", self.scratch)
        self.assertEqual(order, ["detect"])  # detect first; world never reached

    # -----------------------------------------------------------------------
    # BR-3 zero-write NOT_ESTABLISHED noop (all seven), even when forced installed
    # -----------------------------------------------------------------------

    def test_br3_member_is_zero_write_noop_even_when_installed(self) -> None:
        for member in BR3_MEMBERS:
            with self.subTest(member=member):
                family_key = _MEMBER_BRIDGE[member][1]
                self._force_detect(family_key, "installed")
                calls = {"world": 0}
                real = cpa.load_environment_pack
                with mock.patch.object(
                    cpa,
                    "load_environment_pack",
                    lambda p: (calls.__setitem__("world", calls["world"] + 1), real(p))[1],
                ):
                    before = _tree_files(self.scratch)
                    result = cpa.activate_adapter(member, self.scratch)
                self.assertEqual(result["action"], "noop")
                self.assertIs(result["connected"], False)
                self.assertIs(result["changed"], False)
                self.assertIs(result["safe"], True)
                self.assertEqual(result["reason_code"], "read_surface_not_established")
                self.assertEqual(result["bridge_id"], "BR-3")
                self.assertEqual(result["read_surface_disposition"], "NOT_ESTABLISHED")
                self.assertEqual(calls["world"], 0)  # BR-3 needs no world
                self.assertEqual(_tree_files(self.scratch), before)  # zero filesystem mutation

    # -----------------------------------------------------------------------
    # Canonical result shape / truth table
    # -----------------------------------------------------------------------

    def test_canonical_result_carries_bridge_and_disposition(self) -> None:
        self._force_detect("agent_frameworks", "absent")
        result = cpa.activate_adapter("crewai", self.scratch)
        self.assertEqual(result["member"], "crewai")
        self.assertEqual(result["family"], "agent_frameworks")
        self.assertEqual(result["bridge_id"], "BR-3")
        self.assertEqual(result["read_surface_disposition"], "NOT_ESTABLISHED")
        self.assertEqual(result["detection"]["status"], "absent")
        self.assertEqual(result["target_file"], ADAPTERS["crewai"].target)

    def test_probe_context_bypasses_detection_and_br3_gate(self) -> None:
        # A BR-3 member in probe context skips both the detect gate and the BR-3
        # zero-write gate (probe renders to scratch only), proceeding to world
        # load.  With no manifest present this raises FileNotFoundError, proving
        # the BR-3 gate did NOT short-circuit to a canonical noop.
        self._force_detect("agent_frameworks", "absent")
        with self.assertRaises(FileNotFoundError):
            cpa.activate_adapter("crewai", self.scratch, _probe_context=True)

    # -----------------------------------------------------------------------
    # Dynamic write-provenance (authoritative mutation-boundary check)
    # -----------------------------------------------------------------------

    def test_br3_engine_mutates_nothing_even_when_installed(self) -> None:
        """Authoritative mutation provenance: the engine performs zero filesystem
        mutation (create/modify/delete) for a BR-3 member even when detection is
        forced ``installed``."""
        _seed_files(self.scratch)
        for member in BR3_MEMBERS:
            with self.subTest(member=member):
                family_key = _MEMBER_BRIDGE[member][1]
                self._force_detect(family_key, "installed")
                before = _tree_fingerprint(self.scratch)
                cpa.activate_adapter(member, self.scratch)
                self.assertEqual(_tree_fingerprint(self.scratch), before)

    def test_agentfw_family_wrapper_is_pure_forwarding_zero_write(self) -> None:
        """Wrapper/unreachability + mutation provenance for the *converted*
        agentfw family: ``activate`` is a forwarding call over ``activate_adapter``
        that mutates nothing for all five BR-3 members — and needs no Git repo
        (the BR-3 gate short-circuits before any world/git resolution)."""
        root = self.scratch
        mod = importlib.import_module(_FAMILY_MODULES["agent_frameworks"])
        _seed_files(root)
        before = _tree_fingerprint(root)
        for member in mod.ADAPTERS:
            with mock.patch.object(
                mod,
                "detect",
                lambda n, r: {"status": "installed", "method": "forced", "evidence": {}},
            ):
                result = mod.activate(member, root)
            self.assertEqual(result["action"], "noop", member)
            self.assertEqual(result["native_paths"], [], member)
            self.assertEqual(_tree_fingerprint(root), before, member)
        # the family wrapper is a thin projection over the one engine
        self.assertIn("_project_canonical", mod.__dict__)
        self.assertEqual(mod.activate.__doc__.lower().count("forwarding wrapper"), 1)


if __name__ == "__main__":
    unittest.main()
