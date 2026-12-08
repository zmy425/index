/// <reference types="vite/client" />

declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<Record<string, unknown>, Record<string, unknown>, unknown>
  export default component
}

interface ImportMetaEnv {
  readonly VITE_USE_MOCK: string
  readonly VITE_API_BASE: string
  readonly VITE_PROXY_TARGET?: string
  /** 开发期 ?as=xxx 快捷登录的密码：mock 为 123456，乙的后端为 Passw0rd! */
  readonly VITE_DEV_PASSWORD?: string
  /** 学院统一身份认证入口（未配置时 SSO 按钮显示"未接入"） */
  readonly VITE_SSO_AUTHORIZE_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
