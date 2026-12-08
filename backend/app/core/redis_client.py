from __future__ import annotations

import json
import logging
import time
from functools import lru_cache

import redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_cooldown_until = 0.0


@lru_cache
def get_redis() -> redis.Redis:
    settings = get_settings()
    return redis.Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=settings.redis_socket_connect_timeout_seconds,
        socket_timeout=settings.redis_socket_timeout_seconds,
    )


def _available_client() -> redis.Redis | None:
    if time.monotonic() < _cooldown_until:
        return None
    return get_redis()


def _mark_unavailable(exc: Exception) -> None:
    global _cooldown_until
    _cooldown_until = time.monotonic() + get_settings().redis_retry_seconds
    logger.warning("redis unavailable, skipping for %ss: %s", get_settings().redis_retry_seconds, exc)


def bump_authz_version(project_id: int) -> None:
    client = _available_client()
    if client is None:
        return
    settings = get_settings()
    key = f"{settings.authz_version_key_prefix}{project_id}"
    try:
        client.incr(key)
        client.expire(key, settings.authz_cache_ttl_seconds)
    except redis.RedisError as exc:
        _mark_unavailable(exc)


def get_authz_version(project_id: int) -> int | None:
    client = _available_client()
    if client is None:
        return None
    settings = get_settings()
    key = f"{settings.authz_version_key_prefix}{project_id}"
    try:
        value = client.get(key)
        return int(value) if value is not None else None
    except redis.RedisError as exc:
        _mark_unavailable(exc)
        return None
    except ValueError as exc:
        logger.warning("authz version read failed for project %s: %s", project_id, exc)
        return None


def get_json(key: str) -> dict | None:
    client = _available_client()
    if client is None:
        return None
    try:
        raw = client.get(key)
    except redis.RedisError as exc:
        _mark_unavailable(exc)
        return None
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        logger.warning("invalid json in redis key=%s", key)
        return None
    return value if isinstance(value, dict) else None


def set_json(key: str, payload: dict, ttl_seconds: int) -> None:
    client = _available_client()
    if client is None:
        return
    try:
        client.setex(key, ttl_seconds, json.dumps(payload, ensure_ascii=False))
    except redis.RedisError as exc:
        _mark_unavailable(exc)


def deny_token(jti: str, ttl_seconds: int) -> None:
    client = _available_client()
    if client is None:
        return
    try:
        client.setex(f"jwt:deny:{jti}", ttl_seconds, "1")
    except redis.RedisError as exc:
        _mark_unavailable(exc)


def is_token_denied(jti: str) -> bool:
    client = _available_client()
    if client is None:
        return False
    try:
        return client.exists(f"jwt:deny:{jti}") == 1
    except redis.RedisError as exc:
        _mark_unavailable(exc)
        return False
