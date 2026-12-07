"""LC1.12 — regression proofs for the LC1.15 defect fixes routed to K2 (worker K2).

Focused suite only — run with::

    python -m unittest runtime.tests.test_live_attestation_k2_regressions -v

One executed test per defect V1/V2 routed back to the attestation kernel:

* **F1 — implemented-but-unwired** (V1 ``Scenario2ImplementedButUnwiredTests``):
  the declared integration entry point must exist at HEAD, define its symbol
  when one is claimed, and be part of the activation binding (file form), or
  be referenced by an activation-bound file committed at HEAD (hook/config
  wiring form); anything else denies with a precise reason.
* **F3 — rendered-file-only probe** (V1 ``Scenario8RenderedFileProbeTests``):
  ``probe.identity`` must resolve against a real registered probe source (the
  K1 completion contract, the trust anchor's committed ``registered_probes``,
  or a committed probe declaration at HEAD); the evidence file must then be a
  machine-readable probe result attributed to that probe with a PASS verdict —
  file existence alone can never satisfy ``observed_live_result``.
* **O1 — producer round-trip** (V1 observation O1 / IQ-13): plain
  ``create_attestation()`` output carries a ``level`` normalized through K1's
  ``normalize_level``, defaulting honestly to ``verified`` — never OPERATIONAL.
* **D6 — pathless dependency honesty** (V2 probe E3): a dependency fingerprint
  with no path cannot be re-hashed, so the signer marks it
  ``unverifiable_at_verify``; an unmarked pathless entry denies verification.

Discipline: signing keys live in per-suite temp dirs (never ``~/.cosmos``,
never the worktree); fixtures are throwaway git repositories; the real
repository (ledger, receipts, anchor) is read-only here.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools import cosmos_live_attestation as la
from tools import cosmos_levels_of_done as lod

ENVELOPE = ("attestation_id", "attestation_digest", "signature")

UNWIREABLE_ENTRY = "tools/live_execution_path.py:run"  # never existed in any fixture


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _run(repo: Path, *args: str, check: bool = True) -> str:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="K2 Regression Test",
        GIT_AUTHOR_EMAIL="k2-regression@localhost",
        GIT_COMMITTER_NAME="K2 Regression Test",
        GIT_COMMITTER_EMAIL="k2-regression@localhost",
    )
    proc = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {args} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


class RegressionFixture(unittest.TestCase):
    """One base repository + honest attestation; each test gets a private copy."""

    PROBE_IDENTITY = "probe-k2-regression"
    PROBE_VERSION = "1.0.0"

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="k2-regressions-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls._base = Path(cls._tmp.name)
        cls.repo = cls._base / "repo"
        cls.key_dir = cls._base / "keys"
        for name in ("tools", "config", "deps", "evidence", "docs"):
            (cls.repo / name).mkdir(parents=True, exist_ok=True)
        (cls.repo / "tools" / "demo.py").write_text("def main():\n    return 1\n", encoding="utf-8")
        (cls.repo / "config" / "app.json").write_text('{"mode": "live"}\n', encoding="utf-8")
        (cls.repo / "deps" / "lib.txt").write_text("lib-v1\n", encoding="utf-8")
        # Committed probe declaration: registers the fixture probe (identity +
        # pinned version) and doubles as the attributed PASS evidence.
        (cls.repo / "evidence" / "probe.json").write_text(
            json.dumps({
                "status": "PASS",
                "probe": {"identity": cls.PROBE_IDENTITY, "version": cls.PROBE_VERSION},
                "observed": "demo main() invoked on the live path",
            }) + "\n",
            encoding="utf-8",
        )
        # Committed JSON evidence that declares NO probe (attribution-denied fixture).
        (cls.repo / "evidence" / "raw.json").write_text('{"status": "PASS"}\n', encoding="utf-8")
        # Committed JSON evidence attributed to a DIFFERENT probe.
        (cls.repo / "evidence" / "other.json").write_text(
            '{"status": "PASS", "probe": "someone-elses-probe"}\n', encoding="utf-8"
        )
        (cls.repo / "docs" / "rendered-report.md").write_text(
            "# Rendered report\n\nThis rendered file exists.\n", encoding="utf-8"
        )
        _run(cls.repo, "init", "-q")
        _run(cls.repo, "add", "-A")
        _run(cls.repo, "commit", "-q", "-m", "fixture base")
        anchor = la.init_trust_anchor(cls.repo, key_dir=cls.key_dir)
        assert anchor["activated"], "fixture trust anchor must activate"
        assert anchor["registered_probes"] == [], "fixture anchor starts with an empty probe registry"
        _run(cls.repo, "add", "-A")
        _run(cls.repo, "commit", "-q", "-m", "register live-attestation trust anchor")
        (cls._base / "copies").mkdir(exist_ok=True)

    def setUp(self) -> None:
        self.dest = self._base / "copies" / self._testMethodName
        if self.dest.exists():
            shutil.rmtree(self.dest)
        shutil.copytree(self.repo, self.dest)
        self.root = self.dest

    # -- helpers -----------------------------------------------------------

    def create(self, **overrides) -> dict:
        kwargs = dict(
            capability_id="capability:demo-wiring",
            obligation_id="OBL-LAUNCH-LC1.12-REG",
            work_unit="LC1.12",
            integration_entry_point="tools/demo.py:main",
            probe={"identity": self.PROBE_IDENTITY, "version": self.PROBE_VERSION},
            observed_live_result={
                "status": "PASS",
                "summary": "probe observed the live integration path",
                "observed_at": _utc(),
                "evidence": "evidence/probe.json",
            },
            bound_paths=["config/app.json"],
            dependency_paths=["deps/lib.txt"],
            key_dir=self.key_dir,
        )
        kwargs.update(overrides)
        return la.create_attestation(self.root, **kwargs)

    @staticmethod
    def body(attestation: dict) -> dict:
        return {k: v for k, v in attestation.items() if k not in ENVELOPE}

    def resign(self, body: dict) -> dict:
        return la.sign_attestation(body, key_dir=self.key_dir)

    def verify(self, attestation: dict) -> tuple[bool, str]:
        ok, reason = la.verify_attestation(self.root, attestation)
        self.assertIsInstance(reason, str)
        return ok, reason

    def assertDenied(self, attestation: dict, *needles: str) -> str:
        ok, reason = self.verify(attestation)
        self.assertFalse(ok, f"expected denial for {needles!r}, but verification passed: {reason}")
        lowered = reason.lower()
        for needle in needles:
            self.assertIn(needle.lower(), lowered, f"denial reason {reason!r} lacks {needle!r}")
        return reason

    def assertVerified(self, attestation: dict) -> str:
        ok, reason = self.verify(attestation)
        self.assertTrue(ok, f"expected verification to pass, got: {reason}")
        return reason


# ---------------------------------------------------------------------------
# F1 — implemented-but-unwired entry point must never verify
# ---------------------------------------------------------------------------


class EntryPointLivePathTests(RegressionFixture):
    def test_control_honest_entry_point_verifies(self) -> None:
        self.assertVerified(self.create())

    def test_unwired_entry_point_with_unrelated_binding_denied(self) -> None:
        # The builder signs the claim (a well-formed claim must be signable so
        # verification can deny it precisely), then verification resolves it.
        attestation = self.create(integration_entry_point=UNWIREABLE_ENTRY)
        reason = self.assertDenied(
            attestation,
            "integration entry point 'tools/live_execution_path.py:run'",
            "no file 'tools/live_execution_path.py' at HEAD",
            "does not exist in the repository",
        )
        self.assertIn("live_execution_path", reason)

    def test_entry_point_symbol_missing_at_head_denied(self) -> None:
        attestation = self.create(integration_entry_point="tools/demo.py:activate")
        self.assertDenied(
            attestation,
            "does not define symbol 'activate'",
            "not wired onto the live path",
        )

    def test_entry_point_file_outside_activation_binding_denied(self) -> None:
        # The file exists at HEAD, but an activation binding that never
        # re-hashes it cannot prove it is on the live path.
        attestation = self.create()
        body = self.body(attestation)
        body["activation"]["bound_paths"] = [
            entry for entry in body["activation"]["bound_paths"]
            if entry["path"] != "tools/demo.py"
        ]
        self.assertTrue(body["activation"]["bound_paths"], "config binding remains")
        body["activation"]["fingerprint"] = la._fingerprint(body["activation"]["bound_paths"])
        self.assertDenied(
            self.resign(body),
            "is not part of the activation binding",
            "unwired",
        )

    def test_absolute_entry_point_denied(self) -> None:
        attestation = self.create(integration_entry_point="C:\\outside\\run.py:main", bound_paths=["config/app.json"])
        self.assertDenied(attestation, "absolute", "outside the repository")

    def test_dotted_module_entry_point_resolves_and_verifies(self) -> None:
        attestation = self.create(integration_entry_point="tools.demo:main")
        self.assertVerified(attestation)
        bound = {e["path"] for e in attestation["activation"]["bound_paths"]}
        self.assertIn("tools/demo.py", bound, "builder binds the module's file")

    def test_wiring_token_referenced_by_committed_bound_config_verifies(self) -> None:
        config = self.root / "config" / "app.json"
        config.write_text(
            '{"mode": "live", "hooks": {"post-commit": "tools/demo.py:main"}}\n', encoding="utf-8"
        )
        _run(self.root, "add", "-A")
        _run(self.root, "commit", "-q", "-m", "wire post-commit hook")
        attestation = self.create(integration_entry_point="post-commit")
        self.assertVerified(attestation)

    def test_wiring_token_unreferenced_by_any_bound_file_denied(self) -> None:
        attestation = self.create(integration_entry_point="ghost-hook")
        self.assertDenied(
            attestation,
            "not on the live path",
            "no activation-bound file at HEAD references it",
        )


# ---------------------------------------------------------------------------
# F3 — registered probe identity + probe-attributed evidence
# ---------------------------------------------------------------------------


class RegisteredProbeTests(RegressionFixture):
    def test_control_registered_probe_attributed_evidence_verifies(self) -> None:
        self.assertVerified(self.create())

    def test_unknown_probe_identity_denied(self) -> None:
        # The exact V1 scenario-8 probe identity: nothing registers it.
        attestation = self.create(probe={"identity": "file-exists-probe", "version": "0.0.1"})
        self.assertDenied(attestation, "probe identity 'file-exists-probe' is not a registered probe")

    def test_rendered_file_evidence_denied_for_registered_probe(self) -> None:
        # Registration resolves (the fixture probe IS declared at HEAD), but a
        # rendered markdown file cannot satisfy observed_live_result.
        attestation = self.create(
            observed_live_result={
                "status": "PASS",
                "summary": "rendered file docs/rendered-report.md exists",
                "observed_at": _utc(),
                "evidence": "docs/rendered-report.md",
            },
        )
        self.assertDenied(
            attestation,
            "not a machine-readable probe result",
            "file existence alone cannot satisfy observed_live_result",
        )

    def test_json_evidence_without_probe_attribution_denied(self) -> None:
        attestation = self.create(
            observed_live_result={
                "status": "PASS",
                "summary": "json evidence that never names its probe",
                "observed_at": _utc(),
                "evidence": "evidence/raw.json",
            },
        )
        self.assertDenied(
            attestation,
            "not attributed to probe 'probe-k2-regression'",
            "evidence declares probe None",
        )

    def test_evidence_attributed_to_a_different_probe_denied(self) -> None:
        attestation = self.create(
            observed_live_result={
                "status": "PASS",
                "summary": "someone else's probe result",
                "observed_at": _utc(),
                "evidence": "evidence/other.json",
            },
        )
        self.assertDenied(
            attestation,
            "not attributed to probe 'probe-k2-regression'",
            "evidence declares probe 'someone-elses-probe'",
        )

    def test_probe_version_mismatch_against_pinned_declaration_denied(self) -> None:
        attestation = self.create(probe={"identity": self.PROBE_IDENTITY, "version": "9.9.9"})
        self.assertDenied(
            attestation,
            "version '9.9.9' does not match the version pinned by",
            "probe-k2-regression",
        )

    def test_anchor_registered_probes_registry_is_loaded_fail_closed(self) -> None:
        anchor = la.load_trust_anchor(self.root)
        self.assertEqual(anchor["registered_probes"], [])
        self.assertNotIn(self.PROBE_IDENTITY, json.dumps(anchor["registered_probes"]),
                         "registration must never silently appear in the anchor")

    def test_committed_declaration_registers_probe_without_anchor_entry(self) -> None:
        declarations = la._probe_declarations(self.root, self.PROBE_IDENTITY)
        self.assertTrue(declarations, "the committed probe.json declares the fixture probe")
        self.assertEqual(declarations[0].get("version"), self.PROBE_VERSION)
        self.assertEqual(la._probe_declarations(self.root, "no-such-probe-anywhere"), [])


# ---------------------------------------------------------------------------
# O1 — evidence level emitted per K1's ladder (honest default, never free
# OPERATIONAL)
# ---------------------------------------------------------------------------


class EvidenceLevelTests(RegressionFixture):
    def test_create_emits_level_with_honest_default(self) -> None:
        attestation = self.create()
        self.assertIn("level", attestation, "O1: plain create_attestation output must carry level")
        default = attestation["level"]
        self.assertEqual(lod.normalize_level(default), default, "level must be the normalized rung")
        self.assertEqual(default, "verified", "default must be the honest builder floor")
        self.assertNotEqual(default, lod.OPERATIONAL, "the default must never be OPERATIONAL")
        self.assertVerified(attestation)

    def test_create_accepts_level_input_and_normalizes(self) -> None:
        attestation = self.create(level="OPERATIONAL")
        self.assertEqual(attestation["level"], "operational")

    def test_create_accepts_evidence_level_alias_input(self) -> None:
        attestation = self.create(evidence_level="Robust")
        self.assertEqual(attestation["level"], "robust")

    def test_conflicting_level_spellings_rejected(self) -> None:
        with self.assertRaises(la.AttestationError) as ctx:
            self.create(level="verified", evidence_level="operational")
        self.assertIn("disagree", str(ctx.exception))

    def test_unknown_level_rejected_fail_closed(self) -> None:
        with self.assertRaises(la.AttestationError) as ctx:
            self.create(level="production-ready")
        self.assertIn("not a rung of the single levels-of-done ladder", str(ctx.exception))

    def test_round_trip_with_declared_operational_level_verifies(self) -> None:
        attestation = self.create(level="operational")
        self.assertVerified(attestation)

    def test_attestation_with_unknown_level_denied_by_verification(self) -> None:
        body = self.body(self.create())
        body["level"] = "banana"
        self.assertDenied(self.resign(body), "invalid field level", "not a rung")

    def test_level_absent_is_still_a_valid_k2_body_for_k3_to_gate(self) -> None:
        # K2 does not enforce the capability floor (K3 does, against K1's
        # contract); it only refuses a level that is not a rung.
        body = self.body(self.create())
        body.pop("level")
        self.assertVerified(self.resign(body))


# ---------------------------------------------------------------------------
# D6 — pathless dependency fingerprints must be marked unverifiable_at_verify
# ---------------------------------------------------------------------------


class PathlessDependencyTests(RegressionFixture):
    def test_pathless_dependency_is_marked_and_verifies(self) -> None:
        digest = la.file_sha256(self.root / "deps" / "lib.txt")
        attestation = self.create(
            dependency_paths=[],
            dependencies=[{"name": "reqs", "sha256": digest}],
        )
        dep = attestation["dependencies"][0]
        self.assertNotIn("path", dep)
        self.assertIs(dep.get("unverifiable_at_verify"), True,
                      "D6: a pathless fingerprint must be explicitly marked")
        self.assertVerified(attestation)

    def test_pathless_dependency_without_marker_denied(self) -> None:
        digest = la.file_sha256(self.root / "deps" / "lib.txt")
        attestation = self.create(
            dependency_paths=[],
            dependencies=[{"name": "reqs", "sha256": digest}],
        )
        body = self.body(attestation)
        body["dependencies"][0].pop("unverifiable_at_verify")
        self.assertDenied(
            self.resign(body),
            "pathless entry 'reqs' is not marked unverifiable_at_verify",
            "cannot be re-hashed at verification",
        )

    def test_marker_on_path_bound_dependency_rejected_at_signing(self) -> None:
        with self.assertRaises(la.AttestationError) as ctx:
            self.create(dependencies=[{
                "name": "reqs",
                "path": "deps/lib.txt",
                "sha256": la.file_sha256(self.root / "deps" / "lib.txt"),
                "unverifiable_at_verify": True,
            }])
        self.assertIn("unverifiable_at_verify", str(ctx.exception))

    def test_marker_with_path_denied_by_verification(self) -> None:
        digest = la.file_sha256(self.root / "deps" / "lib.txt")
        attestation = self.create(
            dependency_paths=[],
            dependencies=[{"name": "reqs", "sha256": digest}],
        )
        body = self.body(attestation)
        body["dependencies"][0]["path"] = "deps/lib.txt"
        self.assertDenied(self.resign(body), "yet is marked unverifiable_at_verify")

    def test_path_bound_dependency_unchanged_and_verifies(self) -> None:
        attestation = self.create()
        dep = next(d for d in attestation["dependencies"] if d.get("path") == "deps/lib.txt")
        self.assertNotIn("unverifiable_at_verify", dep, "re-hashable dependencies stay unmarked")
        self.assertVerified(attestation)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
