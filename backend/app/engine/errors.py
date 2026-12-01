from __future__ import annotations

from enum import IntEnum

from app.core.errors import ErrorCode


class EngineCode(IntEnum):
    SUCCESS = 0
    NOT_EFFECTIVE = 10
    EXCEPTION = 100
    INVALID_ARGUMENT = 101
    INVALID_DATA = 102
    OPERATION_ERROR = 103
    CONNECTION_ERROR = 105
    STILL_RUNNING = 106
    PERMISSION_ERROR = 108
    AUTHENTICATION_ERROR = 109


KIND_TO_PLATFORM: dict[str, ErrorCode] = {
    "auth": ErrorCode.UPSTREAM_AUTH_ERROR,
    "permission": ErrorCode.UPSTREAM_PERMISSION_ERROR,
    "running": ErrorCode.UPSTREAM_ERROR,
    "unavailable": ErrorCode.UPSTREAM_UNAVAILABLE,
    "timeout": ErrorCode.UPSTREAM_TIMEOUT,
    "request": ErrorCode.UPSTREAM_ERROR,
    "upstream": ErrorCode.UPSTREAM_ERROR,
}


def classify(http_status: int | None, code: int | None, message: str = "") -> str:
    text = (message or "").lower()
    if http_status == 401 or code in (109, 401):
        return "auth"
    if http_status == 403 or code in (108, 403):
        return "permission"
    running_markers = (
        "still running",
        "is running",
        "in progress",
        "wait for a terminal state",
        "operation still running",
    )
    if code == 106 or (code in (102, 103) and any(marker in text for marker in running_markers)):
        return "running"
    if code == 105:
        return "unavailable"
    if http_status == 504:
        return "timeout"
    if code in (101, 102, 103, 400, 404, 409):
        if "permission" in text or "forbidden" in text:
            return "permission"
        return "request"
    if http_status is not None and http_status >= 500:
        return "upstream"
    return "upstream"


class EngineFailure(Exception):
    def __init__(
        self,
        *,
        code: int | None,
        message: str,
        http_status: int | None = None,
        raw: object = None,
        kind: str | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.http_status = http_status
        self.raw = raw
        self.kind = kind or classify(http_status, code, message)
        self.platform_code = KIND_TO_PLATFORM.get(self.kind, ErrorCode.UPSTREAM_ERROR)
        super().__init__(f"engine[{http_status or '-'}/{code}] {message}")

    @property
    def is_auth(self) -> bool:
        return self.kind == "auth"

    @property
    def is_permission(self) -> bool:
        return self.kind == "permission"

    @property
    def is_running(self) -> bool:
        return self.kind == "running"

    @property
    def retryable(self) -> bool:
        return self.kind in {"timeout", "unavailable", "upstream"}


class EngineBusyError(EngineFailure):
    def __init__(
        self,
        *,
        code: int = 106,
        message: str = "operation still running",
        http_status: int | None = None,
        raw: object = None,
        retry_after: float = 2.0,
    ) -> None:
        self.retry_after = retry_after
        super().__init__(
            code=code,
            message=message,
            http_status=http_status,
            raw=raw,
            kind="running",
        )
