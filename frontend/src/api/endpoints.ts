/**
 * 后端契约（v1.0.0）的路径常量与构造器。
 *
 * 为什么集中在一个文件：
 *   契约里 37 个路径里有一半带参数（且 id 是整数），散落在各 api/*.ts 里改起来必然漏；
 *   集中之后，"路径变更"只需要改这一个文件，其余调用点只依赖函数名。
 *
 * 约定：函数参数统一接收"内部 id"（字符串，如 'p1'），内部用 toContractId 转成整数。
 */
import { toContractId } from '@/types/common'

type Id = string | number

const n = (id: Id): number => toContractId(id)

export const paths = {
  // 健康与认证
  health: () => '/health',
  login: () => '/auth/login',
  me: () => '/auth/me',
  logout: () => '/auth/logout',

  // 项目
  projects: () => '/projects',
  project: (id: Id) => `/projects/${n(id)}`,
  projectSubmit: (id: Id) => `/projects/${n(id)}/submit`,
  projectApproval: (id: Id) => `/projects/${n(id)}/approval`,
  projectCloseApply: (id: Id) => `/projects/${n(id)}/close-apply`,
  projectCloseApproval: (id: Id) => `/projects/${n(id)}/close-approval`,
  projectReadiness: (id: Id) => `/projects/${n(id)}/readiness`,

  // 用户目录
  teachers: () => '/teachers',

  // 成员与加入
  projectInvites: (id: Id) => `/projects/${n(id)}/invites`,
  projectJoin: () => '/projects/join',
  projectJoinRequests: (id: Id) => `/projects/${n(id)}/join-requests`,
  projectJoinRequestReview: (id: Id, requestId: Id) =>
    `/projects/${n(id)}/join-requests/${n(requestId)}/review`,
  projectMembers: (id: Id) => `/projects/${n(id)}/members`,
  projectMember: (id: Id, userId: Id) => `/projects/${n(id)}/members/${n(userId)}`,

  // 里程碑与任务
  projectMilestones: (id: Id) => `/projects/${n(id)}/milestones`,
  milestone: (id: Id) => `/milestones/${n(id)}`,
  milestoneTasks: (milestoneId: Id) => `/milestones/${n(milestoneId)}/tasks`,
  task: (id: Id) => `/tasks/${n(id)}`,

  // 材料
  projectMaterials: (id: Id) => `/projects/${n(id)}/materials`,
  material: (id: Id) => `/materials/${n(id)}`,
  materialClassification: (id: Id) => `/materials/${n(id)}/classification`,
  materialVersions: (id: Id) => `/materials/${n(id)}/versions`,
  materialDownload: (id: Id) => `/materials/${n(id)}/download`,
  materialParseStatus: (id: Id) => `/materials/${n(id)}/parse-status`,
  materialReparse: (id: Id) => `/materials/${n(id)}/reparse`,

  // 分析
  projectAnalyses: (id: Id) => `/projects/${n(id)}/analyses`,
  analysis: (id: Id) => `/analyses/${n(id)}`,

  // 问答
  projectChatSessions: (id: Id) => `/projects/${n(id)}/chat/sessions`,
  chatSessionMessages: (sessionId: Id) => `/chat/sessions/${n(sessionId)}/messages`,
  chatSessionArchive: (sessionId: Id) => `/chat/sessions/${n(sessionId)}/archive`,
  messageCitations: (messageId: Id) => `/messages/${n(messageId)}/citations`,

  // 审计与管理
  auditLogs: () => '/audit-logs',
  adminUsers: () => '/admin/users',
  adminUserRoles: (userId: Id) => `/admin/users/${n(userId)}/roles`,
  adminPermissions: () => '/admin/permissions',
} as const

/** 契约里没有、但前端目前依赖的能力（见 docs/契约对照表-甲vs乙.md 第 3 节） */
export const MISSING_IN_CONTRACT = {
  materialGlobalList: 'GET /materials（材料库跨项目视图）',
  projectLevelTasks: 'GET /projects/{id}/tasks（任务按项目聚合，契约里只能按里程碑取）',
} as const
