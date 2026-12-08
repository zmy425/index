<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import dayjs from 'dayjs'
import { projectApi } from '@/api/project'
import { materialApi } from '@/api/material'
import { askStream } from '@/api/qa'
import { chatApi } from '@/api/chat'
import { USE_MOCK } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import type { Project } from '@/types/project'

const auth = useAuthStore()

/** 当前会话 id：由 done 帧带回来，下次提问带上就是"追问" */
const sessionId = ref('')

/** 引用的形状与 ragflow-integration.md 第 6.6 节对齐（document_name / page_no / positions / snippet） */
interface Citation {
  materialId: string
  docName: string
  pageNo?: number | null
  /** [[page, x0, x1, top, bottom], …]，PDF 坐标（原点在左下角） */
  positions?: number[][]
  chunkNo?: number
  snippet: string
  classification: 'public' | 'project' | 'restricted'
}

/** A4 纸的 PDF 坐标尺寸，用来把包围盒换算成百分比 */
const PAGE_W = 595
const PAGE_H = 842

/** 引用定位抽屉 */
const citeDrawer = ref(false)
const activeCitation = ref<Citation | null>(null)

/** 当前引用在它所在页上的高亮框（百分比样式） */
const activeBoxes = computed(() => {
  const cite = activeCitation.value
  if (!cite) return []
  const page = cite.pageNo ?? null
  return (cite.positions ?? [])
    .filter((box) => page === null || box[0] === page)
    .map((box) => ({
      left: `${(box[1] / PAGE_W) * 100}%`,
      width: `${((box[2] - box[1]) / PAGE_W) * 100}%`,
      top: `${(1 - box[4] / PAGE_H) * 100}%`,
      height: `${((box[4] - box[3]) / PAGE_H) * 100}%`,
    }))
})

interface ChatMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  citations: Citation[]
  streaming?: boolean
}

const projects = ref<Project[]>([])
const projectId = ref('')

/**
 * 检索范围：当前项目下"对该用户可见且已可检索"的材料数量。
 * 有了这个数字，"没有命中"才能被解释清楚——是范围里没东西，还是真的没相关片段。
 */
const scope = ref<{ total: number; searchable: number }>({ total: 0, searchable: 0 })

/**
 * 会话记忆：后端目前没有 "GET /projects/{id}/chat/sessions"（实测 405），
 * 所以拿不到会话列表；但 "GET /chat/sessions/{id}/messages" 是可用的。
 * 做法：把「项目 → 最近一次会话 id」存在 localStorage，刷新后按 id 拉历史。
 * 等乙把会话列表接口发过来，这里换成真正的列表即可。
 */
const sessionKey = (pid: string) => `kb:chat:session:${pid}`

function readStoredSession(pid: string): string {
  try {
    return localStorage.getItem(sessionKey(pid)) ?? ''
  } catch {
    return ''
  }
}

function writeStoredSession(pid: string, sid: string) {
  try {
    if (sid) localStorage.setItem(sessionKey(pid), sid)
    else localStorage.removeItem(sessionKey(pid))
  } catch {
    /* 隐私模式下 localStorage 不可用，忽略 */
  }
}

/** 刷新/切项目后恢复历史（含历史消息里内嵌的引用） */
async function restoreHistory() {
  const pid = projectId.value
  if (!pid || USE_MOCK) return
  const sid = readStoredSession(pid)
  if (!sid) return
  try {
    const page = await chatApi.listMessages(sid, { page: 1, size: 50 })
    if (!page.list.length) {
      sessionId.value = sid
      return
    }
    messages.value = page.list.map((item) => ({
      id: ++seq,
      role: item.role,
      content: item.content,
      citations: visibleCitations((item.citations ?? []) as Citation[]),
    }))
    sessionId.value = sid
    await scrollToBottom()
  } catch {
    // 会话不存在（后端重启/被清理）：清掉记忆，重新开始
    writeStoredSession(pid, '')
  }
}

async function loadScope() {  if (!projectId.value) {
    scope.value = { total: 0, searchable: 0 }
    return
  }
  try {
    const page = await materialApi.listByProject(projectId.value, { page: 1, size: 100 })
    const searchable = page.list.filter((m: { parseStatus: string }) => m.parseStatus === 'searchable').length
    scope.value = { total: page.list.length, searchable }
  } catch {
    scope.value = { total: 0, searchable: 0 }
  }
}

const messages = ref<ChatMessage[]>([])
const draft = ref('')
const sending = ref(false)
const scroller = ref<HTMLElement | null>(null)
let seq = 0

const isStudent = computed(() => auth.user?.roles.includes('student') && !auth.user?.roles.includes('teacher'))

/** 演示用的材料片段（真实环境来自 /api/v1/retrieval 的 chunks） */
const FIXTURES: Array<{ question: string; answer: string; citations: Citation[] }> = [
  {
    question: '这个项目的验收标准是怎么定的？',
    answer:
      '根据第 3 次例会纪要与需求说明，验收标准是这样确定的：\n\n1. 功能覆盖：三个校门的访客预约、二维码核验、进出留痕全部可用；\n2. 识别准确率：二维码误识率低于 0.5%；\n3. 数据可追溯：任一条访客记录可以回溯到预约人、审批人与放行时间；\n4. 异常处置：未预约或超时滞留会触发告警并推送保卫处。\n\n以上结论来自 2 份材料，下方引用可点开对应位置。',
    citations: [
      {
        materialId: 'mat2',
        docName: '第3次例会纪要.docx',
        pageNo: 2,
        snippet: '评审意见：验收以三个校门全量可用为准，二维码误识率控制在 0.5% 以下。',
        classification: 'project',
      },
      {
        materialId: 'mat1',
        docName: '需求说明V1.0.docx',
        pageNo: 1,
        snippet: '访客进出记录需包含预约人、审批人、放行时间三项，支持按人按时间检索。',
        classification: 'project',
      },
    ],
  },
  {
    question: '访客系统的经费预算是多少？',
    answer:
      '按第 4 次例会纪要（涉经费部分，密级为「受限」），本项目一期预算为 4.8 万元，其中硬件（二维码闸机改造）3.2 万元、云资源 0.8 万元、实施与培训 0.8 万元。\n\n注意：这份纪要属于受限材料，只有提交人与教师可见。',
    citations: [
      {
        materialId: 'mat6',
        docName: '第4次例会纪要-涉经费.docx',
        pageNo: 3,
        snippet: '一期预算合计 4.8 万元：硬件 3.2 万、云资源 0.8 万、实施与培训 0.8 万。',
        classification: 'restricted',
      },
    ],
  },
]

const suggestions = computed(() =>
  isStudent.value
    ? ['我第6周的周报提到哪些风险？', '这个项目的验收标准是怎么定的？']
    : ['访客系统的经费预算是多少？', '这个项目的验收标准是怎么定的？'],
)

/** 学生看不到「受限」引用 —— 与 policy 的可见性规则一致，演示 AC-01/AC-02 */
function visibleCitations(list: Citation[]): Citation[] {
  if (isStudent.value) return list.filter((item) => item.classification !== 'restricted')
  return list
}

onMounted(async () => {
  const result = await projectApi.list({ page: 1, size: 50 })
  projects.value = result.list
  projectId.value = result.list[0]?.id ?? ''
  void loadScope()
  await restoreHistory()
  void probeSessionList()

  // 演示/截图用：/qa?ask=xxx 自动发问；/qa?ask=1 用第一个示例问题
  const preset = new URLSearchParams(window.location.search).get('ask')
  if (preset) {
    draft.value = preset === '1' ? suggestions.value[0] : preset
    await send()
  }

  // 演示/截图用：/qa?cite=demo 直接打开引用定位抽屉（带 positions，能画高亮框）
  if (new URLSearchParams(window.location.search).get('cite') === 'demo') {
    activeCitation.value = {
      materialId: 'mat6',
      docName: '第4次例会纪要-涉经费.docx',
      pageNo: 9,
      chunkNo: 2,
      positions: [
        [9, 69, 525, 747, 767],
        [9, 266, 350, 730, 743],
      ],
      snippet:
        '一期预算合计 4.8 万元：硬件（二维码闸机改造）3.2 万元、云资源 0.8 万元、实施与培训 0.8 万元。',
      classification: 'restricted',
    }
    citeDrawer.value = true
  }
})

async function scrollToBottom() {
  await nextTick()
  if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
}

function pick(text: string) {
  draft.value = text
}

/** 模拟流式输出：逐字揭示，和真实 SSE 的观感一致 */
function streamText(target: ChatMessage, full: string) {
  let index = 0
  const timer = window.setInterval(() => {
    index = Math.min(full.length, index + 3)
    target.content = full.slice(0, index)
    void scrollToBottom()
    if (index >= full.length) {
      window.clearInterval(timer)
      target.streaming = false
    }
  }, 18)
}

async function send() {
  const question = draft.value.trim()
  if (!question || sending.value) return

  sending.value = true
  draft.value = ''
  messages.value.push({ id: ++seq, role: 'user', content: question, citations: [] })
  await scrollToBottom()

  const reply: ChatMessage = { id: ++seq, role: 'assistant', content: '', citations: [], streaming: true }
  messages.value.push(reply)
  await scrollToBottom()

  let gotDelta = false
  let degraded = false

  const handlers = {
    onDelta: (text: string) => {
      gotDelta = true
      reply.content += text
      void scrollToBottom()
    },
    onCitations: (list: unknown[]) => {
      reply.citations = visibleCitations(list as Citation[])
      void scrollToBottom()
    },
    onMeta: (meta: { sessionId?: string }) => {
      if (meta.sessionId) sessionId.value = meta.sessionId
    },
    onDone: (info: { messageId?: string; sessionId?: string; degraded: boolean }) => {
      reply.streaming = false
      if (info.sessionId) sessionId.value = info.sessionId
      degraded = info.degraded
      if (degraded) {
        reply.content = '知识引擎暂时不可用，已降级回答：请稍后重试，或直接查看材料库里的原文。'
        reply.citations = []
      }
      if (!gotDelta && !degraded) reply.content = '没有收到有效回答，请稍后重试。'

      // 引擎会把上游错误直接写进答案（例如 SiliconFlow 429 限流），
      // 这种内容不能当"答案"展示，否则看起来像系统在胡言乱语。
      const engineProblem = /(\*\*ERROR\*\*|status 429|50609|rate limit|quota)/i.exec(reply.content)
      if (engineProblem && !degraded) {
        reply.citations = []
        reply.content =
          '模型服务当前限流（上游返回 429），这次没有生成答案。\n\n' +
          '这属于调用频率/额度问题，不是材料里没有内容。\n' +
          '可以：① 等 30 秒后点「发送」重试；② 换一句更短的问题；③ 避开同时多人提问。'
      }

      // 命中 0 条引用时，把"检索范围"讲清楚：是范围里没东西，还是真的没相关片段
      if (gotDelta && !degraded && !engineProblem && reply.citations.length === 0) {
        const { total, searchable } = scope.value
        const detail =
          searchable === 0
            ? total === 0
              ? '这个项目下你还没有可见的材料，所以检索范围是空的。'
              : `这个项目下你有 ${total} 份材料，但都还没解析完成（可检索 0 份），所以检索不到内容。去「材料库」看一下解析状态。`
            : `这个项目下你有 ${searchable} 份可检索材料，但这次提问没有命中相关片段。可以换一种问法，或把问题对准材料里出现过的词。`
        reply.content = `现有材料中没有相关依据。\n\n${detail}`
      }
      sending.value = false
      void scrollToBottom()
    },
    onError: (error: { code: number; message: string }) => {
      // 服务出错 ≠ 材料里没有：明确告诉用户是"请求没成功"，不要伪装成"查无依据"
      reply.streaming = false
      sending.value = false
      const hit = FIXTURES.find((item) => question.includes(item.question.slice(0, 6)))
      if (USE_MOCK && hit) {
        // 只有 mock 演示模式才回退样例，避免真实环境下把假答案当真的
        reply.citations = visibleCitations(hit.citations)
        reply.content = ''
        streamText(reply, `${hit.answer}\n\n（演示样例：提问服务暂时连不上，这段内容来自内置样例。）`)
        ElMessage.warning(`${error.message}，已回退到本地样例`)
        return
      }
      reply.citations = []
      reply.content =
        `问答服务出错：${error.message}\n\n` +
        '这不是"材料里没有"，而是请求没有成功。\n' +
        '可以：① 点「发送」重试；② 确认后端 8000 与 RagFlow 9380 在跑；③ 看后端日志里的 engine 报错。'
    },
  }

  if (USE_MOCK) {
    // mock 模式：连本地 SSE 桩（形状由 sse.ts 统一解析）
    await askStream(
      { projectId: projectId.value, question, sessionId: sessionId.value || undefined },
      handlers,
    )
    return
  }

  // 真后端：契约要求"先建会话再发消息"
  try {
    const targetProject = projectId.value || projects.value[0]?.id
    if (!targetProject) throw new Error('请先选择项目')
    if (!sessionId.value) {
      const session = await chatApi.createSession(targetProject, question.slice(0, 30))
      sessionId.value = session.id
      // 记住"项目 → 最近会话"，刷新后能恢复历史
      writeStoredSession(targetProject, session.id)
    }
    await chatApi.sendMessage(sessionId.value, question, handlers)
  } catch (error) {
    handlers.onError({
      code: 1010,
      message: error instanceof Error ? error.message : '问答请求失败',
    })
  }
}

function openMaterial(citation: Citation) {
  activeCitation.value = citation
  citeDrawer.value = true
}

function clearSession() {
  // 只清本地视图与"记住的会话"；归档接口后端还没有（405），所以不调
  if (projectId.value) writeStoredSession(projectId.value, '')
  messages.value = []
  draft.value = ''
  sessionId.value = ''
}

/** 切换项目：换会话（会话绑定项目）并刷新检索范围计数 */
function onProjectChange() {
  clearSession()
  void loadScope()
  void restoreHistory()
  void probeSessionList()
}

// ---------------------------------------------------------------- 会话列表能力探测
/**
 * 契约里有 GET /projects/{id}/chat/sessions，但当前后端只注册了 POST（实测 405）。
 * 这里探测一次：支持就显示侧栏入口，不支持就明确告诉用户"等后端接入"，
 * 而不是让"历史会话"看起来像丢了。
 */
const sessionsSupported = ref<boolean | null>(null)
const sessionCount = ref(0)

async function probeSessionList() {
  if (!projectId.value || USE_MOCK) {
    sessionsSupported.value = null
    return
  }
  const list = await chatApi.listSessions(projectId.value)
  sessionsSupported.value = list !== null
  sessionCount.value = list?.length ?? 0
}

// ---------------------------------------------------------------- 转人工 / 反馈
/**
 * 没有工单后端，所以"转人工"做成**生成一张结构化反馈单**：
 * 自动带上项目、会话 id、问题、最近回答与引用数，一键复制或下载，便于发给指导老师/助教。
 * 明确标注"演示环境不投递工单"，不假装已经有人接手。
 */
const feedbackVisible = ref(false)
const feedbackText = ref('')

function buildFeedback() {
  const lastAnswer = [...messages.value].reverse().find((m) => m.role === 'assistant')
  const lastQuestion = [...messages.value].reverse().find((m) => m.role === 'user')
  const project = projects.value.find((p) => p.id === projectId.value)
  const lines = [
    '# 智能问答 · 转人工反馈单',
    '',
    `生成时间：${dayjs().format('YYYY-MM-DD HH:mm:ss')}`,
    `提问人：${auth.displayName}（${auth.user?.roles?.join('/') ?? '—'}）`,
    `项目：#${projectId.value} ${project?.name ?? ''}`,
    `会话 ID：${sessionId.value || '（尚未建立）'}`,
    `检索范围：可检索 ${scope.value.searchable} / ${scope.value.total} 份材料`,
    '',
    `## 问题`,
    lastQuestion?.content ?? '（暂无提问）',
    '',
    `## 系统回答`,
    (lastAnswer?.content ?? '（暂无回答）').slice(0, 800),
    '',
    `## 引用`,
    lastAnswer?.citations?.length
      ? lastAnswer.citations
          .map((c, i) => `${i + 1}. ${c.docName}${c.pageNo ? ` 第 ${c.pageNo} 页` : ''} — ${c.snippet.slice(0, 80)}`)
          .join('\n')
      : '（无引用：可能是材料未入库，或问题超范围）',
    '',
    '## 请协助',
    '（在这里补充你希望老师/助教确认的点）',
  ]
  return lines.join('\n')
}

function openFeedback() {
  feedbackText.value = buildFeedback()
  feedbackVisible.value = true
}

async function copyFeedback() {
  try {
    await navigator.clipboard.writeText(feedbackText.value)
    ElMessage.success('反馈单已复制，可直接粘贴发给老师/助教')
  } catch {
    ElMessage.info('复制失败，请手动全选复制')
  }
}

function downloadFeedback() {
  const blob = new Blob([feedbackText.value], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `转人工反馈单-${dayjs().format('YYYYMMDD-HHmm')}.md`
  link.click()
  URL.revokeObjectURL(url)
  ElMessage.success('已下载反馈单')
}
</script>

<template>
  <div class="qa-wrap">
    <div class="qa-head">
      <div>
        <p class="sub">
          检索范围 = 项目授权 ∩ 文档密级 ∩ 角色；每条结论都能点开原文定位，没有依据时明确拒答。
        </p>
      </div>
      <div class="qa-head-actions">
        <el-select
          v-model="projectId"
          placeholder="选择项目"
          size="default"
          style="width: 220px"
          clearable
          @change="onProjectChange"
        >
          <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
        </el-select>
        <span v-if="projectId" class="scope-chip" :title="`该项目下你可见 ${scope.total} 份材料，其中可检索 ${scope.searchable} 份`">
          可检索 {{ scope.searchable }} / {{ scope.total }} 份
        </span>
        <el-button :icon="'Refresh'" @click="clearSession">新会话</el-button>
        <el-button v-if="sessionsSupported === false" link type="info" @click="ElMessage.info('会话列表接口后端还没实现（GET /projects/{id}/chat/sessions 返回 405）。目前用浏览器记忆恢复最近一次会话；接口补齐后这里会自动出现历史列表。')">
          会话列表待接入
        </el-button>
        <el-button plain @click="openFeedback">转人工 / 反馈</el-button>
      </div>
    </div>

    <!-- 转人工：生成结构化反馈单（演示环境不投递工单，如实标注） -->
    <el-dialog v-model="feedbackVisible" title="转人工 / 反馈" width="640px">
      <p class="muted" style="margin-top: 0">
        演示环境不投递工单。这一步会生成一张包含「项目 / 会话 id / 问题 / 回答 / 引用」的反馈单，
        复制或下载后发给指导老师或助教即可定位问题。
      </p>
      <el-input v-model="feedbackText" type="textarea" :rows="14" resize="none" />
      <template #footer>
        <el-button @click="feedbackVisible = false">关闭</el-button>
        <el-button @click="downloadFeedback">下载 .md</el-button>
        <el-button type="primary" @click="copyFeedback">复制反馈单</el-button>
      </template>
    </el-dialog>

    <div ref="scroller" class="qa-body">
      <div class="qa-inner">
        <div v-if="!messages.length" class="qa-empty">
          <div class="qa-empty-mark">KB</div>
          <h3>问点什么，答案会带原文出处</h3>
          <p class="muted">
            知识库里的材料已经按项目与密级整理好。下面这些问题可以直接试：
          </p>
          <div class="chips">
            <button v-for="item in suggestions" :key="item" class="chip" @click="pick(item)">
              {{ item }}
            </button>
          </div>
        </div>

        <div v-for="msg in messages" :key="msg.id" class="msg" :class="msg.role">
          <div class="msg-role">
            <span class="avatar-mini" :class="msg.role">{{ msg.role === 'user' ? '我' : 'KB' }}</span>
            <span class="muted">{{ msg.role === 'user' ? auth.displayName : '知识库助手' }}</span>
          </div>

          <div class="bubble" :class="msg.role">
            <template v-if="msg.content">{{ msg.content }}</template>
            <span v-else class="typing"><i /><i /><i /></span>
          </div>

          <div v-if="msg.citations.length && !msg.streaming" class="cites">
            <div class="cites-title">
              引用 {{ msg.citations.length }} 份材料
              <span class="muted">· 点击跳转到原文位置</span>
            </div>
            <button v-for="(c, i) in msg.citations" :key="c.materialId + i" class="cite" @click="openMaterial(c)">
              <div class="cite-head">
                <span class="cite-doc">{{ c.docName }}</span>
                <span class="cite-page">{{ c.pageNo ? `第 ${c.pageNo} 页` : '定位到文档' }}</span>
                <span class="cite-level" :class="c.classification">
                  {{ c.classification === 'restricted' ? '受限' : c.classification === 'public' ? '公开' : '项目内' }}
                </span>
              </div>
              <div class="cite-snippet">{{ c.snippet }}</div>
            </button>
          </div>
        </div>
      </div>
    </div>

    <div class="qa-composer">
      <div class="composer-inner">
        <el-input
          v-model="draft"
          type="textarea"
          :rows="2"
          resize="none"
          placeholder="问点什么…（Enter 发送，Shift + Enter 换行）"
          @keydown.enter.exact.prevent="send"
        />
        <el-button type="primary" :loading="sending" class="send-btn" @click="send">发送</el-button>
      </div>
      <div class="composer-tip muted">
        <template v-if="USE_MOCK">
          MOCK 演示：回答与引用来自内置样例；真实环境走 RagFlow 检索 + 二次校验
        </template>
        <template v-else>
          真实后端：检索范围 = 项目授权 ∩ 文档密级 ∩ 角色；流式返回，引用可点开定位
        </template>
        <span v-if="messages.length"> · {{ dayjs().format('HH:mm') }}</span>
      </div>
    </div>

    <!-- 引用定位：能拿到 positions 就画高亮框，拿不到就退化成"定位到文档" -->
    <el-drawer v-model="citeDrawer" size="520px" :title="activeCitation?.docName ?? '原文定位'">
      <template v-if="activeCitation">
        <div class="cite-meta">
          <span class="cite-page">
            {{ activeCitation.pageNo ? `第 ${activeCitation.pageNo} 页` : '未提供页码' }}
          </span>
          <span class="cite-level" :class="activeCitation.classification">
            {{
              activeCitation.classification === 'restricted'
                ? '受限'
                : activeCitation.classification === 'public'
                  ? '公开'
                  : '项目内'
            }}
          </span>
          <span v-if="activeCitation.chunkNo !== undefined" class="muted">
            chunk #{{ activeCitation.chunkNo }}
          </span>
        </div>

        <div class="cite-quote">{{ activeCitation.snippet }}</div>

        <div class="locate-title">
          原文位置
          <span class="muted" v-if="activeBoxes.length">
            （{{ activeBoxes.length }} 个高亮框，按 positions 换算）
          </span>
          <span class="muted" v-else>（该引用没有坐标信息）</span>
        </div>

        <div v-if="activeBoxes.length" class="page-preview">
          <div v-for="(box, i) in activeBoxes" :key="i" class="hl-box" :style="box" />
          <div class="page-hint">A4 示意 · 595 × 842 pt</div>
        </div>
        <div v-else class="hint-block">
          后端目前只给了字符偏移（offset_start / offset_end），没有页码与包围盒，
          所以只能定位到「{{ activeCitation.docName }}」这份文档，无法精确到页内位置。
          <br />
          这条已在 <code>docs/契约对照表-甲vs乙.md</code> 第 9 问里提给乙。
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.qa-wrap {
  display: flex;
  flex-direction: column;
  /* 顶栏 62px + 内容区自适应：不减掉它，输入框会被挤到屏幕外 */
  height: calc(100vh - 62px);
  background: var(--kb-bg);
}

.qa-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 26px;
  border-bottom: 1px solid var(--kb-border);
}

.qa-head h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 650;
}

.qa-head .sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--kb-muted);
}

.qa-head-actions {
  display: flex;
  gap: 10px;
  align-items: center;
}

.qa-body {
  flex: 1;
  overflow-y: auto;
  padding: 22px 26px 8px;
}

.qa-inner {
  max-width: 860px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 22px;
}

/* 空态 */
.qa-empty {
  padding: 42px 8px 20px;
  text-align: center;
}

.qa-empty-mark {
  width: 52px;
  height: 52px;
  margin: 0 auto 16px;
  border-radius: 14px;
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 15px;
  color: #fff;
  background: linear-gradient(135deg, #c26a3f, #a8542f);
  box-shadow: 0 10px 24px rgba(194, 106, 63, 0.28);
}

.qa-empty h3 {
  margin: 0 0 8px;
  font-size: 17px;
  font-weight: 600;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: center;
  margin-top: 20px;
}

.chip {
  padding: 9px 14px;
  border-radius: 999px;
  border: 1px solid var(--kb-border);
  background: var(--kb-surface-2);
  color: var(--kb-text-2);
  font-size: 12.5px;
  cursor: pointer;
  transition: all 0.16s ease;
}

.chip:hover {
  border-color: var(--kb-primary);
  color: var(--kb-text);
  background: var(--kb-surface-3);
}

/* 消息 */
.msg {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.msg.user {
  align-items: flex-end;
}

.msg-role {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.avatar-mini {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 10px;
  font-weight: 600;
  color: #fff;
  background: linear-gradient(135deg, #c26a3f, #a8542f);
}

.avatar-mini.user {
  background: var(--kb-surface-3);
  color: var(--kb-text-2);
}

/* 引用卡片 */
.cites {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 2px;
}

.cites-title {
  font-size: 12px;
  color: var(--kb-text-2);
}

.cite {
  text-align: left;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--kb-border);
  background: var(--kb-surface);
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease;
}

.cite:hover {
  border-color: var(--kb-primary);
  background: var(--kb-surface-2);
}

.cite-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 5px;
}

.cite-doc {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--kb-text);
}

.cite-page {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--kb-primary-soft);
  color: var(--kb-primary-strong);
}

.cite-level {
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 5px;
  border: 1px solid var(--kb-border);
  color: var(--kb-muted);
}

.cite-level.restricted {
  color: var(--kb-warn);
  border-color: rgba(232, 176, 75, 0.35);
}

.cite-level.public {
  color: var(--kb-accent);
  border-color: rgba(143, 180, 122, 0.35);
}

.cite-snippet {
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--kb-muted);
}

/* 输入区 */
.qa-composer {
  border-top: 1px solid var(--kb-border);
  padding: 14px 26px 18px;
  background: var(--kb-surface);
}

.composer-inner {
  max-width: 860px;
  margin: 0 auto;
  display: flex;
  gap: 10px;
  align-items: flex-end;
}

.composer-inner :deep(.el-textarea__inner) {
  padding: 12px 14px;
  line-height: 1.6;
}

.send-btn {
  height: 44px;
}

.composer-tip {
  max-width: 860px;
  margin: 8px auto 0;
  font-size: 11px;
}

/* 打字动画 */
.typing {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  height: 18px;
}

.typing i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--kb-muted);
  animation: blink 1.1s infinite ease-in-out;
}

.typing i:nth-child(2) {
  animation-delay: 0.15s;
}

.typing i:nth-child(3) {
  animation-delay: 0.3s;
}

@keyframes blink {
  0%,
  80%,
  100% {
    opacity: 0.25;
    transform: translateY(0);
  }
  40% {
    opacity: 1;
    transform: translateY(-2px);
  }
}

/* ---------------------------------------------------------------- 引用定位抽屉 */
.cite-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.cite-quote {
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--kb-surface-2);
  border: 1px solid var(--kb-border);
  font-size: 13px;
  line-height: 1.8;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--kb-text);
}

.locate-title {
  margin: 18px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--kb-text);
}

/* 页面示意图：A4 比例，内部按百分比画高亮框 */
.page-preview {
  position: relative;
  width: 100%;
  aspect-ratio: 595 / 842;
  max-height: 460px;
  border-radius: 8px;
  background: #fffdf9;
  border: 1px solid var(--kb-border);
  box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.02);
  overflow: hidden;
}

.hl-box {
  position: absolute;
  border: 1.5px solid var(--kb-primary);
  background: rgba(194, 106, 63, 0.14);
  border-radius: 3px;
}

.page-hint {
  position: absolute;
  right: 8px;
  bottom: 6px;
  font-size: 10.5px;
  color: var(--kb-muted);
}
</style>
