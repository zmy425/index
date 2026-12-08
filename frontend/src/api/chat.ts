/**
 * 问答接口（契约 v1.0.0）：
 *   POST /projects/{project_id}/chat/sessions   新建会话
 *   GET  /chat/sessions/{session_id}/messages   历史消息（分页）
 *   POST /chat/sessions/{session_id}/messages   发消息（SSE 流式）
 *   POST /chat/sessions/{session_id}/archive    归档
 *
 * 与旧实现的关系：
 *   页面在 mock 模式下仍连本地 SSE 桩（scripts/qa-sse-stub.mjs），因为 mock 不方便模拟长连接；
 *   真后端（VITE_USE_MOCK=false）走这里的契约路径。两者共用 sse.ts 的帧解析。
 */
import type { components } from '@/types/api.generated'
import type { PageResult } from '@/types/common'
import { ErrorCode, isApiError, toContractId, toInternalId } from '@/types/common'
import { dispatchFrame, splitFrames, type AskHandlers } from './sse'
import { paths } from './endpoints'
import { request } from './http'
import http from './http'
import { getToken } from './token'

type Api = components['schemas']

export interface ChatSession {
  id: string
  projectId: string
  title?: string
  archived: boolean
  createdAt: string
  lastMessageAt?: string | null
}

export interface ChatCitation {
  materialId: string
  docName: string
  pageNo?: number | null
  positions?: number[][]
  chunkNo?: number
  snippet: string
  classification: 'public' | 'project' | 'restricted'
}

export interface ChatMessage {
  id: string
  sessionId: string
  role: 'user' | 'assistant'
  content: string
  degraded: boolean
  createdAt: string
  /** 历史消息内嵌的引用（SSE 当轮的引用由页面另外接） */
  citations?: ChatCitation[]
}

/** 契约会话 → 内部会话 */
function adaptSession(session: Api['ChatSession']): ChatSession {
  return {
    id: toInternalId(session.id),
    projectId: toInternalId(session.project_id),
    title: session.title,
    archived: session.archived,
    createdAt: session.created_at,
    lastMessageAt: session.last_message_at ?? null,
  }
}

/** 契约引用 → 内部引用（历史消息里内嵌的引用，字段与 SSE 的 citation 帧一致） */
function adaptCitation(raw: Record<string, unknown>): ChatCitation {
  return {
    materialId: toInternalId(String(raw.material_id ?? '')),
    docName: String(raw.material_title ?? ''),
    pageNo: typeof raw.page_no === 'number' ? raw.page_no : null,
    positions: Array.isArray(raw.positions) ? (raw.positions as number[][]) : [],
    chunkNo: typeof raw.chunk_no === 'number' ? raw.chunk_no : undefined,
    snippet: String(raw.snippet ?? ''),
    // 契约的引用不带密级；历史回显按"项目内"处理（学生侧仍会再过一遍 visibleCitations）
    classification: 'project',
  }
}

/** 契约消息 → 内部消息（历史消息自带 citations，可直接还原引用卡片） */
function adaptMessage(message: Api['ChatMessage']): ChatMessage {
  const raw = message as Api['ChatMessage'] & { citations?: Record<string, unknown>[] }
  return {
    id: toInternalId(message.id),
    sessionId: toInternalId(message.session_id),
    role: message.role,
    content: message.content,
    degraded: message.degraded,
    createdAt: message.created_at,
    citations: Array.isArray(raw.citations) ? raw.citations.map(adaptCitation) : [],
  }
}

export const chatApi = {
  async createSession(projectId: string, title?: string): Promise<ChatSession> {
    const session = await request.post<Api['ChatSession']>(paths.projectChatSessions(projectId), {
      title,
    })
    return adaptSession(session)
  },

  async listMessages(
    sessionId: string,
    query: { page?: number; size?: number } = {},
  ): Promise<PageResult<ChatMessage>> {
    const page = await request.get<{
      items: Api['ChatMessage'][]
      total: number
      page: number
      page_size: number
    }>(paths.chatSessionMessages(sessionId), {
      params: { page: query.page ?? 1, page_size: query.size ?? 50 },
    })
    return {
      list: page.items.map(adaptMessage),
      total: page.total,
      page: page.page,
      size: page.page_size,
    }
  },

  /**
   * 会话列表（契约里有，但 backend-2.0 只注册了 POST，GET 返回 405）。
   * 返回 null 表示"后端不支持"，页面据此隐藏侧栏而不是报错。
   */
  async listSessions(projectId: string, archived = false): Promise<ChatSession[] | null> {
    try {
      const list = await request.get<Api['ChatSession'][]>(
        paths.projectChatSessions(projectId),
        { params: { archived } },
        { silent: true },
      )
      return (list ?? []).map(adaptSession)
    } catch (error) {
      if (isApiError(error) && (error.code === ErrorCode.NOT_FOUND || error.code === ErrorCode.INTERNAL)) {
        return null
      }
      return null
    }
  },

  /** 归档会话（后端 404 时返回 false，页面提示"待后端接入"） */
  async archive(sessionId: string): Promise<ChatSession | null> {
    try {
      const session = await request.post<Api['ChatSession']>(
        paths.chatSessionArchive(sessionId),
        undefined,
        undefined,
        { silent: true },
      )
      return adaptSession(session)
    } catch {
      return null
    }
  },

  /**
   * 发消息（SSE）。用 fetch 而不是 axios，因为要读流。
   * 帧格式由 sse.ts 统一解析（兼容桩与真后端两种写法）。
   */
  async sendMessage(sessionId: string, content: string, handlers: AskHandlers): Promise<void> {
    const url = `${http.defaults.baseURL}${paths.chatSessionMessages(sessionId)}`
    // 令牌在 axios 请求拦截器里现取，不会写进 defaults；这里必须用同一个来源，否则 fetch 裸发会 401
    const token = getToken()
    let response: Response
    try {
      response = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ content }),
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
        const { frames, rest } = splitFrames(buffer)
        buffer = rest
        for (const frame of frames) dispatchFrame(frame, handlers)
      }
      if (buffer.trim()) dispatchFrame(buffer, handlers)
    } catch {
      handlers.onError({ code: 1010, message: '流式响应中断' })
    }
  },
}

/** 供页面调用：把契约 id 转成后端要的整数（方便外部不需要再 import common） */
export const chatId = toContractId
