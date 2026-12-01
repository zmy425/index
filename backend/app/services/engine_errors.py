from __future__ import annotations

import logging
from typing import NoReturn

from app.core.errors import ApiError, ErrorCode
from app.engine.errors import EngineFailure

logger = logging.getLogger(__name__)

DEGRADED_DATA = {"degraded": True, "reason": "ragflow_unavailable"}


def raise_engine_api_error(exc: EngineFailure) -> NoReturn:
    """把引擎语义错误统一映射为对外错误码；鉴权/权限故障对外只暴露 50301。"""
    if exc.is_auth or exc.is_permission:
        logger.warning("engine credential failure code=%s kind=%s", exc.code, exc.kind)
        raise ApiError(ErrorCode.UPSTREAM_UNAVAILABLE, data=DEGRADED_DATA) from exc
    if exc.is_running:
        raise ApiError(ErrorCode.UPSTREAM_UNAVAILABLE, data=DEGRADED_DATA) from exc
    if exc.kind == "timeout":
        raise ApiError(ErrorCode.UPSTREAM_TIMEOUT) from exc
    if exc.kind == "unavailable":
        raise ApiError(ErrorCode.UPSTREAM_UNAVAILABLE, data=DEGRADED_DATA) from exc
    raise ApiError(ErrorCode.UPSTREAM_ERROR) from exc