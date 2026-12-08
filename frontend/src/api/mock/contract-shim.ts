/**
 * mock 的契约垫片：让 mock 后端"听得懂"契约 v1.0.0 的请求，并对齐契约的响应形状。
 *
 * 为什么需要它：
 *   api 层已经按契约（新路径 / snake_case / 数字 id / items+page_size）发请求，
 *   而 mock 内核（handlers.ts）仍是旧路径与内部结构，验收脚本也按旧结构断言。
 *   与其重写 600 行 mock + 三套验收脚本，不如在 axios adapter 里做一次请求/响应翻译。
 *
 * ⚠️ 关键约束：**只有被真正改写过的请求，才翻译它的响应**。
 *    旧路径（契约缺口，如 /teachers、/materials 全局列表）必须原样返回内部结构，
 *    否则页面按 `list` 读、垫片却给 `items`，表格就空了。
 */
import { toContractId } from '@/types/common'

type PlainObject = Record<string, unknown>

interface LegacyRequest {
  method?: string
  url?: string
  params?: PlainObject
  data?: unknown
  headers?: unknown
  __shim?: boolean
  [key: string]: unknown
}

interface MockResult {
  status: number
  body: { code: number; message: string; data: unknown }
}

const ID = String.raw`(\d+)`

/** 契约的分页入参 → mock 的入参 */
function toLegacyPage(params: PlainObject = {}): PlainObject {
  const next: PlainObject = { ...params }
  if ('page_size' in next) {
    next.size = next.page_size
    delete next.page_size
  }
  return next
}

/** 内部 id（'p1' / 'mat6'）→ 契约数字 id */
function num(value: unknown): number {
  return toContractId(String(value ?? ''))
}

/** 标记"这个请求被改写过了"，响应才需要翻译成契约形状 */
function done<T extends LegacyRequest>(config: T): T {
  return { ...config, __shim: true }
}

/**
 * 契约请求 → mock 能理解的旧请求。
 * 认不出的路径原样返回（旧路径继续走 mock 的老实现，响应也不翻译）。
 */
export function toLegacyRequest<T extends LegacyRequest>(config: T): T {
  const method = String(config.method ?? 'get').toLowerCase()
  const rawUrl = String(config.url ?? '')
  const [path, search] = rawUrl.split('?')
  const params: PlainObject = { ...(config.params ?? {}) }
  if (search) {
    new URLSearchParams(search).forEach((value, key) => {
      params[key] = value
    })
  }

  // ------------------------------------------------ 项目
  if (path === '/projects' && method === 'get') {
    return done({ ...config, url: '/projects', params: toLegacyPage(params) })
  }
  if (path === '/projects' && method === 'post') {
    const body = (config.data ?? {}) as PlainObject
    return done({
      ...config,
      url: '/projects',
      params: {},
      data: {
        name: body.name,
        background: body.description ?? '',
        goal: body.goals ?? '',
        milestones: [],
        mentorId: body.mentor_id,
      },
    })
  }

  let m = new RegExp(`^/projects/${ID}$`).exec(path)
  if (m && method === 'get') return done({ ...config, url: `/projects/p${m[1]}`, params: {} })

  m = new RegExp(`^/projects/${ID}/approval$`).exec(path)
  if (m && method === 'post') {
    const body = (config.data ?? {}) as PlainObject
    return done({
      ...config,
      url: `/projects/p${m[1]}/approve`,
      params: {},
      data: { decision: body.decision, comment: body.comment },
    })
  }

  m = new RegExp(`^/projects/${ID}/materials$`).exec(path)
  if (m && method === 'get') {
    return done({
      ...config,
      url: '/materials',
      params: { ...toLegacyPage(params), projectId: `p${m[1]}` },
    })
  }
  if (m && method === 'post') {
    const form = config.data as FormData | undefined
    if (typeof FormData !== 'undefined' && form instanceof FormData && !form.has('projectId')) {
      form.set('projectId', `p${m[1]}`)
    }
    return done({ ...config, url: '/materials', params: {} })
  }

  // ------------------------------------------------ 材料
  m = new RegExp(`^/materials/${ID}$`).exec(path)
  if (m && method === 'get') return done({ ...config, url: `/materials/mat${m[1]}`, params: {} })

  m = new RegExp(`^/materials/${ID}/parse-status$`).exec(path)
  if (m) return done({ ...config, url: `/materials/mat${m[1]}/parse-status`, params: {} })

  m = new RegExp(`^/materials/${ID}/reparse$`).exec(path)
  if (m && method === 'post') return done({ ...config, url: `/materials/mat${m[1]}/parse`, params: {} })

  m = new RegExp(`^/materials/${ID}/versions$`).exec(path)
  if (m) return done({ ...config, url: `/materials/mat${m[1]}/versions`, params: {} })

  m = new RegExp(`^/materials/${ID}/download$`).exec(path)
  if (m) return done({ ...config, url: `/materials/mat${m[1]}/download`, params: {} })

  // 没认出：旧路径（/teachers、/materials、/projects/p1/tasks、/qa/* …）原样放行
  return { ...config, url: path, params }
}

// ---------------------------------------------------------------- 响应：内部 → 契约

function projectToContract(p: PlainObject) {
  return {
    id: num(p.id),
    name: p.name,
    stage: p.stage === 'materials' ? 'material' : p.stage,
    status: p.status === 'approved' ? 'active' : p.status,
    owner: { id: num(p.ownerId), name: p.ownerName ?? '' },
    my_role_in_project: null,
    created_at: p.createdAt ?? '',
    description: p.background ?? '',
    goals: p.goal ?? '',
    approved_at: (p.approval as PlainObject | undefined)?.reviewedAt ?? null,
    member_count: Array.isArray(p.memberIds) ? p.memberIds.length : 0,
    material_count: 0,
    public_scope: 'project',
  }
}

function materialToContract(m: PlainObject) {
  return {
    id: num(m.id),
    project_id: num(m.projectId),
    type: m.type,
    classification: m.classification,
    title: m.title,
    filename: m.fileName,
    size: m.sizeBytes,
    uploader: { id: num(m.uploaderId), name: m.uploaderName ?? '' },
    current_version: m.currentVersion ?? 1,
    parse_status: m.parseStatus,
    created_at: m.createdAt ?? '',
  }
}

function versionToContract(v: PlainObject) {
  return {
    version_no: v.versionNo,
    filename: v.fileName,
    size: v.sizeBytes,
    uploader: { id: num(v.uploaderId ?? ''), name: v.uploaderName ?? '' },
    is_current: Boolean(v.isCurrent),
    created_at: v.createdAt ?? '',
  }
}

function pageToContract(data: PlainObject, mapItem: (item: PlainObject) => unknown) {
  const list = Array.isArray(data.list) ? (data.list as PlainObject[]) : []
  return {
    items: list.map(mapItem),
    total: data.total ?? list.length,
    page: data.page ?? 1,
    page_size: data.size ?? 10,
  }
}

/** mock 响应 → 契约形状。**只有 `__shim` 标记的请求才翻译** */
export function transformResponse(legacy: LegacyRequest, result: MockResult): MockResult {
  if (!legacy.__shim) return result

  const url = String(legacy.url ?? '')
  const method = String(legacy.method ?? 'get').toLowerCase()
  const data = result.body.data as PlainObject | PlainObject[] | null

  // 错误原样返回：内部码 1001/1005/1007 会被 http.ts 透传（它只翻译 5 位码）
  if (!data || typeof data !== 'object') return result

  const wrap = (next: unknown): MockResult => ({ ...result, body: { ...result.body, data: next } })

  if (url === '/projects' && method === 'get') {
    return wrap(pageToContract(data as PlainObject, projectToContract))
  }
  if (url === '/materials' && method === 'get') {
    return wrap(pageToContract(data as PlainObject, materialToContract))
  }
  if (new RegExp(`^/projects/p\\d+$`).test(url) && method === 'get') {
    return wrap(projectToContract(data as PlainObject))
  }
  if (new RegExp(`^/projects/p\\d+/(approve|submit)$`).test(url)) {
    return wrap(projectToContract(data as PlainObject))
  }
  if (url === '/projects' && method === 'post') {
    return wrap(projectToContract(data as PlainObject))
  }
  if (new RegExp(`^/materials/mat\\d+$`).test(url)) {
    const detail = data as PlainObject
    return wrap({
      ...materialToContract(detail),
      versions: Array.isArray(detail.versions)
        ? (detail.versions as PlainObject[]).map(versionToContract)
        : [],
    })
  }
  if (new RegExp(`^/materials/mat\\d+/parse-status$`).test(url)) {
    const status = data as PlainObject
    return wrap({
      material_id: num(status.materialId),
      parse_status: status.parseStatus,
      progress: status.progress,
      error_message: status.parseError ?? null,
      retry_count: 0,
      can_reparse: status.parseStatus === 'failed',
      updated_at: status.updatedAt,
    })
  }
  if (url === '/materials' && method === 'post') {
    return wrap(materialToContract(data as PlainObject))
  }
  if (new RegExp(`^/materials/mat\\d+/parse$`).test(url)) {
    return wrap(materialToContract(data as PlainObject))
  }
  if (new RegExp(`^/materials/mat\\d+/versions$`).test(url) && method === 'post') {
    return wrap(materialToContract(data as PlainObject))
  }
  return result
}

/**
 * 契约缺口清单：这些能力契约里没有，暂时仍走旧路径（只在 mock 下可用，响应不翻译）。
 * 等乙补齐或用替代方案后，逐个从这里删掉。
 */
export const LEGACY_ONLY_PATHS = [
  'GET /teachers（教师列表，学生立项选导师）',
  'PUT /projects/{id}（驳回后编辑）',
  'POST /projects/{id}/submit（草稿提交审批）',
  'GET /projects/pending（院长待审批列表，已用 status 过滤替代）',
  'GET /projects/{id}/tasks 等三个任务接口（契约里任务挂在里程碑下）',
  'GET /materials（跨项目材料列表）',
  'POST /qa/ask（前端问答走本地 SSE 桩，未接契约 chat）',
] as const
