"""Per-tenant encryption of mailbox secrets (WP-4.1, NR-R03).

A mailbox password, app password or OAuth token is sealed with AES-256-GCM under a
key derived per tenant (HKDF-SHA256 over the deployment's master key, with the
organization id as context). The organization and mailbox ids are bound as
associated data, so a ciphertext copied to another tenant or mailbox does not open.
The plain text is never stored, logged, exported or returned by the API.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SALT = b"emailmonitor/mailbox-secret/v1"


class SecretUnavailable(Exception):
    """The secret could not be opened; the reason is never the secret itself."""


@dataclass(frozen=True)
class Sealed:
    key_version: int
    nonce: bytes
    ciphertext: bytes


@dataclass(frozen=True)
class SecretBox:
    master_key: bytes = field(repr=False)
    key_version: int = 1

    def __post_init__(self) -> None:
        if len(self.master_key) != 32:
            raise ValueError("A 32-byte master key is required")
        if self.key_version < 1:
            raise ValueError("Key version starts at 1")

    def _aead(self, organization: UUID) -> AESGCM:
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=SALT, info=organization.bytes).derive(
            self.master_key
        )
        return AESGCM(key)

    def seal(self, organization: UUID, mailbox: UUID, secret: str) -> Sealed:
        nonce = os.urandom(12)
        ciphertext = self._aead(organization).encrypt(
            nonce, secret.encode("utf-8"), organization.bytes + mailbox.bytes
        )
        return Sealed(self.key_version, nonce, ciphertext)

    def open(self, organization: UUID, mailbox: UUID, sealed: Sealed) -> str:
        if sealed.key_version != self.key_version:
            raise SecretUnavailable("key_version_unknown")
        try:
            plain = self._aead(organization).decrypt(
                sealed.nonce, sealed.ciphertext, organization.bytes + mailbox.bytes
            )
        except InvalidTag:
            raise SecretUnavailable("secret_unreadable") from None
        return plain.decode("utf-8")
