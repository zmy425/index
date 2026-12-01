from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.core.errors import ApiError, ErrorCode
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    stored = hash_password("Passw0rd!")
    assert stored.startswith("scrypt$")
    assert verify_password("Passw0rd!", stored)
    assert not verify_password("wrong", stored)
    assert not verify_password("Passw0rd!", "broken")


def test_token_roundtrip() -> None:
    token, expires_in = create_access_token(7, ["teacher"])
    payload = decode_access_token(token)
    assert payload["sub"] == "7"
    assert payload["roles"] == ["teacher"]
    assert expires_in > 0


def test_expired_token() -> None:
    settings = get_settings()
    original = settings.jwt_expire_seconds
    settings.jwt_expire_seconds = -1
    try:
        token, _ = create_access_token(7, ["teacher"])
        with pytest.raises(ApiError) as exc:
            decode_access_token(token)
        assert exc.value.code == ErrorCode.TOKEN_EXPIRED
    finally:
        settings.jwt_expire_seconds = original
