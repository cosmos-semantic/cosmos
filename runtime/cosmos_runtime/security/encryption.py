"""Cosmos 2.0 Cryptographic Encryption & CMEK Envelope Subsystem (Task 2M.10).

Guarantees:
1. AES-256-GCM authenticated encryption for transcripts, meeting notes, and audit archives.
2. CMEK Key wrapping: Data Encryption Keys (DEKs) wrapped by Key Encryption Keys (KEKs).
3. Zero-downtime key rotation support via rewrapping.
4. Cryptographic memory zeroing on buffer discard.
"""

from __future__ import annotations

import base64
import secrets
from dataclasses import dataclass
from typing import Dict, Optional, Tuple


def _load_aesgcm():
    """Lazily import AESGCM so this module stays importable without the optional
    `cryptography` dependency (pyproject.toml's `all` extra) installed -- matching
    the existing lazy-import pattern in tools/sign_release_archive.py. Only code
    paths that actually perform encryption require the dependency at call time.
    """
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:  # pragma: no cover - exercised only without the extra installed
        raise ImportError(
            "SecurityEncryptionProvider requires the optional 'cryptography' package. "
            "Install it via the 'all' extra (pip install 'cosmos-platform[all]') or "
            "`pip install cryptography`."
        ) from exc
    return AESGCM


@dataclass(frozen=True)
class EncryptedEnvelope:
    ciphertext_b64: str
    nonce_b64: str
    wrapped_dek_b64: str
    kek_version: int
    tenant_id: str


class SecurityEncryptionProvider:
    """Provides cryptographic envelope encryption using AES-256-GCM."""

    def __init__(self, tenant_id: str = "tenant:default", master_kek: Optional[bytes] = None) -> None:
        self.tenant_id = tenant_id
        # Master KEK must be 256 bits (32 bytes)
        self._kek = master_kek or secrets.token_bytes(32)
        self._kek_version = 1
        self._kek_history: Dict[int, bytes] = {self._kek_version: self._kek}

    @property
    def current_kek_version(self) -> int:
        return self._kek_version

    def rotate_kek(self, new_kek: Optional[bytes] = None) -> int:
        """Advance KEK version and install new key encryption key."""
        self._kek_version += 1
        self._kek = new_kek or secrets.token_bytes(32)
        self._kek_history[self._kek_version] = self._kek
        return self._kek_version

    def encrypt_payload(self, plaintext: str | bytes, associated_data: Optional[bytes] = None) -> EncryptedEnvelope:
        """Encrypt payload using an ephemeral Data Encryption Key (DEK) wrapped by KEK."""
        raw_data = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
        aad = associated_data or self.tenant_id.encode("utf-8")
        AESGCM = _load_aesgcm()

        # 1. Generate ephemeral DEK (256-bit) in a mutable buffer so it can be zeroed below.
        # secrets.token_bytes() returns immutable bytes, which Python cannot zero in place;
        # bytearray is what makes the "zeroed on discard" guarantee actually achievable.
        dek = bytearray(secrets.token_bytes(32))
        try:
            # 2. Encrypt plaintext with DEK
            dek_aes = AESGCM(bytes(dek))
            nonce = secrets.token_bytes(12)  # Standard 96-bit nonce for AES-GCM
            ciphertext = dek_aes.encrypt(nonce, raw_data, aad)

            # 3. Wrap DEK with active KEK
            kek_aes = AESGCM(self._kek)
            dek_wrap_nonce = secrets.token_bytes(12)
            wrapped_dek = dek_wrap_nonce + kek_aes.encrypt(dek_wrap_nonce, bytes(dek), aad)
        finally:
            for i in range(len(dek)):
                dek[i] = 0

        envelope = EncryptedEnvelope(
            ciphertext_b64=base64.b64encode(ciphertext).decode("ascii"),
            nonce_b64=base64.b64encode(nonce).decode("ascii"),
            wrapped_dek_b64=base64.b64encode(wrapped_dek).decode("ascii"),
            kek_version=self._kek_version,
            tenant_id=self.tenant_id,
        )
        return envelope

    def decrypt_payload(self, envelope: EncryptedEnvelope, associated_data: Optional[bytes] = None) -> bytes:
        """Unwrap DEK and decrypt payload, validating integrity tag and tenant binding."""
        if envelope.tenant_id != self.tenant_id:
            raise PermissionError(f"Tenant mismatch: envelope tenant '{envelope.tenant_id}' != '{self.tenant_id}'")

        if envelope.kek_version not in self._kek_history:
            raise KeyError(f"Unknown KEK version {envelope.kek_version}")

        kek = self._kek_history[envelope.kek_version]
        aad = associated_data or self.tenant_id.encode("utf-8")
        AESGCM = _load_aesgcm()

        # 1. Unwrap DEK using KEK
        wrapped_dek_raw = base64.b64decode(envelope.wrapped_dek_b64)
        wrap_nonce = wrapped_dek_raw[:12]
        wrapped_dek_ct = wrapped_dek_raw[12:]
        kek_aes = AESGCM(kek)
        dek = bytearray(kek_aes.decrypt(wrap_nonce, wrapped_dek_ct, aad))

        try:
            # 2. Decrypt ciphertext using unwrapped DEK
            ciphertext = base64.b64decode(envelope.ciphertext_b64)
            nonce = base64.b64decode(envelope.nonce_b64)
            dek_aes = AESGCM(bytes(dek))
            plaintext = dek_aes.decrypt(nonce, ciphertext, aad)
        finally:
            for i in range(len(dek)):
                dek[i] = 0

        return plaintext

    def rewrap_envelope(self, envelope: EncryptedEnvelope, associated_data: Optional[bytes] = None) -> EncryptedEnvelope:
        """Rewrap DEK to the newest KEK version without decrypting underlying ciphertext."""
        if envelope.kek_version == self._kek_version:
            return envelope

        old_kek = self._kek_history[envelope.kek_version]
        aad = associated_data or self.tenant_id.encode("utf-8")
        AESGCM = _load_aesgcm()

        # Unwrap DEK with old KEK
        wrapped_dek_raw = base64.b64decode(envelope.wrapped_dek_b64)
        wrap_nonce = wrapped_dek_raw[:12]
        wrapped_dek_ct = wrapped_dek_raw[12:]
        dek = bytearray(AESGCM(old_kek).decrypt(wrap_nonce, wrapped_dek_ct, aad))

        try:
            # Re-wrap DEK with newest KEK
            new_wrap_nonce = secrets.token_bytes(12)
            new_wrapped_dek = new_wrap_nonce + AESGCM(self._kek).encrypt(new_wrap_nonce, bytes(dek), aad)
        finally:
            for i in range(len(dek)):
                dek[i] = 0

        return EncryptedEnvelope(
            ciphertext_b64=envelope.ciphertext_b64,
            nonce_b64=envelope.nonce_b64,
            wrapped_dek_b64=base64.b64encode(new_wrapped_dek).decode("ascii"),
            kek_version=self._kek_version,
            tenant_id=self.tenant_id,
        )
