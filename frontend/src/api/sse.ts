/**
 * SSE 协议层（纯函数，不依赖浏览器/axios）。
 *
 * 要同时认两种帧格式，因为我们有两端：
 *
 * 1) **本地桩 / 旧写法**（`scripts/qa-sse-stub.mjs`）：
 *      data: {"type":"delta","text":"…"}
 *
 * 2) **契约 v1.0.0（乙的实现）**：
 *      event: meta
 *      data: {"message_id":12,"session_id":3}
 *      event: delta
 *      data: {"text":"…"}
 *      event: citation
 *      data: {"material_id":6,…}
 *      event: done
 *      data: {"degraded":false}
 *
 * 判定规则：帧里有 `event:` 就用它当类型；没有则读 `data` 里的 `type`。
 * 这样桩和真后端共用同一个客户端，切换只改 URL。
 */

export interface AskCitation {
  materialId: string
  chunkNo?: number
  docName: string
  pageNo?: number | null
  positions?: number[][]
  snippet: string
  classification: 'public' | 'project' | 'restricted'
  verified?: boolean
}

export interface AskMeta {
  messageId?: string
  sessionId?: string
}

export interface AskHandlers {
  onDelta: (text: string) => void
  onCitations: (list: AskCitation[]) => void
  onMeta?: (meta: AskMeta) => void
  onDone: (info: { messageId?: string; sessionId?: string; degraded: boolean }) => void
  onError: (error: { code: number; message: string }) => void
}

/** 从一帧里取出 { event, data }；没有 data 返回 null */
function parseFrame(frame: string): { event: string; data: string } | null {
  let event = ''
  const dataLines: string[] = []
  for (const raw of frame.split(/\r?\n/)) {
    const line = raw.trim()
    if (!line || line.startsWith(':')) continue
    if (line.startsWith('event:')) event = line.slice('event:'.length).trim()
    else if (line.startsWith('data:')) dataLines.push(line.slice('data:'.length).trim())
  }
  if (dataLines.length === 0) return null
  return { event, data: dataLines.join('\n') }
}

/** 契约的 citation（snake_case）→ 内部引用结构 */
export function adaptStreamCitation(raw: Record<string, unknown>): AskCitation {
  const positions = raw.positions
  return {
    materialId: String(raw.material_id ?? raw.materialId ?? ''),
    chunkNo: typeof raw.chunk_no === 'number' ? raw.chunk_no : undefined,
    docName: String(raw.material_title ?? raw.docName ?? ''),
    pageNo: typeof raw.page_no === 'number' ? raw.page_no : null,
    positions: Array.isArray(positions) ? (positions as number[][]) : [],
    snippet: String(raw.snippet ?? ''),
    classification: (raw.classification as AskCitation['classification']) ?? 'project',
    verified: Boolean(raw.verified ?? true),
  }
}

/**
 * 把一帧分派给回调。
 * 导出是为了能在 Node 里直接测协议解析，不必起浏览器（见 scripts/verify-qa-sse.mjs）。
 */
export function dispatchFrame(frame: string, handlers: AskHandlers): void {
  const parsed = parseFrame(frame)
  if (!parsed) return
  const { event, data } = parsed
  if (data === '[DONE]') {
    handlers.onDone({ degraded: false })
    return
  }

  let payload: Record<string, unknown>
  try {
    payload = JSON.parse(data) as Record<string, unknown>
  } catch {
    return
  }

  // 类型优先级：event 行 > payload.type
  const type = event || String(payload.type ?? '')
  const degraded = Boolean(payload.degraded)

  switch (type) {
    case 'delta': {
      const text = String(payload.text ?? payload.delta ?? payload.content ?? '')
      if (text) handlers.onDelta(text)
      break
    }
    case 'citations': {
      const list = Array.isArray(payload.citations) ? payload.citations : []
      handlers.onCitations(list.map((item) => adaptStreamCitation(item as Record<string, unknown>)))
      break
    }
    case 'citation': {
      handlers.onCitations([adaptStreamCitation(payload)])
      break
    }
    case 'meta': {
      handlers.onMeta?.({
        messageId: payload.message_id === undefined ? undefined : String(payload.message_id),
        sessionId: payload.session_id === undefined ? undefined : String(payload.session_id),
      })
      break
    }
    case 'done': {
      handlers.onDone({
        messageId: payload.message_id === undefined ? undefined : String(payload.message_id),
        sessionId: payload.session_id === undefined ? undefined : String(payload.session_id),
        degraded,
      })
      break
    }
    case 'error': {
      handlers.onError({
        code: Number(payload.code ?? 1010),
        message: String(payload.message ?? '知识引擎暂不可用'),
      })
      break
    }
    default:
      // 未知类型忽略（向前兼容）
      break
  }
}

/** 按空行切帧 —— SSE 的帧边界（\n\n 或 \r\n\r\n） */
export function splitFrames(buffer: string): { frames: string[]; rest: string } {
  const frames = buffer.split(/\r?\n\r?\n/)
  const rest = frames.pop() ?? ''
  return { frames, rest }
}
