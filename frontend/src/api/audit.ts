/**
 * 审计日志（契约 v1.0.0，FR-19，仅院长）
 *
 *   GET /audit-logs?page&page_size&actor_id&action&target_type&from&to
 *
 * 保留期 ≥ 180 天；每条形如：
 *   { action: "material.classification.update", target_type: "material",
 *     target_id: "1024", scope: "project:12", result: "success",
 *     actor: {id,name}, ip, request_id, created_at }
 */
import type { components } from '@/types/api.generated'
import type { PageResult } from '@/types/common'
import { toInternalId } from '@/types/common'
import { paths } from './endpoints'
import { request } from './http'

type Api = components['schemas']

export type AuditResult = Api['AuditLog']['result']

export interface AuditLog {
  id: string
  actorId: string
  actorName: string
  action: string
  targetType: string
  targetId: string
  scope: string
  result: AuditResult
  ip: string
  requestId: string
  createdAt: string
}

export interface AuditQuery {
  page?: number
  size?: number
  actorId?: string
  action?: string
  targetType?: string
  from?: string
  to?: string
}

export const AUDIT_RESULT_META: Record<AuditResult, { label: string; type: 'success' | 'warning' | 'danger' }> = {
  success: { label: '成功', type: 'success' },
  denied: { label: '被拒', type: 'warning' },
  failed: { label: '失败', type: 'danger' },
}

/** 常见动作的中文说明；认不出的原样显示（后端可能新增动作） */
export const AUDIT_ACTION_LABEL: Record<string, string> = {
  'auth.login': '登录',
  'auth.logout': '登出',
  'project.create': '创建项目',
  'project.update': '修改项目',
  'project.submit': '提交立项审批',
  'project.approval': '审批立项',
  'project.close.apply': '申请结项',
  'project.close.approval': '审批结项',
  'project.member.add': '添加成员',
  'project.member.update': '调整成员角色',
  'project.member.remove': '移除成员',
  'project.invite.create': '生成邀请码',
  'project.join.apply': '申请加入项目',
  'project.join.review': '审批加入申请',
  'material.upload': '上传材料',
  'material.version.add': '追加版本',
  'material.classification.update': '变更密级',
  'material.download': '下载材料',
  'analysis.create': '发起分析',
  'chat.ask': '提问',
  'chat.agent.verification_failed': '问答引用核验未通过',
  'audit.view': '查看审计',
}

export function actionLabel(action: string): string {
  return AUDIT_ACTION_LABEL[action] ?? action
}

function adaptLog(log: Api['AuditLog']): AuditLog {
  return {
    id: toInternalId(log.id),
    actorId: log.actor ? toInternalId(log.actor.id) : '',
    actorName: log.actor?.name ?? '（系统）',
    action: log.action,
    targetType: log.target_type ?? '',
    targetId: log.target_id ?? '',
    scope: log.scope ?? '',
    result: log.result,
    ip: log.ip ?? '',
    requestId: log.request_id ?? '',
    createdAt: log.created_at,
  }
}

export const auditApi = {
  async list(query: AuditQuery = {}): Promise<PageResult<AuditLog>> {
    const page = await request.get<{
      items: Api['AuditLog'][]
      total: number
      page: number
      page_size: number
    }>(paths.auditLogs(), {
      params: {
        page: query.page ?? 1,
        page_size: query.size ?? 20,
        actor_id: query.actorId ? toInternalId(query.actorId) : undefined,
        action: query.action || undefined,
        target_type: query.targetType || undefined,
        from: query.from || undefined,
        to: query.to || undefined,
      },
    })
    return {
      list: page.items.map(adaptLog),
      total: page.total,
      page: page.page,
      size: page.page_size,
    }
  },
}
