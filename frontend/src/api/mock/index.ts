import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { handleMock } from './handlers'
import { toLegacyRequest, transformResponse } from './contract-shim'

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/**
 * 用 axios 的 adapter 机制实现 mock：
 * 只要把 http.defaults.adapter 换成它，请求就不会发出去，其余逻辑（拦截器、错误码、令牌）全部照常走。
 * 乙的后端就绪后，把 .env.development 的 VITE_USE_MOCK 改成 false 即可，页面代码一行都不用改。
 *
 * api 层现在按契约 v1.0.0 发请求，所以这里先过一层 `contract-shim`：
 * 把契约形状的请求翻译成 mock 内核认识的旧形状，再把响应翻回契约形状。
 */
export const mockAdapter: AxiosAdapter = async (config) => {
  const started = Date.now()
  // 模拟一点网络延迟，免得 loading 态来不及出现
  await sleep(90 + Math.floor(Math.random() * 160))

  const legacy = toLegacyRequest(config as unknown as Record<string, unknown>)
  const result = transformResponse(legacy, handleMock(legacy as never))

  if (import.meta.env.DEV) {
    console.info(
      `[mock] ${String(config.method ?? 'get').toUpperCase()} ${config.url}` +
        (legacy.url !== config.url ? ` → ${legacy.url}` : '') +
        ` → code=${result.body.code} (${Date.now() - started}ms)`,
    )
  }

  return {
    data: result.body,
    status: result.status,
    statusText: 'OK',
    headers: {},
    config: config as InternalAxiosRequestConfig,
    request: {},
  } satisfies AxiosResponse
}
