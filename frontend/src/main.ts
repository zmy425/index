import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import 'element-plus/dist/index.css'

import App from './App.vue'
import router from './router'
import { setUnauthorizedHandler, USE_MOCK } from './api/http'
import { installPermissionDirective } from './policy/directive'
import { useAuthStore } from './stores/auth'
import './styles/index.css'
import './styles/polish.css'

async function bootstrap() {
  const app = createApp(App)

  app.use(createPinia())
  app.use(ElementPlus, { locale: zhCn })

  for (const [name, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(name, component)
  }

  installPermissionDirective(app)

  /**
   * 全局渲染错误兜底：以前组件里一旦抛错（比如 `META[未知值].label`），
   * Vue 会中断渲染但不报错到界面——表现为"页面还在，点菜单没反应"。
   * 现在至少把错误亮出来，方便一眼定位。
   */
  app.config.errorHandler = (error, _instance, info) => {
    console.error('[渲染错误]', info, error)
    if (typeof window !== 'undefined') {
      const message = error instanceof Error ? error.message : String(error)
      // 动态引入避免循环依赖；失败也不影响主流程
      void import('element-plus')
        .then(({ ElMessage }) => {
          ElMessage.error({
            message: `页面渲染出错：${message}（已记录到控制台，请刷新页面）`,
            duration: 6000,
          })
        })
        .catch(() => {})
    }
  }

  // 开发期快捷登录：任意地址加 ?as=teacher / ?as=principal / ?as=student 即自动登录该账号。
  // 密码跟数据源走：mock 是 123456，乙的后端是 Passw0rd!，用 VITE_DEV_PASSWORD 覆盖。
  // 只作用于 DEV 构建，用于快速核对某个角色的界面（也方便截图与验收）。
  if (import.meta.env.DEV) {
    const account = new URLSearchParams(window.location.search).get('as')
    const auth = useAuthStore()
    if (account && !auth.token) {
      const password = import.meta.env.VITE_DEV_PASSWORD || '123456'
      // 后端（非 mock）的院长账号叫 dean，mock 里叫 principal，这里做一次别名
      const realAccount = !USE_MOCK && account === 'principal' ? 'dean' : account
      try {
        await auth.login({ account: realAccount, password })
      } catch {
        // 账号不存在或密码不对就安静忽略，正常走登录页
      }
    }
  }

  // 令牌失效 → 清状态并回登录页（避免 axios 层直接依赖 router 造成循环引用）
  setUnauthorizedHandler(() => {
    const auth = useAuthStore()
    auth.clear()
    if (router.currentRoute.value.name !== 'login') {
      void router.replace({ name: 'login' })
    }
  })

  app.use(router)
  await router.isReady()
  app.mount('#app')
}

void bootstrap()
