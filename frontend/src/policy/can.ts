import permissions from './permissions.json'
import type { RoleCode, User } from '@/types/auth'

export type Grant = 'none' | 'limited' | 'full'
export type ActionKey = keyof typeof permissions.actions

export interface MenuItem {
  key: string
  title: string
  path: string
  icon: string
  action: ActionKey
  /** 该模块的交付周次，用于占位页提示 */
  week?: string
}

const RANK: Record<Grant, number> = { none: 0, limited: 1, full: 2 }

const ACTION_TABLE = permissions.actions as unknown as Record<ActionKey, Record<RoleCode, Grant>>
const MENUS = permissions.menus as MenuItem[]
/** PRD 2.2：一人多角色时取更严的一方，不做叠加放宽 */
const STRATEGY = (permissions.multiRoleStrategy as 'strictest' | 'widest') ?? 'strictest'

export const ALL_ACTIONS = Object.keys(ACTION_TABLE) as ActionKey[]

/**
 * 取某个角色集合在某个动作上的授权等级。
 * - strictest：多角色取更严（PRD 默认）
 * - widest：多角色取更宽（仅用于对比实验，不要在生产用）
 */
export function grantOf(user: Pick<User, 'roles'> | null | undefined, action: ActionKey): Grant {
  if (!user || !user.roles?.length) return 'none'
  const row = ACTION_TABLE[action]
  if (!row) return 'none'
  const grants: Grant[] = user.roles.map((role) => row[role] ?? 'none')
  return STRATEGY === 'widest'
    ? grants.reduce((a, b) => (RANK[a] >= RANK[b] ? a : b), 'none' as Grant)
    : grants.reduce((a, b) => (RANK[a] <= RANK[b] ? a : b), 'full' as Grant)
}

/** 有没有入口（full 或 limited 都算有） */
export function can(user: Pick<User, 'roles'> | null | undefined, action: ActionKey): boolean {
  return grantOf(user, action) !== 'none'
}

/** 是否"完全"可用（用于区分 完全 / 受限 的按钮态） */
export function canFull(user: Pick<User, 'roles'> | null | undefined, action: ActionKey): boolean {
  return grantOf(user, action) === 'full'
}

/** 是否只有"受限"权限（用于给学生按钮加提示） */
export function isLimited(user: Pick<User, 'roles'> | null | undefined, action: ActionKey): boolean {
  return grantOf(user, action) === 'limited'
}

/** 按权限过滤左侧菜单 */
export function menusOf(user: Pick<User, 'roles'> | null | undefined): MenuItem[] {
  return MENUS.filter((m) => can(user, m.action))
}

export { MENUS as ALL_MENUS }
