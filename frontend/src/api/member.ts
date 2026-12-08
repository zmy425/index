/**
 * 成员与授权（契约 v1.0.0，FR-02）
 *
 *   GET    /projects/{id}/members                      成员列表
 *   PATCH  /projects/{id}/members/{user_id}            调整角色 { role_in_project }
 *   DELETE /projects/{id}/members/{user_id}            移除成员
 *   POST   /projects/{id}/invites                      生成邀请码
 *   GET    /projects/{id}/join-requests                加入申请列表
 *   POST   /projects/{id}/join-requests/{rid}/review   审批 { approve, role_in_project }
 *   GET    /admin/users                                选人用的用户列表（仅院长）
 *
 * 注意：契约**没有** POST /projects/{id}/members —— 加人只能走"邀请码 → 申请 → 审批"，
 * 这正是 FR-02 的设计。页面按这个流程做，不要自己造一个直加接口。
 */
import type { components } from '@/types/api.generated'
import type { PageResult } from '@/types/common'
import { ErrorCode, isApiError, toInternalId } from '@/types/common'
import { paths } from './endpoints'
import { request } from './http'

type Api = components['schemas']

export type ProjectRole = Api['ProjectRole']

export interface ProjectMember {
  userId: string
  name: string
  account: string
  role: ProjectRole
  joinedAt: string
}

export interface JoinRequest {
  id: string
  userId: string
  userName: string
  status: 'pending' | 'approved' | 'rejected'
  role: ProjectRole | null
  createdAt: string
}

export interface Invite {
  code: string
  expiresAt: string
  maxUses: number
  usedCount: number
}

export const PROJECT_ROLE_META: Record<ProjectRole, { label: string; hint: string }> = {
  leader: { label: '负责人', hint: '可提交审批、管理成员' },
  teacher: { label: '指导教师', hint: '可见全部材料，可提交审批' },
  student: { label: '成员', hint: '上传材料、参与问答' },
}

const JOIN_STATUS_META = {
  pending: { label: '待审', type: 'warning' as const },
  approved: { label: '已通过', type: 'success' as const },
  rejected: { label: '已驳回', type: 'info' as const },
}

export function joinStatusMeta(status: JoinRequest['status']) {
  return JOIN_STATUS_META[status]
}

function adaptMember(member: Api['Member']): ProjectMember {
  return {
    userId: toInternalId(member.user_id),
    name: member.name,
    account: member.account ?? '',
    role: member.role_in_project,
    joinedAt: member.joined_at,
  }
}

function adaptJoinRequest(item: Api['JoinRequest']): JoinRequest {
  return {
    id: toInternalId(item.id),
    userId: item.user?.id === undefined ? '' : toInternalId(item.user.id),
    userName: item.user?.name ?? '',
    status: item.status,
    role: item.role_in_project ?? null,
    createdAt: item.created_at,
  }
}

/**
 * 后端可能还没实现某个成员相关接口（契约里有、代码里没有）。
 * 这类"不支持"要能被页面识别出来单独降级，而不是让整个页面报错。
 * 返回 null = 该能力后端未实现；抛错 = 真的出问题了。
 */
async function optional<T>(run: () => Promise<T>): Promise<T | null> {
  try {
    return await run()
  } catch (error) {
    if (isApiError(error) && error.code === ErrorCode.NOT_FOUND) {
      return null
    }
    throw error
  }
}

export const memberApi = {
  /** 成员列表：后端已实现，失败就是真失败 */
  async list(projectId: string): Promise<ProjectMember[]> {
    const list = await request.get<Api['Member'][]>(paths.projectMembers(projectId), undefined, {
      silent: true,
    })
    return (list ?? []).map(adaptMember)
  },

  /** 改角色：后端未实现时返回 null（页面把下拉置灰） */
  async updateRole(
    projectId: string,
    userId: string,
    role: ProjectRole,
  ): Promise<ProjectMember | null> {
    const member = await optional(() =>
      request.patch<Api['Member']>(paths.projectMember(projectId, userId), { role_in_project: role }, undefined, {
        silent: true,
      }),
    )
    return member ? adaptMember(member) : null
  },

  /** 移除成员：后端未实现时返回 null */
  async remove(projectId: string, userId: string): Promise<boolean> {
    const result = await optional(() =>
      request.del<null>(paths.projectMember(projectId, userId), undefined, { silent: true }),
    )
    return result !== null
  },

  /** 生成邀请码：后端未实现时返回 null */
  async createInvite(projectId: string, ttlHours = 72, maxUses = 5): Promise<Invite | null> {
    const invite = await optional(() =>
      request.post<Api['Invite']>(
        paths.projectInvites(projectId),
        // 契约字段是 expires_in_hours（不是 ttl_hours），后端会忽略多余字段导致时长退回默认值
        { expires_in_hours: ttlHours, max_uses: maxUses },
        undefined,
        { silent: true },
      ),
    )
    if (!invite) return null
    return {
      code: invite.code,
      expiresAt: invite.expires_at,
      maxUses: invite.max_uses ?? maxUses,
      usedCount: invite.used_count ?? 0,
    }
  },

  /** 加入申请列表：后端未实现时返回 null（页面隐藏该 Tab） */
  async listJoinRequests(projectId: string): Promise<JoinRequest[] | null> {
    const list = await optional(() =>
      request.get<Api['JoinRequest'][]>(paths.projectJoinRequests(projectId), undefined, { silent: true }),
    )
    return list === null ? null : (list ?? []).map(adaptJoinRequest)
  },

  /** 受邀人凭邀请码申请加入：落后端是 pending 申请，须负责人审批后才成为成员 */
  async join(inviteCode: string): Promise<JoinRequest> {
    const item = await request.post<Api['JoinRequest']>(paths.projectJoin(), {
      invite_code: inviteCode.trim().toUpperCase(),
    })
    return adaptJoinRequest(item)
  },

  async reviewJoinRequest(
    projectId: string,
    requestId: string,
    approve: boolean,
    role: ProjectRole,
  ): Promise<JoinRequest> {
    const item = await request.post<Api['JoinRequest']>(
      paths.projectJoinRequestReview(projectId, requestId),
      { approve, role_in_project: role },
    )
    return adaptJoinRequest(item)
  },

  /** 仅院长可用；成员页用它给"邀请码"弹窗做用户提示 */
  async listUsers(query: { page?: number; size?: number; keyword?: string } = {}): Promise<
    PageResult<{ id: string; name: string; account: string; roles: string[] }>
  > {
    const page = await request.get<{
      items: Api['User'][]
      total: number
      page: number
      page_size: number
    }>(paths.adminUsers(), {
      params: { page: query.page ?? 1, page_size: query.size ?? 50, keyword: query.keyword || undefined },
    })
    return {
      list: (page.items ?? []).map((user) => ({
        id: toInternalId(user.id),
        name: user.name,
        account: user.account,
        roles: user.roles as string[],
      })),
      total: page.total,
      page: page.page,
      size: page.page_size,
    }
  },
}
