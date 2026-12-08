import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { authApi } from '@/api/auth'
import { clearToken, getToken, setToken } from '@/api/token'
import { getAuthProvider, type AuthProviderId } from '@/auth/providers'
import type { LoginPayload, RoleCode, User } from '@/types/auth'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string>(getToken())
  const user = ref<User | null>(null)
  const loading = ref(false)

  const isLoggedIn = computed(() => Boolean(token.value))
  const roles = computed<RoleCode[]>(() => user.value?.roles ?? [])
  const displayName = computed(() => user.value?.name ?? '未登录')

  /** 契约返回的 user.id 是数字，前端内部统一用字符串 id 比较 */
  function normalize(user: User): User {
    return { ...user, id: String(user.id) }
  }

  /** 按登录方式登录（默认账号密码；SSO 接入后传 'sso'） */
  async function loginWith(providerId: AuthProviderId, payload: LoginPayload): Promise<User> {
    loading.value = true
    try {
      const result = await getAuthProvider(providerId).login(payload)
      token.value = result.token
      setToken(result.token)
      user.value = normalize(result.user)
      return user.value
    } finally {
      loading.value = false
    }
  }

  async function login(payload: LoginPayload): Promise<User> {
    return loginWith('local', payload)
  }

  /** 刷新页面后靠它恢复登录态 */
  async function fetchMe(): Promise<User | null> {
    if (!token.value) return null
    const me = await authApi.me()
    user.value = normalize(me)
    return user.value
  }

  async function logout(): Promise<void> {
    try {
      await authApi.logout()
    } catch {
      // 后端不可用时也要能退出，忽略异常
    } finally {
      clear()
    }
  }

  function clear(): void {
    token.value = ''
    user.value = null
    clearToken()
  }

  return { token, user, roles, loading, isLoggedIn, displayName, login, loginWith, fetchMe, logout, clear }
})
