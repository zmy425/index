/**
 * 问答的流式客户端（契约 POST /qa/ask）。
 *
 * 为什么自己解析 SSE 而不用 EventSource：
 *   1. EventSource 只支持 GET，而我们要 POST 问题体；
 *   2. 我们要带 Authorization 头（令牌不放在 URL 里）。
 * 用 fetch + ReadableStream 手写最小解析器，协议细节在 ./sse.ts。
 *
 * 端点选择（优先级从高到低）：
 *   1. `VITE_QA_SSE_URL` —— 显式指定（联调乙的后端、或本地桩换端口时用）
 *   2. mock 模式 → 本地 SSE 桩 http://127.0.0.1:8787/qa/ask
 *   3. 否则 → 同源 /api/qa/ask
 */
import http from './http'
import { dispatchFrame, type AskCitation, type AskHandlers } from './sse'

export type { AskCitation, AskHandlers } from './sse'

export interface AskPayload {
  projectId: string
  question: string
  sessionId?: string
}

const USE_MOCK = String(import.meta.env.VITE_USE_MOCK ?? 'true') === 'true'
const EXPLICIT_URL = import.meta.env.VITE_QA_SSE_URL as string | undefined
const STUB_URL = 'http://127.0.0.1:8787/qa/ask'

export function endpoint(): string {
  if (EXPLICIT_URL) return EXPLICIT_URL
  return USE_MOCK ? STUB_URL : '/api/qa/ask'
}

/** 发起一次流式提问。异常（连不上/中断）会转成 onError，不向调用方抛。 */
export async function askStream(payload: AskPayload, handlers: AskHandlers): Promise<void> {
  let response: Response
  try {
    response = await fetch(endpoint(), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(http.defaults.headers.common.Authorization
          ? { Authorization: String(http.defaults.headers.common.Authorization) }
          : {}),
      },
      body: JSON.stringify(payload),
    })
  } catch {
    handlers.onError({ code: 1010, message: '连不上问答服务' })
    return
  }

  if (!response.ok || !response.body) {
    handlers.onError({ code: 1010, message: `问答服务返回 HTTP ${response.status}` })
    return
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      // SSE 以空行分帧
      const frames = buffer.split('\n\n')
      buffer = frames.pop() ?? ''
      for (const frame of frames) dispatchFrame(frame, handlers)
    }
    if (buffer.trim()) dispatchFrame(buffer, handlers)
  } catch {
    handlers.onError({ code: 1010, message: '流式响应中断' })
  }
}

/** 供测试与 UI 复用：把一段完整 SSE 文本按帧喂进回调 */
export function consumeSseText(text: string, handlers: AskHandlers): void {
  for (const frame of text.split('\n\n')) {
    if (frame.trim()) dispatchFrame(frame, handlers)
  }
}
