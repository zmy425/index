from __future__ import annotations

from functools import lru_cache

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.engine.client import RagFlowClient
from app.engine.keys import resolve_project_api_key
from app.engine.mock import MockRagFlowClient


@lru_cache(maxsize=1)
def shared_mock_client() -> MockRagFlowClient:
    """mock 引擎必须跨请求共享，否则数据集与文档状态每次请求都会丢。"""
    return MockRagFlowClient()


def build_engine_client(
    *,
    api_key: str | None = None,
    mock: bool | None = None,
    base_url: str | None = None,
):
    settings = get_settings()
    if mock is None:
        mock = settings.ragflow_mock
    if mock:
        return shared_mock_client()

    key = api_key if api_key is not None else settings.ragflow_api_key
    if not key:
        raise ValueError("RAGFLOW_API_KEY is not configured")
    return RagFlowClient(
        base_url=base_url or settings.ragflow_base_url,
        api_key=key,
        connect_timeout=settings.ragflow_timeout_connect_seconds,
        read_timeout=settings.ragflow_timeout_read_seconds,
    )


def get_engine_client(*, db: Session | None = None, project_id: int | None = None):
    settings = get_settings()
    if settings.ragflow_mock:
        return shared_mock_client()

    api_key = settings.ragflow_api_key
    if db is not None and project_id is not None:
        api_key = resolve_project_api_key(db, project_id)
    return build_engine_client(api_key=api_key, mock=False)
