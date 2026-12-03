"""LC1.14 focused tests — certification invalidation (stale/invalidation/reopen).

Sole-owner test file for worker K4 (``tools/cosmos_cert_invalidation.py``).
Run ONLY this module:

    python -m unittest runtime.tests.test_cert_invalidation_k4 -v

Every fixture is a temporary git repository created inside the test's own
temp directory: no writes anywhere else, no ledger access, no certify()
calls, no kernel signing. Scenarios proven end to end at the decision
level: commit change -> invalidate -> reopen; bound artifact / config flip
-> invalidate -> reopen; host version drift -> invalidate -> reopen;
dependency fingerprint drift, freshness expiry, unreachable history,
tampered tree, unreadable/missing evidence, and fail-closed behaviour for
every unresolvable dependency.
"""
from __future__ import annotations

import hashlib
import json
import re
from tools import cosmos_proc as subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import tools.cosmos_cert_invalidation as ci
import tools.cosmos_obligations as obl

OID = "OBL-TEST-K4-LC1.14"
REASON_PREFIX = re.compile(r"^dependency '[a-z_]+': ")
FIVE_KEYS = ("code", "dependency", "expected", "observed", "reason")


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def _digest_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _run_git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


class _RepoFixture:
    """Temp git repo with a live-style attestation bound to its real state."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="cosmos-k4-invalidation-")
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(
            ["git", "-c", "init.defaultBranch=main", "init", "-q", str(self.repo)],
            check=True, capture_output=True,
        )
        _run_git(self.repo, "symbolic-ref", "HEAD", "refs/heads/main")
        _run_git(self.repo, "config", "user.name", "K4 Fixture")
        _run_git(self.repo, "config", "user.email", "k4-fixture@example.invalid")
        _run_git(self.repo, "config", "commit.gpgsign", "false")
        hooks = self.repo / ".no-hooks"
        hooks.mkdir()
        _run_git(self.repo, "config", "core.hooksPath", ".no-hooks")

        self.write("app/capability.py", "def main():\n    return 'live'\n")
        self.write("app/lib.py", "LIB_VERSION = '1.0.0'\n")
        self.write("config/app.json", json.dumps({"mode": "strict", "ttl": 3600}))
        self.write("probes/live_probe.py", "def probe():\n    return True\n")
        self.write("evidence/live-result.json", json.dumps({"status": "PASS"}))
        self.commit("initial capability commit")

        self.attestation_dir = self.repo / ci.ATTESTATIONS_RELATIVE
        self.attestation_dir.mkdir(parents=True, exist_ok=True)
        self.moment = time.time()

    def cleanup(self) -> None:
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def commit(self, message: str) -> None:
        _run_git(self.repo, "add", "-A")
        _run_git(self.repo, "commit", "-q", "-m", message)

    def head(self) -> str:
        return _run_git(self.repo, "rev-parse", "HEAD").lower()

    def tree_of(self, commit: str) -> str:
        return _run_git(self.repo, "rev-parse", f"{commit}^{{tree}}").lower()

    def digest(self, rel: str) -> str:
        return "sha256:" + hashlib.sha256((self.repo / rel).read_bytes()).hexdigest()

    def default_observed(self) -> dict:
        """Live probe observation for the pristine fixture (HEAD comes from git)."""
        return {
            "probe": {"identity": "cosmos.live-probe/k4-fixture", "version": "1.0.0"},
        }

    def build_attestation(
        self,
        *,
        obligation_id: str = OID,
        commit: str | None = None,
        tree: str | None = None,
        produced_at: str | None = None,
        ttl: int = 3600,
        host: dict | None = None,
        probe: dict | None = None,
        dependencies: list | None = None,
        bound_paths: dict | None = None,
        evidence: str = "evidence/live-result.json",
    ) -> dict:
        commit = commit or self.head()
        if tree is None:
            tree = self.tree_of(commit)
        if bound_paths is None:
            bound_paths = {
                "app/capability.py": self.digest("app/capability.py"),
                "config/app.json": self.digest("config/app.json"),
            }
        entries = [{"path": path, "sha256": digest} for path, digest in sorted(bound_paths.items())]
        if dependencies is None:
            dependencies = [
                {"name": "app-lib", "path": "app/lib.py", "sha256": self.digest("app/lib.py")},
            ]
        return {
            "schema": "cosmos.live-attestation/1",
            "capability_id": "cap:k4-fixture",
            "obligation_id": obligation_id,
            "work_unit": "LC1.14",
            "commit_sha": commit,
            "tree_sha": tree,
            "integration_entry_point": "app/capability.py:main",
            "activation": {"fingerprint": _digest_text(json.dumps(entries, sort_keys=True)), "bound_paths": entries},
            "probe": dict(probe or {"identity": "cosmos.live-probe/k4-fixture", "version": "1.0.0"}),
            "observed_live_result": {
                "status": "PASS",
                "summary": "fixture live pass",
                "observed_at": _iso(self.moment - 30),
                "evidence": evidence,
                "evidence_sha256": self.digest(evidence),
            },
            "host": dict(host or ci.observe_host()),
            "dependencies": dependencies,
            "auto_trigger": {"required": False, "proof": None},
            "produced_at": produced_at or _iso(self.moment - 60),
            "ttl_seconds": ttl,
        }

    def install(self, attestation: dict, name: str = OID) -> Path:
        path = self.attestation_dir / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(attestation, indent=2, sort_keys=True), encoding="utf-8")
        return path

    def attestation_path(self, name: str = OID) -> Path:
        return self.attestation_dir / f"{name}.json"


class CertInvalidationK4Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = _RepoFixture()
        self.addCleanup(self.fx.cleanup)
        self.attestation = self.fx.build_attestation()
        self.fx.install(self.attestation)
        self.observed = self.fx.default_observed()
        self.now = self.fx.moment

    # ------------------------------------------------------------------
    # 1. Certification dependency identity
    # ------------------------------------------------------------------

    def test_identity_enumerates_every_bound_dependency(self):
        receipt = {"target": {"commit": self.fx.head(), "tree": self.fx.tree_of(self.fx.head())}}
        identity = ci.certification_dependency_identity(self.fx.repo, OID, receipt=receipt)

        self.assertEqual(identity["schema"], ci.IDENTITY_SCHEMA)
        self.assertEqual(identity["obligation_id"], OID)
        self.assertEqual(identity["attestation_obligation_id"], OID)
        # commit + tree SHA
        self.assertEqual(identity["commit_sha"], self.fx.head())
        self.assertEqual(identity["tree_sha"], self.fx.tree_of(self.fx.head()))
        # activation/configuration fingerprint + bound paths
        self.assertTrue(ci._DIGEST.match(identity["activation"]["fingerprint"]))
        self.assertEqual(
            sorted(entry["path"] for entry in identity["activation"]["bound_paths"]),
            ["app/capability.py", "config/app.json"],
        )
        # host/harness identity + version
        self.assertEqual(identity["host"]["identity"], ci.observe_host()["identity"])
        self.assertIn("harness_version", identity["host"])
        # dependency fingerprints
        self.assertEqual(identity["dependencies"][0]["name"], "app-lib")
        self.assertTrue(ci._DIGEST.match(identity["dependencies"][0]["sha256"]))
        # probe identity/version
        self.assertEqual(identity["probe"]["identity"], "cosmos.live-probe/k4-fixture")
        self.assertEqual(identity["probe"]["version"], "1.0.0")
        # evidence + freshness/TTL inputs
        self.assertEqual(identity["evidence"]["path"], "evidence/live-result.json")
        self.assertEqual(identity["freshness"]["ttl_seconds"], 3600)
        self.assertIn("produced_at", identity["freshness"])
        self.assertIn("expires_at", identity["freshness"])
        # receipt evidence
        self.assertEqual(identity["receipt"]["commit"], self.fx.head())
        self.assertEqual(identity["receipt"]["tree"], self.fx.tree_of(self.fx.head()))

    def test_identity_missing_attestation_fails_closed(self):
        with self.assertRaises(ci.InvalidationError) as ctx:
            ci.certification_dependency_identity(self.fx.repo, "OBL-DOES-NOT-EXIST")
        self.assertEqual(ctx.exception.code, "attestation-missing")
        self.assertEqual(ctx.exception.dependency, "attestation")

    def test_identity_malformed_fields_name_the_dependency(self):
        cases = [
            ({**self.attestation, "commit_sha": "not-a-sha"}, "commit"),
            ({**self.attestation, "tree_sha": "1234"}, "tree"),
            ({**self.attestation, "activation": "gone"}, "activation"),
            ({**self.attestation, "host": {"identity": ""}}, "host"),
            ({**self.attestation, "probe": {"identity": "p"}}, "probe"),
            ({**self.attestation, "dependencies": [{"name": "x"}]}, "dependency"),
            ({**self.attestation, "observed_live_result": {"evidence": "e"}}, "evidence"),
            ({**self.attestation, "produced_at": "yesterday"}, "freshness"),
            ({**self.attestation, "ttl_seconds": 0}, "freshness"),
        ]
        for broken, dependency in cases:
            with self.assertRaises(ci.InvalidationError, msg=f"expected {dependency} failure") as ctx:
                ci.certification_dependency_identity(self.fx.repo, OID, broken)
            self.assertEqual(ctx.exception.dependency, dependency)
            self.assertEqual(ctx.exception.code, "attestation-malformed")

    # ------------------------------------------------------------------
    # 2. Stale-attestation detection (clean baseline first)
    # ------------------------------------------------------------------

    def test_clean_observed_state_is_not_stale(self):
        stale, reasons = ci.is_stale(
            self.fx.repo, OID, observed=self.observed, now=self.now
        )
        self.assertEqual((stale, reasons), (False, []))
        self.assertEqual(ci.validate_bound_state(self.fx.repo, OID, observed=self.observed, now=self.now), [])

    def test_commit_change_invalidates_and_reopens(self):
        # A new commit lands after certification (does not even touch bound files).
        self.fx.write("docs/notes.md", "later work\n")
        self.fx.commit("unrelated follow-up commit")

        stale, reasons = ci.is_stale(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertTrue(stale)
        self.assertEqual([entry["code"] for entry in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)], ["commit-changed"])

        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'commit': "), decision["reason"])
        # evidence-quoted: both the declared and the observed commit are named
        self.assertIn(self.attestation["commit_sha"][:12], decision["reason"])
        self.assertIn(self.fx.head()[:12], decision["reason"])
        self.assertTrue(any("dependency 'commit'" in reason for reason in reasons))

    def test_bound_artifact_change_uncommitted_invalidates(self):
        self.fx.write("app/capability.py", "def main():\n    return 'broken'\n")

        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["activation-path-changed"])

        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'activation': "), decision["reason"])

    def test_config_flip_committed_invalidates_both_commit_and_config(self):
        self.fx.write("config/app.json", json.dumps({"mode": "permissive", "ttl": 60}))
        self.fx.commit("flip config to permissive")

        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["commit-changed", "activation-path-changed"])

        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(REASON_PREFIX.match(decision["reason"]), decision["reason"])

    def test_missing_bound_artifact_fails_closed(self):
        (self.fx.repo / "config/app.json").unlink()
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["activation-path-missing"])

    # ------------------------------------------------------------------
    # 3. Host / dependency / probe / freshness invalidation
    # ------------------------------------------------------------------

    def test_host_version_drift_invalidates(self):
        declared = dict(ci.observe_host())
        declared["harness_version"] = "1.0.0"
        attestation = self.fx.build_attestation(host=declared)
        self.fx.install(attestation)

        # Explicit drift observation.
        observed = {**self.observed, "host": {"harness_version": "2.0.0"}}
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=observed, now=self.now)]
        self.assertEqual(codes, ["host-version-changed"])

        decision = ci.reopen_decision(self.fx.repo, OID, observed=observed, now=self.now)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'host': "), decision["reason"])
        self.assertIn("1.0.0", decision["reason"])
        self.assertIn("2.0.0", decision["reason"])

        # Default observation (harness_version env is not "1.0.0") is also drift.
        default_stale, _ = ci.is_stale(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertTrue(default_stale)

    def test_host_identity_drift_invalidates(self):
        observed = {**self.observed, "host": {"identity": "host-deadbeefdeadbeef"}}
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=observed, now=self.now)]
        self.assertEqual(codes, ["host-identity-changed"])

    def test_dependency_fingerprint_drift_invalidates(self):
        self.fx.write("app/lib.py", "LIB_VERSION = '2.0.0'\n")
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["dependency-changed"])

        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertTrue(decision["reason"].startswith("dependency 'dependency': "), decision["reason"])

    def test_pathless_dependency_is_fail_closed_until_observed(self):
        attestation = self.fx.build_attestation(
            dependencies=[{"name": "runtime-lib", "sha256": "sha256:" + "ab" * 32}]
        )
        self.fx.install(attestation)

        # No live observation supplied -> unverifiable -> stale (fail-closed).
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["dependency-unverifiable"])

        # Matching observation -> congruent.
        observed = {**self.observed, "dependencies": {"runtime-lib": "sha256:" + "ab" * 32}}
        stale, _ = ci.is_stale(self.fx.repo, OID, observed=observed, now=self.now)
        self.assertFalse(stale)

        # Drifted observation -> invalidated.
        observed = {**self.observed, "dependencies": {"runtime-lib": "sha256:" + "cd" * 32}}
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=observed, now=self.now)]
        self.assertEqual(codes, ["dependency-changed"])

    def test_probe_observations_drive_probe_invalidation(self):
        # Declared probe with no observation -> unverifiable -> stale.
        codes = [e["code"] for e in ci.validate_bound_state(self.fx.repo, OID, now=self.now)]
        self.assertEqual(codes, ["probe-unverifiable"])

        # Version drift.
        observed = {"probe": {"identity": "cosmos.live-probe/k4-fixture", "version": "2.0.0"}}
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=observed, now=self.now)]
        self.assertEqual(codes, ["probe-version-changed"])

        # Identity drift.
        observed = {"probe": {"identity": "some.other.probe", "version": "1.0.0"}}
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=observed, now=self.now)]
        self.assertEqual(codes, ["probe-identity-changed"])

    def test_freshness_expiry_invalidates(self):
        attestation = self.fx.build_attestation(
            produced_at=_iso(self.now - 120), ttl=60
        )
        self.fx.install(attestation)
        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'freshness': "), decision["reason"])
        self.assertIn("expired", decision["reason"])

        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["freshness-expired"])

    def test_freshness_backdated_invalidates(self):
        attestation = self.fx.build_attestation(produced_at=_iso(self.now + 3600), ttl=3600)
        self.fx.install(attestation)
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["freshness-backdated"])

    def test_live_evidence_change_invalidates(self):
        self.fx.write("evidence/live-result.json", json.dumps({"status": "FAIL"}))
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["evidence-changed"])

        (self.fx.repo / "evidence/live-result.json").unlink()
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["evidence-missing"])

    # ------------------------------------------------------------------
    # 4. Reopening decision: evidence-quoted, deterministic, never baseless
    # ------------------------------------------------------------------

    def test_reopen_decision_is_deterministic(self):
        first = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        second = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertEqual(first, second)
        self.assertIs(first["reopen"], False)
        self.assertTrue(first["reason"].startswith("no changed or failed dependency"))

        self.fx.write("app/lib.py", "LIB_VERSION = '3.1.4'\n")
        first = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        second = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertEqual(first, second)
        self.assertIs(first["reopen"], True)

    def test_reopen_never_opens_without_a_named_dependency(self):
        scenarios = {}

        def snapshot(label: str) -> None:
            decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
            scenarios[label] = decision

        snapshot("clean")
        self.fx.write("docs/notes.md", "x\n")
        self.fx.commit("commit drift")
        snapshot("commit-change")
        self.fx.write("app/capability.py", "def main():\n    return 0\n")
        snapshot("artifact-change")

        for label, decision in scenarios.items():
            self.assertEqual(sorted(decision), ["reason", "reopen"], label)
            self.assertIsInstance(decision["reopen"], bool, label)
            self.assertIsInstance(decision["reason"], str, label)
            if decision["reopen"]:
                self.assertRegex(decision["reason"], REASON_PREFIX, label)
            else:
                self.assertTrue(decision["reason"].startswith("no changed or failed dependency"), label)

    def test_unreachable_history_invalidates(self):
        # Subject-rewritten scenario: certify a commit on a side branch,
        # then return to unrelated main — the subject is not reachable from
        # observed HEAD, which ALWAYS invalidates (no carrier exception).
        _run_git(self.fx.repo, "checkout", "-q", "-b", "side")
        self.fx.write("docs/side.md", "side work\n")
        self.fx.commit("side-only commit")
        attestation = self.fx.build_attestation()  # binds the side commit (HEAD)
        subject = self.fx.head()
        _run_git(self.fx.repo, "checkout", "-q", "-f", "main")
        self.fx.install(attestation)
        observed = self.fx.default_observed()  # live observation: HEAD is main

        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=observed, now=self.now)]
        self.assertEqual(codes, ["commit-unreachable"])
        decision = ci.reopen_decision(self.fx.repo, OID, observed=observed, now=self.now)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'commit': "), decision["reason"])
        # evidence-quoted: the unreachable subject and the observed HEAD are both named
        self.assertIn(subject[:12], decision["reason"])
        self.assertIn(self.fx.head()[:12], decision["reason"])

    def test_observed_head_override_is_honored(self):
        # A caller-supplied HEAD observation is used instead of live git state.
        self.fx.write("docs/notes.md", "later work\n")
        self.fx.commit("follow-up commit")
        declared = self.attestation["commit_sha"]

        observed = {**self.observed, "head": declared}
        stale, reasons = ci.is_stale(self.fx.repo, OID, observed=observed, now=self.now)
        self.assertEqual((stale, reasons), (False, []))

        observed = {**self.observed, "head": "0" * 40}
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=observed, now=self.now)]
        self.assertEqual(codes, ["commit-unreachable"])

    def test_unresolvable_commit_and_tree_fail_closed(self):
        attestation = self.fx.build_attestation(commit="0" * 40, tree="1" * 40)
        self.fx.install(attestation)
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["commit-unresolvable", "tree-unresolvable"])

    def test_tampered_tree_sha_invalidates(self):
        attestation = self.fx.build_attestation(tree="f" * 40)
        self.fx.install(attestation)
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["tree-mismatch"])

    def test_obligation_mismatch_invalidates(self):
        attestation = self.fx.build_attestation(obligation_id="OBL-SOMEONE-ELSE")
        self.fx.install(attestation)
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["obligation-mismatch"])
        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertTrue(decision["reason"].startswith("dependency 'obligation': "), decision["reason"])

    def test_receipt_evidence_mismatch_invalidates(self):
        matching = {"target": {"commit": self.fx.head(), "tree": self.fx.tree_of(self.fx.head())}}
        stale, _ = ci.is_stale(
            self.fx.repo, OID, receipt=matching, observed=self.observed, now=self.now
        )
        self.assertFalse(stale)

        conflicting = {"target": {"commit": "a" * 40, "tree": "b" * 40}}
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, receipt=conflicting, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["receipt-commit-mismatch", "receipt-tree-mismatch"])

    def test_missing_and_unreadable_attestation_fail_closed(self):
        path = self.fx.attestation_path()
        path.unlink()
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["attestation-missing"])

        path.write_text("{not json", encoding="utf-8")
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["attestation-unreadable"])

        path.write_text("[1, 2, 3]", encoding="utf-8")
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["attestation-unreadable"])

    # ------------------------------------------------------------------
    # 5. Fail-closed validator: precise reasons, never raises
    # ------------------------------------------------------------------

    def test_validate_bound_state_never_raises(self):
        cases = [
            # (root, obligation, attestation, receipt, observed, now)
            (None, OID, self.attestation, None, None, self.now),
            (self.fx.repo, OID, 123, None, None, self.now),
            (self.fx.repo, OID, [], None, None, self.now),
            (self.fx.repo, OID, self.attestation, "not-a-receipt", None, self.now),
            (self.fx.repo, OID, self.attestation, None, "junk", self.now),
            (self.fx.repo, OID, self.attestation, None, {"host": "junk"}, self.now),
            (self.fx.repo, OID, self.attestation, None, {"head": "short"}, self.now),
            (self.fx.repo, OID, self.attestation, None, None, "not-a-time"),
            (self.fx.repo, None, None, None, None, None),
        ]
        for root, oid, att, receipt, observed, now in cases:
            result = ci.validate_bound_state(
                root, oid, att, receipt, observed=observed, now=now
            )
            self.assertIsInstance(result, list, msg=repr((root, oid, att)))
            self.assertGreaterEqual(len(result), 1, msg=repr((root, oid, att)))
            for entry in result:
                self.assertEqual(sorted(entry), sorted(FIVE_KEYS))
                self.assertTrue(entry["code"], entry)
                self.assertTrue(entry["dependency"], entry)
                self.assertRegex(entry["reason"], REASON_PREFIX, entry)

        # A non-git root cannot resolve HEAD: stale with a named commit dependency.
        plain = self.fx.root / "not-a-repo"
        plain.mkdir(exist_ok=True)
        observed = self.fx.default_observed()
        stale, reasons = ci.is_stale(plain, OID, self.attestation, observed=observed, now=self.now)
        self.assertTrue(stale)
        codes = [e["code"] for e in ci.validate_bound_state(
            plain, OID, self.attestation, observed=observed, now=self.now)]
        self.assertIn("head-unresolvable", codes)
        for reason in reasons:
            self.assertRegex(reason, REASON_PREFIX)

    def test_unusable_observation_fails_closed(self):
        result = ci.validate_bound_state(
            self.fx.repo, OID, observed={"probe": "not-an-object"}, now=self.now
        )
        self.assertEqual([e["code"] for e in result], ["observation-unusable"])

        result = ci.validate_bound_state(
            self.fx.repo, OID, observed={"now": "later"}, now=self.now
        )
        self.assertEqual([e["code"] for e in result], ["observation-unusable"])

        result = ci.validate_bound_state(self.fx.repo, OID, now="soon")
        self.assertEqual([e["code"] for e in result], ["observation-unusable"])

    def test_is_stale_never_raises_on_garbage_inputs(self):
        for args in ((None, OID), (self.fx.repo, None), (self.fx.repo, 42)):
            stale, reasons = ci.is_stale(*args, now=self.now)
            self.assertTrue(stale)
            self.assertGreaterEqual(len(reasons), 1)
            for reason in reasons:
                self.assertRegex(reason, REASON_PREFIX)

    # ------------------------------------------------------------------
    # 6. Subject vs carrier (LC1.14 correction — self-invalidating loop)
    # ------------------------------------------------------------------

    def _commit_paths(self, message: str, *rels: str) -> str:
        """Commit ONLY the given repository-relative paths (exact carrier commits)."""
        for rel in rels:
            _run_git(self.fx.repo, "add", rel)
        _run_git(self.fx.repo, "commit", "-q", "-m", message)
        return self.fx.head()

    def _commit_carrier(self, subject: str) -> dict:
        """Commit ONLY the three admissible metadata families; return the receipt.

        The ledger content is written through K3's own append machinery
        (an ``_append_events``-style write), the receipt binds the subject
        commit, and the signed attestation installed by setUp rides along —
        all tracked, all carrier, nothing else.
        """
        receipt_id = "chk-" + "ab" * 10
        receipt = {
            "schema": "cosmos.check-receipt/1",
            "receipt_id": receipt_id,
            "gate_verdict": "PASS",
            "target": {"commit": subject, "tree": self.fx.tree_of(subject)},
        }
        receipt_rel = f"{ci.DURABLE_RECEIPTS_RELATIVE.as_posix()}/{receipt_id}.json"
        receipt_path = self.fx.repo / receipt_rel
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
        obl._append_events(self.fx.repo, [
            {"event": "OPENED", "ts": "2026-09-27T12:00:00+00:00", "obligation_id": OID,
             "namespace": "LAUNCH", "local_id": "LC1.14", "kind": "work-unit"},
        ])
        _run_git(self.fx.repo, "add",
                 receipt_rel,
                 f"{ci.ATTESTATIONS_RELATIVE.as_posix()}/{OID}.json",
                 "governance/obligations/ledger.jsonl")
        _run_git(self.fx.repo, "commit", "-q", "-m", "certification metadata carrier")
        return receipt

    def test_state_a_subject_at_head_is_valid(self):
        """State A: subject committed and HEAD == subject -> valid, not stale."""
        subject = self.fx.head()
        identity = ci.certification_dependency_identity(self.fx.repo, OID)
        self.assertEqual(identity["commit_sha"], subject)  # the certified artifact

        stale, reasons = ci.is_stale(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertEqual((stale, reasons), (False, []))
        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], False)
        self.assertTrue(decision["reason"].startswith("no changed or failed dependency"))
        self.assertIn(subject[:12], decision["reason"])  # the report names the subject

    def test_state_b_carrier_only_advance_stays_valid(self):
        """State B: a commit of ONLY admissible metadata does not invalidate."""
        subject = self.fx.head()
        receipt = self._commit_carrier(subject)
        head = self.fx.head()
        self.assertNotEqual(head, subject)  # HEAD really advanced past the subject

        # the carrier commit really contains only admissible families
        changed = _run_git(self.fx.repo, "diff", "--name-only", subject, head).splitlines()
        self.assertTrue(changed)
        for path in changed:
            self.assertTrue(ci._is_carrier_path(path), path)

        # NOT commit-changed; the full bound state stays congruent (clean)
        stale, reasons = ci.is_stale(
            self.fx.repo, OID, receipt=receipt, observed=self.observed, now=self.now
        )
        self.assertEqual((stale, reasons), (False, []))
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, receipt=receipt, observed=self.observed, now=self.now)]
        self.assertEqual(codes, [])

        # evidence still names the SUBJECT (not HEAD) as the certified artifact
        identity = ci.certification_dependency_identity(self.fx.repo, OID, receipt=receipt)
        self.assertEqual(identity["commit_sha"], subject)
        self.assertEqual(identity["receipt"]["commit"], subject)
        decision = ci.reopen_decision(
            self.fx.repo, OID, receipt=receipt, observed=self.observed, now=self.now
        )
        self.assertIs(decision["reopen"], False)
        self.assertIn(subject[:12], decision["reason"])

    def test_state_c_activation_change_commit_invalidates(self):
        """State C (activation): material change + commit -> both reasons -> reopen."""
        subject = self.fx.head()
        self.fx.write("config/app.json", json.dumps({"mode": "permissive", "ttl": 60}))
        head = self._commit_paths("flip config past the certified state", "config/app.json")
        self.assertNotEqual(head, subject)

        stale, reasons = ci.is_stale(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertTrue(stale)
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["commit-changed", "activation-path-changed"])

        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], True)
        self.assertTrue(decision["reason"].startswith("dependency 'commit': "), decision["reason"])
        commit_reason = next(r for r in reasons if r.startswith("dependency 'commit': "))
        self.assertIn("config/app.json", commit_reason)  # offending material path named
        self.assertIn("carrier", commit_reason)          # cites the admissibility rule
        self.assertIn(subject[:12], commit_reason)       # subject named
        self.assertIn(head[:12], commit_reason)          # observed HEAD named

    def test_state_c_dependency_change_commit_invalidates(self):
        """State C (dependency): dependency change + commit -> both reasons -> reopen."""
        subject = self.fx.head()
        self.fx.write("app/lib.py", "LIB_VERSION = '9.9.9'\n")
        head = self._commit_paths("bump dependency past the certified state", "app/lib.py")
        self.assertNotEqual(head, subject)

        reasons = [e["reason"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["commit-changed", "dependency-changed"])
        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], True)
        commit_reason = next(r for r in reasons if r.startswith("dependency 'commit': "))
        self.assertIn("app/lib.py", commit_reason)  # offending material path named
        self.assertIn(subject[:12], commit_reason)
        dependency_reason = next(r for r in reasons if r.startswith("dependency 'dependency': "))
        self.assertIn("dependency fingerprint changed", dependency_reason)

    def test_docs_only_commit_is_material_by_policy_not_carrier(self):
        """Explicit policy: documentation-only commits are NOT admissible carrier.

        LC1.14 correction rule: ``docs/**`` is material by default — the
        admissible set must never be weakened to "any descendant commit is
        fine"; extension happens only through governance (Class C).
        """
        self.assertNotIn("docs/", ci.CARRIER_ADMISSIBLE_PATHS)
        self.assertFalse(any(family.startswith("docs") for family in ci.CARRIER_ADMISSIBLE_PATHS))
        subject = self.fx.head()
        self.fx.write("docs/notes.md", "later documentation\n")
        head = self._commit_paths("docs-only follow-up", "docs/notes.md")

        stale, reasons = ci.is_stale(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertTrue(stale)
        codes = [e["code"] for e in ci.validate_bound_state(
            self.fx.repo, OID, observed=self.observed, now=self.now)]
        self.assertEqual(codes, ["commit-changed"])  # nothing bound changed, stale by policy
        commit_reason = next(r for r in reasons if r.startswith("dependency 'commit': "))
        self.assertIn("docs/notes.md", commit_reason)
        self.assertIn(subject[:12], commit_reason)
        self.assertIn(head[:12], commit_reason)
        decision = ci.reopen_decision(self.fx.repo, OID, observed=self.observed, now=self.now)
        self.assertIs(decision["reopen"], True)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
