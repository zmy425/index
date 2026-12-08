/**
 * 清理 Vite 的本地缓存。
 *
 * 为什么需要它：在 Windows 上这个项目已经踩过两次同类问题——
 *   1. 依赖预构建 / SFC 转换缓存里留下坏掉的中间产物，
 *      浏览器弹出 [vue/compiler-sfc] Unexpected token，但 vue-tsc 类型检查却是通过的；
 *   2. CSS 的 HMR 会把旧 <style> 累积在页面里，导致"改了样式没反应"。
 * 这两种情况都不是代码问题，清缓存 + 重启 dev server 即可。
 *
 * 用法：
 *   npm run dev:clean   # 清缓存后启动（推荐：改完依赖/主题/大面积样式后用）
 *   npm run clean       # 只清缓存
 */
import { rmSync, existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const targets = ['node_modules/.vite', 'node_modules/.vite-temp', 'dist']

let cleared = 0
for (const rel of targets) {
  const abs = join(root, rel)
  if (!existsSync(abs)) continue
  rmSync(abs, { recursive: true, force: true })
  console.log(`已删除 ${rel}`)
  cleared += 1
}

if (cleared === 0) console.log('没有需要清理的缓存')
else console.log('缓存已清理。请重新启动 dev server（npm run dev）并在浏览器里强制刷新 Ctrl+F5')
