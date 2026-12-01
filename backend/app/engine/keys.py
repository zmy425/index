from __future__ import annotations

import base64
import binascii
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import ApiKeyVault


class VaultKeyError(RuntimeError):
    pass


def _derive_key(master_key: str | None = None) -> bytes:
    master = master_key if master_key is not None else get_settings().vault_master_key
    if not master:
        raise VaultKeyError("VAULT_MASTER_KEY is not configured")
    return hashlib.sha256(master.encode("utf-8")).digest()


def encrypt_secret(plaintext: str, master_key: str | None = None) -> str:
    nonce = os.urandom(12)
    ciphertext = AESGCM(_derive_key(master_key)).encrypt(nonce, plaintext.encode("utf-8"), None)
    return "v1.{}.{}".format(
        base64.urlsafe_b64encode(nonce).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(ciphertext).decode("ascii").rstrip("="),
    )


def decrypt_secret(token: str, master_key: str | None = None) -> str:
    try:
        version, nonce_b64, ciphertext_b64 = token.split(".")
        if version != "v1":
            raise ValueError("unsupported cipher version")
        nonce = base64.urlsafe_b64decode(nonce_b64 + "=" * (-len(nonce_b64) % 4))
        ciphertext = base64.urlsafe_b64decode(ciphertext_b64 + "=" * (-len(ciphertext_b64) % 4))
        plaintext = AESGCM(_derive_key(master_key)).decrypt(nonce, ciphertext, None)
        return plaintext.decode("utf-8")
    except (ValueError, IndexError, InvalidTag, binascii.Error) as exc:
        raise VaultKeyError("invalid encrypted secret") from exc


def resolve_project_api_key(db: Session, project_id: int | None = None) -> str:
    settings = get_settings()
    if project_id is not None:
        row = db.execute(
            select(ApiKeyVault)
            .where(
                ApiKeyVault.scope_type == "project",
                ApiKeyVault.scope_id == str(project_id),
                ApiKeyVault.revoked_at.is_(None),
            )
            .order_by(ApiKeyVault.id.desc())
        ).scalars().first()
        if row is not None:
            return decrypt_secret(row.key_cipher)
    if settings.ragflow_api_key:
        return settings.ragflow_api_key
    raise VaultKeyError("no RagFlow API key available for this scope")
