import type { LoginPayload, LoginResult, User } from '@/types/auth'
import { request } from './http'

export const authApi = {
  login(payload: LoginPayload): Promise<LoginResult> {
    return request.post<LoginResult>('/auth/login', payload, undefined, { silent: true })
  },
  me(): Promise<User> {
    return request.get<User>('/auth/me', undefined, { silent: true })
  },
  logout(): Promise<null> {
    return request.post<null>('/auth/logout', undefined, undefined, { silent: true })
  },
}
