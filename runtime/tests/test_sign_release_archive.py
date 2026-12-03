from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.sign_release_archive import (
    ReleaseSigner,
    ReleaseSigningRehearsalReport,
    SigningRehearsal,
    compute_file_sha256,
    write_signing_report,
)

try:
    import cryptography.hazmat.primitives.asymmetric.ed25519  # noqa: F401
    _CRYPTOGRAPHY_AVAILABLE = True
except BaseException:
    # Broad on purpose: a broken/partial install surfaces as
    # pyo3_runtime.PanicException, which subclasses BaseException rather
    # than Exception (see the matching fallback in sign_release_archive.py).
    _CRYPTOGRAPHY_AVAILABLE = False


class SignReleaseArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cosmos-test-sign-")
        self.dir = Path(self.temp_dir.name)
        self.dummy_archive = self.dir / "archive.tar.gz"
        self.dummy_archive.write_bytes(b"dummy archive content")

        self.manifest_file = self.dir / "manifest.json"
        manifest_data = {
            "product": "Cosmos",
            "version": "1.5.0",
            "release_assets": {
                "source_tar_gz": str(self.dummy_archive),
            },
            "signature": {
                "kind": "local-annotated-git-tag",
                "cryptographic_signature": False,
                "reason": "Test unsigned manifest.",
            },
        }
        self.manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")
        self.signer = ReleaseSigner(self.manifest_file)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_compute_file_sha256(self):
        digest = compute_file_sha256(self.dummy_archive)
        self.assertEqual(len(digest), 64)

    def test_verify_unsigned_release(self):
        results = self.signer.verify_release()
        self.assertTrue(len(results) >= 1)
        manifest_res = next(r for r in results if r.target_path == str(self.manifest_file))
        self.assertFalse(manifest_res.signature_valid)
        self.assertEqual(manifest_res.signature_kind, "local-annotated-git-tag")

    def test_verify_declared_crypto_signature(self):
        # Update manifest to declare cryptographic_signature = True
        manifest_data = self.signer.load_manifest()
        manifest_data["signature"] = {
            "kind": "ed25519-minisign",
            "cryptographic_signature": True,
            "signer": "key:owner-01",
        }
        self.manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")

        results = self.signer.verify_release()
        manifest_res = next(r for r in results if r.target_path == str(self.manifest_file))
        self.assertTrue(manifest_res.signature_valid)
        self.assertEqual(manifest_res.signature_kind, "ed25519-minisign")
        self.assertEqual(manifest_res.signer_identity, "key:owner-01")

    def test_signing_rehearsal_success(self):
        rehearsal = SigningRehearsal(self.dir)
        report = rehearsal.run_rehearsal()
        self.assertIsInstance(report, ReleaseSigningRehearsalReport)
        self.assertTrue(report.all_passed)
        self.assertTrue(report.key_generation_passed)
        self.assertTrue(report.signature_generation_passed)
        self.assertTrue(report.signature_verification_passed)
        self.assertTrue(report.tamper_detection_passed)
        self.assertIn(report.algorithm, ("Ed25519", "HMAC-SHA256"))
        self.assertTrue(len(report.public_key_fingerprint) > 0)

    def test_write_signing_report(self):
        rehearsal = SigningRehearsal(self.dir)
        report = rehearsal.run_rehearsal()
        out_file = self.dir / "rehearsal_out.json"
        target = write_signing_report(report, out_file)
        self.assertTrue(target.is_file())
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertIn(data["algorithm"], ("Ed25519", "HMAC-SHA256"))
        self.assertTrue(data["all_passed"])

    @unittest.skipUnless(_CRYPTOGRAPHY_AVAILABLE, "cryptography not importable in this environment")
    def test_rehearsal_falls_back_to_hmac_on_a_broken_cryptography_install(self):
        """Regression guard: a broken/partial cryptography install (its
        compiled Rust bindings missing their own cffi dependency, observed
        in practice) raises pyo3_runtime.PanicException, which subclasses
        BaseException rather than Exception. The rehearsal's fallback must
        still engage rather than letting that escape uncaught."""
        from unittest import mock

        class _SimulatedPanic(BaseException):
            pass

        with mock.patch(
            "cryptography.hazmat.primitives.asymmetric.ed25519.Ed25519PrivateKey.generate",
            side_effect=_SimulatedPanic("simulated pyo3 panic"),
        ):
            rehearsal = SigningRehearsal(self.dir)
            report = rehearsal.run_rehearsal()

        self.assertEqual(report.algorithm, "HMAC-SHA256")
        self.assertTrue(report.all_passed)
        self.assertTrue(report.key_generation_passed)
        self.assertTrue(report.signature_generation_passed)
        self.assertTrue(report.signature_verification_passed)
        self.assertTrue(report.tamper_detection_passed)

    @unittest.skipUnless(_CRYPTOGRAPHY_AVAILABLE, "cryptography not importable in this environment")
    def test_rehearsal_does_not_swallow_system_exit(self):
        from unittest import mock

        with mock.patch(
            "cryptography.hazmat.primitives.asymmetric.ed25519.Ed25519PrivateKey.generate",
            side_effect=SystemExit(1),
        ):
            rehearsal = SigningRehearsal(self.dir)
            with self.assertRaises(SystemExit):
                rehearsal.run_rehearsal()


if __name__ == "__main__":
    unittest.main()
