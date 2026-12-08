from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.redis_client import get_authz_version, get_json, set_json
from app.engine.datasets import resolve_dataset_ids
from app.services.access import visible_document_ids

SCOPE_KEY_PREFIX = "authz:scope"


def _cache_key(project_id: int, user_id: int) -> str:
    return f"{SCOPE_KEY_PREFIX}:{project_id}:{user_id}"


def get_retrieval_scope(
    db: Session,
    *,
    project_id: int,
    user_id: int,
    roles: list[str],
) -> tuple[list[str], list[str]]:
    """返回 (dataset_ids, visible_document_ids)。

    Redis 只做加速：命中要求版本号与角色一致；未命中或 Redis 不可用时回源 DB。
    撤权由 TTL 兜底，变更方在提交后 bump 版本号可立即失效。
    """
    settings = get_settings()
    version = get_authz_version(project_id)
    cache_version = 0 if version is None else version
    roles_key = sorted(roles)
    key = _cache_key(project_id, user_id)

    cached = get_json(key)
    if (
        cached is not None
        and cached.get("v") == cache_version
        and cached.get("roles") == roles_key
        and isinstance(cached.get("datasets"), list)
        and isinstance(cached.get("docs"), list)
    ):
        return list(cached["datasets"]), list(cached["docs"])

    dataset_ids = resolve_dataset_ids(db, project_id)
    document_ids = (
        visible_document_ids(db, project_id=project_id, roles=roles, user_id=user_id)
        if dataset_ids
        else []
    )
    set_json(
        key,
        {
            "v": cache_version,
            "roles": roles_key,
            "datasets": dataset_ids,
            "docs": document_ids,
        },
        settings.authz_cache_ttl_seconds,
    )
    return dataset_ids, document_ids
