from __future__ import annotations

import logging

import httpx
from fastapi import APIRouter
from sqlalchemy import text

from app.api.deps import DbSession
from app.core.config import get_settings
from app.core.responses import envelope

logger = logging.getLogger(__name__)

router = APIRouter(tags=["system"])


def _ragflow_status() -> str:
    settings = get_settings()
    if settings.ragflow_mock:
        return "degraded"
    if not settings.ragflow_api_key:
        return "down"
    try:
        response = httpx.get(
            f"{settings.ragflow_base_url.rstrip('/')}/api/v1/datasets",
            headers={"Authorization": f"Bearer {settings.ragflow_api_key}"},
            params={"page": 1, "page_size": 1},
            timeout=settings.ragflow_timeout_connect_seconds,
        )
        return "up" if response.status_code < 500 else "degraded"
    except httpx.HTTPError:
        logger.warning("ragflow health check failed", exc_info=True)
        return "down"


@router.get("/health")
@router.get("/health/live")
def health_live() -> dict:
    return envelope({"status": "up", "version": get_settings().ragflow_version})


@router.get("/health/ready")
def health_ready(db: DbSession) -> dict:
    settings = get_settings()
    try:
        db.execute(text("SELECT 1"))
        db_status = "up"
    except Exception:
        logger.exception("database health check failed")
        db_status = "down"

    ragflow = _ragflow_status()
    overall = "up" if db_status == "up" and ragflow == "up" else ("down" if db_status == "down" else "degraded")
    return envelope(
        {
            "status": overall,
            "database": db_status,
            "ragflow": ragflow,
            "version": settings.ragflow_version,
        }
    )
