from __future__ import annotations

import pytest

from app.engine.keys import VaultKeyError, decrypt_secret, encrypt_secret


def test_secret_roundtrip() -> None:
    token = encrypt_secret("ragflow-secret-key", master_key="unit-test-master")
    assert token.startswith("v1.")
    assert decrypt_secret(token, master_key="unit-test-master") == "ragflow-secret-key"


def test_wrong_key_rejected() -> None:
    token = encrypt_secret("ragflow-secret-key", master_key="unit-test-master")
    with pytest.raises(VaultKeyError):
        decrypt_secret(token, master_key="another-master")


def test_missing_master_key_rejected() -> None:
    with pytest.raises(VaultKeyError):
        encrypt_secret("x", master_key="")
