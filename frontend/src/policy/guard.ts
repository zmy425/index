/**
 * 路由准入判定（纯函数）。
 *
 * 为什么从 router 里抽出来：
 *   路由守卫跑在浏览器里，验收脚本测不到。抽成纯函数后，
 *   "学生访问 /approvals 被拦到 403" 就变成了一条可以自动断言的用例（verify-w1 的 C7），
 *   W7 的权限回归也能直接复用它，不用起浏览器。
 */
import type { User } from '@/types/auth'
import { can, type ActionKey } from './can'

export type GuardDecision =
  | { type: 'allow' }
  | { type: 'redirect-login' }
  | { type: 'forbidden' }

export interface GuardInput {
  meta: {
    /** 公开页（登录页、403、404） */
    public?: boolean
    /** 进入该路由所需的动作权限 */
    action?: ActionKey
  }
  token: string | null | undefined
  user: User | null | undefined
  /** 恢复登录态是否失败（fetchMe 抛错，比如令牌过期） */
  restoreFailed?: boolean
}

export function resolveAccess(input: GuardInput): GuardDecision {
  if (input.meta.public) return { type: 'allow' }
  if (input.restoreFailed) return { type: 'redirect-login' }
  if (!input.token) return { type: 'redirect-login' }
  if (!input.user) return { type: 'redirect-login' }

  const action = input.meta.action
  if (action && !can(input.user, action)) return { type: 'forbidden' }

  return { type: 'allow' }
}
