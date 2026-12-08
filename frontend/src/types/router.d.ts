import type { ActionKey } from '@/policy/can'

declare module 'vue-router' {
  interface RouteMeta {
    /** 公开页面：不需要登录 */
    public?: boolean
    title?: string
    /** 进入该路由所需的动作权限；缺失则只校验登录 */
    action?: ActionKey
    /** 占位页用：该模块计划交付的周次 */
    week?: string
  }
}
