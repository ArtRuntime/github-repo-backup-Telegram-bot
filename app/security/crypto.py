"""Symmetric encryption for Telegram session strings and API tokens."""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class CryptoService:
    """Encrypts and decrypts sensitive strings using Fernet (AES-128-CBC + HMAC-SHA256)."""

    def __init__(self, key_or_passphrase: str) -> None:
        if not key_or_passphrase or not key_or_passphrase.strip():
            raise ValueError("Encryption key must not be empty.")
        self._fernet = Fernet(self._normalize_key(key_or_passphrase.strip()))

    @staticmethod
    def _normalize_key(value: str) -> bytes:
        """Accept either a valid 32-byte urlsafe-base64 Fernet key or derive one from a passphrase."""
        raw = value.encode("utf-8")
        try:
            Fernet(raw)
            return raw
        except Exception:
            digest = hashlib.sha256(raw).digest()
            return base64.urlsafe_b64encode(digest)

    def encrypt(self, plaintext: str) -> str:
        """Encrypt a plaintext string into a UTF-8 token."""
        if not plaintext:
            raise ValueError("Plaintext must not be empty.")
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        """Decrypt a ciphertext token back to plaintext."""
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Failed to decrypt data: invalid key or corrupted payload.") from exc
