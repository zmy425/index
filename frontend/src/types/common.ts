/**
 * 平台统一的响应信封与错误码。
 * 契约来源：docs/ERROR-CODES.md（甲乙共同维护），改动必须同步 openapi.yaml。
 */

export interface ApiEnvelope<T> {
  /** 业务码，0 表示成功 */
  code: number
  message: string
  data: T
  /** 后端契约里的追踪号（snake_case），用于排查与日志 */
  request_id?: string
  /** 兼容早期写法；新代码统一用 request_id */
  traceId?: string
}

/**
 * 平台业务码。
 * 注意：1006 / 1008 / 1009 / 1010 是"知识引擎（RagFlow）"错误在平台侧的统一映射，
 * 引擎原始业务码 106 / 109 / 108 要保留在 message 或 traceId 里，不要丢。
 */
export const ErrorCode = {
  OK: 0,
  PARAM_INVALID: 1001,
  AUTH_FAILED: 1002,
  TOKEN_EXPIRED: 1003,
  FORBIDDEN: 1004,
  NOT_FOUND: 1005,
  PROCESSING: 1006,
  DUPLICATE: 1007,
  ENGINE_AUTH: 1008,
  ENGINE_FORBIDDEN: 1009,
  ENGINE_UNAVAILABLE: 1010,
  INTERNAL: 1011,
  FILE_INVALID: 1012,
} as const

export type ErrorCodeValue = (typeof ErrorCode)[keyof typeof ErrorCode]

export const ERROR_MESSAGE: Record<number, string> = {
  [ErrorCode.OK]: '成功',
  [ErrorCode.PARAM_INVALID]: '参数不合法，请检查后重试',
  [ErrorCode.AUTH_FAILED]: '账号或密码不正确',
  [ErrorCode.TOKEN_EXPIRED]: '登录已过期，请重新登录',
  [ErrorCode.FORBIDDEN]: '当前角色无权执行该操作',
  [ErrorCode.NOT_FOUND]: '资源不存在或无权访问',
  [ErrorCode.PROCESSING]: '任务处理中，请稍候',
  [ErrorCode.DUPLICATE]: '操作已提交，请勿重复提交',
  [ErrorCode.ENGINE_AUTH]: '知识引擎认证失败，请联系管理员',
  [ErrorCode.ENGINE_FORBIDDEN]: '知识引擎权限校验失败',
  [ErrorCode.ENGINE_UNAVAILABLE]: '知识引擎暂不可用，已降级',
  [ErrorCode.INTERNAL]: '服务异常，请稍后重试',
  [ErrorCode.FILE_INVALID]: '文件不合法（类型不支持、为空或超过 20MB）',
}

/** 统一的前端异常：调用方 catch 到它，就能拿到业务码做分支 */
export class ApiError extends Error {
  readonly code: number
  readonly raw?: unknown

  constructor(code: number, message?: string, raw?: unknown) {
    super(message || ERROR_MESSAGE[code] || '请求失败')
    this.name = 'ApiError'
    this.code = code
    this.raw = raw
  }
}

export function isApiError(e: unknown): e is ApiError {
  return e instanceof ApiError
}

export interface PageQuery {
  page?: number
  size?: number
  keyword?: string
}

export interface PageResult<T> {
  list: T[]
  total: number
  page: number
  size: number
}

/**
 * 后端契约（v1.0.0）的 5 位业务码 → 前端内部码。
 *
 * 来源：后端 `contracts/error-codes.md` + openapi 里 responses 描述：
 *   40400 无权访问或不存在（不暴露存在性）
 *   40300 角色无该操作权限
 *   42200 参数校验失败
 *   40900 / 40901 / 40903 冲突或非法状态流转
 *   50301 上游（知识引擎）不可用
 *   40001 / 40003 请求体或参数问题
 * 未列出的码一律落到 1011（服务异常），并把原始码写进日志与 raw。
 */
export const CONTRACT_ERROR_MAP: Record<number, ErrorCodeValue> = {
  40001: ErrorCode.PARAM_INVALID,
  40003: ErrorCode.PARAM_INVALID,
  42200: ErrorCode.PARAM_INVALID,
  40300: ErrorCode.FORBIDDEN,
  40400: ErrorCode.NOT_FOUND,
  40900: ErrorCode.DUPLICATE,
  40901: ErrorCode.DUPLICATE,
  40903: ErrorCode.DUPLICATE,
  50301: ErrorCode.ENGINE_UNAVAILABLE,
}

/** 把后端 5 位码翻译成内部码；已经是内部码的原样返回 */
export function translateContractCode(code: number, httpStatus?: number): ErrorCodeValue {
  if (code === 0) return ErrorCode.OK
  if (CONTRACT_ERROR_MAP[code] !== undefined) return CONTRACT_ERROR_MAP[code]
  if (code >= 1000 && code < 2000) return code as ErrorCodeValue
  switch (httpStatus) {
    case 401:
      return ErrorCode.TOKEN_EXPIRED
    case 403:
      return ErrorCode.FORBIDDEN
    case 404:
      return ErrorCode.NOT_FOUND
    case 409:
      return ErrorCode.DUPLICATE
    case 400:
    case 422:
      return ErrorCode.PARAM_INVALID
    case 503:
      return ErrorCode.ENGINE_UNAVAILABLE
    default:
      return ErrorCode.INTERNAL
  }
}

/** 契约分页（items/page_size）→ 内部分页（list/size） */
export function fromContractPage<T, R>(input: {
  items?: T[]
  total?: number
  page?: number
  page_size?: number
}, map: (item: T) => R): PageResult<R> {
  return {
    list: (input.items ?? []).map(map),
    total: input.total ?? 0,
    page: input.page ?? 1,
    size: input.page_size ?? 10,
  }
}

/** 内部 id（字符串或数字）→ 契约 id（整数）。用于把页面上的 id 发回后端 */
export function toContractId(id: string | number): number {
  if (typeof id === 'number') return id
  const trimmed = id.trim()
  // mock 里的 'p1' / 'mat6' 这类占位 id 在真实后端不存在，转为 NaN 时由调用方拦截
  const direct = Number(trimmed)
  if (Number.isFinite(direct)) return direct
  const digits = trimmed.replace(/^\D+/, '')
  return Number(digits)
}

/** 契约 id（整数）→ 内部 id（字符串）。页面与 mock 目前都用字符串 */
export function toInternalId(id: number | string): string {
  return String(id)
}
