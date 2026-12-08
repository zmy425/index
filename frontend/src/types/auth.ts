export type RoleCode = 'principal' | 'teacher' | 'student'

export interface User {
  id: string
  name: string
  account: string
  /** 一人可有多角色；权限按"取更严"计算，见 policy/can.ts */
  roles: RoleCode[]
  /** 展示用：所属部门 / 身份说明 */
  title?: string
}

export interface LoginPayload {
  account: string
  password: string
}

export interface LoginResult {
  token: string
  user: User
}

export const ROLE_META: Record<RoleCode, { label: string; short: string; tag: 'danger' | 'warning' | 'success' | 'info' }> = {
  principal: { label: '院长', short: '院', tag: 'danger' },
  teacher: { label: '教师', short: '师', tag: 'warning' },
  student: { label: '学生/项目成员', short: '生', tag: 'success' },
}
