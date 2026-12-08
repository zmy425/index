/** 项目状态机：draft → pending → approved / rejected → archived */
export type ProjectStatus = 'draft' | 'pending' | 'approved' | 'rejected' | 'archived'

/** 项目阶段（PRD 3.1 四阶段）：立项启动 → 材料汇总 → 分析督导 → 结项归档 */
export type ProjectStage = 'initiation' | 'materials' | 'analysis' | 'closing'

export type MilestoneStatus = 'todo' | 'doing' | 'done' | 'overdue'

export interface Milestone {
  id?: string
  title: string
  /** YYYY-MM-DD */
  dueDate: string
  status?: MilestoneStatus
}

export interface ApprovalInfo {
  status: 'none' | 'pending' | 'approved' | 'rejected'
  comment?: string
  reviewerName?: string
  reviewedAt?: string
}

export interface ProjectHistory {
  at: string
  action: string
  actorName: string
  comment?: string
}

export interface Project {
  id: string
  name: string
  /** 项目编号，如 XY-2026-001 */
  code?: string
  background: string
  goal: string
  stage: ProjectStage
  status: ProjectStatus
  ownerId: string
  ownerName: string
  /**
   * 指导教师（仅在"学生发起"的项目上必填）。
   * 学生不能自主提交审批，由 mentor 确认并提交 —— 见 docs/decisions.md ADR-003。
   */
  mentorId?: string
  mentorName?: string
  /** 项目成员 id 列表（含负责人），用于"按项目隔离"的可见性判断 */
  memberIds: string[]
  memberNames: string[]
  milestones: Milestone[]
  createdAt: string
  submittedAt?: string
  approval: ApprovalInfo
  history: ProjectHistory[]
}

export interface ProjectPayload {
  name: string
  background: string
  goal: string
  milestones: Milestone[]
  /** 学生发起时必填：指定指导教师 */
  mentorId?: string
}

export type TaskStatus = 'todo' | 'doing' | 'done'

/** 里程碑下可执行的任务（FR-03） */
export interface Task {
  id: string
  projectId: string
  /** 归属里程碑；留空表示直接挂在项目下 */
  milestoneId?: string
  title: string
  ownerId: string
  ownerName: string
  dueDate: string
  status: TaskStatus
}

export interface TaskPayload {
  title: string
  ownerId: string
  ownerName: string
  dueDate: string
  milestoneId?: string
}

export interface ProjectQuery {
  keyword?: string
  status?: ProjectStatus | ''
  stage?: ProjectStage | ''
  /** 只看我负责的（负责人 = 当前用户） */
  mine?: boolean
  page?: number
  size?: number
}

export interface ApprovalPayload {
  decision: 'approve' | 'reject'
  /** 驳回时必填 */
  comment?: string
}

export const PROJECT_STATUS_META: Record<
  ProjectStatus,
  { label: string; type: 'info' | 'primary' | 'success' | 'danger' | 'warning' }
> = {
  draft: { label: '草稿', type: 'info' },
  pending: { label: '待审批', type: 'warning' },
  approved: { label: '已立项', type: 'success' },
  rejected: { label: '已驳回', type: 'danger' },
  archived: { label: '已归档', type: 'info' },
}

export const PROJECT_STAGE_META: Record<ProjectStage, { label: string; week: string }> = {
  initiation: { label: '立项启动', week: 'W1' },
  materials: { label: '材料汇总', week: 'W2' },
  analysis: { label: '分析督导', week: 'W5' },
  closing: { label: '结项归档', week: 'W6' },
}
