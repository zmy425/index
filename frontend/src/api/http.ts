/**
 * 唯一的 HTTP 出口。所有页面只能通过 src/api/* 里的函数请求，禁止在组件里直接写 axios。
 *
 * 与乙对接的三条约定（见 docs/ERROR-CODES.md）：
 * 1. 统一信封 { code, message, data }，code=0 才算成功；
 * 2. 令牌走 Authorization: Bearer <token>；
 * 3. 1006 表示"任务处理中"，调用方自己轮询，前端不弹错误提示。
 */
import axios, { type AxiosError, type AxiosInstance, type AxiosRequestConfig } from 'axios'
import { ElMessage } from 'element-plus'
import {
  ApiError,
  ErrorCode,
  ERROR_MESSAGE,
  translateContractCode,
  type ApiEnvelope,
} from '@/types/common'
import { getToken } from './token'
import { mockAdapter } from './mock'

export interface RequestOptions {
  /** 静默：不弹全局错误提示，由调用方自己处理 */
  silent?: boolean
}

export const USE_MOCK = import.meta.env.VITE_USE_MOCK === 'true'

const http: AxiosInstance = axios.create({
  // 契约 v1.0.0 的 base 是 /api/v1；本地仍可由 .env 覆盖
  baseURL: import.meta.env.VITE_API_BASE || '/api/v1',
  timeout: 15_000,
  headers: { 'Content-Type': 'application/json' },
})

// mock 模式：换掉 axios 的 adapter，真实网络请求一个都不发
if (USE_MOCK) {
  http.defaults.adapter = mockAdapter
}

let unauthorizedHandler: (() => void) | null = null

/** 由 main.ts 注册：令牌失效时清状态并跳登录 */
export function setUnauthorizedHandler(handler: () => void) {
  unauthorizedHandler = handler
}

http.interceptors.request.use((config) => {
  const token = getToken()
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

function toApiError(input: unknown): ApiError {
  if (input instanceof ApiError) return input
  const err = input as AxiosError<ApiEnvelope<unknown>>
  const envelope = err?.response?.data
  const status = err?.response?.status
  if (envelope && typeof envelope.code === 'number') {
    // 后端回的是 5 位码；翻译成内部码后再交给页面判断
    const internal = translateContractCode(envelope.code, status)
    return new ApiError(internal, envelope.message, { ...envelope, contractCode: envelope.code })
  }
  if (status) {
    return new ApiError(translateContractCode(-1, status))
  }
  if (err?.code === 'ECONNABORTED') {
    return new ApiError(ErrorCode.INTERNAL, '请求超时，请稍后重试')
  }
  return new ApiError(ErrorCode.INTERNAL, err?.message || '网络异常，请检查后端是否已启动')
}

http.interceptors.response.use(
  (response) => {
    const envelope = response.data as ApiEnvelope<unknown> | undefined
    if (envelope && typeof envelope === 'object' && typeof envelope.code === 'number') {
      if (envelope.code === ErrorCode.OK) {
        // 顺手记下追踪号，联调排查时能对上后端日志
        if (envelope.request_id) http.defaults.headers.common['X-Request-Id'] = envelope.request_id
        return envelope.data as unknown
      }
      const internal = translateContractCode(envelope.code, response.status)
      throw new ApiError(internal, envelope.message, { ...envelope, contractCode: envelope.code })
    }
    // 没有信封就直接返回（兼容乙早期还没套信封的接口）
    return response.data
  },
  (error) => Promise.reject(toApiError(error)),
)

/** 这些码不弹全局提示：认证类交给跳转，1006 交给调用方轮询 */
const SILENT_CODES = new Set<number>([ErrorCode.AUTH_FAILED, ErrorCode.TOKEN_EXPIRED, ErrorCode.PROCESSING])

async function run<T>(task: Promise<T>, options?: RequestOptions): Promise<T> {
  try {
    return await task
  } catch (raw) {
    const error = toApiError(raw)
    if (error.code === ErrorCode.AUTH_FAILED || error.code === ErrorCode.TOKEN_EXPIRED) {
      unauthorizedHandler?.()
    }
    if (!options?.silent && !SILENT_CODES.has(error.code)) {
      ElMessage.error(error.message || ERROR_MESSAGE[error.code] || '请求失败')
    }
    throw error
  }
}

export const request = {
  get<T>(url: string, config?: AxiosRequestConfig, options?: RequestOptions): Promise<T> {
    return run(http.get(url, config) as unknown as Promise<T>, options)
  },
  post<T>(url: string, data?: unknown, config?: AxiosRequestConfig, options?: RequestOptions): Promise<T> {
    return run(http.post(url, data, config) as unknown as Promise<T>, options)
  },
  put<T>(url: string, data?: unknown, config?: AxiosRequestConfig, options?: RequestOptions): Promise<T> {
    return run(http.put(url, data, config) as unknown as Promise<T>, options)
  },
  patch<T>(url: string, data?: unknown, config?: AxiosRequestConfig, options?: RequestOptions): Promise<T> {
    return run(http.patch(url, data, config) as unknown as Promise<T>, options)
  },
  del<T>(url: string, config?: AxiosRequestConfig, options?: RequestOptions): Promise<T> {
    return run(http.delete(url, config) as unknown as Promise<T>, options)
  },
}

export default http
