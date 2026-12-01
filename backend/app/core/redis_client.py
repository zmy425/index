from __future__ import annotations

import logging
from functools import lru_cache

import redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def get_redis() -> redis.Redis:
    settings = get_settings()
    return redis.Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=2)


def bump_authz_version(project_id: int) -> None:
    settings = get_settings()
    key = f"{settings.authz_version_key_prefix}{project_id}"
    try:
        client = get_redis()
        client.incr(key)
        client.expire(key, settings.authz_cache_ttl_seconds)
    except redis.RedisError as exc:
        logger.warning("authz version bump failed for project %s: %s", project_id, exc)


def get_authz_version(project_id: int) -> int | None:
    settings = get_settings()
    key = f"{settings.authz_version_key_prefix}{project_id}"
    try:
        value = get_redis().get(key)
        return int(value) if value is not None else None
    except (redis.RedisError, ValueError) as exc:
        logger.warning("authz version read failed for project %s: %s", project_id, exc)
        return None


def deny_token(jti: str, ttl_seconds: int) -> None:
    try:
        get_redis().setex(f"jwt:deny:{jti}", ttl_seconds, "1")
    except redis.RedisError as exc:
        logger.warning("token deny-list write failed: %s", exc)


def is_token_denied(jti: str) -> bool:
    try:
        return get_redis().exists(f"jwt:deny:{jti}") == 1
    except redis.RedisError as exc:
        logger.warning("token deny-list read failed: %s", exc)
        return False
