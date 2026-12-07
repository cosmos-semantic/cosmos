"""LC1.12 — kernel-owned live attestation: adversarial + contract tests (worker K2).

Focused suite only — run with::

    python -m unittest runtime.tests.test_live_attestation_k2 -v

Proves the LC1.12 gate: forged, tampered, wrong-SHA, wrong-tree,
stale-config, stale-dependency, expired-TTL, missing-field, missing-anchor,
unregistered-key and absent-auto-trigger attestations all FAIL verification
with a precise reason, and that hand-written JSON can never produce a valid
live PASS.  Signing keys live outside the repository (temp dirs here, never
the worktree); the real trust anchor is exercised read-only.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools import cosmos_live_attestation as la

REPO_ROOT = Path(__file__).resolve().parents[2]
ENVELOPE = ("attestation_id", "attestation_digest", "signature")

# --- parity with enterprise/secrets/src/secret-scanner.ts (the repository
# secret scan) so committed attestation material can never trip it ------------
_KNOWN_SECRET_PATTERNS = (
    ("Anthropic API Key", re.compile(r"sk-ant-[a-zA-Z0-9_-]{20,}")),
    ("OpenAI API Key", re.compile(r"sk-[a-zA-Z0-9_-]{24,}")),
    ("AWS Access Key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub Personal Access Token", re.compile(r"\b(ghp_[a-zA-Z0-9]{36}|github_pat_[a-zA-Z0-9_]{50,})\b")),
    ("Private Key Header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("JWT Bearer Token", re.compile(r"Bearer\s+eyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+")),
)
_FORBIDDEN_SECRET_FIELDS = {
    "api_key", "apikey", "client_secret", "private_key", "secret_value",
    "raw_secret", "auth_token", "password", "passphrase",
}


def _shannon(text: str) -> float:
    import math
    from collections import Counter
    counts = Counter(text)
    total = len(text)
    return -sum((n / total) * math.log2(n / total) for n in counts.values())


def _scan_for_secrets(data, path: str = "$") -> list[str]:
    """Return secret-scan violations found in *data* (mirrors SecretScanner)."""
    violations: list[str] = []
    if isinstance(data, str):
        for name, pattern in _KNOWN_SECRET_PATTERNS:
            if pattern.search(data):
                violations.append(f"{path}: {name}")
        if " " not in data and not data.startswith(("sha256:", "cosmos:")) and len(data) >= 32:
            if _shannon(data) > 4.6 and re.fullmatch(r"[a-zA-Z0-9+/=_-]+", data) \
                    and not re.fullmatch(r"[a-f0-9-]{36}", data):
                violations.append(f"{path}: High-entropy suspicious secret string")
    elif isinstance(data, list):
        for index, item in enumerate(data):
            violations.extend(_scan_for_secrets(item, f"{path}[{index}]"))
    elif isinstance(data, dict):
        for key, value in data.items():
            if key.lower() in _FORBIDDEN_SECRET_FIELDS and isinstance(value, str) and value \
                    and not value.startswith(("secret:", "lease:", "sha256:")):
                violations.append(f"{path}.{key}: Forbidden secret key '{key}'")
            violations.extend(_scan_for_secrets(value, f"{path}.{key}"))
    return violations


def _utc(offset_seconds: float = 0.0) -> str:
    moment = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return moment.isoformat().replace("+00:00", "Z")


def _run(repo: Path, *args: str, check: bool = True) -> str:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="K2 Live Attestation Test",
        GIT_AUTHOR_EMAIL="k2-attestation@localhost",
        GIT_COMMITTER_NAME="K2 Live Attestation Test",
        GIT_COMMITTER_EMAIL="k2-attestation@localhost",
    )
    proc = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {args} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


class LiveAttestationFixture(unittest.TestCase):
    """One base repository + signed attestation; each test gets a private copy."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="k2-live-attestation-")
        cls._base = Path(cls._tmp.name)
        cls.repo = cls._base / "repo"
        cls.key_dir = cls._base / "keys"
        for name in ("tools", "config", "deps", "evidence"):
            (cls.repo / name).mkdir(parents=True, exist_ok=True)
        (cls.repo / "tools" / "demo.py").write_text("def main():\n    return 1\n", encoding="utf-8")
        (cls.repo / "config" / "app.json").write_text('{"mode": "live"}\n', encoding="utf-8")
        (cls.repo / "deps" / "lib.txt").write_text("lib-v1\n", encoding="utf-8")
        (cls.repo / "evidence" / "probe.json").write_text(
            '{"status": "PASS", "probe": {"identity": "probe-k2-smoke", "version": "1.0.0"}}\n',
            encoding="utf-8",
        )
        _run(cls.repo, "init", "-q")
        _run(cls.repo, "add", "-A")
        _run(cls.repo, "commit", "-q", "-m", "fixture base")
        anchor = la.init_trust_anchor(cls.repo, key_dir=cls.key_dir)
        assert anchor["activated"], "fixture trust anchor must activate"
        _run(cls.repo, "add", "-A")
        _run(cls.repo, "commit", "-q", "-m", "register live-attestation trust anchor")
        cls.base_attestation = la.create_attestation(
            cls.repo,
            capability_id="capability:cosmos-live-attestation",
            obligation_id="OBL-LAUNCH-LC1.12",
            work_unit="LC1.12",
            integration_entry_point="tools/demo.py:main",
            probe={"identity": "probe-k2-smoke", "version": "1.0.0", "method": "unittest-live-probe"},
            observed_live_result={
                "status": "PASS",
                "summary": "probe observed the live integration path",
                "observed_at": _utc(),
                "evidence": "evidence/probe.json",
            },
            bound_paths=["config/app.json"],
            dependency_paths=["deps/lib.txt"],
            auto_trigger_required=True,
            auto_trigger_proof={"trigger": "check-runner", "observed_at": _utc(), "evidence": "evt-lc1.12"},
            key_dir=cls.key_dir,
        )
        (cls._base / "copies").mkdir(exist_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    # -- helpers -----------------------------------------------------------
    def setUp(self) -> None:
        self.dest = self._base / "copies" / self._testMethodName
        if self.dest.exists():
            shutil.rmtree(self.dest)
        shutil.copytree(self.repo, self.dest)
        self.root = self.dest
        self.attestation = copy.deepcopy(self.__class__.base_attestation)

    def body(self, attestation=None) -> dict:
        attestation = self.attestation if attestation is None else attestation
        return {k: v for k, v in attestation.items() if k not in ENVELOPE}

    def resign(self, body: dict, key_dir=None) -> dict:
        return la.sign_attestation(body, key_dir=key_dir or self.__class__.key_dir)

    def assertVerified(self, attestation=None, root=None) -> str:
        attestation = self.attestation if attestation is None else attestation
        ok, reason = la.verify_attestation(root or self.root, attestation)
        self.assertTrue(ok, f"expected verification to pass, got: {reason}")
        self.assertIsInstance(reason, str)
        return reason

    def assertDenied(self, attestation, needle: str) -> str:
        ok, reason = la.verify_attestation(self.root, attestation)
        self.assertFalse(ok, f"expected denial ({needle!r}), but verification passed")
        self.assertIsInstance(reason, str)
        self.assertIn(needle.lower(), reason.lower(), f"reason {reason!r} does not explain {needle!r}")
        return reason


class VerificationContractTests(LiveAttestationFixture):
    # -- happy path --------------------------------------------------------
    def test_round_trip_verifies(self) -> None:
        reason = self.assertVerified()
        self.assertIn("live attestation verified", reason)

    def test_round_trip_accepts_str_root(self) -> None:
        self.assertVerified(root=str(self.root))

    def test_freshness_ok_true_for_live_attestation(self) -> None:
        self.assertTrue(la.freshness_ok(self.attestation))

    # -- the core invariant: writing JSON cannot PASS ----------------------
    def test_hand_written_json_cannot_produce_live_pass(self) -> None:
        fake = copy.deepcopy(self.attestation)
        fake["signature"]["value"] = "0" * 128  # well-formed hex, but not a real signature
        fake["attestation_digest"] = la.digest_value(self.body(fake))
        fake["attestation_id"] = "latt-" + fake["attestation_digest"][7:27]
        self.assertDenied(fake, "signature verification failed")

    def test_attestation_without_signature_field_denied(self) -> None:
        unsigned = {k: v for k, v in self.attestation.items() if k != "signature"}
        self.assertDenied(unsigned, "missing required field: signature")

    def test_forged_signature_value_denied(self) -> None:
        forged = copy.deepcopy(self.attestation)
        value = forged["signature"]["value"]
        forged["signature"]["value"] = ("1" if value[0] != "1" else "2") + value[1:]  # one hex digit flipped
        self.assertDenied(forged, "signature verification failed")

    def test_tampered_payload_denied(self) -> None:
        tampered = copy.deepcopy(self.attestation)
        tampered["observed_live_result"]["summary"] = "everything is fine (it is not)"
        self.assertDenied(tampered, "digest mismatch")

    def test_injected_extra_field_denied(self) -> None:
        injected = copy.deepcopy(self.attestation)
        injected["bypass"] = True
        self.assertDenied(injected, "digest mismatch")

    def test_missing_required_fields_denied(self) -> None:
        for field in la.REQUIRED_FIELDS:
            with self.subTest(field=field):
                broken = copy.deepcopy(self.attestation)
                if field == "schema":
                    broken.pop(field)
                    self.assertDenied(broken, "unexpected schema")
                    continue
                broken.pop(field)
                self.assertDenied(broken, f"missing required field: {field}")

    def test_garbage_payloads_never_raise(self) -> None:
        for payload in (None, [], "x", 42, 3.14, {"schema": la.SCHEMA}, {"schema": la.SCHEMA, "capability_id": 1}):
            with self.subTest(payload=type(payload).__name__):
                ok, reason = la.verify_attestation(self.root, payload)
                self.assertFalse(ok)
                self.assertIsInstance(reason, str)
                self.assertTrue(reason)

    # -- wrong SHA / wrong tree -------------------------------------------
    def test_signed_attestation_for_unknown_commit_denied(self) -> None:
        body = copy.deepcopy(self.body())
        body["commit_sha"] = "deadbeef" * 5
        self.assertDenied(self.resign(body), "is not a commit in this repository")

    def test_signed_attestation_for_other_branch_commit_denied(self) -> None:
        _run(self.root, "checkout", "-q", "-b", "side-branch")
        (self.root / "deps" / "lib.txt").write_text("lib-side\n", encoding="utf-8")
        _run(self.root, "add", "-A")
        _run(self.root, "commit", "-q", "-m", "side work")
        side_commit = _run(self.root, "rev-parse", "HEAD")
        side_tree = _run(self.root, "rev-parse", "HEAD^{tree}")
        _run(self.root, "checkout", "-q", "-")
        body = copy.deepcopy(self.body())
        body["commit_sha"] = side_commit
        body["tree_sha"] = side_tree
        self.assertDenied(self.resign(body), "not reachable from HEAD")

    def test_signed_attestation_with_wrong_tree_denied(self) -> None:
        body = copy.deepcopy(self.body())
        body["tree_sha"] = "1" * 40
        self.assertDenied(self.resign(body), "tree SHA")

    # -- freshness / TTL ---------------------------------------------------
    def test_expired_ttl_denied(self) -> None:
        body = copy.deepcopy(self.body())
        body["produced_at"] = _utc(-2 * 3600)
        expired = self.resign(body)
        self.assertDenied(expired, "not fresh")
        self.assertFalse(la.freshness_ok(expired))

    def test_backdated_future_attestation_denied(self) -> None:
        body = copy.deepcopy(self.body())
        body["produced_at"] = _utc(3600)
        self.assertDenied(self.resign(body), "in the future")

    def test_ttl_beyond_kernel_policy_denied(self) -> None:
        body = copy.deepcopy(self.body())
        body["ttl_seconds"] = la.MAX_TTL_SECONDS + 1
        self.assertDenied(self.resign(body), "kernel policy range")

    def test_freshness_ok_with_explicit_now(self) -> None:
        body = copy.deepcopy(self.body())
        body["produced_at"] = _utc(-100)
        body["ttl_seconds"] = 120
        attestation = self.resign(body)
        produced = la._parse_iso(attestation["produced_at"])
        self.assertIsNotNone(produced)
        self.assertTrue(la.freshness_ok(attestation, now=produced + 110))
        self.assertFalse(la.freshness_ok(attestation, now=produced + 121))

    def test_freshness_ok_rejects_malformed(self) -> None:
        for broken in (None, {}, {"produced_at": "not-a-date", "ttl_seconds": 60},
                       {"produced_at": _utc(), "ttl_seconds": "60"},
                       {"produced_at": _utc(), "ttl_seconds": 0},
                       {"produced_at": _utc(-999999), "ttl_seconds": 60}):
            with self.subTest(broken=broken):
                self.assertFalse(la.freshness_ok(broken))

    # -- live state bindings ----------------------------------------------
    def test_stale_configuration_denied(self) -> None:
        config = self.root / "config" / "app.json"
        config.write_text('{"mode": "changed-after-signing"}\n', encoding="utf-8")
        self.assertDenied(self.attestation, "stale activation/configuration")

    def test_missing_bound_configuration_denied(self) -> None:
        (self.root / "config" / "app.json").unlink()
        self.assertDenied(self.attestation, "bound path config/app.json is missing")

    def test_stale_dependency_denied(self) -> None:
        (self.root / "deps" / "lib.txt").write_text("lib-v2\n", encoding="utf-8")
        self.assertDenied(self.attestation, "stale dependency fingerprint")

    def test_stale_live_evidence_denied(self) -> None:
        (self.root / "evidence" / "probe.json").write_text('{"status": "FICTION"}\n', encoding="utf-8")
        self.assertDenied(self.attestation, "live evidence stale")

    def test_path_traversal_bound_path_denied(self) -> None:
        body = copy.deepcopy(self.body())
        body["activation"]["bound_paths"] = [{"path": "../outside/secret.txt", "sha256": "sha256:" + "0" * 64}]
        self.assertDenied(self.resign(body), "unsafe path")

    # -- auto-trigger proof ------------------------------------------------
    def test_required_auto_trigger_without_proof_denied(self) -> None:
        body = copy.deepcopy(self.body())
        body["auto_trigger"] = {"required": True, "proof": None}
        self.assertDenied(self.resign(body), "auto-trigger is required but no proof")

    def test_auto_trigger_proof_shape_enforced(self) -> None:
        body = copy.deepcopy(self.body())
        body["auto_trigger"] = {"required": True, "proof": {"trigger": "", "observed_at": _utc(), "evidence": "x"}}
        self.assertDenied(self.resign(body), "auto_trigger.proof.trigger")

    def test_auto_trigger_not_required_needs_no_proof(self) -> None:
        body = copy.deepcopy(self.body())
        body["auto_trigger"] = {"required": False, "proof": None}
        self.assertVerified(self.resign(body))

    # -- observed live result ---------------------------------------------
    def test_non_pass_live_result_denied(self) -> None:
        body = copy.deepcopy(self.body())
        body["observed_live_result"]["status"] = "FAIL"
        self.assertDenied(self.resign(body), "not PASS")

    # -- key/anchor trust --------------------------------------------------
    def test_signed_attestation_json_passes_secret_scanner_parity(self) -> None:
        """A committed signed attestation (as evidence) must stay scan-clean."""
        violations = _scan_for_secrets(json.loads(json.dumps(self.attestation)))
        self.assertEqual(violations, [], f"repository secret scan would flag the attestation: {violations}")

    def test_unregistered_signing_key_denied(self) -> None:
        rogue_dir = self._base / "rogue-keys"
        body = copy.deepcopy(self.body())
        rogue = la.sign_attestation(body, key_dir=rogue_dir)
        self.assertDenied(rogue, "not registered in the trust anchor")
        self.assertFalse(any(p.suffix == ".pem" for p in self.root.rglob("*") if p.is_file()),
                         "private key material must never appear inside the repository")

    def test_edited_uncommitted_anchor_denied(self) -> None:
        anchor_file = self.root / la.ANCHOR_RELATIVE
        anchor_file.write_text(anchor_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assertDenied(self.attestation, "differs from HEAD")

    def test_anchor_not_committed_at_head_denied(self) -> None:
        anchor_file = self.root / la.ANCHOR_RELATIVE
        saved = anchor_file.read_text(encoding="utf-8")
        _run(self.root, "rm", "-q", "--", la.ANCHOR_RELATIVE.as_posix())
        _run(self.root, "commit", "-q", "-m", "drop anchor from history")
        anchor_file.parent.mkdir(parents=True, exist_ok=True)
        anchor_file.write_text(saved, encoding="utf-8")  # present on disk, absent at HEAD
        self.assertDenied(self.attestation, "not committed at HEAD")

    def test_inactive_anchor_denied(self) -> None:
        anchor_file = self.root / la.ANCHOR_RELATIVE
        data = json.loads(anchor_file.read_text(encoding="utf-8"))
        data["status"] = "inactive"
        data["activated"] = False
        anchor_file.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        _run(self.root, "add", "-A")
        _run(self.root, "commit", "-q", "-m", "deactivate anchor")
        self.assertDenied(self.attestation, "not active")

    def test_missing_anchor_denied(self) -> None:
        (self.root / la.ANCHOR_RELATIVE).unlink()
        self.assertDenied(self.attestation, "not active")

    # -- creation-side fail-closed ----------------------------------------
    def test_create_fails_closed(self) -> None:
        cases = [
            ("no bound paths", dict(integration_entry_point="no.such.module:main", bound_paths=[])),
            ("missing evidence", dict(observed_live_result={"status": "PASS", "summary": "s", "evidence": "evidence/nope.json"})),
            ("bad ttl", dict(ttl_seconds=10)),
            ("auto no proof", dict(auto_trigger_required=True, auto_trigger_proof=None)),
            ("probe no version", dict(probe={"identity": "p"})),
            ("wrong tree", dict(tree="1" * 40)),
            ("empty capability", dict(capability_id="")),
        ]
        for label, override in cases:
            with self.subTest(case=label):
                kwargs = dict(
                    capability_id="capability:cosmos-live-attestation",
                    obligation_id="OBL-LAUNCH-LC1.12",
                    work_unit="LC1.12",
                    integration_entry_point="tools/demo.py:main",
                    probe={"identity": "p", "version": "1"},
                    observed_live_result={"status": "PASS", "summary": "s", "evidence": "evidence/probe.json"},
                    bound_paths=["config/app.json"],
                    key_dir=self.__class__.key_dir,
                )
                kwargs.update(override)
                with self.assertRaises(la.AttestationError):
                    la.create_attestation(self.root, **kwargs)


class TrustAnchorAndKeyTests(unittest.TestCase):
    """Anchor registration, key locality, and the real repository anchor."""

    def test_load_trust_anchor_missing_root_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="k2-no-root-") as tmp:
            anchor = la.load_trust_anchor(Path(tmp) / "does-not-exist")
        self.assertFalse(anchor["activated"])
        self.assertEqual(anchor["status"], "missing")
        self.assertEqual(anchor["keys"], [])

    def test_load_trust_anchor_malformed_file_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="k2-bad-anchor-") as tmp:
            root = Path(tmp)
            (root / la.ANCHOR_RELATIVE).parent.mkdir(parents=True, exist_ok=True)
            (root / la.ANCHOR_RELATIVE).write_text("{not json", encoding="utf-8")
            self.assertEqual(la.load_trust_anchor(root)["status"], "invalid")
            (root / la.ANCHOR_RELATIVE).write_text(json.dumps({"schema": "wrong/9"}), encoding="utf-8")
            self.assertEqual(la.load_trust_anchor(root)["status"], "invalid-schema")
            (root / la.ANCHOR_RELATIVE).write_text(
                json.dumps({"schema": la.ANCHOR_SCHEMA, "status": "active", "keys": []}), encoding="utf-8"
            )
            self.assertFalse(la.load_trust_anchor(root)["activated"])

    def test_default_key_location_is_outside_any_repository(self) -> None:
        key_dir = la.resolve_key_dir()
        self.assertTrue(key_dir.is_absolute())
        self.assertIn(".cosmos", key_dir.parts)
        self.assertNotIn(str(REPO_ROOT), str(key_dir))

    @unittest.skipIf(os.name == "nt", "POSIX permission bits are not enforced on Windows")
    def test_private_key_permissions_restrictive(self) -> None:
        with tempfile.TemporaryDirectory(prefix="k2-key-perms-") as tmp:
            key_dir = Path(tmp) / "keys"
            la.ensure_signing_key(key_dir)
            mode = (key_dir / la.KEY_FILENAME).stat().st_mode & 0o777
            self.assertEqual(mode, 0o600, f"private key mode {oct(mode)} must be 0600")

    def test_signing_generates_key_only_in_key_dir(self) -> None:
        with tempfile.TemporaryDirectory(prefix="k2-key-locality-") as tmp:
            key_dir = Path(tmp) / "outside"
            la.ensure_signing_key(key_dir)
            self.assertTrue((key_dir / la.KEY_FILENAME).is_file())
            self.assertEqual(list(key_dir.glob("*.pem")), [key_dir / la.KEY_FILENAME])

    def test_real_anchor_registers_public_material_only(self) -> None:
        anchor_path = REPO_ROOT / la.ANCHOR_RELATIVE
        if not anchor_path.is_file():
            self.skipTest("trust anchor not present in this checkout")
        text = anchor_path.read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE KEY", text, "only public key material may be registered")
        self.assertIn("BEGIN PUBLIC KEY", text, "anchor must register the PEM public key")
        data = json.loads(text)
        self.assertEqual(data["schema"], la.ANCHOR_SCHEMA)
        self.assertTrue(data["keys"], "anchor must register at least one verification key")
        for key in data["keys"]:
            self.assertEqual(key["algorithm"], "ed25519")
            self.assertIn("BEGIN PUBLIC KEY", key["public_key"])

    def test_real_anchor_passes_secret_scanner_parity(self) -> None:
        anchor_path = REPO_ROOT / la.ANCHOR_RELATIVE
        if not anchor_path.is_file():
            self.skipTest("trust anchor not present in this checkout")
        violations = _scan_for_secrets(json.loads(anchor_path.read_text(encoding="utf-8")))
        self.assertEqual(violations, [], f"repository secret scan would flag the anchor: {violations}")

    def test_real_repo_hand_written_json_cannot_pass(self) -> None:
        anchor = la.load_trust_anchor(REPO_ROOT)
        if not anchor.get("activated"):
            self.skipTest("trust anchor not committed/active in this checkout")
        key_id = anchor["keys"][0]["key_id"]
        fake = {
            "schema": la.SCHEMA,
            "capability_id": "capability:whatever-i-claim",
            "obligation_id": "OBL-LAUNCH-LC1.12",
            "work_unit": "LC1.12",
            "commit_sha": "ab" * 20,
            "tree_sha": "cd" * 20,
            "integration_entry_point": "tools/whatever.py:main",
            "activation": {"fingerprint": "sha256:" + "0" * 64,
                           "bound_paths": [{"path": "tools/whatever.py", "sha256": "sha256:" + "0" * 64}]},
            "probe": {"identity": "hand-written", "version": "9.9.9"},
            "observed_live_result": {"status": "PASS", "summary": "trust me", "observed_at": _utc(),
                                     "evidence": "docs/README.md", "evidence_sha256": "sha256:" + "0" * 64},
            "host": {"identity": "host-forged", "platform": "any"},
            "dependencies": [],
            "auto_trigger": {"required": False, "proof": None},
            "produced_at": _utc(),
            "ttl_seconds": 3600,
        }
        fake["attestation_digest"] = la.digest_value(fake)
        fake["attestation_id"] = "latt-" + fake["attestation_digest"][7:27]
        fake["signature"] = {"algorithm": "ed25519", "key_id": key_id, "value": "0" * 128}
        ok, reason = la.verify_attestation(REPO_ROOT, fake)
        self.assertFalse(ok, "hand-written JSON must never verify against the real anchor")
        self.assertIn("signature", reason.lower())

    def test_real_repo_verify_never_raises(self) -> None:
        for payload in (None, {}, [], "x", {"schema": la.SCHEMA}):
            with self.subTest(payload=payload):
                ok, reason = la.verify_attestation(REPO_ROOT, payload)
                self.assertFalse(ok)
                self.assertIsInstance(reason, str)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
