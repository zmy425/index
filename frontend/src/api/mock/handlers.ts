/**
 * mock 服务端：按 openapi.yaml 的路径与字段实现，乙的后端落地后行为应一致。
 *
 * 这里刻意实现了三条和 PRD 强相关的规则，用来提前暴露越权问题：
 *   1. 项目外材料 / 项目不可见 → 返回 1005（404 口径，不暴露存在性）
 *   2. 角色不可执行该动作   → 返回 1004（403 口径）
 *   3. 状态机不合法的流转   → 返回 1007（重复/冲突提交）
 */
import type { User } from '@/types/auth'
import { ErrorCode, ERROR_MESSAGE } from '@/types/common'
import type { ApprovalPayload, Project, ProjectPayload, Task } from '@/types/project'
import type { Classification, Material, MaterialDetail, MaterialType } from '@/types/material'
import {
  ALLOWED_EXTENSIONS,
  CLASSIFICATION_META,
  MATERIAL_TYPE_META,
  MAX_FILE_SIZE,
  defaultClassificationOf,
  isLooserThan,
} from '@/types/material'
import {
  materials,
  nextMaterialId,
  nextProjectCode,
  nextProjectId,
  projects,
  users,
  type MockUser,
} from './data'

/** 任务清单（FR-03）：mock 里按项目存一份 */
const tasks: Task[] = [
  { id: 't1', projectId: 'p1', milestoneId: 'm1', title: '访谈保卫处，确认三校门通行规则', ownerId: 'u2', ownerName: '李文博', dueDate: '2026-11-28', status: 'done' },
  { id: 't2', projectId: 'p1', milestoneId: 'm2', title: '预约流程原型评审', ownerId: 'u3', ownerName: '王雨菲', dueDate: '2026-12-05', status: 'doing' },
  { id: 't3', projectId: 'p1', milestoneId: 'm2', title: '二维码核验接口联调', ownerId: 'u2', ownerName: '李文博', dueDate: '2026-12-12', status: 'todo' },
  { id: 't4', projectId: 'p4', milestoneId: 'm5', title: '实验室设备清单梳理', ownerId: 'u2', ownerName: '李文博', dueDate: '2026-12-03', status: 'doing' },
  { id: 't5', projectId: 'p4', milestoneId: 'm5', title: '预约规则与冲突检测设计', ownerId: 'u2', ownerName: '李文博', dueDate: '2026-12-10', status: 'todo' },
]

let taskSeq = 100

/** 里程碑（契约 Milestone 形状） */
function milestoneToContract(
  milestone: { id?: string; title: string; dueDate: string; status?: string },
  projectId: string,
) {
  return {
    id: Number(String(milestone.id ?? '').replace(/\D/g, '')),
    project_id: Number(String(projectId).replace(/\D/g, '')),
    title: milestone.title,
    due_date: milestone.dueDate,
    status:
      milestone.status === 'doing'
        ? 'in_progress'
        : milestone.status === 'todo'
          ? 'planned'
          : milestone.status ?? 'planned',
  }
}

/** 任务（契约 Task 形状） */
function taskToContract(task: Task) {
  return {
    id: Number(String(task.id).replace(/\D/g, '')),
    milestone_id: Number(String(task.milestoneId).replace(/\D/g, '')),
    title: task.title,
    owner: {
      id: Number(String(task.ownerId).replace(/\D/g, '')) || 0,
      name: task.ownerName,
    },
    due_date: task.dueDate,
    status: task.status,
  }
}

/** 按契约里的数字/字符串里程碑 id 找到它属于哪个项目 */
function findMilestone(id: string) {
  const key = `m${String(id).replace(/\D/g, '')}`
  for (const project of projects) {
    const milestone = (project.milestones ?? []).find((item) => item.id === key)
    if (milestone) return { project, milestone }
  }
  return null
}

/** 分析任务（契约 AnalysisRun 形状，mock 里内存维护） */
interface MockAnalysisRun {
  id: number
  project_id: number
  type: 'progress' | 'quality' | 'collaboration'
  status: 'queued' | 'running' | 'done' | 'failed'
  requester: { id: number; name: string }
  result: Record<string, unknown> | null
  created_at: string
  finished_at: string | null
}

let analysisSeq = 0

/** 成员（契约 Member 形状）：按项目号惰性初始化，之后可增删改 */
interface MockMember {
  user_id: number
  name: string
  account: string
  role_in_project: 'leader' | 'teacher' | 'student'
  joined_at: string
}

const memberStore = new Map<number, MockMember[]>()

function membersOf(projectNum: number): MockMember[] {
  if (!memberStore.has(projectNum)) {
    const project = projects.find((p) => p.id === `p${projectNum}`)
    const seed: MockMember[] = []
    if (project) {
      seed.push({
        user_id: Number(String(project.ownerId).replace(/\D/g, '')) || 1,
        name: project.ownerName,
        account: users.find((u) => u.id === project.ownerId)?.account ?? '',
        role_in_project: 'leader',
        joined_at: project.createdAt ?? new Date().toISOString(),
      })
      for (const memberId of project.memberIds ?? []) {
        const user = users.find((u) => u.id === memberId)
        if (!user || seed.some((item) => item.user_id === Number(memberId.replace(/\D/g, '')))) continue
        seed.push({
          user_id: Number(memberId.replace(/\D/g, '')),
          name: user.name,
          account: user.account,
          role_in_project: user.roles.includes('teacher') ? 'teacher' : 'student',
          joined_at: '2026-11-21T09:30:00+08:00',
        })
      }
    }
    memberStore.set(projectNum, seed)
  }
  return memberStore.get(projectNum)!
}

/** 加入申请 */
interface MockJoinRequest {
  id: number
  project_id: number
  user: { id: number; name: string }
  status: 'pending' | 'approved' | 'rejected'
  role_in_project: 'leader' | 'teacher' | 'student' | null
  created_at: string
}

let joinSeq = 10
const joinRequests: MockJoinRequest[] = [
  { id: 1, project_id: 1, user: { id: 5, name: '陈晓' }, status: 'pending', role_in_project: 'student', created_at: '2026-11-29T16:20:00+08:00' },
  { id: 2, project_id: 1, user: { id: 4, name: '刘洋' }, status: 'approved', role_in_project: 'student', created_at: '2026-11-24T10:05:00+08:00' },
]

/** 邀请码 */
interface MockInvite {
  code: string
  project_id: number
  expires_at: string
  max_uses: number
  used_count: number
}

const invites = new Map<string, MockInvite>()
interface MockAuditLog {
  id: number
  actor: { id: number; name: string } | null
  action: string
  target_type?: string
  target_id?: string
  scope?: string
  result: 'success' | 'denied' | 'failed'
  ip?: string
  request_id?: string
  created_at: string
}

const auditLogs: MockAuditLog[] = [
  { id: 21, actor: { id: 1, name: '张建国' }, action: 'project.approval', target_type: 'project', target_id: '3', scope: 'project:3', result: 'success', ip: '10.20.3.11', request_id: 'req_a1', created_at: '2026-11-30T16:42:10+08:00' },
  { id: 20, actor: { id: 2, name: '李文博' }, action: 'material.classification.update', target_type: 'material', target_id: '6', scope: 'project:1', result: 'success', ip: '10.20.7.55', request_id: 'req_a2', created_at: '2026-11-30T15:08:22+08:00' },
  { id: 19, actor: { id: 3, name: '王雨菲' }, action: 'material.classification.update', target_type: 'material', target_id: '6', scope: 'project:1', result: 'denied', ip: '10.20.7.63', request_id: 'req_a3', created_at: '2026-11-30T15:06:40+08:00' },
  { id: 18, actor: { id: 3, name: '王雨菲' }, action: 'material.upload', target_type: 'material', target_id: '5', scope: 'project:1', result: 'success', ip: '10.20.7.63', request_id: 'req_a4', created_at: '2026-11-29T11:20:03+08:00' },
  { id: 17, actor: { id: 2, name: '李文博' }, action: 'analysis.create', target_type: 'analysis', target_id: '1', scope: 'project:1', result: 'success', ip: '10.20.7.55', request_id: 'req_a5', created_at: '2026-11-29T10:20:00+08:00' },
  { id: 16, actor: { id: 1, name: '张建国' }, action: 'project.member.add', target_type: 'project', target_id: '1', scope: 'project:1', result: 'success', ip: '10.20.3.11', request_id: 'req_a6', created_at: '2026-11-28T09:12:44+08:00' },
  { id: 15, actor: { id: 2, name: '李文博' }, action: 'auth.login', target_type: 'user', target_id: '2', result: 'success', ip: '10.20.7.55', request_id: 'req_a7', created_at: '2026-11-28T08:59:01+08:00' },
  { id: 14, actor: { id: 3, name: '王雨菲' }, action: 'chat.ask', target_type: 'chat', target_id: '12', scope: 'project:1', result: 'success', ip: '10.20.7.63', request_id: 'req_a8', created_at: '2026-11-27T14:33:19+08:00' },
  { id: 13, actor: { id: 5, name: '陈晓' }, action: 'material.download', target_type: 'material', target_id: '6', scope: 'project:1', result: 'denied', ip: '10.20.7.71', request_id: 'req_a9', created_at: '2026-11-27T10:02:31+08:00' },
  { id: 12, actor: { id: 2, name: '李文博' }, action: 'project.create', target_type: 'project', target_id: '1', scope: 'project:1', result: 'success', ip: '10.20.7.55', request_id: 'req_a10', created_at: '2026-11-20T09:00:00+08:00' },
]

const analysisRuns: MockAnalysisRun[] = [
  {
    id: 1,
    project_id: 1,
    type: 'progress',
    status: 'done',
    requester: { id: 2, name: '李文博' },
    result: {
      summary: '里程碑完成 2/3，整体进度约 67%，无阻塞项。',
      metrics: [
        { label: '里程碑完成率', value: '67%' },
        { label: '逾期任务', value: '0' },
        { label: '剩余天数', value: '28' },
      ],
      risks: ['第 3 个里程碑（试运行与验收）时间较紧，建议提前准备验收材料'],
    },
    created_at: '2026-11-29T10:20:00+08:00',
    finished_at: '2026-11-29T10:20:06+08:00',
  },
  {
    // p3（学院项目知识库平台）—— 项目列表的第一项，保证进页面就有数据可看
    id: 2,
    project_id: 3,
    type: 'quality',
    status: 'done',
    requester: { id: 3, name: '王雨菲' },
    result: {
      summary: '需求类材料 2 份、会议纪要 2 份，覆盖度良好；缺「验收标准」单独成文。',
      metrics: [
        { label: '材料总数', value: '5' },
        { label: '密级分布', value: '公开 0 / 项目内 3 / 受限 2' },
        { label: '解析成功率', value: '100%' },
      ],
      risks: ['验收标准散落在会议纪要里，建议单独出一份《验收标准》以便结题引用'],
    },
    created_at: '2026-11-30T15:05:00+08:00',
    finished_at: '2026-11-30T15:05:05+08:00',
  },
]

/** 造一份看起来像真的分析结果（三种类型各不同） */
function buildMockAnalysis(type: string, project: { milestones?: { status?: string }[] }) {
  const milestones = project.milestones ?? []
  const total = milestones.length || 3
  const done = milestones.filter((m) => m.status === 'done').length || 1
  if (type === 'progress') {
    return {
      summary: `里程碑完成 ${done}/${total}，整体进度约 ${Math.round((done / total) * 100)}%，无阻塞项。`,
      metrics: [
        { label: '里程碑完成率', value: `${Math.round((done / total) * 100)}%` },
        { label: '逾期任务', value: '0' },
        { label: '剩余天数', value: '28' },
      ],
      risks: ['第 3 个里程碑（试运行与验收）时间较紧，建议提前准备验收材料'],
    }
  }
  if (type === 'quality') {
    return {
      summary: '需求类材料 2 份、会议纪要 2 份，覆盖度良好；缺「验收标准」单独成文。',
      metrics: [
        { label: '材料总数', value: '5' },
        { label: '密级分布', value: '公开 0 / 项目内 3 / 受限 2' },
        { label: '解析成功率', value: '100%' },
      ],
      risks: ['验收标准散落在会议纪要里，建议单独出一份《验收标准》以便结题引用'],
    }
  }
  return {
    summary: '两名成员分工清晰：李文博负责需求与实现，王雨菲负责材料与周报。',
    metrics: [
      { label: '成员数', value: '2' },
      { label: '近 4 周会议', value: '3 次' },
      { label: '任务闭环率', value: '67%' },
    ],
    risks: ['周报只有王雨菲提交，建议两名成员都留存过程记录'],
  }
}

/** 问答会话与消息（契约 /qa/*）：mock 里只在内存存活，够走通界面即可 */
interface MockQaSession {
  id: string
  projectId: string
  title: string
  messageCount: number
  createdAt: string
}

interface MockQaMessage {
  id: string
  sessionId: string
  role: 'user' | 'assistant'
  content: string
  citations: unknown[]
  degraded: boolean
  createdAt: string
}

const qaSessions: MockQaSession[] = []
const qaMessages: MockQaMessage[] = []
let qaSeq = 0

export interface MockResult {
  status: number
  body: { code: number; message: string; data: unknown }
}

interface Ctx {
  method?: string
  url?: string
  params?: Record<string, unknown>
  data?: unknown
  headers?: Record<string, string>
}

const HTTP_OF: Record<number, number> = {
  [ErrorCode.OK]: 200,
  [ErrorCode.PARAM_INVALID]: 400,
  [ErrorCode.AUTH_FAILED]: 401,
  [ErrorCode.TOKEN_EXPIRED]: 401,
  [ErrorCode.FORBIDDEN]: 403,
  [ErrorCode.NOT_FOUND]: 404,
  [ErrorCode.PROCESSING]: 409,
  [ErrorCode.FILE_INVALID]: 400,
}

const ok = (data: unknown): MockResult => ({ status: 200, body: { code: ErrorCode.OK, message: 'ok', data } })

function fail(code: number, message?: string): MockResult {
  return {
    status: HTTP_OF[code] ?? 400,
    body: { code, message: message ?? ERROR_MESSAGE[code] ?? '请求失败', data: null },
  }
}

// ---------------------------------------------------------------- 基础工具
function header(ctx: Ctx, name: string): string {
  const h = ctx.headers ?? {}
  const key = Object.keys(h).find((k) => k.toLowerCase() === name.toLowerCase())
  return key ? String(h[key]) : ''
}

function tokenOf(ctx: Ctx): string {
  return header(ctx, 'authorization').replace(/^Bearer\s+/i, '').trim()
}

/**
 * token 自带用户 id（mock-u2-xxxx）：页面刷新后内存里的会话表会清空，
 * 靠它把登录态恢复回来，否则"刷新就掉线"——演示时最尴尬的一种故障。
 */
function currentUser(token: string): MockUser | null {
  if (!token) return null
  const matched = /^mock-(u\d+)-/.exec(token)
  if (matched) return users.find((u) => u.id === matched[1]) ?? null
  return null
}

const isTeacher = (u: MockUser): boolean => u.roles.includes('teacher')
const isPrincipal = (u: MockUser): boolean => u.roles.includes('principal')
const isStudentOnly = (u: MockUser): boolean => u.roles.includes('student') && !u.roles.includes('teacher')

/** 读取 multipart / JSON 表单（兼容测试脚本传普通对象的情形） */
function readForm(ctx: Ctx): Record<string, unknown> {
  const raw = ctx.data
  if (raw && typeof raw === 'object' && !(raw instanceof FormData)) return raw as Record<string, unknown>
  if (typeof raw === 'string' && raw.trim().startsWith('{')) {
    try {
      return JSON.parse(raw) as Record<string, unknown>
    } catch {
      return {}
    }
  }
  if (typeof FormData !== 'undefined' && raw instanceof FormData) {
    const out: Record<string, unknown> = {}
    raw.forEach((value, key) => {
      out[key] = value
    })
    return out
  }
  return {}
}

// ---------------------------------------------------------------- 可见性
/** 院长看得全；其他人只看自己参与的项目（PRD 2.1 项目隔离） */
function visibleTo(me: MockUser, project: Project): boolean {
  if (isPrincipal(me)) return true
  return project.memberIds.includes(me.id)
}

/** 材料可见性：院长全部；教师按项目；学生在项目内再看密级与作者（PRD 2.1 / 3.2） */
function canSeeMaterial(me: MockUser, material: Material): boolean {
  if (isPrincipal(me)) return true
  const project = projects.find((p) => p.id === material.projectId)
  if (!project) return false
  if (isTeacher(me)) return project.memberIds.includes(me.id)
  if (!project.memberIds.includes(me.id)) return false
  if (material.classification === 'restricted') return material.uploaderId === me.id
  return true
}

/**
 * 解析是异步任务（对接约定 3）。mock 用"最后更新时间距今超过 4 秒即视为解析完成"来模拟，
 * 让前端轮询能真的看到 parsing → searchable 的状态变化，而不是写死一个字段。
 */
const PARSE_DELAY_MS = 4000

function tickParse(material: Material): Material {
  if (
    material.parseStatus === 'parsing' &&
    Date.now() - new Date(material.updatedAt).getTime() > PARSE_DELAY_MS
  ) {
    material.parseStatus = 'searchable'
    material.ragflowDocId = material.ragflowDocId ?? `doc-${material.id}`
    material.updatedAt = new Date().toISOString()
  }
  return material
}

function pageOf<T>(list: T[], params: Record<string, unknown>) {
  const page = Math.max(1, Number(params.page ?? 1) || 1)
  const size = Math.max(1, Number(params.size ?? 10) || 10)
  return { list: list.slice((page - 1) * size, page * size), total: list.length, page, size }
}

// ---------------------------------------------------------------- 路由
interface Route {
  method: string
  pattern: RegExp
  handler: (ctx: Ctx, matched: RegExpExecArray) => MockResult
}

const routes: Route[] = [
  // ------------------------------------------------ 认证
  {
    method: 'post',
    pattern: /^\/auth\/login$/,
    handler: (ctx) => {
      const body = readForm(ctx)
      const account = String(body.account ?? '').trim()
      const password = String(body.password ?? '')
      const user = users.find((u) => u.account === account)
      if (!user || user.password !== password) return fail(ErrorCode.AUTH_FAILED, '账号或密码错误')
      const token = `mock-${user.id}-${Date.now()}`
      const { password: _pwd, ...safe } = user
      return ok({ token, user: safe as User })
    },
  },
  {
    method: 'get',
    pattern: /^\/auth\/me$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const { password: _pwd, ...safe } = me
      return ok(safe as User)
    },
  },
  {
    method: 'post',
    pattern: /^\/auth\/logout$/,
    handler: () => ok(true),
  },

  // ------------------------------------------------ 教师列表
  {
    method: 'get',
    pattern: /^\/teachers$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      return ok(
        users
          .filter((u) => u.roles.includes('teacher'))
          .map(({ password: _p, ...u }) => u as User),
      )
    },
  },

  // ------------------------------------------------ 项目
  {
    method: 'get',
    pattern: /^\/projects$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      let list = projects.filter((p) => visibleTo(me, p))

      const keyword = String(ctx.params?.keyword ?? '').trim()
      const status = String(ctx.params?.status ?? '')
      const stage = String(ctx.params?.stage ?? '')
      const mine = ['1', 'true'].includes(String(ctx.params?.mine ?? ''))
      if (keyword) list = list.filter((p) => p.name.includes(keyword) || (p.code ?? '').includes(keyword))
      if (status) list = list.filter((p) => p.status === status)
      if (stage) list = list.filter((p) => p.stage === stage)
      if (mine) list = list.filter((p) => p.ownerId === me.id)

      list = [...list].sort((a, b) => b.createdAt.localeCompare(a.createdAt))
      return ok(pageOf(list, ctx.params ?? {}))
    },
  },
  {
    method: 'get',
    pattern: /^\/projects\/pending$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      if (!isPrincipal(me)) return fail(ErrorCode.FORBIDDEN, '仅院长可查看待审批列表')
      return ok(projects.filter((p) => p.status === 'pending'))
    },
  },
  // ------------------------------------------------ 任务清单（FR-03）
  {
    method: 'get',
    pattern: /^\/projects\/([^/]+)\/tasks$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      return ok(tasks.filter((t) => t.projectId === matched[1]))
    },
  },
  {
    method: 'post',
    pattern: /^\/projects\/([^/]+)\/tasks$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const body = readForm(ctx)
      const title = String(body.title ?? '').trim()
      if (!title) return fail(ErrorCode.PARAM_INVALID, '任务标题必填')
      if (!body.dueDate) return fail(ErrorCode.PARAM_INVALID, '截止日期必填')
      const task: Task = {
        id: `t${++taskSeq}`,
        projectId: matched[1],
        milestoneId: body.milestoneId ? String(body.milestoneId) : undefined,
        title,
        ownerId: body.ownerId ? String(body.ownerId) : me.id,
        ownerName: body.ownerName ? String(body.ownerName) : me.name,
        dueDate: String(body.dueDate),
        status: 'todo',
      }
      tasks.push(task)
      return ok(task)
    },
  },
  {
    method: 'patch',
    pattern: /^\/projects\/([^/]+)\/tasks\/([^/]+)$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const task = tasks.find((t) => t.id === matched[2] && t.projectId === matched[1])
      if (!task) return fail(ErrorCode.NOT_FOUND, '任务不存在')
      const body = readForm(ctx)
      const status = String(body.status ?? '')
      if (['todo', 'doing', 'done'].includes(status)) task.status = status as Task['status']
      return ok(task)
    },
  },
  {
    method: 'post',
    pattern: /^\/projects$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const body = readForm(ctx) as Partial<ProjectPayload>
      if (!body.name?.trim()) return fail(ErrorCode.PARAM_INVALID, '项目名称必填')
      // ADR-003：学生发起必须指定指导教师；指导教师自动成为项目成员
      if (isStudentOnly(me) && !body.mentorId) {
        return fail(ErrorCode.PARAM_INVALID, '学生发起立项必须指定指导教师')
      }
      const mentor = body.mentorId ? users.find((u) => u.id === body.mentorId) : undefined
      const memberIds = mentor && mentor.id !== me.id ? [me.id, mentor.id] : [me.id]
      const memberNames = mentor && mentor.id !== me.id ? [me.name, mentor.name] : [me.name]
      const now = new Date().toISOString()
      const project: Project = {
        id: nextProjectId(),
        code: nextProjectCode(),
        name: body.name.trim(),
        background: body.background ?? '',
        goal: body.goal ?? '',
        stage: 'initiation',
        status: 'draft',
        ownerId: me.id,
        ownerName: me.name,
        memberIds,
        memberNames,
        mentorId: body.mentorId,
        approval: { status: 'none' },
        milestones: body.milestones ?? [],
        history: [{ at: now, action: '创建立项申请', actorName: me.name }],
        createdAt: now,
      }
      projects.unshift(project)
      return ok(project)
    },
  },
  {
    method: 'get',
    pattern: /^\/projects\/([^/]+)$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === matched[1])
      // 越权读一律 1005，不暴露存在性
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      return ok(project)
    },
  },
  {
    method: 'put',
    pattern: /^\/projects\/([^/]+)$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === matched[1])
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      if (project.ownerId !== me.id) return fail(ErrorCode.FORBIDDEN, '只有项目负责人可以编辑')
      if (project.status !== 'draft' && project.status !== 'rejected') {
        return fail(ErrorCode.DUPLICATE, '当前状态不允许编辑')
      }
      const body = readForm(ctx) as Partial<ProjectPayload>
      if (body.name) project.name = body.name
      if (body.background !== undefined) project.background = body.background
      if (body.goal !== undefined) project.goal = body.goal
      if (body.milestones) project.milestones = body.milestones
      if (body.mentorId !== undefined) project.mentorId = body.mentorId
      return ok(project)
    },
  },
  {
    method: 'post',
    pattern: /^\/projects\/([^/]+)\/submit$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === matched[1])
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      if (project.status !== 'draft' && project.status !== 'rejected') {
        return fail(ErrorCode.DUPLICATE, '当前状态不允许提交')
      }
      // ADR-003：学生发起的项目由指导教师提交，学生本人不能自己送审
      if (isStudentOnly(me) && project.ownerId === me.id) {
        return fail(ErrorCode.FORBIDDEN, '学生发起的项目需由指导教师提交审批')
      }
      if (project.ownerId !== me.id && !(project.mentorId && project.mentorId === me.id)) {
        return fail(ErrorCode.FORBIDDEN, '只有项目负责人可以提交审批')
      }
      project.status = 'pending'
      project.submittedAt = new Date().toISOString()
      project.approval = { status: 'pending' }
      project.history.push({
        at: new Date().toISOString(),
        action: '提交立项审批',
        actorName: me.name,
      })
      return ok(project)
    },
  },
  {
    method: 'post',
    pattern: /^\/projects\/([^/]+)\/approve$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      if (!isPrincipal(me)) return fail(ErrorCode.FORBIDDEN, '仅院长可审批立项')
      const project = projects.find((p) => p.id === matched[1])
      if (!project) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      if (project.status !== 'pending') return fail(ErrorCode.DUPLICATE, '只有待审批的项目可以处理')
      const body = readForm(ctx) as Partial<ApprovalPayload>
      const decision = body.decision
      if (decision !== 'approve' && decision !== 'reject') {
        return fail(ErrorCode.PARAM_INVALID, '审批结论必须是 approve 或 reject')
      }
      const comment = String(body.comment ?? '').trim()
      if (decision === 'reject' && !comment) return fail(ErrorCode.PARAM_INVALID, '驳回必须填写意见')
      const now = new Date().toISOString()
      project.status = decision === 'approve' ? 'approved' : 'rejected'
      project.approval = {
        status: decision === 'approve' ? 'approved' : 'rejected',
        comment,
        reviewerName: me.name,
        reviewedAt: now,
      }
      project.history.push({
        at: now,
        action: decision === 'approve' ? '审批通过' : '审批驳回',
        actorName: me.name,
        comment,
      })
      return ok(project)
    },
  },

  // ------------------------------------------------ 材料
  {
    method: 'get',
    pattern: /^\/materials$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      let list = materials.filter((m) => canSeeMaterial(me, m)).map((m) => tickParse(m))

      const keyword = String(ctx.params?.keyword ?? '').trim()
      const projectId = String(ctx.params?.projectId ?? '')
      const type = String(ctx.params?.type ?? '')
      const classification = String(ctx.params?.classification ?? '')
      const parseStatus = String(ctx.params?.parseStatus ?? '')
      if (keyword) list = list.filter((m) => m.title.includes(keyword) || m.fileName.includes(keyword))
      if (projectId) list = list.filter((m) => m.projectId === projectId)
      if (type) list = list.filter((m) => m.type === type)
      if (classification) list = list.filter((m) => m.classification === classification)
      if (parseStatus) list = list.filter((m) => m.parseStatus === parseStatus)

      list = [...list].sort((a, b) => b.createdAt.localeCompare(a.createdAt))
      return ok(pageOf(list, ctx.params ?? {}))
    },
  },
  {
    method: 'post',
    pattern: /^\/materials$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const form = readForm(ctx)
      const file = form.file as File | undefined
      const fileName = file?.name ?? String(form.fileName ?? '')
      const size = Number(file?.size ?? form.sizeBytes ?? 0)
      if (!fileName) return fail(ErrorCode.FILE_INVALID, '请选择文件')
      if (size <= 0) return fail(ErrorCode.FILE_INVALID, '空文件不能入库')
      const ext = (fileName.split('.').pop() ?? '').toLowerCase()
      if (!ALLOWED_EXTENSIONS.includes(ext)) {
        return fail(ErrorCode.FILE_INVALID, `不支持的文件类型：${ext || '未知'}`)
      }
      if (size > MAX_FILE_SIZE) return fail(ErrorCode.FILE_INVALID, '文件超过大小上限')

      const projectId = String(form.projectId ?? '')
      const project = projects.find((p) => p.id === projectId)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')

      const type = String(form.type ?? '') as MaterialType
      if (!type || !MATERIAL_TYPE_META[type]) return fail(ErrorCode.PARAM_INVALID, '请选择材料类型')
      const classification = String(form.classification ?? '') as Classification
      if (!classification || !CLASSIFICATION_META[classification]) {
        return fail(ErrorCode.PARAM_INVALID, '未定级材料不得入库：请选择密级')
      }
      const defaultLevel = defaultClassificationOf(type)
      const reason = String(form.reason ?? '').trim()
      if (isLooserThan(classification, defaultLevel)) {
        if (!isTeacher(me)) return fail(ErrorCode.FORBIDDEN, '只有教师可以放宽材料密级')
        if (!reason) return fail(ErrorCode.PARAM_INVALID, '放宽密级必须填写理由（将记入留痕）')
      }

      const now = new Date().toISOString()
      const newId = nextMaterialId()
      const material: Material = {
        id: newId,
        projectId,
        projectName: project.name,
        type,
        classification,
        classificationReason: reason || undefined,
        title: String(form.title ?? fileName),
        fileName,
        mime: file?.type ?? String(form.mime ?? ''),
        sizeBytes: size,
        storageKey: `projects/${projectId}/${newId}/v1/${fileName}`,
        uploaderId: me.id,
        uploaderName: me.name,
        currentVersion: 1,
        versionCount: 1,
        parseStatus: 'parsing',
        createdAt: now,
        updatedAt: now,
      } as Material
      materials.unshift(material as unknown as MaterialDetail)
      return ok(material)
    },
  },
  // 解析失败重试（W3）：把 failed 打回 parsing，前端轮询会接着推到 searchable
  {
    method: 'post',
    pattern: /^\/materials\/([^/]+)\/parse$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const material = materials.find((m) => m.id === matched[1])
      if (!material || !canSeeMaterial(me, material)) {
        return fail(ErrorCode.NOT_FOUND, '材料不存在或无权访问')
      }
      if (material.parseStatus === 'searchable') {
        return fail(ErrorCode.PARAM_INVALID, '该材料已解析完成，无需重试')
      }
      material.parseStatus = 'parsing'
      material.updatedAt = new Date().toISOString()
      return ok(material)
    },
  },
  {
    method: 'post',
    pattern: /^\/materials\/([^/]+)\/versions$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const material = materials.find((m) => m.id === matched[1])
      if (!material || !canSeeMaterial(me, material)) {
        return fail(ErrorCode.NOT_FOUND, '材料不存在或无权访问')
      }
      if (!isTeacher(me) && material.uploaderId !== me.id) {
        return fail(ErrorCode.FORBIDDEN, '只有提交人或教师可以追加版本')
      }
      const form = readForm(ctx)
      const file = form.file as File | undefined
      const fileName = file?.name ?? String(form.fileName ?? material.fileName)
      const size = Number(file?.size ?? form.sizeBytes ?? 0)
      if (size <= 0) return fail(ErrorCode.FILE_INVALID, '空文件不能入库')
      const ext = (fileName.split('.').pop() ?? '').toLowerCase()
      if (!ALLOWED_EXTENSIONS.includes(ext)) {
        return fail(ErrorCode.FILE_INVALID, `不支持的文件类型：${ext || '未知'}`)
      }
      material.currentVersion += 1
      material.versionCount += 1
      material.fileName = fileName
      material.parseStatus = 'parsing'
      // 新版本要重新解析：清空旧的引擎文档 id 与错误信息
      material.ragflowDocId = undefined
      material.parseError = undefined
      material.updatedAt = new Date().toISOString()
      return ok(material)
    },
  },
  {
    method: 'get',
    pattern: /^\/materials\/([^/]+)$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const material = materials.find((m) => m.id === matched[1])
      if (!material || !canSeeMaterial(me, material)) {
        return fail(ErrorCode.NOT_FOUND, '材料不存在或无权访问')
      }
      const detail: MaterialDetail = {
        ...tickParse(material),
        versions: Array.from({ length: material.versionCount }).map((_, i) => {
          const no = material.versionCount - i
          return {
            id: `ver-${material.id}-${no}`,
            versionNo: no,
            isCurrent: no === material.currentVersion,
            fileName: material.fileName,
            sizeBytes: material.sizeBytes,
            uploaderName: material.uploaderName,
            createdAt: material.updatedAt,
          }
        }),
      } as MaterialDetail
      return ok(detail)
    },
  },

  // ------------------------------------------------ 解析状态（契约 /materials/{id}/parse-status）
  {
    method: 'get',
    pattern: /^\/materials\/([^/]+)\/parse-status$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const material = materials.find((m) => m.id === matched[1])
      if (!material || !canSeeMaterial(me, material)) {
        return fail(ErrorCode.NOT_FOUND, '材料不存在或无权访问')
      }
      tickParse(material)
      return ok({
        materialId: material.id,
        parseStatus: material.parseStatus,
        progress: material.parseStatus === 'searchable' ? 1 : 0.4,
        parseError: material.parseError,
        ragflowDocId: material.ragflowDocId ?? null,
        updatedAt: material.updatedAt,
      })
    },
  },

  // ------------------------------------------------ 里程碑与任务（契约 /projects/{id}/milestones、/milestones/{id}/tasks）
  {
    method: 'get',
    pattern: /^\/projects\/(\d+)\/milestones$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      return ok((project.milestones ?? []).map((m) => milestoneToContract(m, project.id)))
    },
  },
  {
    method: 'get',
    pattern: /^\/milestones\/([a-z]*\d+)\/tasks$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const found = findMilestone(matched[1])
      if (!found || !visibleTo(me, found.project)) return fail(ErrorCode.NOT_FOUND, '里程碑不存在或无权访问')
      const list = tasks.filter((task) => task.milestoneId === found.milestone.id)
      return ok(list.map(taskToContract))
    },
  },
  {
    method: 'post',
    pattern: /^\/milestones\/([a-z]*\d+)\/tasks$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const found = findMilestone(matched[1])
      if (!found || !visibleTo(me, found.project)) return fail(ErrorCode.NOT_FOUND, '里程碑不存在或无权访问')
      const body = readForm(ctx)
      const title = String(body.title ?? '').trim()
      if (!title) return fail(ErrorCode.PARAM_INVALID, '任务标题不能为空')
      const task: Task = {
        id: `t${++taskSeq}`,
        projectId: found.project.id,
        milestoneId: found.milestone.id,
        title,
        ownerId: body.owner_id !== undefined ? `u${body.owner_id}` : me.id,
        ownerName:
          body.owner_id !== undefined
            ? users.find((u) => u.id === `u${body.owner_id}`)?.name ?? me.name
            : me.name,
        dueDate: String(body.due_date ?? ''),
        status: 'todo',
      }
      tasks.push(task)
      return ok(taskToContract(task))
    },
  },
  {
    method: 'patch',
    pattern: /^\/tasks\/([a-z]*\d+)$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const task = tasks.find((item) => item.id === `t${String(matched[1]).replace(/\D/g, '')}`)
      if (!task) return fail(ErrorCode.NOT_FOUND, '任务不存在')
      const project = projects.find((p) => p.id === task.projectId)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '任务不存在或无权访问')
      const body = readForm(ctx)
      const status = String(body.status ?? '')
      if (status && !['todo', 'doing', 'done', 'overdue'].includes(status)) {
        return fail(ErrorCode.PARAM_INVALID, '状态必须是 todo / doing / done / overdue')
      }
      if (status) task.status = status as Task['status']
      if (body.title) task.title = String(body.title)
      return ok(taskToContract(task))
    },
  },
  // ------------------------------------------------ 智能分析（契约 /projects/{id}/analyses）
  {
    method: 'get',
    pattern: /^\/projects\/(\d+)\/analyses$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      const type = String(ctx.params?.type ?? '')
      const list = analysisRuns
        .filter((run) => run.project_id === Number(matched[1]))
        .filter((run) => !type || run.type === type)
        .sort((a, b) => b.created_at.localeCompare(a.created_at))
      return ok(list)
    },
  },
  {
    method: 'post',
    pattern: /^\/projects\/(\d+)\/analyses$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      const body = readForm(ctx)
      const type = String(body.type ?? '')
      if (!['progress', 'quality', 'collaboration'].includes(type)) {
        return fail(ErrorCode.PARAM_INVALID, '分析类型必须是 progress / quality / collaboration')
      }
      const run: MockAnalysisRun = {
        id: ++analysisSeq + 1000,
        project_id: Number(matched[1]),
        type: type as MockAnalysisRun['type'],
        status: 'queued',
        requester: { id: Number(me.id.replace(/\D/g, '')), name: me.name },
        result: null,
        created_at: new Date().toISOString(),
        finished_at: null,
      }
      analysisRuns.push(run)
      // 模拟异步：1.5s 进入 running，4s 出结果（用 globalThis，便于在 Node 验收脚本里跑）
      globalThis.setTimeout(() => {
        run.status = 'running'
      }, 1500)
      globalThis.setTimeout(() => {
        run.status = 'done'
        run.result = buildMockAnalysis(type, project)
        run.finished_at = new Date().toISOString()
      }, 4000)
      return ok(run)
    },
  },
  {
    method: 'get',
    pattern: /^\/analyses\/(\d+)$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const run = analysisRuns.find((item) => item.id === Number(matched[1]))
      if (!run) return fail(ErrorCode.NOT_FOUND, '分析记录不存在')
      const project = projects.find((p) => p.id === `p${run.project_id}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      return ok(run)
    },
  },
  // ------------------------------------------------ 成员 / 邀请 / 加入申请（契约 /projects/{id}/...）
  {
    method: 'get',
    pattern: /^\/projects\/(\d+)\/members$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      // 返回副本：否则调用方拿到的就是内部数组，后续增删会让"审批前"的快照跟着变
      return ok(membersOf(Number(matched[1])).map((item) => ({ ...item })))
    },
  },
  {
    method: 'patch',
    pattern: /^\/projects\/(\d+)\/members\/(\d+)$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      const isOwner = project.ownerId === me.id
      if (!isPrincipal(me) && !isOwner && !isTeacher(me)) {
        return fail(ErrorCode.FORBIDDEN, '仅负责人、指导教师或院长可调整成员角色')
      }
      const members = membersOf(Number(matched[1]))
      const member = members.find((item) => item.user_id === Number(matched[2]))
      if (!member) return fail(ErrorCode.NOT_FOUND, '成员不存在')
      const role = String(readForm(ctx).role_in_project ?? '')
      if (!['leader', 'teacher', 'student'].includes(role)) {
        return fail(ErrorCode.PARAM_INVALID, '角色必须是 leader / teacher / student')
      }
      // 负责人唯一：把别人设成 leader 时，原 leader 降为 member
      if (role === 'leader') {
        for (const item of members) if (item.role_in_project === 'leader') item.role_in_project = 'student'
      }
      member.role_in_project = role as MockMember['role_in_project']
      return ok(member)
    },
  },
  {
    method: 'delete',
    pattern: /^\/projects\/(\d+)\/members\/(\d+)$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      const isOwner = project.ownerId === me.id
      if (!isPrincipal(me) && !isOwner && !isTeacher(me)) {
        return fail(ErrorCode.FORBIDDEN, '仅负责人、指导教师或院长可移除成员')
      }
      const members = membersOf(Number(matched[1]))
      const index = members.findIndex((item) => item.user_id === Number(matched[2]))
      if (index < 0) return fail(ErrorCode.NOT_FOUND, '成员不存在')
      if (members[index].role_in_project === 'leader') {
        return fail(ErrorCode.DUPLICATE, '不能移除负责人，请先转移负责人')
      }
      members.splice(index, 1)
      return ok(null)
    },
  },
  {
    method: 'post',
    pattern: /^\/projects\/(\d+)\/invites$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      if (!isPrincipal(me) && project.ownerId !== me.id && !isTeacher(me)) {
        return fail(ErrorCode.FORBIDDEN, '仅负责人、指导教师或院长可生成邀请码')
      }
      const body = readForm(ctx)
      const maxUses = Number(body.max_uses ?? 5)
      const ttlHours = Number(body.ttl_hours ?? 72)
      const code = `KB-${Math.random().toString(36).slice(2, 8).toUpperCase()}`
      const invite: MockInvite = {
        code,
        project_id: Number(matched[1]),
        expires_at: new Date(Date.now() + ttlHours * 3600_000).toISOString(),
        max_uses: maxUses,
        used_count: 0,
      }
      invites.set(code, invite)
      return ok(invite)
    },
  },
  {
    method: 'get',
    pattern: /^\/projects\/(\d+)\/join-requests$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      const list = joinRequests
        .filter((item) => item.project_id === Number(matched[1]))
        .sort((a, b) => b.created_at.localeCompare(a.created_at))
        .map((item) => ({
          id: item.id,
          user: item.user,
          status: item.status,
          role_in_project: item.role_in_project,
          created_at: item.created_at,
        }))
      return ok(list)
    },
  },
  {
    method: 'post',
    pattern: /^\/projects\/(\d+)\/join-requests\/(\d+)\/review$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const project = projects.find((p) => p.id === `p${matched[1]}`)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      if (!isPrincipal(me) && project.ownerId !== me.id && !isTeacher(me)) {
        return fail(ErrorCode.FORBIDDEN, '仅负责人、指导教师或院长可审批加入申请')
      }
      const request = joinRequests.find(
        (item) => item.id === Number(matched[2]) && item.project_id === Number(matched[1]),
      )
      if (!request) return fail(ErrorCode.NOT_FOUND, '加入申请不存在')
      if (request.status !== 'pending') return fail(ErrorCode.DUPLICATE, '该申请已处理过')
      const body = readForm(ctx)
      const approve = Boolean(body.approve)
      const role = String(body.role_in_project ?? 'student')
      if (!['leader', 'teacher', 'student'].includes(role)) {
        return fail(ErrorCode.PARAM_INVALID, '角色必须是 leader / teacher / student')
      }
      request.status = approve ? 'approved' : 'rejected'
      request.role_in_project = approve ? (role as MockJoinRequest['role_in_project']) : null
      if (approve) {
        const members = membersOf(Number(matched[1]))
        if (!members.some((item) => item.user_id === request.user.id)) {
          members.push({
            user_id: request.user.id,
            name: request.user.name,
            account: '',
            role_in_project: role as MockMember['role_in_project'],
            joined_at: new Date().toISOString(),
          })
        }
      }
      return ok({
        id: request.id,
        user: request.user,
        status: request.status,
        role_in_project: request.role_in_project,
        created_at: request.created_at,
      })
    },
  },
  // ------------------------------------------------ 审计日志（契约 /audit-logs，仅院长）
  {
    method: 'get',
    pattern: /^\/audit-logs$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      if (!isPrincipal(me)) return fail(ErrorCode.FORBIDDEN, '仅院长可查看审计日志')

      const params = ctx.params ?? {}
      const page = Math.max(1, Number(params.page ?? 1))
      const size = Math.max(1, Number(params.page_size ?? params.size ?? 20))
      const actorId = params.actor_id === undefined ? '' : String(params.actor_id)
      const action = String(params.action ?? '')
      const targetType = String(params.target_type ?? '')
      const from = params.from ? String(params.from) : ''
      const to = params.to ? String(params.to) : ''

      const filtered = auditLogs
        .filter((log) => (actorId ? String(log.actor?.id ?? '') === actorId : true))
        .filter((log) => (action ? log.action === action : true))
        .filter((log) => (targetType ? log.target_type === targetType : true))
        .filter((log) => (from ? log.created_at >= from : true))
        .filter((log) => (to ? log.created_at <= to : true))
        .sort((a, b) => b.created_at.localeCompare(a.created_at))

      const start = (page - 1) * size
      return ok({
        items: filtered.slice(start, start + size),
        total: filtered.length,
        page,
        page_size: size,
      })
    },
  },
  // ------------------------------------------------ 问答（契约 /qa/*；真实实现是 SSE，mock 一次性返回）
  {
    method: 'post',
    pattern: /^\/qa\/sessions$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const body = readForm(ctx)
      const projectId = String(body.projectId ?? '')
      const project = projects.find((p) => p.id === projectId)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')
      const session = {
        id: `qs${++qaSeq}`,
        projectId,
        title: String(body.title ?? '新会话'),
        messageCount: 0,
        createdAt: new Date().toISOString(),
      }
      qaSessions.push(session)
      return ok(session)
    },
  },
  {
    method: 'get',
    pattern: /^\/qa\/sessions\/([^/]+)\/messages$/,
    handler: (ctx, matched) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const session = qaSessions.find((s) => s.id === matched[1])
      if (!session) return fail(ErrorCode.NOT_FOUND, '会话不存在')
      return ok(qaMessages.filter((m) => m.sessionId === session.id))
    },
  },
  {
    method: 'post',
    pattern: /^\/qa\/ask$/,
    handler: (ctx) => {
      const me = currentUser(tokenOf(ctx))
      if (!me) return fail(ErrorCode.TOKEN_EXPIRED)
      const body = readForm(ctx)
      const question = String(body.question ?? '').trim()
      if (!question) return fail(ErrorCode.PARAM_INVALID, '问题不能为空')
      const projectId = String(body.projectId ?? '')
      const project = projects.find((p) => p.id === projectId)
      if (!project || !visibleTo(me, project)) return fail(ErrorCode.NOT_FOUND, '项目不存在或无权访问')

      let session = body.sessionId ? qaSessions.find((s) => s.id === String(body.sessionId)) : undefined
      if (!session) {
        session = {
          id: `qs${++qaSeq}`,
          projectId,
          title: question.slice(0, 20),
          messageCount: 0,
          createdAt: new Date().toISOString(),
        }
        qaSessions.push(session)
      }

      // 引用池 = 本项目里当前用户可见的材料（学生看不到别人上传的受限材料）
      const pool = materials.filter((m) => m.projectId === projectId && canSeeMaterial(me, m))
      // mock 用关键词对齐问题与材料标题，模拟"检索命中"；一个都没命中时退回前 3 条
      const KEYWORDS = ['验收', '经费', '预算', '周报', '纪要', '需求', '规则', '事件', '里程碑']
      const hits = KEYWORDS.filter((k) => question.includes(k))
      const matched = hits.length
        ? pool.filter((m) => hits.some((k) => m.title.includes(k) || m.fileName.includes(k)))
        : []
      const picked = (matched.length ? matched : pool).slice(0, 3)
      const citations = picked.map((m, i) => ({
        materialId: m.id,
        chunkNo: i,
        docName: m.fileName,
        pageNo: 1 + i,
        positions: [[1 + i, 60, 520, 300, 320]],
        snippet: `${m.title} · ${m.fileName}`,
        classification: m.classification,
        verified: true,
      }))
      const answer = citations.length
        ? `根据 ${citations.length} 份材料，关于「${question}」的要点见下方引用。`
        : '现有材料中没有相关依据。'

      const now = new Date().toISOString()
      qaMessages.push({ id: `qm${++qaSeq}`, sessionId: session.id, role: 'user', content: question, citations: [], degraded: false, createdAt: now })
      const answerId = `qm${++qaSeq}`
      qaMessages.push({ id: answerId, sessionId: session.id, role: 'assistant', content: answer, citations, degraded: false, createdAt: now })
      session.messageCount += 2

      return ok({ messageId: answerId, sessionId: session.id, answer, citations, degraded: false })
    },
  },
]

export function handleMock(input: Ctx): MockResult {
  const method = (input.method ?? 'get').toLowerCase()
  const [pathPart, searchPart] = (input.url ?? '').split('?')
  const params: Record<string, unknown> = { ...(input.params ?? {}) }
  if (searchPart) {
    new URLSearchParams(searchPart).forEach((value, key) => {
      params[key] = value
    })
  }
  const ctx: Ctx = { ...input, method, url: pathPart, params }

  for (const route of routes) {
    if (route.method !== method) continue
    const matched = route.pattern.exec(pathPart)
    if (matched) return route.handler(ctx, matched)
  }
  return fail(ErrorCode.NOT_FOUND, `mock 未实现：${method.toUpperCase()} ${pathPart}`)
}
