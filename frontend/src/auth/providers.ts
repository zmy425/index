/**
 * 登录方式的可扩展点（W1 checklist 的一条：先自建账号，但预留 SSO 的位置）。
 *
 * PRD 第 7 章把"统一身份与单点登录"列为待确认事项，院办可能给 CAS / OAuth2 / OIDC 中的任意一种。
 * 这里先把接口定死：以后接 SSO 只需要实现 ssoProvider.login()，页面与 store 都不用改。
 */
import { authApi } from '@/api/auth'
import { ApiError, ErrorCode } from '@/types/common'
import type { LoginPayload, LoginResult } from '@/types/auth'

export type AuthProviderId = 'local' | 'sso'

export interface AuthProvider {
  id: AuthProviderId
  label: string
  /** 是否已配置好可用；未配置时登录页显示"未接入"而不是报错 */
  isReady(): boolean
  login(payload: LoginPayload): Promise<LoginResult>
}

const localProvider: AuthProvider = {
  id: 'local',
  label: '账号密码',
  isReady: () => true,
  login: (payload) => authApi.login(payload),
}

const ssoProvider: AuthProvider = {
  id: 'sso',
  label: '学院统一身份（SSO）',
  isReady: () => Boolean(import.meta.env.VITE_SSO_AUTHORIZE_URL),
  async login() {
    // TODO(待院办给出协议后再实现，约 1 天)：
    //   1. 跳转 `${VITE_SSO_AUTHORIZE_URL}?client_id=...&redirect_uri=...&state=...`
    //   2. 回调页拿 code，调后端 `POST /api/auth/sso/callback` 换 token
    //   3. 后端返回的 user.roles 仍需映射到 principal / teacher / student
    //      并继续遵守 permissions.json 的"多角色取更严"
    throw new ApiError(
      ErrorCode.INTERNAL,
      'SSO 尚未接入：待院办给出协议后配置 VITE_SSO_AUTHORIZE_URL',
    )
  },
}

export const AUTH_PROVIDERS: AuthProvider[] = [localProvider, ssoProvider]

export function getAuthProvider(id: AuthProviderId = 'local'): AuthProvider {
  const found = AUTH_PROVIDERS.find((provider) => provider.id === id)
  if (!found) throw new ApiError(ErrorCode.INTERNAL, `未知的登录方式：${id}`)
  return found
}
