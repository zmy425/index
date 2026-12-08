from __future__ import annotations

from enum import IntEnum


class ErrorCode(IntEnum):
    OK = 0

    UNAUTHENTICATED = 40100
    TOKEN_EXPIRED = 40101
    TOKEN_INVALID = 40102

    ACTION_FORBIDDEN = 40300
    NOT_FOUND_OR_DENIED = 40400

    VALIDATION_ERROR = 42200
    CONFLICT = 40900
    INVALID_STATE_TRANSITION = 40901
    MATERIAL_NOT_READY = 40902
    DUPLICATE_SUBMISSION = 40903

    CLASSIFICATION_REQUIRED = 40001
    REQUIRED_FIELD = 40001
    CLASSIFICATION_INVALID = 40002
    CLASSIFICATION_ESCALATION_REASON_REQUIRED = 40003

    RATE_LIMITED = 42900
    QUEUE_FULL = 50300
    UPSTREAM_UNAVAILABLE = 50301
    UPSTREAM_AUTH_ERROR = 50302
    UPSTREAM_PERMISSION_ERROR = 50303
    UPSTREAM_TIMEOUT = 50400
    UPSTREAM_ERROR = 50200
    INTERNAL_ERROR = 50000


HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.OK: 200,
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.TOKEN_EXPIRED: 401,
    ErrorCode.TOKEN_INVALID: 401,
    ErrorCode.ACTION_FORBIDDEN: 403,
    ErrorCode.NOT_FOUND_OR_DENIED: 404,
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.CONFLICT: 409,
    ErrorCode.INVALID_STATE_TRANSITION: 409,
    ErrorCode.MATERIAL_NOT_READY: 409,
    ErrorCode.DUPLICATE_SUBMISSION: 409,
    ErrorCode.CLASSIFICATION_REQUIRED: 400,
    ErrorCode.CLASSIFICATION_INVALID: 400,
    ErrorCode.CLASSIFICATION_ESCALATION_REASON_REQUIRED: 400,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.QUEUE_FULL: 503,
    ErrorCode.UPSTREAM_UNAVAILABLE: 503,
    ErrorCode.UPSTREAM_AUTH_ERROR: 503,
    ErrorCode.UPSTREAM_PERMISSION_ERROR: 503,
    ErrorCode.UPSTREAM_TIMEOUT: 504,
    ErrorCode.UPSTREAM_ERROR: 502,
    ErrorCode.INTERNAL_ERROR: 500,
}

DEFAULT_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.OK: "ok",
    ErrorCode.UNAUTHENTICATED: "未登录或登录状态无效",
    ErrorCode.TOKEN_EXPIRED: "登录已过期，请重新登录",
    ErrorCode.TOKEN_INVALID: "登录状态无效，请重新登录",
    ErrorCode.ACTION_FORBIDDEN: "当前角色无权执行该操作",
    ErrorCode.NOT_FOUND_OR_DENIED: "无权访问或不存在",
    ErrorCode.VALIDATION_ERROR: "请求参数不合法",
    ErrorCode.CONFLICT: "资源冲突",
    ErrorCode.INVALID_STATE_TRANSITION: "当前状态不允许该操作",
    ErrorCode.MATERIAL_NOT_READY: "材料尚未解析完成",
    ErrorCode.DUPLICATE_SUBMISSION: "请求重复提交",
    ErrorCode.CLASSIFICATION_REQUIRED: "请选择材料密级",
    ErrorCode.CLASSIFICATION_INVALID: "密级不合法",
    ErrorCode.CLASSIFICATION_ESCALATION_REASON_REQUIRED: "上调密级必须说明理由",
    ErrorCode.RATE_LIMITED: "请求过于频繁，请稍后重试",
    ErrorCode.QUEUE_FULL: "当前排队人数较多，请稍后重试",
    ErrorCode.UPSTREAM_UNAVAILABLE: "知识服务暂时不可用，请稍后重试；本次无法基于材料作答",
    ErrorCode.UPSTREAM_AUTH_ERROR: "知识服务暂时不可用，请稍后重试；本次无法基于材料作答",
    ErrorCode.UPSTREAM_PERMISSION_ERROR: "知识服务暂时不可用，请稍后重试；本次无法基于材料作答",
    ErrorCode.UPSTREAM_TIMEOUT: "知识服务响应超时，请稍后重试",
    ErrorCode.UPSTREAM_ERROR: "知识服务处理失败，请稍后重试",
    ErrorCode.INTERNAL_ERROR: "服务内部错误，请稍后重试",
}


class ApiError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str | None = None,
        data: dict | None = None,
        http_status: int | None = None,
    ) -> None:
        self.code = code
        self.message = message or DEFAULT_MESSAGES[code]
        self.data = data
        self.http_status = http_status or HTTP_STATUS[code]
        super().__init__(self.message)
