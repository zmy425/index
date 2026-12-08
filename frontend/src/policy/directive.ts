import type { App, DirectiveBinding } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { can, type ActionKey } from './can'

/**
 * 按钮级权限指令：
 *   v-can="'project:create'"           无权限 → 直接移除元素
 *   v-can.disable="'project:approve'"  无权限 → 置灰不可点（保留占位，便于说明为什么点不了）
 */
export function installPermissionDirective(app: App) {
  app.directive('can', {
    mounted(el: HTMLElement, binding: DirectiveBinding<ActionKey | ActionKey[]>) {
      const auth = useAuthStore()
      const actions = Array.isArray(binding.value) ? binding.value : [binding.value]
      const allowed = actions.every((action) => can(auth.user, action))
      if (allowed) return

      if (binding.modifiers.disable) {
        el.setAttribute('disabled', 'disabled')
        el.setAttribute('aria-disabled', 'true')
        el.classList.add('is-disabled')
        el.style.pointerEvents = 'none'
        el.style.opacity = '0.5'
        el.title = '当前角色无权执行该操作'
      } else {
        el.parentNode?.removeChild(el)
      }
    },
  })
}
