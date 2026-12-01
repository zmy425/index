from __future__ import annotations

from typing import Any

from app.core.context import get_request_id
from app.core.errors import ErrorCode


def envelope(
    data: Any = None,
    code: ErrorCode | int = ErrorCode.OK,
    message: str = "ok",
) -> dict[str, Any]:
    return {
        "code": int(code),
        "message": message,
        "data": data,
        "request_id": get_request_id(),
    }


def error_envelope(code: ErrorCode, message: str, data: Any = None) -> dict[str, Any]:
    return {
        "code": int(code),
        "message": message,
        "data": data,
        "request_id": get_request_id(),
    }
