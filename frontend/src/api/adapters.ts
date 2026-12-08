/**
 * 契约 DTO → 内部模型的适配层（防腐层）。
 *
 * 目的：让页面与 mock 继续用内部类型（字符串 id、camelCase、枚举 approved/materials），
 * 只在边界上做一次翻译。好处：
 *   1. 后端字段从 `ownerId` 变成 `owner{id,name}`、`approved` 变成 `active`，页面一行不用改；
 *   2. 翻译逻辑集中在这一个文件，联调只查这里；
 *   3. 字段一变就在 types/contract.check.ts 编译报错。
 *
 * 注意：id 一律在这里转成字符串（后端是整数），页面与 mock 都按字符串走。
 */
import type { components } from '@/types/api.generated'
import type { User } from '@/types/auth'
import type { PageResult } from '@/types/common'
import { fromContractPage, toInternalId } from '@/types/common'
import type { Project, ProjectStage, ProjectStatus, Task, TaskStatus } from '@/types/project'
import type { Material, MaterialDetail } from '@/types/material'
import { fromContractMaterialType } from '@/types/material'

export type Api = components['schemas']

/** 契约分页（items + page_size）→ 内部（list + size） */
export function adaptPage<T, R>(
  page: { items?: T[]; total?: number; page?: number; page_size?: number } | null | undefined,
  map: (item: T) => R,
): PageResult<R> {
  return fromContractPage(page ?? {}, map)
}

/** 契约用户（id 为整数）→ 内部 User */
export function adaptUser(user: Api['User']): User {
  return {
    id: toInternalId(user.id),
    name: user.name,
    account: user.account,
    roles: user.roles as User['roles'],
  }
}

/** 契约 id 数组 → 内部字符串数组 */
export function adaptIds(ids: number[] | null | undefined): string[] {
  return (ids ?? []).map((id) => toInternalId(id))
}

/**
 * 契约项目状态 → 内部状态。
 * 契约（v1.3.0）：draft / pending / active / rejected / closing / archived
 * 内部：draft / pending / approved / rejected / archived
 * 差异：契约的 `active` 对应内部 `approved`；closing/archived 均归到内部 archived。
 */
export function adaptProjectStatus(status: Api['ProjectStatus']): ProjectStatus {
  switch (status) {
    case 'draft':
      return 'draft'
    case 'pending':
      return 'pending'
    case 'active':
      return 'approved'
    case 'rejected':
      return 'rejected'
    case 'closing':
    case 'archived':
      return 'archived'
    default:
      return 'draft'
  }
}

/** 内部状态 → 契约状态（发请求用） */
export function toContractStatus(status: ProjectStatus): Api['ProjectStatus'] {
  switch (status) {
    case 'approved':
      return 'active'
    case 'draft':
    case 'rejected':
    case 'archived':
      return status
    case 'pending':
    default:
      return 'pending'
  }
}

/** 契约阶段 material → 内部 materials；archived 归到 closing */
export function adaptProjectStage(stage: Api['ProjectStage']): ProjectStage {
  switch (stage) {
    case 'material':
      return 'materials'
    case 'analysis':
      return 'analysis'
    case 'closing':
    case 'archived':
      return 'closing'
    default:
      return 'initiation'
  }
}

/** 内部阶段 → 契约阶段 */
export function toContractStage(stage: ProjectStage): Api['ProjectStage'] {
  return stage === 'materials' ? 'material' : (stage as Api['ProjectStage'])
}

/**
 * 契约任务状态 → 内部三态。
 * 契约多一个 `overdue`（逾期），内部目前只有 todo/doing/done，先归到 todo，
 * 等任务清单改版时再加"逾期"展示。
 */
export function adaptTaskStatus(status: string): TaskStatus {
  if (status === 'doing' || status === 'in_progress') return 'doing'
  if (status === 'done' || status === 'completed') return 'done'
  return 'todo'
}

/** 契约项目摘要 → 内部 Project（列表用；详情字段由 getProject 补齐） */
export function adaptProjectBrief(brief: Api['ProjectBrief']): Project {
  return {
    id: toInternalId(brief.id),
    name: brief.name,
    // 契约没有项目编号（code）。用 #id 占位，避免列表该列空白；真正的编号待乙补字段
    code: `#${brief.id}`,
    background: '',
    goal: '',
    stage: adaptProjectStage(brief.stage),
    status: adaptProjectStatus(brief.status),
    ownerId: brief.owner ? toInternalId(brief.owner.id) : '',
    ownerName: brief.owner?.name ?? '',
    memberIds: [],
    memberNames: [],
    approval: { status: 'none' },
    milestones: [],
    history: [],
    createdAt: brief.created_at ?? '',
  } as Project
}

/**
 * 契约任务 → 内部 Task。
 * ⚠️ 契约的 Task **必挂在里程碑下**（milestone_id 必填），没有 project_id，
 * 所以 projectId 只能留空，由调用方从上下文补。
 */
export function adaptTask(task: Api['Task']): Task {
  // 契约的 Task 只有 milestone_id；项目级视图需要 project_id，调用方可以补进来
  const extra = task as Api['Task'] & { project_id?: number }
  return {
    id: toInternalId(task.id),
    projectId: extra.project_id === undefined ? '' : toInternalId(extra.project_id),
    milestoneId: toInternalId(task.milestone_id),
    title: task.title,
    ownerId: task.owner ? toInternalId(task.owner.id) : '',
    ownerName: task.owner?.name ?? '',
    dueDate: task.due_date ?? '',
    status: adaptTaskStatus(String(task.status ?? 'todo')),
  }
}

/**
 * 契约引用 → 内部引用。
 *
 * ⚠️ 差异预警：契约里是 `offset_start/offset_end`（字符偏移），
 * 而 RagFlow 实际返回的是 `positions: [[page,x0,x1,top,bottom], ...]`（页码 + 包围盒）。
 * 两者不是一回事——"点开定位"必须能给出页码与高亮框，字符偏移做不到。
 * 已在契约对照表里列为待与乙确认的问题；在确认前，pageNo/positions 先留空。
 */
export function adaptCitation(citation: Api['Citation']) {
  // 契约目前只有 offset；`page_no` / `positions` 是待乙补的可选字段。
  // 用可选读取的方式兼容：乙补上就自动生效，没补就留空（页面降级成"定位到文档"）。
  const extra = citation as Api['Citation'] & {
    page_no?: number | null
    positions?: number[][]
  }
  return {
    materialId: toInternalId(citation.material_id),
    docName: citation.material_title ?? '',
    chunkNo: citation.chunk_no,
    pageNo: extra.page_no ?? null,
    positions: Array.isArray(extra.positions) ? extra.positions : [],
    snippet: citation.snippet,
    verified: citation.verified,
    offsetStart: citation.offset_start ?? null,
    offsetEnd: citation.offset_end ?? null,
  }
}

/** 契约项目详情 → 内部 Project */
export function adaptProject(project: Api['Project']): Project {
  const detail = project as unknown as {
    description?: string
    goals?: string
    approved_at?: string | null
    created_at?: string
  }
  const brief = project as unknown as Api['ProjectBrief']
  const status =
    project.status === 'active'
      ? 'approved'
      : project.status === 'rejected'
        ? 'rejected'
        : project.status === 'pending'
          ? 'pending'
          : 'none'
  return {
    id: toInternalId(project.id),
    name: project.name,
    background: detail.description ?? '',
    goal: detail.goals ?? '',
    stage: adaptProjectStage(project.stage),
    status: adaptProjectStatus(project.status),
    ownerId: project.owner ? toInternalId(project.owner.id) : '',
    ownerName: project.owner?.name ?? '',
    memberIds: [],
    memberNames: [],
    mentorId: project.mentor_id ? toInternalId(project.mentor_id) : undefined,
    approval: { status, reviewedAt: detail.approved_at ?? undefined },
    milestones: [],
    history: [],
    createdAt: detail.created_at ?? brief.created_at ?? '',
  } as Project
}

/**
 * 契约材料 → 内部 Material。
 * 契约缺 projectName / storageKey / versionCount / updated_at，用安全默认值补上，
 * 页面显示兜底文案而不是崩掉。
 */
export function adaptMaterial(material: Api['Material']): Material {
  return {
    id: toInternalId(material.id),
    projectId: toInternalId(material.project_id),
    projectName: '',
    // 后端类型名是 minutes/deliverable，前端枚举是 meeting/result，这里做一次归一
    type: fromContractMaterialType(String(material.type)),
    classification: material.classification as Material['classification'],
    title: material.title,
    fileName: material.filename ?? '',
    sizeBytes: material.size ?? 0,
    storageKey: '',
    uploaderId: material.uploader ? toInternalId(material.uploader.id) : '',
    uploaderName: material.uploader?.name ?? '',
    currentVersion: material.current_version,
    versionCount: material.current_version,
    parseStatus: material.parse_status as Material['parseStatus'],
    createdAt: material.created_at,
    updatedAt: material.created_at,
  } as Material
}

/** 契约材料详情（带版本列表）→ 内部 MaterialDetail */
export function adaptMaterialDetail(
  detail: Api['Material'] & { versions?: Api['MaterialVersion'][] },
): MaterialDetail {
  return {
    ...adaptMaterial(detail),
    versions: (detail.versions ?? []).map((version) => ({
      // 契约的 MaterialVersion 没有 id，用「材料id-v版本号」合成一个稳定的内部 id
      id: `${toInternalId(detail.id)}-v${version.version_no}`,
      versionNo: version.version_no,
      fileName: version.filename ?? '',
      sizeBytes: version.size ?? 0,
      uploaderName: version.uploader?.name ?? '',
      isCurrent: version.is_current,
      createdAt: version.created_at,
    })),
  } as MaterialDetail
}
